# Sent by the Installer over authenticated SSH, before using any bundle code.
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import zlib


class BoundedHeader(tarfile.TarInfo):
    # Reject oversized extended headers before tarfile allocates their payload.
    def _extension(self, archive, parse):
        depth = getattr(archive, "bundle_header_depth", 0)
        if not 0 < self.size <= 65536 or depth >= 4:
            raise ValueError("oversized or nested bundle header")
        archive.bundle_header_depth = depth + 1
        try:
            return parse(archive)
        finally:
            archive.bundle_header_depth = depth

    def _proc_pax(self, archive):
        return self._extension(archive, super()._proc_pax)

    def _proc_gnulong(self, archive):
        return self._extension(archive, super()._proc_gnulong)

    def _reject_sparse(self, *args):
        raise ValueError("sparse bundle member")

    _proc_sparse = _reject_sparse
    _proc_gnusparse_00 = _reject_sparse
    _proc_gnusparse_01 = _reject_sparse
    _proc_gnusparse_10 = _reject_sparse


def reuse_images(candidate, entries, images, size, digest):
    """Run under prepare.lock. Link only immutable TARs from the active release."""
    import yaml

    def checked(path, directory=False):
        info = path.lstat()
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        if not kind(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("unsafe runtime entry")
        return info

    releases = candidate.parent
    root = releases.parent
    active = Path(os.readlink(root / "current"))
    if active.parent != releases or not re.fullmatch("[0-9a-f]{64}", active.name):
        raise ValueError("unexpected active release")
    checked(active, True)
    manifest = active / "manifest.yaml"
    if checked(manifest).st_size > 16 * 1024 * 1024:
        raise ValueError("oversized manifest")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != active.name:
        raise ValueError("active manifest changed")
    old = yaml.safe_load(raw)
    if old["imageArchive"] != {"path": "offline-images.tar.gz", "size": size, "sha256": digest}:
        raise ValueError("different archive")
    expected = {item["path"]: item for item in entries if item["path"] in images}
    if not expected or set(expected) != {image["archiveRef"] for image in old["containerImages"]}:
        raise ValueError("different image index")
    existing = {item["path"]: item for item in old["components"] if item["path"] in expected}
    if existing != expected:
        raise ValueError("different image components")
    for name, item in expected.items():
        if not name.startswith("runtime/artifacts/offline-images/") or any(
                part in ("", ".", "..") for part in name.split("/")):
            raise ValueError("invalid archive path")
        source = active
        for part in Path(name).parts[:-1]:
            source = source / part
            checked(source, True)
        if checked(active / name).st_size != item["size"]:
            raise ValueError("incomplete image")
        target = candidate / name
        target.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        os.link(active / name, target, follow_symlinks=False)


def verified_unpack(stage, candidate, entries, images=(), packed_size=0, images_only=False):
    expected = {}
    for entry in entries:
        name = entry["path"]
        if name in expected or any(part in ("", ".", "..") for part in name.split("/")):
            raise ValueError("invalid expected path")
        expected[name] = (entry["size"], entry["sha256"])

    if any(not name.startswith("runtime/artifacts/") or name not in expected for name in images):
        raise ValueError("invalid image archive reference")
    total = sum(size for size, _ in expected.values())
    done = last = 0
    if packed_size:
        # Run the same bounded extractor twice. The second pass reads only
        # the compressed Docker payload, after Python is available.
        expected = {name: item for name, item in expected.items() if (name in images) == images_only}
        if images_only:
            done = total - sum(size for size, _ in expected.values())
    elif images_only:
        raise ValueError("image archive not declared")

    def write_component(name, data, size, digest):
        nonlocal done, last
        target = candidate / name
        target.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        checksum = None if name in images else hashlib.sha256()
        with target.open("xb") as output:
            while size:
                block = data.read(min(size, 1024 * 1024))
                if not block:
                    raise ValueError("truncated component")
                if checksum is not None:
                    checksum.update(block)
                output.write(block)
                size -= len(block)
                done += len(block)
                percent = min(99, done * 100 // total)
                if percent > last:
                    print(f"PI_VERIFY={percent}", flush=True)
                    last = percent
            if data.read(1):
                raise ValueError("oversized component")
        if checksum is not None and "sha256:" + checksum.hexdigest() != digest:
            raise ValueError("component checksum mismatch")

    def extract(stream):
        with tarfile.open(fileobj=stream, mode="r|", tarinfo=BoundedHeader, bufsize=1024 * 1024) as archive:
            for member in archive:
                size, digest = expected.pop(member.name)
                if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or member.sparse is not None or member.size != size:
                    raise ValueError("unexpected member type or size")
                with archive.extractfile(member) as data:
                    write_component(member.name, data, size, digest)

    directory = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        filename = "offline-images.tar.gz" if images_only else "bundle.tar"
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.fstat(directory).st_uid:
                raise ValueError("unsafe archive")
            if images_only:
                if info.st_size != packed_size:
                    raise ValueError("wrong image archive size")
                with gzip.GzipFile(fileobj=source, mode="rb") as raw:
                    extract(raw)
                    # Consume the bounded tar padding and force gzip CRC validation.
                    tail = raw.read(10241)
                    if len(tail) > 10240 or any(tail):
                        raise ValueError("unexpected image archive trailer")
                if expected:
                    raise ValueError("missing Docker archive")
                return
            extract(source)
            # Direct SCP uses the manifest component index, with manifest.yaml at zero.
            for index, entry in enumerate(entries):
                name = entry["path"]
                if name not in expected or name not in images:
                    continue
                size, digest = expected.pop(name)
                fd = os.open(f"image-{index}", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as data:
                    info = os.fstat(data.fileno())
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                            or info.st_uid != os.fstat(directory).st_uid or info.st_size != size):
                        raise ValueError("unsafe or incomplete image")
                    write_component(name, data, size, digest)
            if expected:
                raise ValueError("bundle components missing")
            for directory_name in ("runtime/packages", "runtime/python"):
                (candidate / directory_name).mkdir(mode=0o750, parents=True, exist_ok=True)
    finally:
        os.close(directory)


if __name__ == "__main__":
    os.umask(0o027)
    try:
        entries = json.loads(base64.b64decode(verified_manifest))
        images = json.loads(base64.b64decode(image_archives))
        if sys.argv[3] == "reuse":
            reuse_images(Path(sys.argv[2]), entries, images, packed_image_size, packed_digest)
        else:
            verified_unpack(sys.argv[1], Path(sys.argv[2]), entries, images, packed_image_size, sys.argv[3] == "images")
    except (OSError, EOFError, ValueError, KeyError, tarfile.TarError, zlib.error):
        sys.exit(78)
