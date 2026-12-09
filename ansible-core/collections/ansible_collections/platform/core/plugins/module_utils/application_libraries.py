"""Read-only application contract checks. Ansible owns composition and templating."""
import hashlib
import copy
import json
import os
import re

try:
    from .project_validation import canonical_digest
    from .schema_validation import SchemaValidator
    from .kafka_listener_resolution import project_member_listeners
    from .kafka_schema_registry import registry_projection
    from .application_images import registry_request
    from .application_endpoints import https_endpoint
    from .application_connections import provided_connections, application_connection, enabled, active_script, library_script_hosts, script_secret_source, connection_callback
except ImportError:
    from project_validation import canonical_digest
    from schema_validation import SchemaValidator
    from kafka_listener_resolution import project_member_listeners
    from kafka_schema_registry import registry_projection
    from application_images import registry_request
    from application_endpoints import https_endpoint
    from application_connections import provided_connections, application_connection, enabled, active_script, library_script_hosts, script_secret_source, connection_callback

CONTRACT = "platform.installer/project-desired-state/v3alpha1"
ID = re.compile(r"^[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)*$")
COMPOSE_PROJECT = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
REF = re.compile(r"^([a-z][a-z0-9-]*)@([0-9]+\.[0-9]+\.[0-9]+)$")


def finding(code, field):
    return {"apiVersion": "platform.installer/finding/v1alpha1", "kind": "Finding",
            "code": code, "field": field, "category": "application-libraries",
            "status": "BLOCKED", "safeMessage": "Application library input violates the declared contract"}


class PackageInputError(ValueError):
    """A package or deployment error with an operator-facing message."""

    def __init__(self, *messages):
        super().__init__(messages[0])
        self.messages = messages


def _package_document(root, path, loader):
    try:
        source = checked_file(root, path)
    except ValueError as error:
        reason = {
            "Package file missing": "Не найден файл пакета: ",
            "Package symlinks are forbidden": "Путь к файлу пакета содержит символическую ссылку: ",
        }.get(str(error), "Недопустимый путь к файлу пакета: ")
        raise PackageInputError(reason + path) from None
    try:
        document = loader(source)
    except (OSError, ValueError):
        raise PackageInputError("Не удалось прочитать YAML: " + path) from None
    if not isinstance(document, dict):
        raise PackageInputError("Корневой элемент YAML должен быть объектом: " + path)
    return document


def _check_package_schema(validator, document, schema, path, **kwargs):
    explanations = {
        "additionalProperties": "Есть поля, не предусмотренные схемой.",
        "required": "Отсутствует обязательное поле.",
        "type": "Неверный тип значения.",
        "minimum": "Значение ниже допустимого минимума.",
        "maximum": "Значение выше допустимого максимума.",
        "pattern": "Недопустимый формат значения.",
    }
    messages = []
    for problem in validator.validate(document, schema, **kwargs):
        pointer = problem["field"]
        if not re.fullmatch(r"/[a-zA-Z0-9_./~-]{1,160}", pointer):
            pointer = ""
        reason = explanations.get(problem["safeDetails"]["keyword"], "Значение не соответствует схеме пакета.")
        location = path + (" (" + pointer + ")" if pointer else "")
        messages.append(reason + " Файл: " + location)
    if messages:
        raise PackageInputError(*dict.fromkeys(messages))


def infrastructure_state(desired):
    return {key: value for key, value in desired.items() if key != "applicationLibraryDeployments"}


def schema_version(desired, contract):
    if "applicationLibraryDeployments" in desired:
        if contract != CONTRACT:
            raise ValueError("Application library contract must be selected explicitly")
        return "v3alpha1"
    if contract not in (None, "", "platform.installer/project-desired-state/v2alpha1", CONTRACT):
        raise ValueError("Unsupported desired state contract")
    return "v2alpha1"


def checked_file(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative or relative.startswith("/"):
        raise ValueError("Invalid package path")
    parts = relative.split("/")
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        raise ValueError("Invalid package component")
    current = os.path.abspath(root)
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise ValueError("Package symlinks are forbidden")
    if os.path.commonpath((os.path.realpath(root), os.path.realpath(current))) != os.path.realpath(root):
        raise ValueError("Package path escapes project")
    if not os.path.isfile(current):
        raise ValueError("Package file missing")
    return current


def nonsecret_values(value, field, findings):
    """User-defined names and assignments are unrestricted; private keys are runtime material."""
    if isinstance(value, dict):
        for key, item in value.items():
            path = field + "." + str(key)
            nonsecret_values(item, path, findings)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            nonsecret_values(item, field + ".%s" % index, findings)
    elif isinstance(value, str) and "PRIVATE KEY-----" in value:
        findings.append(finding("APPLICATION_PLAINTEXT_FORBIDDEN", field))


def package_inputs(root):
    """Include all package bytes (including library .env) in existing revision hashing."""
    paths = []
    for folder in ("application-packages", "library-packages"):
        directory = os.path.join(root, folder)
        if not os.path.exists(directory):
            continue
        if os.path.islink(directory):
            raise ValueError("Package root must not be a symlink")
        for current, dirs, files in os.walk(directory):
            if any(os.path.islink(os.path.join(current, name)) for name in dirs):
                raise ValueError("Package directory symlink")
            dirs.sort()
            for name in sorted(files):
                relative = os.path.relpath(os.path.join(current, name), root).replace("\\", "/")
                checked_file(root, relative)
                paths.append(relative)
                if len(paths) > 512:
                    raise ValueError("Package file limit exceeded")
    return paths


def _has_template_key(value):
    pending = [value]
    visited = set()
    while pending:
        item = pending.pop()
        if not isinstance(item, (dict, list)) or id(item) in visited:
            continue
        visited.add(id(item))
        if isinstance(item, dict):
            if any(isinstance(key, str) and ("{{" in key or "{%" in key) for key in item):
                return True
            pending.extend(item.values())
        else:
            pending.extend(item)
    return False


def package_user_scenarios(manifest, definition, checksums):
    """Validate scenario metadata using the hashes already computed by the package loader."""
    scenarios = manifest.get("user_scenarios", {})
    settings, scripts, resources = set(), set(), set()
    defaults = definition.get("defaults", {}).get("parameters", {})
    for scenario in scenarios.values():
        setting = scenario["setting"]
        if setting in settings or setting in defaults:
            raise ValueError("APPLICATION_SCENARIO_SETTING_CONFLICT")
        settings.add(setting)
        for action in scenario_actions(scenario):
            if action["kind"] in ("package_script", "library_script"):
                slot = action["slot_ref"]
                script_id = action.get("id") or action["script_ref"]
                target = (slot, script_id)
                if slot not in definition["slots"] or target in scripts:
                    raise ValueError("APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID")
                if action["kind"] == "library_script":
                    if "script_ref" in action:
                        replaced = (slot, action["script_ref"])
                        if replaced == target or replaced in scripts:
                            raise ValueError("APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID")
                        scripts.add(replaced)
                    if action["source"] not in checksums or action["source"] == "library.yml":
                        raise ValueError("APPLICATION_SCENARIO_SCRIPT_ASSET_INVALID")
                    if any(s["id"] == script_id for s in manifest.get("scripts", [])):
                        raise ValueError("APPLICATION_SCRIPT_ID_CONFLICT")
                    if "assets_directory" in action:
                        directory = action["assets_directory"]
                        members = [p[len(directory):] for p in checksums if p.startswith(directory)]
                        if (not directory.endswith("/") or directory not in manifest["files"] or not members
                                or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", p) for p in members)
                                or len({p.casefold() for p in members}) != len(members)):
                            raise ValueError("APPLICATION_SCENARIO_SCRIPT_ASSET_INVALID")
                scripts.add(target)
                continue
            target = action["resource_ref"]
            if target in resources:
                raise ValueError("APPLICATION_SCENARIO_RESOURCE_TARGET_CONFLICT")
            resources.add(target)
            for key in ("restore_on_create", "restore_when_disabled"):
                if key in action:
                    restore = action[key]
                    source = restore["source"]
                    if source == "library.yml" or checksums.get(source) != restore["sha256"]:
                        raise ValueError("APPLICATION_SCENARIO_RESTORE_ASSET_INVALID")
    return scenarios


def scenario_actions(scenario):
    return scenario["actions"] if "actions" in scenario else (scenario["action"],)


def load_package(root, reference, kind, loader, validator, inputs=None):
    match = REF.fullmatch(reference or "")
    if not match:
        raise PackageInputError("Ожидается ссылка на пакет в формате имя@X.Y.Z.")
    name, version = match.groups()
    folder = "%s-packages/%s/%s" % (kind, name, version)
    manifest_path = folder + "/" + kind + ".yml"
    manifest = _package_document(root, manifest_path, loader)
    package_version = {'platform.installer/application-package/v1alpha1': 'v1alpha1',
                       'platform.installer/application-package/v1alpha2': 'v1alpha2',
                       'platform.installer/application-package/v1alpha3': 'v1alpha3',
                       'platform.installer/application-package/v1alpha4': 'v1alpha4',
                       'platform.installer/application-package/v1alpha5': 'v1alpha5',
                       'platform.installer/application-package/v1alpha6': 'v1alpha6',
                       'platform.installer/application-package/v1alpha7': 'v1alpha7'}.get(manifest.get('apiVersion'))
    if package_version is None:
        raise PackageInputError("Неподдерживаемая версия apiVersion в файле: " + manifest_path)
    schema = os.path.join(validator.schema_root, "application-libraries", package_version, "package.schema.json")
    _check_package_schema(validator, manifest, schema, manifest_path)
    if (manifest["name"], manifest["version"], manifest["kind"]) != (name, version, kind.title() + "Package"):
        raise PackageInputError("Имя, версия или тип пакета не совпадают с его расположением: " + manifest_path)
    defaults_path = "roles/%s_%s/defaults/main.yml" % (kind, name)
    if defaults_path not in manifest["files"]:
        raise PackageInputError("В files манифеста не указан файл настроек роли: " + manifest_path)
    input_paths = package_inputs(root) if inputs is None else inputs
    listed = {kind + ".yml"}
    for entry in manifest["files"]:
        if entry.endswith("/"):
            prefix = entry[:-1]
            if not prefix or not all(part not in ("", ".", "..") and ":" not in part for part in prefix.split("/")):
                raise PackageInputError("Недопустимый путь каталога в files манифеста: " + manifest_path)
            listed.update(relative[len(folder) + 1:] for relative in input_paths
                          if relative.startswith(folder + "/" + entry))
        else:
            listed.add(entry)
    discovered = set()
    digest = []
    for relative in input_paths:
        if not relative.startswith(folder + "/"):
            continue
        short = relative[len(folder) + 1:]
        discovered.add(short)
        path = checked_file(root, relative)
        checksum = hashlib.sha256()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
        digest.append([short, checksum.hexdigest()])
    if discovered != listed:
        raise PackageInputError("Состав пакета не совпадает со списком files в манифесте: " + manifest_path)
    scripts = manifest.get("scripts", [])
    if len({script["id"] for script in scripts}) != len(scripts):
        raise PackageInputError("В манифесте повторяется идентификатор сценария: " + manifest_path)
    for script in scripts:
        if script["source"] not in discovered or script["source"].endswith("/"):
            raise PackageInputError("Файл сценария не входит в список файлов пакета: " + manifest_path)
        checked_file(root, folder + "/" + script["source"])
        for argument in script.get("argv", []):
            if not isinstance(argument, dict):
                continue
            source = argument["valueFrom"]
            expected = ({"valueFrom", "name"} if source in ("parameter", "endpoint", "connection", "library_secret", "provided_connection") else
                        {"valueFrom", "application"} if source == "placement_https" else {"valueFrom"})
            if source == 'endpoint' and script['phase'] == 'connection_apply' and set(argument) == {'valueFrom'}:
                expected = {'valueFrom'}
            if set(argument) - {'field'} != expected or ('field' in argument and source not in ('connection', 'provided_connection')):
                raise PackageInputError("Некорректная ссылка в аргументах сценария: " + manifest_path)
    defaults_path = folder + "/" + defaults_path
    defaults = _package_document(root, defaults_path, loader)
    key = "platform_%s_definition" % kind
    if set(defaults) != {key}:
        raise PackageInputError("Ожидается единственный корневой ключ " + key + " в файле: " + defaults_path)
    definition = defaults[key]
    if _has_template_key(definition):
        raise PackageInputError("Ключи YAML не могут содержать шаблоны Jinja: " + defaults_path)
    template_sections = ("defaults",) if kind == "application" else (
        "defaults", "resource_defaults", "connection_defaults", "provided_connections",
        ("slots", None, "overrides"))
    _check_package_schema(validator, definition,
                          os.path.join(validator.schema_root, "application-libraries", "v1alpha1", kind + ".schema.json"),
                          defaults_path, template_sections=template_sections)
    if (definition["name"], definition["version"]) != (name, version):
        raise PackageInputError("Имя или версия в настройках не совпадают с расположением пакета: " + defaults_path)
    if kind == "library" and "files/.env" in discovered:
        with open(checked_file(root, folder + "/files/.env"), encoding="utf-8") as stream:
            env_keys = set()
            for number, line in enumerate(stream, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                match_env = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line)
                if not match_env or match_env[1] in env_keys or match_env[1] == "SERVER_ID":
                    raise PackageInputError("Некорректная строка в " + folder + "/files/.env, строка " + str(number))
                env_keys.add(match_env[1])
    user_scenarios = manifest.get("user_scenarios")
    if user_scenarios:
        user_scenarios = package_user_scenarios(manifest, definition, dict(digest))
    return {"name": name, "version": version, "defaultsPath": os.path.join(root, defaults_path),
            **({"userScenarios": user_scenarios} if user_scenarios else {}),
            "definition": definition, "digest": canonical_digest(sorted(digest)), "logicalPath": folder,
            "render": manifest.get("render", {}), "scripts": scripts, "files": sorted(listed - {kind + ".yml"}),
            "directoryEntries": [entry for entry in manifest["files"] if entry.endswith("/")]}


def invocation_package_loader(root, loader, validator):
    """Share checked inputs and read-only packages only within one preparation."""
    inputs = None
    packages = {}

    def load(reference, kind):
        nonlocal inputs
        key = (kind, reference)
        if key not in packages:
            if inputs is None:
                try:
                    inputs = package_inputs(root)
                except (ValueError, OSError):
                    raise PackageInputError(
                        "Не удалось прочитать состав application-packages и library-packages. "
                        "Проверьте доступ к файлам, отсутствие символических ссылок и лимит в 512 файлов."
                    ) from None
            packages[key] = load_package(root, reference, kind, loader, validator, inputs)
        return packages[key]

    return load


def library_resources(definition, deployment, applications=()):
    """Select default resources through the library's unambiguous provider bindings."""
    resources = {}
    explicit = deployment.get('resources', {})
    connections = list(definition.get('connections', {}).items())
    for application in applications:
        if isinstance(application.get('connections'), dict):
            connections.extend(application['connections'].items())
    defaults = (definition.get('resource_defaults', {}), deployment.get('resource_defaults', {}))
    kinds = (
        ('postgresql.database', 'databases', ('postgres', 'postgresql')),
        ('clickhouse.database', 'databases', ('clickhouse',)),
        ('kafka.topic', 'topics', ('kafka',)),
        ('redis.key', 'keys', ('redis',)),
    )
    for kind, section, roles in kinds:
        bindings = {row['library_binding'] for name, row in connections
                    if name in roles and isinstance(row, dict) and row.get('library_binding')}
        if len(bindings) != 1:
            continue
        binding = next(iter(bindings))
        provider = kind.split('.')[0]
        identifiers = set()
        for source in defaults:
            provider_defaults = source.get(provider, {})
            if not isinstance(provider_defaults, dict) or not isinstance(provider_defaults.get(section, {}), dict):
                raise PackageInputError("В resource_defaults ожидается словарь в разделе " + provider + "." + section + ".")
            identifiers.update(provider_defaults.get(section, {}))
        for name in sorted(identifiers - explicit.keys()):
            if name in resources:
                raise PackageInputError("В resource_defaults идентификатор ресурса повторяется у разных провайдеров.")
            resource = dict(kind=kind, binding=binding, parameters={})
            if kind != 'redis.key':
                resource['mode'] = 'managed'
            resources[name] = resource
    resources.update(copy.deepcopy(explicit))
    return resources


def _literal_library_input(value):
    if isinstance(value, str):
        return not any(marker in value for marker in ('{', '}', '#jinja2'))
    if isinstance(value, dict):
        return all(isinstance(key, str) and _literal_library_input(key) and
                   _literal_library_input(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_literal_library_input(item) for item in value)
    return value is None or type(value) in (bool, int, float)

def application_instance_id(slot_id, library_id, strategy='qualified'):
    return slot_id if strategy == 'application-name' else slot_id + '-' + library_id


def resolve_user_scenarios(library, deployment, applications, package, field):
    """Resolve a library selection once before expanding host placements."""
    scripts, restores, findings = {}, {}, []
    slots = library['definition']['slots']
    parameters = deployment.get('overrides', {}).get('parameters', {})
    for scenario_id, scenario in library.get('userScenarios', {}).items():
        scenario_field = field + '.user_scenarios.' + scenario_id
        enabled = parameters.get(scenario['setting'], False)
        if type(enabled) is not bool:
            findings.append(finding('APPLICATION_SCENARIO_SETTING_INVALID',
                                    field + '.overrides.parameters.' + scenario['setting']))
            continue
        for action in scenario_actions(scenario):
            if action['kind'] == 'library_script':
                slot_id, script_id = action['slot_ref'], action['id']
                app = applications.get(slot_id) or package(slots[slot_id]['applicationRef'], 'application')
                if 'script_ref' in action:
                    original = next((s for s in app['scripts'] if s['id'] == action['script_ref']), {})
                    if original.get('phase') != 'after_ready' or original.get('execution') != 'once':
                        findings.append(finding('APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID', scenario_field))
                        continue
                    scripts.setdefault(slot_id, {})[action['script_ref']] = None
                if any(s['id'] == script_id for s in app['scripts']) or (enabled and slot_id not in applications):
                    findings.append(finding('APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID', scenario_field))
                elif enabled:
                    directory = action.get('assets_directory')
                    assets = [p for p in library['files'] if p.startswith(directory)] if directory else []
                    scripts.setdefault(slot_id, {})[script_id] = dict(
                        id=script_id, source=action['source'], phase='after_ready', execution='once',
                        scenarioId=scenario_id, sourcePackage='library', assets=assets, argv=action.get('argv', []))
                continue
            if action['kind'] == 'package_script':
                slot_id = action['slot_ref']
                app = applications.get(slot_id) or package(slots[slot_id]['applicationRef'], 'application')
                script_id = action['script_ref']
                script = next((item for item in app['scripts'] if item['id'] == script_id), None)
                if (script is None or script.get('execution') != 'once'
                        or (enabled and slot_id not in applications)):
                    findings.append(finding('APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID', scenario_field))
                    continue
                scripts.setdefault(slot_id, {})[script_id] = scenario_id if enabled else None
                continue
            restore = action.get('restore_on_create' if enabled else 'restore_when_disabled')
            if restore is None:
                continue
            resource_id = action['resource_ref']
            resource = deployment.get('resources', {}).get(resource_id)
            if (not resource or resource['kind'] != 'postgresql.database'
                    or resource.get('mode', 'managed') != 'managed'
                    or resource['binding'] not in deployment.get('bindings', {})):
                findings.append(finding('APPLICATION_SCENARIO_RESOURCE_TARGET_INVALID', scenario_field))
                continue
            restores[resource_id] = restore
    return scripts, restores, findings


def prepare(root, desired, memberships, contract, loader, contracts_root):
    schema_version(desired, contract)
    validator = SchemaValidator(contracts_root)
    # Kept here for callers/tests: no package/defaults is templated before validation.
    deployments = desired.get("applicationLibraryDeployments", {})
    findings = validator.validate(deployments, os.path.join(contracts_root, "application-libraries", "v1alpha1", "deployments.schema.json"))
    endpoint_groups = desired.get('x-applicationLibraryEndpointGroups', {})
    if not isinstance(endpoint_groups, dict) or len(endpoint_groups) > 128:
        findings.append(finding('APPLICATION_LIBRARY_ENDPOINT_INVALID', 'x-applicationLibraryEndpointGroups'))
    else:
        for library_id, group in sorted(endpoint_groups.items()):
            if (library_id not in deployments or not isinstance(group, str) or not ID.fullmatch(group)
                    or group not in desired.get('endpointGroups', {})):
                findings.append(finding('APPLICATION_LIBRARY_ENDPOINT_INVALID', 'x-applicationLibraryEndpointGroups.' + str(library_id)))
    for library_id, deployment in sorted(deployments.items()):
        bindings = deployment.get('bindings') if isinstance(deployment, dict) else None
        binding = bindings.get('endpoint') if isinstance(bindings, dict) else None
        if binding is not None and (not isinstance(binding, dict) or not isinstance(binding.get('endpointGroupRef'), str) or binding['endpointGroupRef'] not in desired.get('endpointGroups', {})):
            findings.append(finding('APPLICATION_LIBRARY_ENDPOINT_INVALID', 'applicationLibraryDeployments.' + library_id + '.bindings.endpoint'))
    for host, membership in sorted(memberships.items()):
        findings.extend(validator.validate(membership, os.path.join(contracts_root, "application-libraries", "v1alpha1", "membership.schema.json")))
        for library in membership if isinstance(membership, dict) else []:
            if library not in deployments:
                findings.append(finding("APPLICATION_LIBRARY_UNKNOWN", "hosts.%s.%s" % (host, library)))
    if findings:
        return {"jobs": [], "findings": findings}
    jobs = []
    package = invocation_package_loader(root, loader, validator)
    connection_maps = {}
    for library_id, deployment in sorted(deployments.items()):
        field = "applicationLibraryDeployments." + library_id
        try:
            library = package(deployment["libraryRef"], "library")
            deployment = copy.deepcopy(deployment)
            if set(deployment.get('provided_connections', {})) - set(library['definition'].get('provided_connections', {})):
                raise PackageInputError("Переопределение provided_connections ссылается на подключение, не объявленное библиотекой.")
            has_exports = bool(library['definition'].get('provided_connections') or
                               deployment.get('provided_connections'))
            for resource in deployment.get("resources", {}).values():
                restore = resource.get("parameters", {}).get("restore_on_create")
                if restore is None:
                    continue
                if (resource["kind"] != "postgresql.database" or resource.get("mode", "managed") != "managed"
                        or restore["source"] not in library["files"]):
                    raise PackageInputError("В restore_on_create требуется управляемая база PostgreSQL и файл из пакета библиотеки.")
                checksum = hashlib.sha256()
                with open(checked_file(root, library["logicalPath"] + "/" + restore["source"]), "rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        checksum.update(chunk)
                if checksum.hexdigest() != restore["sha256"]:
                    raise PackageInputError("Контрольная сумма файла restore_on_create не совпадает с объявленной.")
            selected = deployment["applications"]
            slots = library["definition"]["slots"]
            unknown_slots = sorted(set(selected) - set(slots))
            missing_slots = sorted(name for name, slot in slots.items()
                                   if slot.get("required", False) and name not in selected)
            if unknown_slots or missing_slots:
                for name in unknown_slots + missing_slots:
                    diagnostic = finding("APPLICATION_PACKAGE_INVALID", field + ".applications." + name)
                    diagnostic["safeMessage"] = ("Выбранный слот отсутствует в пакете библиотеки." if name in unknown_slots
                                                 else "Обязательный слот библиотеки не выбран.")
                    findings.append(diagnostic)
                continue
            applications = {name: package(slots[name]['applicationRef'], 'application') for name in selected}
            deployment['resources'] = library_resources(library['definition'], deployment,
                [application['definition'] for application in applications.values()])
            scenario_scripts, scenario_restores, scenario_findings = resolve_user_scenarios(
                library, deployment, applications, package, field)
            if scenario_findings:
                findings.extend(scenario_findings)
                continue
            placements = [host for host, membership in sorted(memberships.items()) if library_id in membership]
            if not placements:
                findings.append(finding("APPLICATION_LIBRARY_PLACEMENT_MISSING", field))
            for slot_id in sorted(selected):
                slot = slots[slot_id]
                application = applications[slot_id]
                script_selection = scenario_scripts.get(slot_id, {})
                if script_selection:
                    selected_scripts = []
                    for script in application['scripts']:
                        if script['id'] not in script_selection:
                            selected_scripts.append(script)
                            continue
                        scenario_id = script_selection[script['id']]
                        if scenario_id is not None or script['phase'] in ('account_apply', 'connection_apply'):
                            selected_scripts.append(dict(script, scenarioId=scenario_id))
                    selected_scripts.extend(s for s in script_selection.values() if isinstance(s, dict))
                    application = dict(application, scripts=selected_scripts)
                connection_pair = (deployment["libraryRef"], slot["applicationRef"])
                if connection_pair not in connection_maps:
                    declarations = application["definition"].get("connections", {})
                    library_connections = library["definition"].get("connections", {})
                    if isinstance(declarations, dict):
                        connection_maps[connection_pair] = declarations
                    elif all(key in library_connections for key in declarations):
                        connection_maps[connection_pair] = {key: library_connections[key] for key in declarations}
                    else:
                        connection_maps[connection_pair] = None

                for host in placements:
                    host_override = memberships[host][library_id].get('overrides', {})
                    if 'connections' in host_override:
                        raise PackageInputError("Переопределение connections на уровне хоста не поддерживается.")
                    # Keep the early Ansible render for templated endpoint inputs,
                    # including libraries whose endpoints are never exported.
                    skip_connection_topology = not has_exports and all(
                        isinstance(values.get(key, {}), dict) and _literal_library_input(values.get(key, {}))
                        for values in (application['definition'].get('defaults', {}), slot.get('overrides', {}),
                                       selected[slot_id].get('overrides', {}), host_override)
                        for key in ('endpoint', 'endpoints', 'ports'))
                    jobs.append({"libraryId": library_id, "slotId": slot_id, "hostId": host,
                                 "instanceId": application_instance_id(slot_id, library_id,
                                     library['definition'].get('instance_id_strategy', 'qualified')),
                                 "library": library, "application": application,
                                 "connections": connection_maps[connection_pair],
                                 "skipConnectionTopology": skip_connection_topology,
                                 "deployment": deployment, "instance": selected[slot_id],
                                 **({"scenarioRestores": scenario_restores} if scenario_restores else {}),
                                 "slot": slot, "hostOverride": host_override})
        except PackageInputError as error:
            for message in error.messages:
                diagnostic = finding("APPLICATION_PACKAGE_INVALID", field)
                diagnostic["safeMessage"] = message
                findings.append(diagnostic)
        except (ValueError, OSError, KeyError, TypeError):
            findings.append(finding("APPLICATION_PACKAGE_INVALID", field))
    return {"jobs": [] if findings else jobs, "findings": findings}


def _value(configuration, name):
    item = configuration.get(name, {})
    return item.get("value") if isinstance(item, dict) and item.get("state") == "RESOLVED" else None


def resolve_connection(deployment_id, declaration, selector, desired, configuration, catalog, hosts):
    """Use effective provider settings; never use a catalog port as effective config."""
    deployment = desired["serviceDeployments"][deployment_id]
    service_type = deployment["serviceType"]
    effective = configuration.get("services", {}).get(deployment_id, {})
    members = deployment.get("members", {})
    purpose = declaration.get("purpose", "client")
    if service_type == 'redis' and selector in ('client', 'sentinel'):
        purpose = selector
    targets = []
    if service_type == 'kafka' and purpose == 'schema-registry':
        if _value(effective.get('configuration', {}), 'schemaRegistryEnabled') is not True:
            raise ValueError('Schema Registry disabled')
        inputs = []
        for member_id, member in sorted(members.items()):
            config = effective.get('members', {}).get(member_id, {}).get('configuration', {})
            inputs.append(dict(member, id=member_id, deployment_id=deployment_id,
                advertised_host=hosts[member['host']]['ansibleHost'],
                listeners=_value(config, 'listeners') or _value(effective.get('configuration', {}), 'listeners'),
                schema_registry={'http_port': _value(config, 'schemaRegistryHttpPort') or _value(effective.get('configuration', {}), 'schemaRegistryHttpPort'),
                                 'https_port': _value(config, 'schemaRegistryHttpsPort') or _value(effective.get('configuration', {}), 'schemaRegistryHttpsPort'),
                                 'tls_profile': _value(config, 'tlsProfile') or _value(effective.get('configuration', {}), 'tlsProfile')}))
        projection = registry_projection(inputs, listener=_value(effective.get('configuration', {}), 'schemaRegistryKafkaListener'))
        if projection['findings']:
            raise ValueError('Schema Registry unresolved')
        targets = [{'hostId': item['host'], 'memberId': item['id'], 'address': item['advertised_host'],
                    'port': item['https_port'], 'protocol': 'https', 'tlsProfileRef': item['tls_profile']}
                   for item in projection['instances']]
        selector = 'schema-registry'
    elif service_type == "kafka":
        if not selector:
            raise ValueError("Kafka selector required")
        listeners = _value(effective.get("configuration", {}), "listeners")
        for member_id, member in sorted(members.items()):
            member_settings = effective.get("members", {}).get(member_id, {}).get("configuration", {})
            member_listeners = _value(member_settings, "listeners") or listeners
            projected_member = dict(member)
            projected_member.setdefault("advertised_host", hosts[member["host"]]["ansibleHost"])
            projection = project_member_listeners({"listeners": member_listeners}, projected_member)
            if projection["status"] != "PASS":
                raise ValueError("Kafka listener unresolved")
            # An explicitly selected inter-broker listener serves the same broker
            # protocol; controller listeners are never application connections.
            selected = [item for item in projection["listeners"] if item["name"] == selector
                        and item["purpose"] in {"client", "interBroker"} and "broker" in member.get("roles", [])]
            if "broker" in member.get("roles", []) and not selected:
                raise ValueError("Kafka client listener missing")
            for item in selected:
                targets.append({"hostId": member["host"], "memberId": member_id, "address": item["advertisedAddress"],
                                "port": item["port"], "protocol": "tcp", "tls": item["securityProtocol"] in {"SSL", "SASL_SSL"},
                                "securityProtocol": item["securityProtocol"],
                                "saslMechanism": "SCRAM-SHA-512" if item["securityProtocol"] == "SASL_SSL" else None})
    else:
        mapping = {"postgresql": {"client": ("port", "tcp")}, "redis": {"client": ("redisPort", "tcp"), "sentinel": ("sentinelPort", "tcp")},
                   "clickhouse": {"client": ("port", "https"), "native": ("nativePort", "tcp")}, "vault": {"client": ("port", "https")}}
        eligible = {key: value for key, value in mapping.get(service_type, {}).items()
                    if key == purpose and (not declaration.get("protocol") or value[1] == declaration["protocol"])}
        if selector:
            eligible = {key: value for key, value in eligible.items() if key == selector}
        if len(eligible) != 1:
            raise ValueError("Connection selector ambiguous or unsupported")
        selector, (setting, protocol) = next(iter(eligible.items()))
        allocated = {}
        if service_type in {'redis', 'clickhouse'}:
            # Import the provider's pure allocation function, also consumed by
            # its infrastructure role. Do not copy slot arithmetic here.
            if service_type == 'redis':
                from ansible_collections.platform.redis.plugins.module_utils.member_projection import project_members
                bases = {'port': 'redisPort', 'sentinel_port': 'sentinelPort'}
            else:
                from ansible_collections.platform.clickhouse.plugins.module_utils.member_projection import project_members
                bases = {'port': 'port', 'native_port': 'nativePort'}
            settings = {key: _value(effective.get('configuration', {}), value) for key, value in bases.items()
                        if _value(effective.get('configuration', {}), value) is not None}
            required = {'port', 'sentinel_port'} if service_type == 'redis' else {'port', 'native_port'} if purpose == 'native' else {'port'}
            if not required <= settings.keys() or any(not isinstance(port, int) or isinstance(port, bool) for port in settings.values()):
                raise ValueError('Effective connection port unavailable')
            inputs = [dict(value, id=key) for key, value in members.items()]
            if service_type == 'clickhouse':
                for item in inputs:
                    override = _value(effective.get('members', {}).get(item['id'], {}).get('configuration', {}), 'port')
                    if override is not None:
                        item['port'] = override
            allocated = {item['id']: item for item in project_members(inputs, deployment_id, settings)}
        for member_id, member in sorted(members.items()):
            if service_type == "postgresql" and "database" not in member.get("roles", []):
                continue
            if service_type == 'redis' and ('sentinel' if purpose == 'sentinel' else 'redis') not in member.get('roles', []):
                continue
            if service_type == 'clickhouse' and 'server' not in member.get('roles', []):
                continue
            member_effective = effective.get("members", {}).get(member_id, {}).get("configuration", {})
            # Multiple local instances require the provider's allocation projection,
            # not an invented copy of its slot/ordinal algorithm in this resolver.
            port = _value(member_effective, setting)
            if allocated:
                port = allocated[member_id]['sentinel_port' if purpose == 'sentinel' else 'redis_port' if service_type == 'redis' else 'native_port' if purpose == 'native' else 'https_port']
            if port is None:
                port = _value(effective.get("configuration", {}), setting)
            if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
                raise ValueError("Effective connection port unavailable")
            host = member["host"]
            targets.append({"hostId": host, "memberId": member_id, "address": hosts[host]["ansibleHost"],
                            "port": port, "protocol": protocol, "tlsProfileRef": _value(member_effective, "tlsProfile") or _value(effective.get("configuration", {}), "tlsProfile")})
    if not targets:
        raise ValueError("Connection targets unavailable")
    connection = {"deploymentRef": deployment_id, "serviceType": service_type, "connectionRef": selector, "targets": targets}
    if service_type == 'redis' and purpose == 'sentinel':
        connection['masterName'] = min(allocated.values(), key=lambda member: member['slot'])['id']
    return connection


def account_policies(settings, layers):
    """Keep typed source and policy alternatives atomic after Ansible combine.

    The resolving task supplies layers in its existing order. Credential
    inheritance remains field-level; an explicit source replaces its descriptor.
    """
    import copy
    result = copy.deepcopy(settings)
    policies = {}
    for layer in layers:
        for name, declaration in layer.get('accounts', {}).items():
            for field, credential in declaration.get('credentials', {}).items():
                if isinstance(credential, dict) and 'source' in credential:
                    result['accounts'][name]['credentials'][field]['source'] = copy.deepcopy(credential['source'])
            if 'databaseAccess' in declaration:
                if 'databaseRef' in declaration or 'grants' in declaration:
                    raise ValueError('APPLICATION_PROVIDER_GRANTS_INVALID')
                policies[name] = 'databaseAccess'
            elif 'databaseRef' in declaration or 'grants' in declaration:
                policies[name] = 'legacy'
    for name, policy in policies.items():
        for key in (('databaseRef', 'grants') if policy == 'databaseAccess' else ('databaseAccess',)):
            result['accounts'][name].pop(key, None)
    return result


def scenario_topic(library, instance, argument):
    alias, role = argument['connection'], argument['name']
    connection = instance['connections'].get(alias, {})
    roles = instance.get('topics', {}).get(alias, {})
    topic = roles.get(role) if isinstance(roles, dict) else None
    topic = topic or library['topics'].get(role, {})
    if connection.get('serviceType') == 'kafka' and topic.get('deploymentRef') == connection.get('deploymentRef'):
        return topic.get('name')


def resolve_topics(resources, bindings, desired):
    """Pure projection; Ansible already resolved resource parameters and topology."""
    topics = {}
    for key, resource in resources.items():
        if resource['kind'] != 'kafka.topic':
            continue
        ref = bindings[resource['binding']]['deploymentRef']
        deployment = desired['serviceDeployments'][ref]
        if deployment['serviceType'] != 'kafka' or deployment['mode'] not in ('kraft-standalone', 'kraft-distributed'):
            raise ValueError('APPLICATION_TOPIC_PROVIDER_INVALID')
        count = sum('broker' in m.get('roles', []) for m in deployment.get('members', {}).values())
        p = resource['parameters']
        name = p['name']
        if (set(p) - {'name', 'partitions', 'replication_factor', 'config'} or
                not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,249}', name) or name in ('.', '..')):
            raise ValueError('APPLICATION_TOPIC_SETTINGS_INVALID')
        partitions = p.get('partitions', 1)
        rf = p.get('replication_factor', 1 if deployment['mode'] == 'kraft-standalone' else min(3, count))
        config = dict(p.get('config', {}))
        minimum = config.get('min.insync.replicas', min(2, rf) if type(rf) is int else 0)
        if isinstance(minimum, str) and minimum.isdecimal():
            minimum = int(minimum)
        if (any(type(v) is not int or v < 1 for v in (partitions, rf, minimum)) or rf > count or
                any(not isinstance(k, str) or not isinstance(v, (str, int, float, bool)) for k, v in config.items())):
            raise ValueError('APPLICATION_TOPIC_SETTINGS_INVALID')
        config = {k: str(v).lower() if type(v) is bool else str(v) for k, v in config.items()}
        config['min.insync.replicas'] = str(minimum)
        topics[key] = dict(resourceId=key, deploymentRef=ref, name=name,
                           mode=resource.get('mode', 'managed'), partitions=partitions,
                           replicationFactor=rf, config=config,
                           minISRWarning=minimum > rf)
    return topics


def resolve_tables(resources, bindings, desired, defaults, catalog, project_id):
    result = {}
    for resource_id, resource in resources.items():
        if resource['kind'] != 'clickhouse.database':
            continue
        ref = bindings[resource['binding']]['deploymentRef']
        deployment = desired['serviceDeployments'][ref]
        if deployment['serviceType'] != 'clickhouse' or deployment['mode'] not in ('standalone', 'raft-ha'):
            raise ValueError('APPLICATION_TABLE_PROVIDER_INVALID')
        specs = defaults.get('clickhouse', {}).get('tables', {})
        if specs and 'service.clickhouse.table' not in catalog['definitions']['clickhouse'].get('capabilities', []):
            raise ValueError('APPLICATION_TABLE_CAPABILITY_UNSUPPORTED')
        result[resource_id] = [dict(spec, name=name,
            engine=('Replicated' if deployment['mode'] == 'raft-ha' else '') + spec['engine'],
            replicationPath='/clickhouse/tables/%s/%s/{shard}/%s/%s' % (project_id, ref, resource['parameters']['name'], name))
            for name, spec in sorted(specs.items())]
    return result


def project(rows, desired, configuration, catalog, hosts, project_id="ansible-project"):
    findings, libraries, ports = [], {}, set()
    try:
        exports = provided_connections(rows, desired, hosts)
    except (ValueError, KeyError, TypeError):
        exports = {}
        findings.append(finding('APPLICATION_PROVIDED_CONNECTION_INVALID', 'applicationLibraryDeployments'))
    instance_owners = {}
    if not isinstance(project_id, str) or not ID.fullmatch(project_id):
        return {"apiVersion": "platform.installer/application-libraries/v1alpha1", "status": "BLOCKED", "libraries": {},
                "findings": [finding("APPLICATION_PROJECT_ID_INVALID", "project.id")]}
    for row in rows:
        library_id, app_id, host = row["libraryId"], row["instanceId"], row["hostId"]
        compose_project = "%s-%s-%s-%s" % (project_id, library_id, app_id, host)
        if not COMPOSE_PROJECT.fullmatch(compose_project):
            findings.append(finding("APPLICATION_COMPOSE_PROJECT_INVALID", "applicationLibraryDeployments." + library_id + ".placements." + host + ".composeProject"))
            continue
        field = "applicationLibraryDeployments.%s.applications.%s" % (library_id, row["slotId"])
        owner = (library_id, row["slotId"])
        if app_id in instance_owners and instance_owners[app_id] != owner:
            findings.append(finding("APPLICATION_IDENTITY_DUPLICATE", field))
        instance_owners[app_id] = owner
        settings = row["settings"]
        strategy = row.get("instanceIdStrategy", "qualified")
        expected_id = application_instance_id(row['slotId'], library_id, strategy)
        if strategy not in ("qualified", "application-name") or app_id != expected_id or host not in hosts or not ID.fullmatch(app_id) or len(app_id) > 128:
            findings.append(finding("APPLICATION_IDENTITY_INVALID", field))
        for section in ("parameters", "environment", "command"):
            nonsecret_values(settings.get(section, {}), field + "." + section, findings)
        for key in ('commonDefaults', 'inherited'):
            nonsecret_values(row.get(key, {}), field + '.' + key, findings)
        nonsecret_values(settings.get("endpoint", {}), field + ".endpoint", findings)
        nonsecret_values(settings.get("endpoints", {}), field + ".endpoints", findings)
        for resource_id, resource in row["resources"].items():
            nonsecret_values(resource.get("parameters", {}), field + ".resources." + resource_id + ".parameters", findings)
        declared_accounts = settings.get("accounts", {})
        accounts = {name: value for name, value in declared_accounts.items() if enabled(settings, name)}
        secret_bindings = settings.get("provisioner", {}).get("secret_bindings", {})
        secret_bindings = {name: value for name, value in secret_bindings.items()
                           if all(enabled(settings, alias) for alias in value.get('requires_connections', []))
                           and enabled(settings, value['source'].get('account', ''))}
        skipped = {name for name, declaration in row['connections'].items()
                   if not (row['bindings'].get(declaration['library_binding'], {}).get('deploymentRef')
                           or row['bindings'].get(declaration['library_binding'], {}).get('providedConnectionRef'))}
        accounts = {name: account for name, account in accounts.items() if name not in skipped}
        secret_bindings = {name: binding for name, binding in secret_bindings.items()
                           if binding['source'].get('account') not in skipped}
        agent_required = bool(secret_bindings)
        if (accounts or agent_required) and settings.get("provisioner", {}).get("type") != "vault-agent":
            findings.append(finding("APPLICATION_PROVISIONER_REQUIRED", field))
        for name, account in declared_accounts.items():
            nonsecret_values(account.get("databaseAccess", []), field + ".accounts." + name + ".databaseAccess", findings)
            nonsecret_values(account.get("grants", []), field + ".accounts." + name + ".grants", findings)
            for credential, descriptor in account["credentials"].items():
                source = descriptor["source"]
                if credential == "password" and source["kind"] == "literal":
                    findings.append(finding("APPLICATION_PLAINTEXT_FORBIDDEN", field + ".accounts." + name))
                if source["kind"] == "runtime_secret_ref" and not ID.fullmatch(source["ref"]):
                    findings.append(finding("APPLICATION_SECRET_REF_INVALID", field + ".accounts." + name))
                if account["mode"] == "existing" and source["kind"] == "generated":
                    findings.append(finding("APPLICATION_EXISTING_CREDENTIAL_INVALID", field + ".accounts." + name))
        for name, descriptor in row["sharedSecrets"].items():
            if descriptor["source"]["kind"] == "literal":
                findings.append(finding("APPLICATION_PLAINTEXT_FORBIDDEN", field + ".shared_secrets." + name))
        declared_env = settings.get("environment", {})
        if set(secret_bindings).intersection(declared_env) or set(secret_bindings).intersection(row["identityNames"]):
            findings.append(finding("APPLICATION_ENVIRONMENT_CONFLICT", field))
        if any(name in declared_env for name in row["identityNames"]) or "SERVER_ID" in declared_env:
            findings.append(finding("APPLICATION_IDENTITY_OVERRIDE", field))
        connections = {}
        for name, declaration in row["connections"].items():
            if not enabled(settings, name):
                continue
            binding = row["bindings"].get(declaration["library_binding"], {})
            if not binding and settings.get('connections', {}).get(name, {}).get('enabled') is True:
                findings.append(finding('APPLICATION_BINDING_REQUIRED', field + '.bindings.' + declaration['library_binding']))
                continue
            if 'providedConnectionRef' in binding:
                try:
                    connections[name] = application_connection(binding, declaration, exports)
                    if name in accounts and not connections[name].get('accountProvisioner'):
                        raise ValueError('APPLICATION_ACCOUNT_CAPABILITY_UNSUPPORTED')
                except (ValueError, KeyError, TypeError):
                    findings.append(finding('APPLICATION_PROVIDED_CONNECTION_INVALID', field + '.connections.' + name))
                continue
            reference = binding.get("deploymentRef")
            if not reference:
                if name in accounts:
                    findings.append(finding("APPLICATION_PROVIDER_REQUIRED", field + ".connections." + name))
                continue
            try:
                service_type = desired["serviceDeployments"][reference]["serviceType"]
                selector = row["connectionDefaults"].get(service_type, {}).get("connectionRef")
                connections[name] = resolve_connection(reference, declaration, selector, desired, configuration, catalog, hosts)
            except (ValueError, KeyError, TypeError):
                findings.append(finding("APPLICATION_CONNECTION_INVALID", field + ".connections." + name))
        for name in accounts:
            if name not in connections:
                findings.append(finding("APPLICATION_ACCOUNT_PROVIDER_MISSING", field + ".accounts." + name))
            if name in connections and connections[name]["serviceType"] == "kafka":
                if ('service.kafka.account' not in catalog['definitions']['kafka'].get('capabilities', [])
                        or any(t.get('securityProtocol') != 'SASL_SSL' for t in connections[name]['targets'])):
                    findings.append(finding("APPLICATION_ACCOUNT_CAPABILITY_UNSUPPORTED", field + ".accounts." + name))
        if (accounts or agent_required) and "vault" not in connections:
            findings.append(finding("APPLICATION_VAULT_REQUIRED", field))
        for binding_id, binding in row["bindings"].items():
            if binding.get("deploymentRef") and binding["deploymentRef"] not in desired.get("serviceDeployments", {}):
                findings.append(finding("APPLICATION_BINDING_UNKNOWN", field + ".bindings." + binding_id))
            if binding.get("profileRef") and binding["profileRef"] not in desired.get("tlsProfiles", {}):
                findings.append(finding("APPLICATION_PKI_UNKNOWN", field + ".bindings." + binding_id))
        for resource_id, resource in row["resources"].items():
            binding = row["bindings"].get(resource["binding"], {})
            provider = desired.get("serviceDeployments", {}).get(binding.get("deploymentRef"), {})
            if provider.get("serviceType") != resource["kind"].split(".")[0]:
                findings.append(finding("APPLICATION_RESOURCE_PROVIDER_INVALID", field + ".resources." + resource_id))
        for variable, binding in secret_bindings.items():
            source = binding["source"]
            if binding.get('format') == 'kafka_scram_jaas':
                connection = connections.get(source.get('account'), {})
                if (connection.get('serviceType') != 'kafka' or source.get('field') != 'password'
                        or source.get('account') not in accounts):
                    findings.append(finding("APPLICATION_SECRET_BINDING_INVALID", field + ".secret_bindings." + variable))
            if source.get("account") and (source["account"] not in accounts or source.get("field") not in accounts[source["account"]]["credentials"]):
                findings.append(finding("APPLICATION_SECRET_BINDING_INVALID", field + ".secret_bindings." + variable))
            if source.get("library_secret") and source["library_secret"] not in row["sharedSecrets"]:
                findings.append(finding("APPLICATION_SECRET_BINDING_INVALID", field + ".secret_bindings." + variable))
        endpoint = https_endpoint(settings)
        if endpoint.get("enabled") and (endpoint.get("listener") not in settings.get("ports", {}) or endpoint.get("endpoint_group") not in desired.get("endpointGroups", {})):
            findings.append(finding("APPLICATION_ENDPOINT_INVALID", field + ".endpoint"))
        tcp = settings.get('endpoints', {}).get('tcp', {})
        if tcp.get('enabled') and (tcp.get('listener') not in settings.get('ports', {}) or
                                  endpoint.get('endpoint_group') not in desired.get('endpointGroups', {}) or
                                  'public_port' not in tcp):
            findings.append(finding("APPLICATION_ENDPOINT_INVALID", field + ".endpoints.tcp"))
        runtime_ref = row["runtimeRef"]
        runtime = desired.get("serviceDeployments", {}).get(runtime_ref, {})
        if runtime.get("serviceType") != "docker" or not (runtime_ref in hosts.get(host, {}).get("platformDeployments", {}) or any(member.get("host") == host for member in runtime.get("members", {}).values())):
            findings.append(finding("APPLICATION_DOCKER_PLACEMENT_INVALID", field + ".runtimeRef"))
        for listener, port in settings.get("ports", {}).items():
            key = (host, runtime_ref, port["published"])
            if key in ports:
                findings.append(finding("APPLICATION_PORT_COLLISION", field + ".ports." + listener))
            ports.add(key)
        shared_connections = {}
        for name, declaration in row.get('libraryConnections', {}).items():
            if 'providedConnectionRef' in row['bindings'].get(declaration['library_binding'], {}):
                try:
                    shared_connections[name] = application_connection(row['bindings'][declaration['library_binding']], declaration, exports)
                except (ValueError, KeyError, TypeError):
                    pass  # A disabled optional consumer need not resolve this connection.
                continue
            reference = row['bindings'].get(declaration['library_binding'], {}).get('deploymentRef')
            if not reference:
                continue
            try:
                service_type = desired['serviceDeployments'][reference]['serviceType']
                selector = row['connectionDefaults'].get(service_type, {}).get('connectionRef')
                shared_connections[name] = resolve_connection(reference, declaration, selector, desired, configuration, catalog, hosts)
            except (ValueError, KeyError, TypeError):
                findings.append(finding('APPLICATION_CONNECTION_INVALID', field + '.libraryConnections.' + name))
        try:
            topics = resolve_topics(row['resources'], row['bindings'], desired)
            topic_bindings = {}
            for alias, refs in settings.get('topicBindings', {}).items():
                connection = connections[alias]
                selected = {role: topics[ref] for role, ref in refs.items()} if isinstance(refs, dict) else [topics[ref] for ref in refs]
                values = selected.values() if isinstance(selected, dict) else selected
                if connection['serviceType'] != 'kafka' or any(t['deploymentRef'] != connection['deploymentRef'] for t in values):
                    raise ValueError('APPLICATION_TOPIC_BINDING_INVALID')
                topic_bindings[alias] = selected
        except (KeyError, TypeError, ValueError):
            topics, topic_bindings = {}, {}
            findings.append(finding('APPLICATION_TOPIC_BINDING_INVALID', field + '.topicBindings'))
        library = libraries.setdefault(library_id, {"libraryRef": row["libraryRef"], "packages": {}, "instances": {}, "resources": row["resources"], 'topics': topics, "sharedSecretRequirements": row["sharedSecrets"], 'connections': shared_connections, 'runtimeDirectory': row.get('runtimeDirectory', '~/' + library_id), 'scripts': row.get('libraryScripts', [])})
        library['providedConnections'] = exports.get(library_id, {})
        if library.setdefault('registryCredentials', row.get('registryCredentials', {})) != row.get('registryCredentials', {}):
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        registries = library.setdefault('registries', [])
        if row['settings'].get('image'):
            try:
                registry = registry_request(row['settings']['image'])['registry']
            except ValueError:
                findings.append(finding('APPLICATION_IMAGE_REFERENCE_INVALID', field + '.image'))
            else:
                if registry not in registries:
                    registries.append(registry)
                    registries.sort()
        if (library['connections'] != shared_connections or library['runtimeDirectory'] != row.get('runtimeDirectory', '~/' + library_id)
                or library['scripts'] != row.get('libraryScripts', [])):
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        library["packages"][row["applicationName"]] = row["packageIdentity"]
        try:
            tables = resolve_tables(row['resources'], row['bindings'], desired, row.get('resourceDefaults', {}), catalog, project_id)
            if library.setdefault('tables', tables) != tables:
                findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        except (KeyError, ValueError, TypeError):
            findings.append(finding('APPLICATION_TABLE_RESOURCE_INVALID', field))
        if library.setdefault('resourceDefaults', row.get('resourceDefaults', {})) != row.get('resourceDefaults', {}):
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        instance = library["instances"].setdefault(app_id, {"applicationName": row["applicationName"], "slotId": row["slotId"],
                                                            "startupPriority": row.get("startupPriority", 100), "placements": {},
                                                            "scripts": row.get('applicationScripts', []),
                                                           "connections": connections, 'topics': topic_bindings, "credentialRequirements": accounts,
                                                           "identityEnvironment": {name: app_id for name in row["identityNames"]},
                                                           "agentRequired": agent_required, "executionPrerequisites": ["A2_IMAGE_DELIVERY", "A4_PROVIDER_PROVISIONING"] if accounts or agent_required else ["A2_IMAGE_DELIVERY"]})
        if 'endpoints' in settings:
            domain = desired.get('endpointGroups', {}).get(endpoint.get('endpoint_group'), {}).get('address', {}).get('domain')
            public_endpoints = {}
            if domain:
                fqdn = app_id + '.' + domain
                if endpoint.get('enabled'):
                    public_endpoints['https'] = 'https://' + fqdn
                if tcp.get('enabled') and 'public_port' in tcp:
                    public_endpoints['tcp'] = fqdn + ':' + str(tcp['public_port'])
            if instance.setdefault('publicEndpoints', public_endpoints) != public_endpoints:
                findings.append(finding('APPLICATION_HOST_ENDPOINT_CONFLICT', field + '.endpoints'))
        if library['resources'] != row['resources'] or library['sharedSecretRequirements'] != row['sharedSecrets']:
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        if instance['connections'] != connections:
            findings.append(finding('APPLICATION_HOST_CONNECTION_CONFLICT', field))
        if instance['scripts'] != row.get('applicationScripts', []):
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        if instance['startupPriority'] != row.get('startupPriority', 100):
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        if instance['topics'] != topic_bindings:
            findings.append(finding('APPLICATION_HOST_RESOURCE_CONFLICT', field))
        if instance["credentialRequirements"] != accounts:
            findings.append(finding("APPLICATION_HOST_CREDENTIAL_CONFLICT", field))
        if instance['agentRequired'] != agent_required or ('secretBindings' in instance and instance['secretBindings'] != secret_bindings):
            findings.append(finding('APPLICATION_HOST_SECRET_BINDING_CONFLICT', field))
        instance["imageRequirement"] = {"image": settings.get("image"), "artifactType": "container-image",
                                        "sourcePolicy": "REPOSITORY_THEN_OFFLINE"}
        instance["secretBindings"] = secret_bindings
        instance["runtimeSecretRequirements"] = sorted({source["ref"] for account in accounts.values()
                                                        for credential in account["credentials"].values()
                                                        for source in [credential["source"]] if source["kind"] == "runtime_secret_ref"})
        instance["approle"] = {"bind_secret_id": False, "token_bound_cidrs": "RUNTIME_HOST_SUBNET_AND_LOOPBACK"} if agent_required else None
        # Settings safe projection is explicit: do not send raw defaults/hostvars to callers.
        instance["placements"][host] = {"SERVER_ID": host, "runtimeRef": runtime_ref, "command": settings.get("command", []),
                                          "commonDefaults": row.get('commonDefaults', {}), "inherited": row.get('inherited', {}),
                                          "imageRequirement": {"image": settings.get("image"), "artifactType": "container-image"},
                                          "origin": {"resolution": "ANSIBLE", "precision": "RESOLUTION_SCOPE",
                                                     "applicationPackage": row['applicationName'] + '@' + row['applicationVersion'],
                                                     "libraryPackage": row['libraryRef'], "host": host},
                                          "connectionSettings": settings.get('connections', {}),
                                          "parameters": settings.get("parameters", {}), "environment": settings.get("environment", {}),
                                          "topicBindings": settings.get('topicBindings', {}),
                                          "ports": settings.get("ports", {}), "endpoint": settings.get("endpoint", {}),
                                          "containerName": "%s-%s" % (app_id, host),
                                          "composeProject": compose_project,
                                          "runtimeDirectory": library['runtimeDirectory'],
                                          "runtimePath": app_id, "libraryEnvPath": '.env'}
        if 'endpoints' in settings:
            instance['placements'][host]['endpoints'] = settings['endpoints']
    for library in libraries.values():
        used = {binding["source"]["library_secret"] for instance in library["instances"].values()
                for binding in instance.get("secretBindings", {}).values() if "library_secret" in binding["source"]}
        used.update(source['name'] for instance in library['instances'].values()
                    for script in library.get('scripts', []) + instance.get('scripts', []) if active_script(script, instance)
                    for source in script.get('secretInputs', {}).values() if source.get('valueFrom') == 'library_secret')
        library["sharedSecretRequirements"] = {key: value for key, value in library["sharedSecretRequirements"].items() if key in used}
    for library_id, library in libraries.items():
        for export_name, export in library.get('providedConnections', {}).items():
            callback = export.get('accountProvisioner', {}).get('apply_script')
            if callback and len([script for script in library['instances'][export['applicationId']].get('scripts', [])
                                 if script['id'] == callback and script['phase'] == 'account_apply']) != 1:
                findings.append(finding('APPLICATION_ACCOUNT_CALLBACK_INVALID',
                                        'applicationLibraryDeployments.' + library_id + '.provided_connections.' + export_name))
            if export.get('connectionProvisioner'):
                try:
                    connection_callback(libraries, export)
                except (ValueError, KeyError, TypeError):
                    diagnostic = finding('APPLICATION_CONNECTION_CALLBACK_INVALID',
                                         'applicationLibraryDeployments.' + library_id + '.provided_connections.' + export_name)
                    diagnostic['safeMessage'] = (
                        'У поставщика подключения не найден единственный сценарий с фазой connection_apply и execution: once.'
                    )
                    findings.append(diagnostic)
    # Validate export declarations with their callbacks present, then remove
    # disabled callbacks before checking consumers or returning runnable scripts.
    for library in libraries.values():
        for instance in library['instances'].values():
            instance['scripts'] = [script for script in instance['scripts']
                                   if script.get('scenarioId', '') is not None]
    for library_id, library in libraries.items():
        named = {instance['slotId']: instance for instance in library['instances'].values()}
        packages = {}
        for instance in library['instances'].values():
            packages.setdefault(instance['applicationName'], []).append(instance)
        for name, instances in packages.items():
            if len(instances) == 1:
                named.setdefault(name, instances[0])
        for consumer in library['instances'].values():
            for alias, connection in consumer.get('connections', {}).items():
                if connection.get('accountProvisioner') and alias in consumer['credentialRequirements']:
                    callback = connection['accountProvisioner']['apply_script']
                    provider = libraries.get(connection['libraryId'], {}).get('instances', {}).get(connection['applicationId'], {})
                    if not any(script['id'] == callback and script['phase'] == 'account_apply'
                               for script in provider.get('scripts', [])):
                        findings.append(finding('APPLICATION_ACCOUNT_CALLBACK_INVALID',
                                                'applicationLibraryDeployments.' + library_id + '.applications.' +
                                                consumer['slotId'] + '.accounts.' + alias))
                if not connection.get('connectionProvisioner'):
                    continue
                reason = 'У поставщика подключения не найден единственный сценарий с фазой connection_apply и execution: once.'
                try:
                    provider, _, callback = connection_callback(libraries, connection)
                    reason = 'Для сценария подключения не разрешена обязательная ссылка на секрет.'
                    for source in callback.get('secretInputs', {}).values():
                        value = script_secret_source(source, library, consumer, provider)
                        if value is None and not source.get('optional', False):
                            raise ValueError('APPLICATION_SCRIPT_REFERENCE_INVALID')
                    for argument in callback.get('argv', []):
                        if not isinstance(argument, dict):
                            continue
                        reason = 'Не удалось проверить аргументы сценария подключения.'
                        if argument['valueFrom'] == 'parameter':
                            reason = 'На одном или нескольких размещениях приложения не задан обязательный параметр сценария подключения.'
                            if any(argument['name'] not in placement.get('parameters', {})
                                   for placement in consumer['placements'].values()):
                                raise ValueError('APPLICATION_SCRIPT_REFERENCE_INVALID')
                        if argument['valueFrom'] == 'endpoint' and 'name' not in argument:
                            reason = 'На одном или нескольких размещениях приложения выключен HTTPS-маршрут, требуемый сценарием подключения.'
                            if any(not https_endpoint(placement).get('enabled') for placement in consumer['placements'].values()):
                                raise ValueError('APPLICATION_SCRIPT_REFERENCE_INVALID')
                except (ValueError, KeyError, TypeError):
                    diagnostic = finding('APPLICATION_CONNECTION_CALLBACK_INVALID',
                                         'applicationLibraryDeployments.' + library_id + '.applications.' +
                                         consumer['slotId'] + '.connections.' + alias)
                    diagnostic['safeMessage'] = reason
                    findings.append(diagnostic)

        for instance_id, instance in library['instances'].items():
            scripts = library.get('scripts', []) + instance.get('scripts', [])
            if len({script['id'] for script in scripts}) != len(scripts):
                findings.append(finding('APPLICATION_SCRIPT_ID_CONFLICT', 'applicationLibraryDeployments.' + library_id))
            for script in scripts:
                if script in library.get('scripts', []) and not library_script_hosts(library, instance_id, script):
                    continue
                if script['phase'] == 'connection_apply':
                    continue
                if script['phase'] != 'account_apply' and not active_script(script, instance):
                    if script.get('scenarioId'):
                        findings.append(finding('APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID',
                                                'applicationLibraryDeployments.' + library_id
                                                + '.user_scenarios.' + script['scenarioId']))
                    continue
                for source in script.get('secretInputs', {}).values():
                    try:
                        value = script_secret_source(source, library, instance)
                        if value is None and script['phase'] != 'account_apply' and not source.get('optional', False):
                            raise ValueError('APPLICATION_SCRIPT_REFERENCE_INVALID')
                    except (ValueError, KeyError, TypeError):
                        findings.append(finding('APPLICATION_SCRIPT_REFERENCE_INVALID',
                                                'applicationLibraryDeployments.' + library_id + '.scripts.' + script['id']))
                for argument in script.get('argv', []):
                    if not isinstance(argument, dict):
                        continue
                    source = argument['valueFrom']
                    name = argument.get('name')
                    if source == 'parameter':
                        valid = all(name in p.get('parameters', {}) and isinstance(p['parameters'][name], (str, int, float, bool, dict, list))
                                    for p in instance['placements'].values())
                    elif source == 'kafka_topic':
                        valid = bool(scenario_topic(library, instance, argument))
                    elif source == 'library_placements':
                        valid = script.get('sourcePackage') == 'library'
                    elif source in ('placement_https', 'endpoint'):
                        target = named.get(argument.get('application', name), {})
                        valid = bool(target) and all(
                            host in target.get('placements', {}) and
                            (target['placements'][host].get('endpoint', {}).get('protocol') == 'https'
                             if source == 'placement_https' else https_endpoint(target['placements'][host]).get('enabled')) and
                            (target['placements'][host].get('endpoint', {}) if source == 'placement_https'
                             else https_endpoint(target['placements'][host])).get('listener') in target['placements'][host].get('ports', {})
                            for host in instance['placements'])
                    elif source == 'connection':
                        valid = name in instance.get('connections', {}) and bool(instance['connections'][name].get('targets'))
                    elif source == 'provided_connection':
                        valid = name in library.get('providedConnections', {})
                    elif source == 'account_batch':
                        valid = script['phase'] == 'account_apply'
                    else:
                        valid = source in ('applicationId', 'projectId', 'libraryId', 'targetHostId', 'integration_consumers')
                    if not valid:
                        findings.append(finding('APPLICATION_SCRIPT_REFERENCE_INVALID',
                                                'applicationLibraryDeployments.' + library_id + '.scripts.' + script['id']))
    if findings:
        libraries = {}  # Never return potentially unsafe settings on invalid input.
    return {"apiVersion": "platform.installer/application-libraries/v1alpha1", "status": "BLOCKED" if findings else "PASS",
            "libraries": libraries, "findings": findings}


def validate_public_projection(projection):
    """Final boundary check of free fields; typed credential descriptors remain intact."""
    findings = []
    for library_id, library in projection.get("libraries", {}).items():
        field = "applicationLibraries." + library_id
        nonsecret_values(library.get('resourceDefaults', {}), field + '.resourceDefaults', findings)
        for resource_id, resource in library.get("resources", {}).items():
            nonsecret_values(resource.get("parameters", {}), field + ".resources." + resource_id + ".parameters", findings)
        for instance_id, instance in library.get("instances", {}).items():
            prefix = field + ".instances." + instance_id
            for account_id, account in instance.get("credentialRequirements", {}).items():
                nonsecret_values(account.get("grants", []), prefix + ".accounts." + account_id + ".grants", findings)
            for host_id, placement in instance.get("placements", {}).items():
                for section in ("parameters", "environment", "command", "endpoint", "endpoints", "commonDefaults", "inherited"):
                    nonsecret_values(placement.get(section, {}), prefix + ".placements." + host_id + "." + section, findings)
    return findings
