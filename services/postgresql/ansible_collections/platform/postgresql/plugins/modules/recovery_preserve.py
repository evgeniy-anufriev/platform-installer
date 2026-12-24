"""Перед пересозданием узла переносим старые данные в соседние каталоги.

К имени каждого каталога добавляем .platform-recovery-<generation>.
При повторном Apply по номеру устройства и inode проверяем, что под этим
именем сохранился исходный каталог. Новая база может уже занимать старый путь."""
import os
import pwd
import re
import stat
import shutil
import subprocess
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule


def identity(path, uid):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise ValueError("POSTGRES_RECOVERY_DIRECTORY_OWNERSHIP_UNKNOWN")
    return dict(device=info.st_dev, inode=info.st_ino, uid=info.st_uid, gid=info.st_gid)


def command(*args):
    return subprocess.run(args, text=True, capture_output=True, timeout=10, check=True).stdout


def trusted_file(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022


def packaged_timeout_drop_in(path):
    # В RED OS этот файл задаёт тайм-аут для всех служб. Другие настройки
    # могут изменить условия запуска PostgreSQL, поэтому проверяем и содержимое.
    if path != "/usr/lib/systemd/system/service.d/10-timeout-abort.conf":
        return False
    file = Path(path)
    if not trusted_file(file):
        return False
    directives = [line for raw in file.read_text().splitlines()
                  if (line := raw.strip()) and not line.startswith(("#", ";"))]
    return directives == ["[Service]", "TimeoutStopFailureMode=abort"]


def unit_binary(node):
    unit = node["unit"]
    if not re.fullmatch(r"[a-zA-Z0-9._@-]+\.service", unit):
        raise ValueError("POSTGRES_RECOVERY_UNIT_IDENTITY_CHANGED")
    path = Path("/etc/systemd/system") / unit
    if trusted_file(path):
        lines = path.read_text().splitlines()
        pattern = r"ExecStart=(/[a-zA-Z0-9._/-]+)/pg_autoctl run --pgdata " + re.escape(node["data"])
        if node["ownership"] in lines:
            return next((match[1] for line in lines if (match := re.fullmatch(pattern, line))), None)


def inspect(node):
    data = Path(node["data"])
    try:
        binary = unit_binary(node)
        empty = False
    except FileNotFoundError:
        binary = None
        try:
            empty = stat.S_ISDIR(data.lstat().st_mode) and not any(data.iterdir())
        except FileNotFoundError:
            empty = True
    version = data / "PG_VERSION"
    placement = {k: v for k, v in node.items() if k not in ("ownership", "user")}
    placement["machine"] = Path("/etc/machine-id").read_text().strip()
    return dict(node=node, bin=binary, probe=dict(owned=bool(binary), empty=empty, identity=placement,
                port=node["port"], initialized=version.is_file() and not version.is_symlink()))


# Остановленной службы недостаточно. PostgreSQL могли запустить вручную.
def guard_fence(fence, required_space=None):
    unit, data, port = (fence[key] for key in ("unit", "data", "port"))
    if not unit_binary(fence):
        raise ValueError("POSTGRES_RECOVERY_UNIT_IDENTITY_CHANGED")
    unit_path = Path("/etc/systemd/system") / unit
    settings = dict(line.split("=", 1) for line in command(
        "systemctl", "show", unit, "--property=FragmentPath,ActiveState,MainPID,ControlGroup,DropInPaths,NeedDaemonReload"
    ).splitlines() if "=" in line)
    if (settings.get("FragmentPath") != str(unit_path) or settings.get("MainPID") != "0"
            or settings.get("ActiveState") not in ("inactive", "failed")):
        raise ValueError("POSTGRES_RECOVERY_TARGET_NOT_FENCED")
    marker = Path(str(unit_path) + ".d") / ".platform-postgresql-fenced"
    if marker.parent.exists() or marker.parent.is_symlink():
        info = marker.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid or stat.S_IMODE(info.st_mode) not in (0o755, 0o750, 0o700):
            raise ValueError("POSTGRES_RECOVERY_FENCE_PATH_UNSAFE")
    if required_space is not None:
        if shutil.disk_usage(Path(data).parent).free < required_space:
            raise ValueError("POSTGRES_RECOVERY_INSUFFICIENT_SPACE")
        return
    drop_in = marker.parent / "91-platform-recovery.conf"
    if (not trusted_file(marker) or marker.read_text() != fence["generation"]
            or not trusted_file(drop_in) or drop_in.read_text() != f"[Unit]\nConditionPathExists=!{marker}\n"):
        raise ValueError("POSTGRES_RECOVERY_FENCE_UNPROVEN")
    unit_drop_ins = [path for path in settings.get("DropInPaths", "").split()
                     if not packaged_timeout_drop_in(path)]
    if unit_drop_ins != [str(drop_in)] or settings.get("NeedDaemonReload") != "no":
        raise ValueError("POSTGRES_RECOVERY_FENCE_UNPROVEN")
    group = settings.get("ControlGroup", "")
    if group:
        root = Path("/sys/fs/cgroup")
        if not (root / "cgroup.controllers").exists() or not group.startswith("/"):
            raise ValueError("POSTGRES_RECOVERY_CGROUP_UNPROVEN")
        cgroup = root / group.lstrip("/")
        if cgroup.exists():
            processes = (cgroup / "cgroup.procs", *cgroup.glob("**/cgroup.procs"))
            if any(path.read_text().strip() for path in processes):
                raise ValueError("POSTGRES_RECOVERY_CGROUP_ACTIVE")
    if command("ss", "-H", "-ltn", f"sport = :{port}").strip():
        raise ValueError("POSTGRES_RECOVERY_TCP_LISTENER_ACTIVE")
    sockets = command("ss", "-H", "-xln")
    if any(re.search(rf"(?:/|^)\.s\.PGSQL\.{port}(?=\s|$)", line) for line in sockets.splitlines()):
        raise ValueError("POSTGRES_RECOVERY_UNIX_LISTENER_ACTIVE")

    prefix = os.fsencode(data.rstrip("/") + "/")
    argument = os.fsencode(data)
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cwd = os.fsencode(os.readlink(entry / "cwd"))
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        executable = os.path.basename(argv[0])
        if (cwd == argument or cwd.startswith(prefix) or
                (executable in (b"postgres", b"pg_autoctl", b"postmaster") and
                 any(value == argument or value.startswith(b"--pgdata=" + argument)
                     or value == b"-D" + argument for value in argv[1:]))):
            raise ValueError("POSTGRES_RECOVERY_DATA_PROCESS_ACTIVE")


def preserve(path, node, operation, expected):
    generation = node["generation"]
    if (not path.startswith("/") or path.count("/") < 3 or os.path.normpath(path) != path
            or os.path.realpath(path) != path or not re.fullmatch(r"[a-z0-9]{20}", generation)):
        raise ValueError("POSTGRES_RECOVERY_PRESERVATION_PATH_UNSAFE")
    data = path == node["data"]
    if operation != "verify":
        guard_fence(node)
    uid = pwd.getpwnam(node["user"]).pw_uid
    saved = path + ".platform-recovery-" + generation
    backup = identity(saved, uid)
    if operation == "verify":
        if backup != expected:
            raise ValueError("POSTGRES_RECOVERY_PRESERVATION_CONFLICT")
        return backup, False
    current = identity(path, uid)
    if backup:
        if current or backup != expected or operation in ("snapshot", "before_drop"):
            raise ValueError("POSTGRES_RECOVERY_PRESERVATION_CONFLICT")
        return backup, False
    if operation != "snapshot" and current != expected:
        raise ValueError("POSTGRES_RECOVERY_DIRECTORY_IDENTITY_CHANGED")
    if current and os.path.ismount(path):
        raise ValueError("POSTGRES_RECOVERY_PRESERVATION_MOUNTPOINT")
    if current and data:
        wal, spaces = Path(path)/"pg_wal", Path(path)/"pg_tblspc"
        if (identity(wal, uid) and wal.is_mount()) or (identity(spaces, uid) and any(spaces.iterdir())):
            raise ValueError("POSTGRES_RECOVERY_EXTERNAL_STORAGE_UNSUPPORTED")
    if operation != "save" or not current:
        return current, False
    os.rename(path, saved)
    fd = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return current, True


def main():
    module = AnsibleModule(argument_spec=dict(
        operation=dict(required=True, choices=["inspect", "preflight", "snapshot", "before_drop", "resume", "save", "verify"]),
        size=dict(type="int", default=0), node=dict(type="dict", required=True), paths=dict(type="dict", default={})))
    node, op, paths = (module.params[k] for k in ("node", "operation", "paths"))
    try:
        if op == "inspect":
            module.exit_json(changed=False, **inspect(node))
        if op == "preflight":
            guard_fence(node, module.params["size"] * 1.2 + 67108864)
            module.exit_json(changed=False)
        data = node["data"]
        # PGDATA переносим последним, когда оба каталога pg_autoctl уже сохранены.
        directories = [node["config_root"] + data, node["state_root"] + data, data]
        result, changed = {}, False
        for path in directories:
            result[path], moved = preserve(path, node, op, None if op == "snapshot" else paths[path])
            changed |= moved
        module.exit_json(changed=changed, paths=result)
    except ValueError as exc:
        module.fail_json(msg=str(exc))
    except (OSError, KeyError, subprocess.SubprocessError):
        module.fail_json(msg="POSTGRES_RECOVERY_PRESERVATION_FAILED")


if __name__ == "__main__":
    main()
