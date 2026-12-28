"""При каждом Apply решаем, нужно ли пересоздать реплику или монитор.

Если монитор недоступен, проверяем связь между узлами напрямую.
Реплика должна получать WAL от текущего primary через активный слот.
При повторном Apply сверяем узел и время запуска primary с данными
предыдущей попытки. Если primary сменился или перезапустился, останавливаем Apply."""
from secrets import token_hex
from ansible.errors import AnsibleFilterError


def fail(code):
    raise AnsibleFilterError("POSTGRES_RECOVERY_" + code)


REPLICA_STATES = ("secondary", "catchingup", "maintenance")


# Если прошлый Apply уже удалил запись реплики, пропускаем этот шаг.
# Если запись осталась, сверяем её с той, которую собирались удалить.
def registered_replica(registry, recovery):
    rows = registry.get("registrations", [])
    identity = ("nodeid", "nodename", "nodehost", "nodeport", "formation", "group_id")
    primary = recovery["primary_registration"]
    if len(rows) not in (1, 2) or sum(row["nodeid"] == primary["nodeid"] for row in rows) != 1:
        fail("REGISTRATION_CHANGED")
    for row in rows:
        leader = row["nodeid"] == primary["nodeid"]
        expected = primary if leader else recovery["registration"]
        current, goal = row["current_group_state"], row["assigned_group_state"]
        states = ("primary", "wait_primary", "single") if leader else REPLICA_STATES
        if (any(row[key] != expected[key] for key in identity) or current not in states
                or goal not in states or (leader and current != goal)):
            fail("REGISTRATION_CHANGED")
    return len(rows) == 2


# Пустой словарь означает, что роль продолжит обычную установку без восстановления.
def plan_recovery(members, probes, registrations, checkpoint):
    monitor, = [m["host"] for m in members if "monitor" in m["roles"]]
    # Ansible can render a nested module argument as text, while SQL returns an integer.
    data = {}
    for member in members:
        if "database" in member["roles"]:
            host = member["host"]
            port = str(probes[host]["port"])
            if not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535:
                fail("MONITOR_MEMBERSHIP_UNPROVEN")
            data[host] = (member["address"], int(port))
    if len(data) != 2 or len(probes) != 3:
        fail("TOPOLOGY_UNSUPPORTED")
    monitor_probe = probes[monitor]
    placement = {host: item["identity"] for host, item in probes.items()}
    for item in probes.values():
        if item["sql"] and item["sql"].get("data_directory") != item["identity"]["data"]:
            fail("DATA_DIRECTORY_MISMATCH")
    by_address = {(r["nodehost"], int(r["nodeport"])): r for r in registrations or []}
    empty = {h for h, p in probes.items() if p["empty"] and not p["sql"]}
    if not checkpoint and not registrations and len(empty) == len(probes):
        return {}
    if not checkpoint and registrations is not None and monitor_probe["owned"] and empty.intersection(data):
        existing = {data[h] for h in data.keys() - empty if probes[h]["owned"]}
        if by_address.keys() <= existing:
            return {}
    if not all(item["owned"] for item in probes.values()):
        fail("MONITOR_CATALOG_UNPROVEN" if registrations is None else "UNIT_OWNERSHIP_UNKNOWN")

    leaders = [h for h in data if probes[h]["sql"].get("role") == "primary"]
    if len(leaders) != 1:
        fail("PRIMARY_UNPROVEN")
    primary = leaders[0]
    replica, = data.keys() - {primary}
    live, replica_sql = probes[primary]["sql"], probes[replica]["sql"]
    if checkpoint:
        saved = checkpoint
        target = {"monitor": monitor, "replica": replica}.get(saved["kind"])
        if (not target or saved["target"] != target or saved.get("placement") != placement or "phase" in saved
                or (saved["kind"] == "monitor" and saved.get("keepers") != [primary, replica])):
            fail("CHECKPOINT_TOPOLOGY_MISMATCH")
        if saved["primary"] != primary or saved["started"] != live["started"]:
            fail("PRIMARY_CHANGED_DURING_RECOVERY")
        if "paths" in saved:
            node = placement[target]
            path = node["data"]
            if set(saved["paths"]) != {path, node["config_root"] + path, node["state_root"] + path}:
                fail("CHECKPOINT_TOPOLOGY_MISMATCH")
        if "preserved" in saved and (saved["preserved"] != saved["generation"] or not saved.get("paths")):
            fail("PRESERVATION_CONFLICT")
        if saved["kind"] == "replica" or "preserved" in saved:
            return saved
        if registrations is not None:
            fail("MONITOR_ALREADY_ACTIVE")
    if registrations is None:
        receiver = replica_sql.get("receiver") or {}
        if (replica_sql.get("role") != "replica"
                or replica_sql.get("system_id") != live["system_id"]
                or receiver.get("host") != data[primary][0]
                or int(receiver.get("port") or 0) != data[primary][1]
                or not receiver.get("slot")
                or receiver["slot"] not in live.get("streaming_slots", [])):
            fail("MONITOR_CATALOG_UNPROVEN")
        return checkpoint or dict(kind="monitor", target=monitor, primary=primary,
                    keepers=[primary, replica], generation=token_hex(10),
                    started=live["started"], monitor_system_id=monitor_probe["system_id"],
                    placement=placement)

    if (len(registrations) != 2 or by_address.keys() != set(data.values())
            or any(r["formation"] != "default" or int(r["group_id"]) != 0 for r in registrations)):
        fail("MONITOR_MEMBERSHIP_UNPROVEN")
    primary_row, replica_row = by_address[data[primary]], by_address[data[replica]]
    current = primary_row["current_group_state"]
    goal = primary_row["assigned_group_state"]
    if current in ("primary", "wait_primary") and goal in ("primary", "wait_primary") and replica_sql.get("role") == "replica":
        if replica_sql["system_id"] != live["system_id"]:
            fail("DATA_IDENTITY_MISMATCH")
        return {}
    if (current != goal or current not in ("primary", "wait_primary")
            or replica_sql or replica_row["health"] == 1
            or replica_row["current_group_state"] not in REPLICA_STATES
            or replica_row["assigned_group_state"] not in REPLICA_STATES):
        fail("REPLICA_IDENTITY_UNPROVEN")
    return dict(kind="replica", generation=token_hex(10), target=replica, primary=primary, started=live["started"],
                registration=replica_row, primary_registration=primary_row,
                placement=placement)


def confirmed_postgresql_apply_failure(result, action, async_seconds=0):
    """При обрыве связи задача могла продолжить работу на сервере. Снимать запрет на повтор рано."""
    if (async_seconds or result.get("unreachable") or result.get("ansible_job_id")
            or result.get("timedout") or result.get("timed_out")
            or result.get("module_stderr") is not None or result.get("module_stdout") is not None
            or result.get("_ansible_parsed") is False):
        return False

    action = action.removeprefix("ansible.builtin.")
    if action == "assert":
        return result.get("evaluated_to") is False and "assertion" in result
    if action == "fail":
        return result.get("failed") is True and not result.get("exception") and bool(result.get("msg"))

    returned = result.get("invocation")
    args = returned.get("module_args") if isinstance(returned, dict) else None
    if not isinstance(args, dict):
        return False
    if action == "platform.postgresql.recovery_preserve":
        return (args.get("operation") in ("preflight", "snapshot", "before_drop", "resume", "verify")
                and result.get("failed") is True and not result.get("exception")
                and str(result.get("msg")).startswith("POSTGRES_RECOVERY_"))
    if action in ("package", "dnf", "dnf5"):
        # При отказе в транзакции пакетный менеджер тоже возвращает результат.
        return type(result.get("rc")) is int or isinstance(result.get("failures"), list)
    # Эти модули завершают работу до возврата результата.
    # При обрыве связи такой результат получить нельзя.
    return action in ("copy", "file", "find", "lineinfile", "slurp", "stat", "template")


class FilterModule:
    def filters(self):
        return {"plan_postgresql_recovery": plan_recovery,
                "registered_replica": registered_replica,
                "confirmed_postgresql_apply_failure": confirmed_postgresql_apply_failure}
