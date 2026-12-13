#!/usr/bin/env python3
"""Extend the GitLab runtime artifact with registry images or local Docker-save archives."""

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

import yaml


REGISTRY = "evoscada-docker.artifacts.tn.tngrp.ru"
ARCHIVE = "execution-runtime-bundle.tar.gz"
BUILDER = "ansible-core/tools/build_execution_runtime_bundle.py"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_bundle(root):
    """Verify only regular files in this tree, never follow paths from the manifest."""
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"unsafe bundle entry: {path}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path
    manifest = yaml.safe_load(files.pop("manifest.yaml").read_bytes())
    if (manifest["apiVersion"] != "platform.installer/execution-bundle/v1alpha1"
            or manifest["kind"] != "ExecutionRuntimeBundle" or not manifest["bundleVersion"]
            or manifest["bootstrapProtocol"] != "v1alpha1" or not manifest["coreVersion"]
            or not manifest["platforms"] or BUILDER not in files):
        raise ValueError("invalid runtime bundle manifest")
    for field in ("catalogDigest", "schemaDigest"):
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", manifest[field]):
            raise ValueError(f"invalid {field}")
    components = manifest["components"]
    if [item["path"] for item in components] != sorted(files):
        raise ValueError("bundle files do not match the sorted component list")
    for item in components:
        path = files[item["path"]]
        if path.stat().st_size != item["size"] or "sha256:" + sha256(path) != item["sha256"]:
            raise ValueError(f"component checksum mismatch: {item['path']}")
    by_path = {item["path"]: item for item in components}
    for source in manifest.get("artifactSources", []):
        component = by_path[source["ref"]]
        if (not source["ref"].startswith("runtime/artifacts/") or source["size"] != component["size"]
                or source["sha256"] != component["sha256"] or source["digest"] != component["sha256"]):
            raise ValueError(f"artifact checksum mismatch: {source['ref']}")
    seen = set()
    for image in manifest.get("containerImages", []):
        platform = image["platform"]
        key = (image["reference"], platform["architecture"], platform.get("variant", ""))
        if (not image["reference"] or key in seen or platform["os"] != "linux"
                or platform["architecture"] not in ("amd64", "arm64")
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", image["imageId"])
                or not image["archiveRef"].startswith("runtime/artifacts/") or image["archiveRef"] not in files):
            raise ValueError("invalid bundle image index")
        seen.add(key)
    return manifest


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
        manifest = verify_bundle(base)
        version = args.bundle_version or manifest["bundleVersion"] + "-offline"
        if manifest.get("containerImages") or version == manifest["bundleVersion"]:
            raise ValueError("expected an image-free base and a new bundle version")
        # Already shipped builders call an executable twice via --validator.
        validator = work / "verify-bundle"
        command = shlex.join([sys.executable, "-B", str(Path(__file__).resolve())])
        validator.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
        validator.chmod(0o700)
        images_dir = args.images_dir
        if images:
            images_dir = work / "images"
            download(images, args.registry, images_dir, username, password)
        result = work / "extended"
        subprocess.run([sys.executable, "-B", base / BUILDER, "--base-bundle", base, "--images-dir", images_dir,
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
        if len(sys.argv) == 5 and sys.argv[1:4] == ["-command", "validate-bundle", "-bundle"]:
            verify_bundle(Path(sys.argv[4]))
        else:
            build(parser.parse_args())
    except (KeyError, TypeError, AttributeError):
        parser.exit(1, "Offline build failed: malformed bundle manifest\n")
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"{error.cmd[0]} failed with exit code {error.returncode}\n")
    except (OSError, ValueError, tarfile.TarError, EOFError, yaml.YAMLError) as error:
        parser.exit(1, f"Offline build failed: {error}\n")


if __name__ == "__main__":
    main()
