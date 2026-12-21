"""Create a service scaffold or import trusted playbooks or a complete package."""
import argparse
from contextlib import contextmanager
import filecmp
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

from service_catalog import expand_artifact_references, load_yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ansible-core/collections"))
from ansible_collections.platform.core.plugins.module_utils.haproxy_resolution import normalize_backend_settings
from ansible_collections.platform.core.plugins.module_utils.schema_validation import SchemaValidator


ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")


def plain_tree(path):
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"expected a service directory: {path}")
    for child in path.rglob("*"):
        if child.is_symlink() or not (child.is_file() or child.is_dir()):
            raise ValueError(f"unsupported entry: {child}")


def same_package(left, right):
    def files(directory):
        return {p.relative_to(directory) for p in directory.rglob("*")
                if p.is_file() and p.relative_to(directory).as_posix() != "configuration.schema.json"}
    names = files(left)
    return names == files(right) and all(filecmp.cmp(left / name, right / name, shallow=False) for name in names)


def dump(path, value, *, header="", width=80):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = yaml.safe_dump(value, allow_unicode=True, sort_keys=False, width=width)
    path.write_text(header + document, encoding="utf-8")


def backend_settings(tls, path):
    defaults = {"balance": "roundrobin", "check": True, "fall": 3, "rise": 2, "ssl": tls}
    if tls:
        defaults["sslVerify"] = "required"
    if path is None:
        return defaults
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular HAProxy backend YAML file")
    overrides = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(overrides, dict) or not all(isinstance(key, str) for key in overrides):
        raise ValueError("expected a mapping of HAProxy backend settings")
    # Validate the partial mapping against the same schema as a project override.
    contracts = ROOT / "contracts"
    deployment = {"serviceType": "sample", "mode": "standalone", "haproxy": {"backend": overrides}}
    issues = SchemaValidator(contracts).validate(
        {"serviceDeployments": {"sample": deployment}}, contracts / "project/v2alpha1/desired-state.schema.json")
    if issues:
        raise ValueError("invalid HAProxy backend setting: " + issues[0]["field"])
    check_path = overrides.get("httpCheck", {}).get("path", "")
    if any(token in check_path for token in ("{{", "{%", "{#")):
        raise ValueError("HAProxy check path must be literal")
    effective, findings = normalize_backend_settings(defaults, overrides, "haproxy.backend")
    if findings:
        raise ValueError(findings[0]["code"] + ": " + findings[0]["safeMessage"])
    if set(overrides) - set(effective):
        raise ValueError("sslVerify requires ssl, fall and rise require check")
    return effective


def read_play(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular playbook: {path}")
    plays = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(plays, list) or len(plays) != 1 or not isinstance(plays[0], dict):
        raise ValueError("use --package for multi-play playbooks or local dependencies")
    play = plays[0]
    if (set(play) - {"name", "hosts", "become", "gather_facts", "tasks"}
            or play.get("hosts") != "platform_targets" or not isinstance(play.get("tasks"), list)):
        raise ValueError("simple playbooks require hosts: platform_targets and self-contained tasks; otherwise use --package")
    play["hosts"] = "platform_service_targets"
    play["any_errors_fatal"] = True
    return play


def author_tasks(stage, task_file, action, sid):
    """Keep author-owned tasks separate from the generated integration steps."""
    instruction = ("Добавьте задачи настройки и запуска сервиса." if action == "apply"
                   else "Добавьте проверку работающего сервиса без изменения его состояния.")
    task_file.parent.mkdir(parents=True, exist_ok=True)
    task_file.write_text(f"# {instruction}\n# Формат — список задач Ansible без hosts и tasks.\n", encoding="utf-8")
    relative = task_file.relative_to(stage).as_posix()
    # Stop an unfinished scaffold before any package or certificate delivery.
    return {
        "name": f"Check {sid} {action} tasks",
        "hosts": "localhost", "connection": "local", "gather_facts": False, "any_errors_fatal": True,
        "tasks": [{
            "name": "Require service-specific tasks",
            "ansible.builtin.assert": {
                "that": ["service_tasks is sequence", "service_tasks is not string",
                         "service_tasks is not mapping", "service_tasks | length > 0"],
                "fail_msg": f"Complete services/{sid}/{relative} before {action}",
            },
            "vars": {"service_tasks": "{{ lookup('ansible.builtin.file', playbook_dir ~ '/../" + relative + "') | from_yaml }}"},
        }],
    }


def write_playbooks(args, stage, role_path, fqcn, prefix):
    sid = args.id
    for action, path in (("apply", args.apply), ("verify", args.verify)):
        tasks_from = "main" if action == "apply" else "verify"
        task_file = role_path / "tasks" / (tasks_from + ".yml")
        plays = [{"import_playbook": "../../../ansible-core/playbooks/check-service-placement.yml",
                  "vars": {"platform_placement_service_type": sid, "platform_placement_verify_only": action == "verify"}}]
        if path:
            play = read_play(path)
            dump(task_file, play["tasks"])
        else:
            plays.append(author_tasks(stage, task_file, action, sid))
            play = {"name": f"{action} {sid}", "hosts": "platform_service_targets", "become": True,
                    "gather_facts": False, "any_errors_fatal": True}
        play["tasks"] = [{
            "name": "Load execution configuration",
            "ansible.builtin.include_role": {"name": "platform.core.runtime_role_variables"},
            "when": "platform_execution_role_variables_by_host is defined",
        }]
        if action == "apply" and args.rpm:
            install_rpm = {"name": "Install approved RPM", "ansible.builtin.include_role": {"name": "platform.core.install_service_rpms"},
                           "vars": {"platform_service_rpms": [{"id": sid, "name": args.rpm}]}}
            if args.tls_profile:
                plays.append({"name": "Install service RPM before PKI delivery", "hosts": "platform_service_targets",
                              "become": True, "gather_facts": False, "any_errors_fatal": True, "tasks": [install_rpm]})
            else:
                play["tasks"].append(install_rpm)
        if args.tls_profile:
            pki = "pki-apply" if action == "apply" else "pki-resolve"
            plays.append({"import_playbook": f"../../../ansible-core/playbooks/{pki}.yml"})
            play["tasks"].append({"name": "Select service certificate", "ansible.builtin.include_role":
                                  {"name": "platform.core.pki_materialize", "tasks_from": "select_consumer_plan.yml"},
                                  "vars": {"platform_pki_consumer_tls_profile_id": "{{ " + prefix + "tls_profile }}"}})
        play["tasks"].append({"ansible.builtin.include_role": {"name": fqcn, "tasks_from": tasks_from}})
        plays.append(play)
        if args.publish_endpoint:
            endpoint = {"import_playbook": "../../integrations/playbooks/apply-endpoint.yml"}
            if action == "verify":
                endpoint["vars"] = {"platform_endpoint_verify_only": True}
            plays.append(endpoint)
        dump(stage / "playbooks" / (action + ".yml"), plays, width=80 if path else 180)


def simple_package(args, stage):
    sid = args.id
    role = sid.replace("-", "_")
    role_path = stage / "ansible_collections/platform" / role / "roles" / role
    fqcn = f"platform.{role}.{role}"
    prefix = f"platform_{role}_"
    write_playbooks(args, stage, role_path, fqcn, prefix)
    defaults = {}
    manifest = {
        "apiVersion": "platform.installer/service-manifest/v1alpha2", "kind": "ServiceManifest",
        "metadata": {"id": sid, "version": "1.0.0", "displayName": sid},
        "modes": {"standalone": {"displayName": "Standalone", "memberRoles": [], "placement": {"explicit": True, "hostScoped": True, "minMembers": 1, "distinctHosts": True}}},
        "configurationSchema": {"$ref": "configuration.schema.json"},
        "configuration": {"additionalProperties": False, "settings": {}},
        "roleEntrypoints": {k: {"fqcn": fqcn, "variablesPrefix": prefix} for k in ("apply", "verify")},
        "runtimeRequirements": [],
        "compatibilityRef": "compatibility.yml"}
    if args.rpm:
        manifest["runtimeRequirements"].append({"id": sid, "name": args.rpm, "version": "", "os": "redos",
                                                "architecture": "x86_64", "requiredOffline": False})
    settings = manifest["configuration"]["settings"]
    backend = None
    if args.publish_endpoint:
        backend = backend_settings(args.tls_profile, getattr(args, "haproxy_backend", None))
    if args.port:
        secure = backend["ssl"] if backend else args.tls_profile
        manifest["listeners"] = {"client": {"protocol": "https" if secure else "http",
                                           "defaultPort": args.port, "tlsCapable": secure, "scope": "deployment"}}
        settings["port"] = {
            "kind": "MANAGED", "type": "integer", "scopes": ["deployment"], "roleVariable": prefix + "port",
            "validation": {"minimum": 1, "maximum": 65535},
            "ui": {"label": "Порт сервиса", "section": "Network", "order": 20}}
        defaults[prefix + "port"] = args.port
    if getattr(args, "data_directory", False):
        settings["dataRoot"] = {
            "kind": "MANAGED", "type": "string", "scopes": ["deployment"], "roleVariable": prefix + "data_root",
            "validation": {"minLength": 1, "maxLength": 255},
            "ui": {"label": "Каталог данных", "section": "Хранение", "order": 0,
                   "description": "По умолчанию <корневой каталог данных сервисов>/<ID развёртывания>. Существующие данные автоматически не переносятся."}}
        manifest["x-dataDirectoryProjection"] = {
            "deploymentSetting": "dataRoot", "rootVariable": "platform_data_root_directory",
            "appendMemberIdWhenCoLocated": False}
        defaults[prefix + "data_root"] = "{{ platform_data_root_directory | default('/var/lib') | regex_replace('/+$', '') }}/{{ platform_execution_service_deployment }}"
    if backend:
        manifest["endpoint"] = {}
        manifest["x-haproxyBackendDefaults"] = backend
    if args.tls_profile:
        settings["tlsProfile"] = {
            "kind": "MANAGED", "type": "string", "scopes": ["deployment"], "roleVariable": prefix + "tls_profile",
            "validation": {"minLength": 1}, "ui": {"label": "TLS profile", "x-referenceKind": "TLS_PROFILE"}}
        defaults[prefix + "tls_profile"] = ""
        if not args.apply:
            settings["tlsProfile"]["ui"].update(section="TLS", order=10)
    if defaults or not args.apply:
        header = ""
        if not args.apply and backend:
            header += ("# HAProxy: настройки пакета в service.yml → x-haproxyBackendDefaults,\n"
                       "# настройки развёртывания в haproxy.backend. Порт задаётся ниже.\n")
        if not args.apply and args.tls_profile:
            header += ("# Выберите TLS-профиль в проекте. В задачах роли каталог сертификатов\n"
                       "# доступен через platform_pki_selected_consumer_plan.targetDirectory.\n")
        dump(role_path / "defaults/main.yml", defaults, header=header)
    dump(stage / "service.yml", manifest)
    dump(stage / "compatibility.yml", {"apiVersion": "platform.installer/compatibility/v1alpha1", "service": sid, "combinations": [{"os": "redos", "osVersion": "8.0", "architecture": "x86_64", "source": "system-repository", "status": "candidate"}]})


@contextmanager
def import_lock(root):
    lock = root / ".platform-service-import.lock"
    stream = lock.open("x")
    try:
        with stream:
            yield
    finally:
        lock.unlink()


def install(root, stage, sid, *, update_fixtures=False):
    if not ID.fullmatch(sid) or len(sid) > 63:
        raise ValueError("invalid service ID")
    destination = root / "services" / sid
    tools = root / "ansible-core/tools"
    controller = tools / "execution_controller.py"
    new = not destination.exists()
    if destination.is_symlink() or destination.resolve().is_relative_to(stage.resolve()) and stage.resolve() != destination.resolve():
        raise ValueError("invalid source or destination directory")
    app_config = root / "config/application.yml"
    files = [controller, app_config, destination / "configuration.schema.json"]
    if update_fixtures:
        catalog = tools / "build_fixture_catalog.py"
        fixture_output = root / "examples/catalog/service-catalog.yml"
        temporary_catalog = fixture_output.with_suffix(".yml.tmp")
        files.extend([catalog, fixture_output, temporary_catalog])
        for pattern in ("examples/valid/*/project.yml", "examples/invalid/*/project.yml", "ansible-core/examples/*/project.yml"):
            files.extend(root.glob(pattern))
    for path in files:
        component = root
        for part in path.relative_to(root).parts:
            component = component / part
            if component.is_symlink():
                raise ValueError(f"refusing symlink output: {component}")
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError(f"expected unshared regular output: {path}")
    if update_fixtures and temporary_catalog.exists():
        raise ValueError(f"catalog generation already has a temporary output: {temporary_catalog}")
    if not new:
        plain_tree(destination)
        if not same_package(stage, destination):
            raise ValueError(f"service ID already in use: {sid}")
    if not update_fixtures:
        # Validate this package even when the fixture catalog compiler is skipped.
        source_manifest = stage / "service.yml"
        expand_artifact_references(load_yaml(source_manifest), source_manifest, root)
    originals = {p: p.read_bytes() if p.exists() else None for p in files}
    try:
        config_source = app_config.read_text(encoding="utf-8")
        priorities = yaml.safe_load(config_source)["serviceExecutionPriorities"]
        if not any(row["serviceType"] == sid for row in priorities):
            if len(priorities) >= 64 or config_source.count("serviceExecutionPriorities:\n") != 1:
                raise ValueError("cannot register service execution priority")
            priority = max(row["priority"] for row in priorities) + 1
            entry = f"  - {{serviceType: '{sid}', priority: {priority}}}\n"
            app_config.write_text(config_source.replace("serviceExecutionPriorities:\n", "serviceExecutionPriorities:\n" + entry), encoding="utf-8")
        if new:
            shutil.copytree(stage, destination)
        source = controller.read_text(encoding="utf-8")
        match = re.search(r'^SERVICE_TYPES = frozenset\(\(([^\n]+)\)\)$', source, re.M)
        if not match:
            raise ValueError("unrecognized execution allowlist")
        if f'"{sid}"' not in match[1]:
            controller.write_text(source[:match.end(1)] + f', "{sid}"' + source[match.end(1):], encoding="utf-8")
        subprocess.run([sys.executable, tools / "build_service_configuration_schema.py", "--service", sid], check=True)
        if update_fixtures:
            source = catalog.read_text(encoding="utf-8")
            entry = f'    ("{sid}", REPOSITORY / "services" / "{sid}" / "service.yml"),'
            if entry not in source:
                if source.count("SOURCES = (\n") != 1:
                    raise ValueError("unrecognized fixture catalog")
                catalog.write_text(source.replace("SOURCES = (\n", "SOURCES = (\n" + entry + "\n"), encoding="utf-8")
            subprocess.run([sys.executable, catalog], check=True)
    except BaseException:
        for path, data in originals.items():
            if data is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_bytes() != data:
                path.write_bytes(data)
        if new and destination.exists():
            shutil.rmtree(destination)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True, help="Service ID. By itself, creates a scaffold with editable task files.")
    parser.add_argument("--package", type=Path, help="Import a complete existing service package")
    parser.add_argument("--apply", type=Path, help="Import a self-contained Apply playbook with --verify and --rpm")
    parser.add_argument("--verify", type=Path, help="Import a self-contained Verify playbook")
    parser.add_argument("--rpm", help="Install this RPM during Apply using the approved source resolver")
    parser.add_argument("--tls-profile", "--tls", action="store_true", help="Require a project TLS profile and select its PKI plan")
    parser.add_argument("--publish-endpoint", "--haproxy", action="store_true", help="Enable endpoint integration (requires --port)")
    parser.add_argument("--haproxy-backend", type=Path, help="YAML mapping of HAProxy backend defaults")
    parser.add_argument("--data-directory", action="store_true", help="Expose an overridable per-deployment dataRoot")
    parser.add_argument("--port", type=int, help="Default listener port (1–65535)")
    parser.add_argument("--update-fixtures", action="store_true",
                        help="Also register the service in the test catalog and update example project locks")
    args = parser.parse_args()
    if not ID.fullmatch(args.id) or len(args.id) > 63:
        parser.error("invalid service ID")
    if args.package and (args.port is not None or args.rpm is not None or any((
            args.apply, args.verify, args.tls_profile, args.data_directory, args.publish_endpoint, args.haproxy_backend))):
        parser.error("--package accepts only --id and --update-fixtures")
    if (args.apply or args.verify) and not all((args.apply, args.verify, args.rpm)):
        parser.error("importing playbooks requires --apply, --verify and --rpm together")
    if args.haproxy_backend and not args.publish_endpoint:
        parser.error("--haproxy-backend requires --haproxy")
    if args.publish_endpoint and args.port is None:
        parser.error("--haproxy requires --port")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.rpm is not None and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", args.rpm):
        parser.error("invalid RPM name")
    with tempfile.TemporaryDirectory() as temp:
        stage = args.package or Path(temp)
        if args.package:
            plain_tree(stage)
        else:
            try:
                simple_package(args, stage)
            except yaml.YAMLError:
                parser.error("invalid input YAML")
            except (OSError, ValueError) as error:
                parser.error(str(error))
        manifest = yaml.safe_load((stage / "service.yml").read_text(encoding="utf-8"))
        if manifest["metadata"]["id"] != args.id or not all((stage / "playbooks" / (a + ".yml")).is_file() for a in ("apply", "verify")):
            parser.error("package ID or playbook entrypoints do not match")
        try:
            with import_lock(ROOT):
                install(ROOT, stage, args.id, update_fixtures=args.update_fixtures)
        except ValueError as error:
            parser.error(str(error))
        if not args.package and not args.apply:
            role = args.id.replace("-", "_")
            tasks = f"services/{args.id}/ansible_collections/platform/{role}/roles/{role}/tasks"
            print(f"Registered {args.id}. Complete {tasks}/main.yml and {tasks}/verify.yml before use.")


if __name__ == "__main__":
    main()
