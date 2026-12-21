"""One private, data-only view for service roles. Never export arbitrary role inputs."""
import copy
import posixpath
import re
from collections.abc import Mapping

_SAFE_DATA_ROOT = re.compile(r"^/(?:[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/)*[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}")
_ADDRESS = re.compile(r"[A-Za-z0-9_.:-]{1,255}(?:%[A-Za-z0-9_.-]{1,64})?")
_PORTS = {"port", "clusterPort", "redisPort", "sentinelPort", "nativePort", "httpPort", "httpsPort"}


def _source(entry):
    source = entry.get("source")
    return entry.get("origin", "ROLE_DEFAULT") if source == "STATIC_REFERENCE" else source


def _safe_data_root(value):
    if not isinstance(value, str) or len(value) > 240 or not _SAFE_DATA_ROOT.fullmatch(value):
        return None
    return posixpath.normpath(value)


def _project_effective_data_directories(configuration, catalog, hostvars, placements=None):
    """Derive paths without replacing the current service's own Ansible defaults."""
    if placements is None:
        configuration = copy.deepcopy(configuration)
    services = configuration.get("services", {}) if isinstance(configuration, dict) else {}
    definitions = catalog.get("definitions", {}) if isinstance(catalog, dict) else {}
    # Ansible exposes ``hostvars`` as its HostVars mapping proxy, not always a
    # built-in dict. Accept the mapping contract or project-global inventory
    # values silently disappear from this calculation.
    hostvars = hostvars if isinstance(hostvars, Mapping) else {}
    if not isinstance(services, dict) or not isinstance(definitions, dict):
        return configuration

    for deployment_id, service in services.items():
        if not isinstance(deployment_id, str) or not isinstance(service, dict):
            continue
        definition = definitions.get(service.get("serviceType"), {})
        projection = definition.get("x-dataDirectoryProjection") if isinstance(definition, dict) else None
        if not isinstance(projection, dict) or set(projection) - {
            "deploymentSetting", "memberSetting", "rootVariable", "deploymentPathSuffix", "appendMemberIdWhenCoLocated"
        }:
            continue
        deployment_setting = projection.get("deploymentSetting")
        member_setting = projection.get("memberSetting")
        root_variable = projection.get("rootVariable")
        deployment_path_suffix = projection.get("deploymentPathSuffix", "")
        append_member = projection.get("appendMemberIdWhenCoLocated")
        if (not isinstance(deployment_setting, str) or
                (member_setting is not None and not isinstance(member_setting, str)) or
                not isinstance(root_variable, str) or
                not root_variable.startswith("platform_") or
                not isinstance(deployment_path_suffix, str) or
                (deployment_path_suffix and (deployment_path_suffix.startswith("/") or ".." in deployment_path_suffix.split("/"))) or
                type(append_member) is not bool):
            continue

        if placements is not None and (root_variable != "platform_data_root_directory" or
                                       deployment_setting not in ("dataRoot", "dataDirectory") or
                                       member_setting not in (None, "dataDirectory")):
            continue
        deployment_values = service.get("configuration", {})
        members = service.get("members", {})
        if not isinstance(deployment_values, dict) or not isinstance(members, dict):
            continue
        deployment_value = deployment_values.get(deployment_setting)
        if (placements is not None and isinstance(deployment_value, dict) and
                deployment_value.get("state") != "RESOLVED" and
                deployment_value.get("reason") != "NON_LITERAL_ROLE_DEFAULT"):
            continue
        if isinstance(deployment_value, dict) and deployment_value.get("state") == "RESOLVED":
            base_path = _safe_data_root(deployment_value.get("value"))
            explicit_deployment = _source(deployment_value) != "ROLE_DEFAULT"
        else:
            base_path = None
            explicit_deployment = False

        member_hosts = {
            member.get("variableContext", {}).get("hostId")
            for member in members.values()
            if isinstance(member, dict) and isinstance(member.get("variableContext"), dict)
        }
        member_hosts.discard(None)
        root_hosts = (member_hosts or set(hostvars)) if placements is None else set(placements.get(deployment_id, {}))
        default_roots = {}
        for host_id in root_hosts:
            values = hostvars.get(host_id)
            raw_root = values.get(root_variable, "/var/lib") if isinstance(values, Mapping) else None
            root = _safe_data_root(raw_root)
            if root is not None:
                default_roots[host_id] = root

        def default_path(host_id, member_id=None):
            root = default_roots.get(host_id)
            if root is None:
                return None
            parts = [root, deployment_id]
            if deployment_path_suffix:
                parts.extend(deployment_path_suffix.split("/"))
            if member_id is not None:
                parts.append(member_id)
            path = posixpath.normpath(posixpath.join(*parts))
            return path if len(path) <= 255 else None

        if not explicit_deployment:
            unique_roots = set(default_roots.values())
            if len(unique_roots) == 1 and (placements is None or len(default_roots) == len(root_hosts)):
                base_path = default_path(next(iter(default_roots))) if default_roots else None
            else:
                base_path = None
            if base_path is None and placements is not None:
                deployment_values.pop(deployment_setting, None)
            if base_path is not None:
                deployment_values[deployment_setting] = {
                    "state": "RESOLVED", "source": "ROLE_DEFAULT", "value": base_path,
                }

        host_counts = {}
        for host_id in member_hosts:
            host_counts[host_id] = sum(
                1 for member in members.values()
                if isinstance(member, dict) and
                isinstance(member.get("variableContext"), dict) and
                member["variableContext"].get("hostId") == host_id
            )

        if member_setting is None:
            continue
        for member_id, member in members.items():
            if not isinstance(member_id, str) or not isinstance(member, dict):
                continue
            values = member.get("configuration", {})
            context = member.get("variableContext", {})
            host_id = context.get("hostId") if isinstance(context, dict) else None
            if not isinstance(values, dict) or not isinstance(host_id, str):
                continue
            current = values.get(member_setting)
            if isinstance(current, dict) and current.get("state") == "RESOLVED" and _source(current) == "MEMBER_OVERRIDE":
                continue
            if explicit_deployment and base_path is not None:
                path = base_path
                if append_member and host_counts.get(host_id, 0) > 1:
                    path = posixpath.normpath(posixpath.join(base_path, member_id))
            else:
                path = default_path(
                    host_id,
                    member_id if append_member and host_counts.get(host_id, 0) > 1 else None,
                )
            if path is not None and len(path) <= 255:
                values[member_setting] = {
                    "state": "RESOLVED",
                    "source": "MEMBER_OVERRIDE" if current and _source(current) == "MEMBER_OVERRIDE" else (
                        "DEPLOYMENT_OVERRIDE" if explicit_deployment else "ROLE_DEFAULT"
                    ),
                    "value": path,
                }
    return configuration


def _name(value):
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def _port(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _public_settings(values):
    result = {}
    for key, entry in values.items():
        if not isinstance(entry, dict) or entry.get("state") != "RESOLVED":
            continue
        value = entry.get("value")
        if key in _PORTS and _port(value):
            result[key] = value
        elif key in ("nodeId", "replicationFactor") and isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            result[key] = value
        elif key in ("dataRoot", "dataDirectory") and isinstance(value, str) and _SAFE_DATA_ROOT.fullmatch(value):
            result[key] = value
        elif key == "listeners" and isinstance(value, dict):
            result[key] = {name: {"port": listener["port"]} for name, listener in value.items()
                           if _name(name) and isinstance(listener, dict) and _port(listener.get("port"))}
    return result


def resolved_services(snapshot, definitions, configuration, hostvars=None):
    """Select public fields from the resolved configuration, including skipped deployments."""
    services = configuration.get("services", {})
    hosts = snapshot.get("hosts", {})
    placed = {}
    for host, placements in (snapshot.get("topology") or {}).get("placementsByHost", {}).items():
        if not placements:
            continue
        address = hosts.get(host, {}).get("ansibleHost", host)
        if isinstance(address, str) and address.startswith("[") and address.endswith("]") and ":" in address:
            address = address[1:-1]
        if not _name(host) or not isinstance(address, str) or not _ADDRESS.fullmatch(address):
            raise ValueError("RESOLVED_SERVICE_ADDRESS_INVALID")
        for key in placements:
            placed.setdefault(key, {})[host] = {"address": address}

    # Work on shallow copies of the setting maps only. The preview algorithm
    # replaces complete entries and must not turn defaults into role overrides.
    data = {}
    for key, deployment in snapshot["serviceDeployments"].items():
        sid = deployment.get("serviceType")
        if not _name(key) or not _name(sid):
            continue
        settings = services.get(key, {})
        data[key] = {"serviceType": sid, "configuration": dict(settings.get("configuration", {})),
                     "members": {mid: {"variableContext": row.get("variableContext", {}),
                                       "configuration": dict(row.get("configuration", {}))}
                                 for mid, row in settings.get("members", {}).items() if _name(mid)}}
    if hostvars is not None:
        _project_effective_data_directories({"services": data}, {"definitions": definitions}, hostvars, placed)

    endpoints = (snapshot.get("endpoints") or {}).get("deployments", {})
    result = {}
    for key, settings in data.items():
        sid = settings["serviceType"]
        mode = snapshot["serviceDeployments"][key].get("mode")
        capabilities = definitions.get(sid, {}).get("capabilities", [])
        row = {"serviceType": sid, "capabilities": sorted({c for c in capabilities if _name(c)}),
               "configuration": _public_settings(settings["configuration"]),
               "hosts": placed.get(key, {}), "members": {}}
        if _name(mode):
            row["mode"] = mode
        for mid, member in settings["members"].items():
            host = member["variableContext"].get("hostId")
            if host in row["hosts"]:
                row["members"][mid] = {"host": host, "configuration": _public_settings(member["configuration"])}
        fqdn = (endpoints.get(key) or {}).get("fqdn")
        if _name(fqdn):
            row["endpoint"] = {"fqdn": fqdn}
        result[key] = row
    return result
