#!/usr/bin/env python3
"""Extend the GitLab runtime artifact with registry images or local Docker-save archives."""

import argparse
import getpass
import gzip
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import time
import shutil
import subprocess
import sys
import tarfile
import tempfile
import warnings

import yaml


REGISTRY = "evoscada-docker.artifacts.tn.tngrp.ru"
ARCHIVE = "execution-runtime-bundle.tar.gz"
IMAGE_ARCHIVE = "offline-images.tar.gz"
BUILDER = "ansible-core/tools/build_execution_runtime_bundle.py"


GIB = 1024 ** 3


def progress(message):
    print(message, flush=True)


def check_space(path, reserve, required=0):
    free = shutil.disk_usage(path).free
    if free < reserve + required:
        raise ValueError(f"low disk space on {path}: {free/GIB:.2f} GiB free, "
                         f"need {required/GIB:.2f} GiB plus {reserve/GIB:.2f} GiB reserve")
    return free


def sha256(path):
    digest = hashlib.sha256()
    last = time.monotonic()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            if time.monotonic() - last >= 5:
                progress(f"SHA256 {path.name}: {stream.tell()/path.stat().st_size:.1%}")
                last = time.monotonic()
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
    by_path = {item["path"]: item for item in components}
    if list(by_path) != sorted(by_path) or len(by_path) != len(components):
        raise ValueError("invalid component order")
    physical = dict(by_path)
    if "imageArchive" in manifest:
        packed = manifest["imageArchive"]
        refs = {image["archiveRef"] for image in manifest["containerImages"]}
        if (not refs or packed["path"] != IMAGE_ARCHIVE or IMAGE_ARCHIVE in physical
                or any(not ref.startswith("runtime/artifacts/offline-images/") for ref in refs)
                or any(source["ref"] in refs for source in manifest.get("artifactSources", []))):
            raise ValueError("invalid image archive")
        for ref in refs:
            physical.pop(ref)
        physical[IMAGE_ARCHIVE] = packed
    if set(physical) != set(files):
        raise ValueError("bundle files do not match the sorted component list")
    for item in physical.values():
        path = files[item["path"]]
        if path.stat().st_size != item["size"] or "sha256:" + sha256(path) != item["sha256"]:
            raise ValueError(f"component checksum mismatch: {item['path']}")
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
                or not image["archiveRef"].startswith("runtime/artifacts/") or image["archiveRef"] not in by_path):
            raise ValueError("invalid bundle image index")
        seen.add(key)
    return manifest


def unpack_base(artifacts, work, reserve):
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
                check_space(work, reserve, member.size)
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


def monitored(command, work, reserve, docker_root, stdout=None):
    """Stop the client if either local filesystem runs into its reserve."""
    def sample():
        free = check_space(work, reserve)
        status = f"work free {free/GIB:.2f} GiB"
        if docker_root:
            status += f", Docker free {check_space(docker_root, reserve)/GIB:.2f} GiB"
        return status

    progress(f"{command[3]}: {sample()}")
    with subprocess.Popen(command, stdout=stdout) as process:
        try:
            last = time.monotonic()
            while process.poll() is None:
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    status = sample()
                    if time.monotonic() - last >= 10:
                        progress(status)
                        last = time.monotonic()
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
            if command[3] != "pull":
                sample()
        except BaseException:
            if process.poll() is None:
                process.kill()
            raise


def download(docker, image, target, reserve, docker_root, keep):
    def image_id():
        return subprocess.check_output(docker + ["image", "ls", "--no-trunc", "--quiet", image],
                                       text=True).strip()

    existed = bool(image_id())
    monitored(docker + ["pull", "--platform", "linux/amd64", image], target.parent, reserve, docker_root)
    pulled = image_id()
    if not pulled:
        raise ValueError(f"image not found after pull: {image}")
    try:
        if docker_root:
            check_space(docker_root, reserve)
        size = int(subprocess.check_output(docker + ["image", "inspect", "--format", "{{.Size}}", image]))
        check_space(target.parent, reserve, size)
        with target.open("xb") as output:
            monitored(docker + ["save", image], target.parent, reserve, docker_root, stdout=output)
    finally:
        if not keep and not existed and image_id() == pulled:
            subprocess.run(docker + ["image", "rm", image], check=True)


class ImageReader:
    """Hash the exact bytes passed to tarfile and report compression progress."""

    def __init__(self, source, size, archive, reserve):
        self.source = source
        self.size = size
        self.archive = archive
        self.reserve = reserve
        self.digest = hashlib.sha256()
        self.last = 0

    def read(self, count):
        free = check_space(self.archive.parent, self.reserve, count)
        chunk = self.source.read(count)
        self.digest.update(chunk)
        now = time.monotonic()
        if now - self.last >= 5 or self.source.tell() == self.size:
            progress(f"Packing {self.source.tell()/self.size:.1%} of {self.size/GIB:.2f} GiB, "
                     f"bundle {self.archive.stat().st_size/GIB:.2f} GiB, free {free/GIB:.2f} GiB")
            self.last = now
        return chunk


def pack_images(stream, archive, work, manifest, builder, args, images, username, password, reserve):
    docker_root = None
    if images:
        config = work / ".runtime/secrets/docker"
        config.mkdir(mode=0o700, parents=True)
        docker = ["docker", "--config", str(config)]
        root = subprocess.check_output(docker + ["info", "--format", "{{.DockerRootDir}}"], text=True).strip()
        if root and os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock").startswith("unix:"):
            try:
                shutil.disk_usage(root)
                docker_root = root
            except OSError:
                pass
        if not docker_root:
            progress("Docker storage is not accessible locally; monitoring the output filesystem only")
        subprocess.run(docker + ["login", args.registry, "--username", username, "--password-stdin"],
                       input=password.encode(), check=True)
        sources = images
    else:
        sources = sorted(p for p in args.images_dir.iterdir() if p.name.endswith((".tar", ".tar.gz", ".tgz")))
        if not sources or any(p.is_symlink() or not p.is_file() for p in sources):
            raise ValueError("expected regular Docker-save archives in --images-dir")

    entries = []
    for number, item in enumerate(sources, 1):
        progress(f"[{number}/{len(sources)}] {item}, free {check_space(work, reserve)/GIB:.2f} GiB")
        if images:
            source = work / "current.tar"
            download(docker, item, source, reserve, docker_root, args.keep_images)
        else:
            source = item
        progress("Checking image tags and layer checksums")
        before = source.stat()
        records = builder["docker_save_images"](source)
        if images and {entry["reference"] for entry in records} != {item}:
            raise ValueError(f"Docker archive tags do not match {item}")
        suffix = ".tar.gz" if source.name.endswith((".tar.gz", ".tgz")) else ".tar"
        relative = f"runtime/artifacts/offline-images/{number:04d}{suffix}"
        entries.extend(dict(entry, archiveRef=relative) for entry in records)
        with source.open("rb") as incoming:
            info = stream.gettarinfo(fileobj=incoming, arcname=relative)
            reader = ImageReader(incoming, info.size, archive, reserve)
            stream.addfile(info, reader)
        after = source.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError(f"image archive changed: {source}")
        manifest["components"].append(dict(path=relative, size=info.size, sha256="sha256:" + reader.digest.hexdigest()))
        if images:
            source.unlink()
    manifest["containerImages"] = builder["image_index"](entries)


def verify_archive(archive, manifest):
    """Read back the compressed result once without unpacking it to disk."""
    refs = {image["archiveRef"] for image in manifest["containerImages"]}
    expected = {item["path"]: item for item in manifest["components"] if item["path"] in refs}
    last = time.monotonic()
    with gzip.open(archive, "rb") as raw, tarfile.open(fileobj=raw, mode="r|", bufsize=1024 * 1024) as stream:
        for member in stream:
            item = expected.pop(member.name, None)
            if not item or not member.isfile() or item["size"] != member.size:
                raise ValueError(f"unexpected output component: {member.name}")
            digest = hashlib.sha256()
            with stream.extractfile(member) as incoming:
                for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
                    digest.update(chunk)
                    if time.monotonic() - last >= 5:
                        progress(f"Verifying {member.name}: {incoming.tell()/member.size:.1%}")
                        last = time.monotonic()
            if "sha256:" + digest.hexdigest() != item["sha256"]:
                raise ValueError(f"output checksum mismatch: {member.name}")
        # Consume gzip trailer to check the CRC even after tar end markers.
        while raw.read(1024 * 1024):
            pass
    if expected:
        raise ValueError("incomplete output archive")


def registry_credentials(registry, username, password):
    username = username.strip()
    if username and password:
        return username, password
    if not sys.stdin.isatty():
        missing = [key for key, value in (("EVOSCADA_DOCKER_USER", username),
                                          ("EVOSCADA_DOCKER_PASSWORD", password)) if not value]
        raise ValueError("non-interactive registry login requires " + " and ".join(missing))
    try:
        if not username:
            username = input(f"Логин для {registry}: ").strip()
            if not username:
                raise ValueError("Логин не может быть пустым")
        if not password:
            with warnings.catch_warnings():
                # Never fall back to echoing the password on an unsupported terminal.
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass(f"Пароль для {registry}: ")
            if not password:
                raise ValueError("Пароль не может быть пустым")
    except getpass.GetPassWarning:
        raise ValueError("Скрытый ввод недоступен. Задайте EVOSCADA_DOCKER_PASSWORD") from None
    except (EOFError, KeyboardInterrupt):
        raise ValueError("Ввод учётных данных отменён") from None
    return username, password


def build(args):
    username = os.environ.pop("EVOSCADA_DOCKER_USER", "")
    password = os.environ.pop("EVOSCADA_DOCKER_PASSWORD", "")
    output = args.output.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError(f"output already exists: {output}")
    images = []
    if args.images_dir is None:
        images = image_list(args.images_file or Path("images.txt"), args.registry)
        username, password = registry_credentials(args.registry, username, password)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".offline-") as temp:
        work = Path(temp)
        reserve = int(args.min_free_gb * GIB)
        if reserve < 0:
            raise ValueError("reserve must be non-negative")
        progress(f"Checking base bundle, free {check_space(work, reserve)/GIB:.2f} GiB")
        base = unpack_base(args.artifacts, work, reserve)
        manifest = verify_bundle(base)
        version = args.bundle_version or manifest["bundleVersion"] + "-offline"
        if manifest.get("containerImages") or version == manifest["bundleVersion"]:
            raise ValueError("expected an image-free base and a new bundle version")
        # Reserve the archive namespace before any Docker operations.
        archive = base / IMAGE_ARCHIVE
        if archive.exists() or (base / "runtime/artifacts/offline-images").exists():
            raise ValueError("base already contains offline images")
        sys.dont_write_bytecode = True
        builder = runpy.run_path(str(base / BUILDER))
        manifest["bundleVersion"] = version
        release = work / "release"
        release.mkdir()
        progress("Packing Docker archives only")
        with tarfile.open(archive, "x:gz", compresslevel=1, copybufsize=1024 * 1024) as stream:
            pack_images(stream, archive, work, manifest, builder, args, images, username, password, reserve)
        manifest["components"].sort(key=lambda component: component["path"])
        check_space(work, reserve)
        progress(f"Verifying {archive.stat().st_size/GIB:.2f} GiB image archive")
        verify_archive(archive, manifest)
        manifest["imageArchive"] = dict(path=IMAGE_ARCHIVE, size=archive.stat().st_size,
                                        sha256="sha256:" + sha256(archive))
        if "build_timestamp" in builder:
            builder["write_manifest"](base, manifest, built_at=builder["build_timestamp"]())
        else:
            # Older base artifacts carry a two-argument manifest writer.
            manifest["builtAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            header = {key: manifest.pop(key) for key in ("apiVersion", "kind", "bundleVersion", "builtAt")}
            builder["write_manifest"](base, {**header, **manifest})
        base.rename(release / "execution-bundle")
        release.rename(output)
    print(f"Created {output / 'execution-bundle'} ({version})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("."), help="GitLab artifact directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--images-file", type=Path, help="registry image list (default: images.txt)")
    source.add_argument("--images-dir", type=Path, help="use local Docker-save archives without registry access")
    parser.add_argument("--min-free-gb", type=float, default=1, help="free space reserve in GiB (default: 1)")
    parser.add_argument("--keep-images", action="store_true", help="keep newly pulled Docker tags")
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
    except (OSError, ValueError, OverflowError, tarfile.TarError, EOFError, yaml.YAMLError) as error:
        parser.exit(1, f"Offline build failed: {error}\n")


if __name__ == "__main__":
    main()
