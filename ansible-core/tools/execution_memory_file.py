"""Pass invocation-scoped secrets to tools that require real file paths."""
from contextlib import contextmanager
import ctypes
import mmap
import os
import tempfile

from execution_lifecycle import LifecycleError


@contextmanager
def memory_file(content):
    """Keep one private tmpfs file locked in RAM for the calling operation."""
    root = "/dev/shm"
    try:
        device = os.stat(root).st_dev
        device_id = f"{os.major(device)}:{os.minor(device)}"
        with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
            if os.path.realpath(root) != root or not any(
                line.split()[2:5:2] == [device_id, root] and line.split(" - ", 1)[1].split()[0] == "tmpfs"
                for line in mounts
            ):
                raise LifecycleError("EXECUTION_MEMORY_FILE_UNAVAILABLE")
        directory = tempfile.TemporaryDirectory(prefix="platform-installer-input-", dir=root)
    except OSError:
        raise LifecycleError("EXECUTION_MEMORY_FILE_UNAVAILABLE") from None
    with directory as temporary:
        path = os.path.join(temporary, "input")
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except OSError:
            raise LifecycleError("EXECUTION_MEMORY_FILE_UNAVAILABLE") from None
        try:
            try:
                os.ftruncate(descriptor, len(content))
                pages = mmap.mmap(descriptor, len(content))
            except (OSError, ValueError):
                raise LifecycleError("EXECUTION_MEMORY_FILE_UNAVAILABLE") from None
            with pages:
                address = ctypes.addressof(ctypes.c_char.from_buffer(pages))
                if ctypes.CDLL(None).mlock(ctypes.c_void_p(address), ctypes.c_size_t(len(content))) != 0:
                    raise LifecycleError("EXECUTION_MEMORY_FILE_UNAVAILABLE")
                try:
                    pages[:] = content
                    yield path
                finally:
                    pages[:] = b"\0" * len(content)
        finally:
            os.close(descriptor)
