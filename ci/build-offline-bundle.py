#!/usr/bin/env python3
"""Extend the GitLab runtime artifact with registry images or local Docker-save archives."""

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

import yaml


REGISTRY = "evoscada-docker.artifacts.tn.tngrp.ru"
ARCHIVE = "execution-runtime-bundle.tar.gz"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def unpack_base(artifacts, work):
    archive = artifacts / ARCHIVE
    fields = (artifacts / (ARCHIVE + ".sha256")).read_text(encoding="utf-8").split()
    if fields != [sha256(archive), ARCHIVE]:
        raise ValueError("base archive checksum mismatch")
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            path = PurePosixPath(member.name)
            if (not path.parts or path.parts[0] != "execution-bundle" or ".." in path.parts
                    or "\\" in member.name or not (member.isdir() or member.isfile())):
                raise ValueError("unsafe base archive entry")
            target = work / path
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(member) as incoming, target.open("xb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
    return work / "execution-bundle"


def image_list(path, registry):
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?", registry):
        raise ValueError("expected registry hostname with optional port")
    images = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        if name.startswith(registry + "/"):
            name = name[len(registry) + 1:]
        elif "/" in name and ("." in name.split("/")[0] or name.startswith("localhost/")):
            raise ValueError(f"{path}:{number}: unexpected registry")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", name):
            raise ValueError(f"{path}:{number}: expected repository:tag")
        images[f"{registry}/{name}"] = None
    if not images:
        raise ValueError("image list is empty")
    return list(images)


def download(images, registry, destination, username, password):
    destination.mkdir()
    secrets = destination.parent / ".runtime/secrets"
    secrets.mkdir(mode=0o700, parents=True)
    with tempfile.TemporaryDirectory(dir=secrets, prefix="docker-") as config:
        docker = ["docker", "--config", config]
        subprocess.run(docker + ["login", registry, "--username", username, "--password-stdin"],
                       input=password.encode(), check=True)
        for number, image in enumerate(images, 1):
            print(f"[{number}/{len(images)}] {image}", flush=True)
            subprocess.run(docker + ["pull", "--platform", "linux/amd64", image], check=True)
            subprocess.run(docker + ["save", "--output", destination / f"{number:04d}.tar", image], check=True)


def build(args):
    username = os.environ.pop("EVOSCADA_DOCKER_USER", "")
    password = os.environ.pop("EVOSCADA_DOCKER_PASSWORD", "")
    output = args.output.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError(f"output already exists: {output}")
    images = []
    if args.images_dir is None:
        images = image_list(args.images_file or Path("images.txt"), args.registry)
        if not username or not password:
            raise ValueError("set EVOSCADA_DOCKER_USER and EVOSCADA_DOCKER_PASSWORD")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".offline-") as temp:
        work = Path(temp)
        base = unpack_base(args.artifacts, work)
        validator = work / "platform-installer"
        shutil.copyfile(args.artifacts / "platform-installer", validator)
        validator.chmod(0o700)
        subprocess.run([validator, "-command", "validate-bundle", "-bundle", base],
                       check=True, stdout=subprocess.DEVNULL)
        manifest = yaml.safe_load((base / "manifest.yaml").read_bytes())
        builder_path = "ansible-core/tools/build_execution_runtime_bundle.py"
        components = {item["path"] for item in manifest["components"]}
        files = {path.relative_to(base).as_posix() for path in base.rglob("*") if path.is_file()}
        if builder_path not in components or files != components | {"manifest.yaml"}:
            raise ValueError("base archive contents do not match the manifest")
        version = args.bundle_version or manifest["bundleVersion"] + "-offline"
        if manifest.get("containerImages") or version == manifest["bundleVersion"]:
            raise ValueError("expected an image-free base and a new bundle version")
        builder = base / builder_path
        images_dir = args.images_dir
        if images:
            images_dir = work / "images"
            download(images, args.registry, images_dir, username, password)
        result = work / "extended"
        subprocess.run([sys.executable, "-B", builder, "--base-bundle", base, "--images-dir", images_dir,
                        "--validator", validator, "--bundle-version", version, "--output", result], check=True)
        if images:
            indexed = yaml.safe_load((result / "manifest.yaml").read_bytes())["containerImages"]
            if {entry["reference"] for entry in indexed} != set(images):
                raise ValueError("Docker archive tags do not match the requested image list")
            shutil.rmtree(images_dir)
        release = work / "release"
        release.mkdir()
        archive = release / ARCHIVE
        with tarfile.open(archive, "w:gz", compresslevel=1) as stream:
            stream.add(result, arcname="execution-bundle")
        (release / (ARCHIVE + ".sha256")).write_text(f"{sha256(archive)}  {ARCHIVE}\n", encoding="ascii")
        release.rename(output)
    print(f"Created {output / ARCHIVE} ({version})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("."), help="GitLab artifact directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--images-file", type=Path, help="registry image list (default: images.txt)")
    source.add_argument("--images-dir", type=Path, help="use local Docker-save archives without registry access")
    parser.add_argument("--registry", default=REGISTRY)
    parser.add_argument("--bundle-version", help="default: base version with -offline suffix")
    parser.add_argument("--output", type=Path, default=Path("offline"), help="new directory (default: offline)")
    try:
        build(parser.parse_args())
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"{error.cmd[0]} failed with exit code {error.returncode}\n")
    except (OSError, ValueError, tarfile.TarError, EOFError, yaml.YAMLError) as error:
        parser.exit(1, f"Offline build failed: {error}\n")


if __name__ == "__main__":
    main()
