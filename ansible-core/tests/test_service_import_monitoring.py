import argparse
import copy
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
MONITORING_INVENTORY = Path(__file__).resolve().parent / "fixtures/podman-monitoring/inventory"
sys.path.insert(0, str(ROOT / "ansible-core/tools"))
from import_platform_service import import_lock, install, plain_tree, simple_package
from place_monitoring import place
from execution_controller import _service_limit
sys.path.insert(0, str(ROOT / "ansible-core/collections"))
from ansible_collections.platform.core.plugins.module_utils.haproxy_resolution import (
    BACKEND_FIELDS, normalize_backend_settings, resolve_haproxy_backends,
)


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class PlacementTests(unittest.TestCase):
    def test_projected_settings_are_data_only_and_placement_scoped(self):
        from ansible_collections.platform.core.plugins.module_utils.resolved_services import resolved_services
        def value(v):
            return {"state": "RESOLVED", "value": v, "origin": "excluded"}
        settings = {"password": value("excluded"), "port": value(1234), "nodeId": value(False),
                    "listeners": value({"client": {"port": 9093, "auth": "excluded"},
                                        "other": {"port": "{{ excluded }}"}}),
                    "clusterPort": {"state": "DEFERRED", "expression": "excluded"}}
        definitions = {"demo": {"capabilities": ["service.demo"],
                                "x-dataDirectoryProjection": {"deploymentSetting": "dataRoot",
                                    "rootVariable": "platform_data_root_directory", "appendMemberIdWhenCoLocated": False}}}
        snapshot = {"serviceDeployments": {"custom": {"serviceType": "demo", "mode": "cluster"}},
                    "hosts": {"a": {"ansibleHost": "a.example.org", "ansibleUser": "excluded"}, "b": {}},
                    "topology": {"placementsByHost": {"a": {"custom": {}}, "b": {"custom": {}}}},
                    "endpoints": {"deployments": {"custom": {"fqdn": "custom.example.org", "key": "excluded"}}}}
        config = {"services": {"custom": {"configuration": settings, "members": {
            name: {"variableContext": {"hostId": name}, "configuration": {"port": value(2000 + i)}}
            for i, name in enumerate(("a", "b"))}}}}
        roots = {h: {"platform_data_root_directory": "/data/" + h} for h in ("a", "b")}
        before = copy.deepcopy(config)
        row = resolved_services(snapshot, definitions, config, roots)["custom"]
        self.assertEqual(row["configuration"], {"port": 1234, "listeners": {"client": {"port": 9093}}})
        self.assertEqual(row["members"]["b"], {"host": "b", "configuration": {"port": 2001}})
        self.assertEqual(row["endpoint"], {"fqdn": "custom.example.org"})
        self.assertNotIn("excluded", str(row))
        self.assertEqual(before, config)
        settings["dataRoot"] = dict(value("/mnt/custom"), source="STATIC_REFERENCE", origin="DEPLOYMENT_OVERRIDE")
        self.assertEqual(resolved_services(snapshot, definitions, config, roots)["custom"]["configuration"]["dataRoot"],
                         "/mnt/custom")
        settings["dataRoot"]["origin"] = "ROLE_DEFAULT"
        self.assertNotIn("dataRoot", resolved_services(snapshot, definitions, config, roots)["custom"]["configuration"])
        same = {h: {"platform_data_root_directory": "/base"} for h in roots}
        self.assertEqual(resolved_services(snapshot, definitions, config, same)["custom"]["configuration"]["dataRoot"],
                         "/base/custom")
        del settings["dataRoot"]
        snapshot["hosts"]["b"]["ansibleHost"] = "[fe80::1%eth0]"
        self.assertEqual(resolved_services(snapshot, definitions, config, roots)["custom"]["hosts"]["b"]["address"],
                         "fe80::1%eth0")
        snapshot["hosts"]["b"]["ansibleHost"] = "{{ excluded }}"
        with self.assertRaisesRegex(ValueError, "RESOLVED_SERVICE_ADDRESS_INVALID"):
            resolved_services(snapshot, definitions, config, roots)
        del snapshot["hosts"]["b"]["ansibleHost"]
        definitions["demo"]["x-dataDirectoryProjection"]["rootVariable"] = "platform_private_path"
        private = {h: {"platform_private_path": "/excluded"} for h in roots}
        self.assertNotIn("dataRoot", resolved_services(snapshot, definitions, config, private)["custom"]["configuration"])

    def test_monitoring_resolves_deployment_ports_and_storage(self):
        from ansible_collections.platform.core.plugins.module_utils.deployment_plan import build_deployment_plan
        from ansible_collections.platform.core.plugins.module_utils.service_configuration_resolution import resolve_service_configuration
        from ansible_collections.platform.core.plugins.action.project_snapshot import _project_effective_data_directories

        digest = "sha256:" + "a" * 64
        definitions, defaults, schemas = {}, {}, {}
        for sid in ("prometheus", "node-exporter", "cadvisor"):
            base = ROOT / "services" / sid
            definitions[sid] = dict(load(base / "service.yml"), **{"x-definitionDigest": digest})
            defaults[sid] = load(next(base.glob("ansible_collections/platform/*/roles/*/defaults/main.yml")))
            schemas[sid] = load(base / "configuration.schema.json")
        # A previously unknown package needs only a public port and the capability.
        from ansible_collections.platform.core.plugins.module_utils.service_configuration_contract import generated_schema
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            simple_package(argparse.Namespace(id="disk-stats", port=9201, apply=None, verify=None, rpm=None,
                                              tls_profile=False, publish_endpoint=False), package)
            exporter = load(package / "service.yml")
            exporter["capabilities"] = ["service.metrics.prometheus"]
            definitions["disk-stats"] = dict(exporter, **{"x-definitionDigest": digest})
            defaults["disk-stats"] = load(next(package.glob("**/defaults/main.yml")))
            schemas["disk-stats"] = generated_schema(exporter)
        deployments = {
            "qa-disk": {"serviceType": "disk-stats", "configuration": {"port": 19201}},
            "qa-node": {"serviceType": "node-exporter", "configuration": {"port": 19100}},
            "qa-cadvisor": {"serviceType": "cadvisor"},
            "other": {"serviceType": "node-exporter"},
            "metrics": {"serviceType": "prometheus", "configuration": {"port": 19090}},
        }
        for item in deployments.values():
            item["mode"] = "standalone"
        hosts = {"one": {"qa-disk": {}, "qa-node": {}, "qa-cadvisor": {}}, "two": {"other": {}}, "three": {"metrics": {}}}
        inventory = {h: {"platform_deployments": entries, "ansible_connection": "local"}
                     for h, entries in hosts.items()}
        inventory["one"]["ansible_host"] = "192.0.2.1"
        inventory["two"]["ansible_host"] = "2001:db8::2"
        for host, values in inventory.items():
            values["ansibleHost"] = values.get("ansible_host", host)
        desired = {"serviceDeployments": deployments}
        catalog = {"definitions": definitions, "digest": digest}
        snapshot = dict(desired, project={"id": "test", "identitySource": "PROJECT_MANIFEST"},
                        projectRevision=digest, validation={"status": "PASS"}, findings=[],
                        hosts=inventory, topology={"placementsByHost": hosts})
        group = {"kind": "GROUP_VARS", "logicalPath": "inventory/group_vars/containers.yml",
                 "deploymentId": "qa-cadvisor", "groupId": "containers", "serviceType": "cadvisor",
                 "variables": {"platform_cadvisor_port": 18080}}
        for override in (None, "/mnt/ssd/metrics"):
            if override:
                deployments["metrics"]["configuration"]["dataRoot"] = override
            config = resolve_service_configuration({"resolvedTopology": desired}, desired, catalog, defaults,
                                                   schemas, variable_documents=[group])
            self.assertEqual(config["findings"], [])
            preview = _project_effective_data_directories(copy.deepcopy(config), catalog,
                                                          {"three": {"platform_data_root_directory": "/data"}})
            expected = override or "/data/metrics"
            self.assertEqual(preview["services"]["metrics"]["configuration"]["dataRoot"]["value"], expected)
            result = build_deployment_plan(
                snapshot, catalog, {"bundleDigest": digest, "coreVersion": "0.1.0", "catalogDigest": digest,
                                    "planningProtocol": "v1alpha1"}, deployment_order=list(deployments),
                execution_configuration=config, skip_service_deployments=["qa-node", "qa-cadvisor", "other", "qa-disk"],
                projection_hostvars={"three": {"platform_data_root_directory": "/data"}},
                execution_connections={h: {"address": h, "port": 22} for h in hosts})
            projection = result["executionManifest"]["resolvedServices"]
            self.assertEqual(projection["metrics"]["configuration"]["dataRoot"], expected)
            self.assertEqual(projection["qa-cadvisor"]["configuration"]["port"], 18080)
            self.assertEqual(projection["qa-disk"]["configuration"]["port"], 19201)
            self.assertNotIn("resolvedServices", result["deploymentPlan"])
            ops = result["executionManifest"]["operations"]
            self.assertEqual(len(ops), 2)
            for op in ops:
                values = op["roleVariablesByHost"]["three"]
                self.assertNotIn("platform_prometheus_exporter_ports", values)
                self.assertNotIn("platform_resolved_services", values)
                self.assertEqual(values["platform_prometheus_port"], 19090)
                self.assertEqual(values.get("platform_prometheus_data_root"), override)
            self.render_monitoring(inventory, desired, defaults["prometheus"], dict(values, platform_resolved_services=projection), expected)

    def render_monitoring(self, inventory, desired, defaults, values, expected):
        template = next((ROOT / "services/prometheus").glob("**/templates/prometheus.yml.j2"))
        variables = dict(defaults, **values, platform_desired_state=desired, platform_data_root_directory="/data/",
                         platform_execution_service_deployment="metrics")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "hosts.yml").write_text(yaml.safe_dump({"all": {"children": {"platform_targets": {"hosts": inventory}}}}))
            tasks = [{"ansible.builtin.assert": {"that": [
                "platform_prometheus_data_root == '" + expected + "'",
                "jobs | map(attribute='job_name') | list == ['other', 'qa-cadvisor', 'qa-disk', 'qa-node']",
                "jobs | map(attribute='static_configs') | flatten | map(attribute='targets') | flatten == ['[2001:db8::2]:9100', '192.0.2.1:18080', '192.0.2.1:19201', '192.0.2.1:19100']"]},
                      "vars": {"jobs": "{{ (lookup('ansible.builtin.template', '" + str(template) + "') | from_yaml).scrape_configs }}"}}]
            # Render the actual unit directives and Verify predicates without starting any services.
            for sid, port in (("node-exporter", 19100), ("cadvisor", 18080), ("prometheus", 19090)):
                role = next((ROOT / "services" / sid).glob("ansible_collections/platform/*/roles/*"))
                variables["platform_" + sid.replace("-", "_") + "_port"] = port
                apply = load(role / "tasks" / ("configure.yml" if sid == "prometheus" else "main.yml"))
                unit = next(t["ansible.builtin.copy"]["content"] for t in apply if "ansible.builtin.copy" in t)
                verify = load(role / "tasks/verify.yml")
                checks = [f"'{port}' in unit", f"':{port}/' in url"]
                if sid == "prometheus":
                    checks.append(f"'--storage.tsdb.path={expected} ' in unit")
                tasks.append({"ansible.builtin.assert": {"that": checks},
                              "vars": {"unit": unit, "url": verify[0]["ansible.builtin.uri"]["url"]}})
            probe = verify[-1]
            probe["vars"]["expected_jobs"] = probe["vars"]["expected_jobs"].replace("prometheus.yml.j2", str(template))
            pairs = [("qa-disk", "192.0.2.1:19201"), ("qa-cadvisor", "192.0.2.1:18080"), ("qa-node", "192.0.2.1:19100"),
                     ("other", "[2001:db8::2]:9100")]
            for valid in (True, False):
                observed = [{"labels": {"job": job, "instance": address}, "health": "up"} for job, address in pairs]
                if not valid:
                    observed[0]["labels"]["job"] = "wrong-id"
                response = {"status": 200, "json": {"data": {"activeTargets": observed}}}
                tasks.append({"ansible.builtin.assert": {"that": ["(" + probe["until"] + ") == " + str(valid)]},
                              "vars": dict(probe["vars"], prometheus_targets=response)})
            (path / "check.yml").write_text(yaml.safe_dump([{"hosts": "three", "gather_facts": False,
                                                               "vars": variables, "tasks": tasks}]))
            result = subprocess.run(["ansible-playbook", "-i", "hosts.yml", "check.yml"], cwd=tmp,
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-1500:])

    def test_real_entrypoint_limits(self):
        project = MONITORING_INVENTORY / "hosts.yml"
        collections = [ROOT / "ansible-core/collections"]
        collections.extend(p.parent for p in (ROOT / "services").glob("*/ansible_collections"))
        env = dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible-core/ansible.cfg"),
                   ANSIBLE_COLLECTIONS_PATH=os.pathsep.join(map(str, collections)))
        for service, deployment, targets in (("podman", "engine", "node1:node2"),
                                            ("prometheus", "monitoring", "node3"),
                                            ("node-exporter", "nodes", "node1:node2:node3"),
                                            ("cadvisor", "containers", "node1:node2")):
            for action in ("apply", "verify"):
                playbook = ROOT / "services" / service / "playbooks" / (action + ".yml")
                for hosts, allowed in ((targets, True), ("node1", False)):
                    with self.subTest(service=service, action=action, limit=hosts):
                        result = subprocess.run(["ansible-playbook", "-i", project, playbook,
                                                 "--tags", "platform_check_placement", "--limit", "localhost:" + hosts,
                                                 "-e", "platform_execution_service_deployment=" + deployment],
                                                env=env, capture_output=True, text=True)
                        self.assertEqual(result.returncode == 0, allowed, result.stdout + result.stderr)
                        if not allowed:
                            self.assertIn("SERVICE_PLACEMENT_LIMIT_INVALID", result.stdout)

    def test_select_and_move(self):
        inventory = MONITORING_INVENTORY
        original = load(inventory / "hosts.yml")
        desired = load(inventory / "group_vars/all/platform.yml")["platform_desired_state"]
        self.assertEqual(original, place(copy.deepcopy(original), desired, ["node3"]))
        moved = copy.deepcopy(original)
        hosts = moved["all"]["hosts"]
        hosts["node3"]["platform_deployments"]["engine"] = hosts["node2"]["platform_deployments"].pop("engine")
        place(moved, desired, ["node1", "node2"])
        for host, values in hosts.items():
            if host == "localhost":
                continue
            placements = values["platform_deployments"]
            self.assertIn("nodes", placements)
            self.assertEqual("containers" in placements, host in ("node1", "node3"))
            self.assertEqual("monitoring" in placements, host in ("node1", "node2"))
        with self.assertRaises(ValueError):
            place(moved, desired, ["other"])


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "checkout"
        for folder in ("services", "contracts", "config", "examples/catalog", "ansible-core/tools",
                       "ansible-core/collections/ansible_collections/platform/core/plugins/module_utils"):
            shutil.copytree(ROOT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        self.stage = Path(tmp.name) / "source"

    def run_import(self, *args, success=True):
        result = subprocess.run([sys.executable, self.root / "ansible-core/tools/import_platform_service.py", *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0 if success else 2, result.stdout + result.stderr)
        return result

    def test_scaffold_registration_and_options(self):
        controller = self.root / "ansible-core/tools/execution_controller.py"
        before = controller.read_bytes()
        for sid, options, expected in (
                ("minimal", [], {}),
                ("secure", ["--tls"], {"tlsProfile": ""}),
                ("web-demo", ["--haproxy", "--port", "8080"], {"port": 8080}),
                ("api-demo", ["--tls", "--haproxy", "--port", "8443", "--rpm", "example-rpm"],
                 {"port": 8443, "tlsProfile": ""})):
            with self.subTest(sid=sid):
                self.run_import("--id", sid, *options)
                package = self.root / "services" / sid
                manifest = load(package / "service.yml")
                settings = manifest["configuration"]["settings"]
                role = sid.replace("-", "_")
                defaults = load(package / f"ansible_collections/platform/{role}/roles/{role}/defaults/main.yml")
                self.assertEqual({key: defaults[value["roleVariable"]] for key, value in settings.items()}, expected)
                self.assertEqual(len(defaults), len(expected))
                self.assertEqual(set(load(package / "configuration.schema.json")["properties"]), set(expected))
                self.assertEqual("endpoint" in manifest, "--haproxy" in options)
                self.assertEqual("listeners" in manifest, "port" in expected)
                self.assertEqual(bool(manifest["runtimeRequirements"]), "--rpm" in options)
                if "--tls" in options:
                    self.assertEqual(settings["tlsProfile"]["ui"]["x-referenceKind"], "TLS_PROFILE")
                if "--haproxy" in options:
                    self.assertEqual(manifest["listeners"]["client"]["defaultPort"], expected["port"])
                    backend = manifest["x-haproxyBackendDefaults"]
                    self.assertEqual(backend["ssl"], "--tls" in options)
                    self.assertEqual(backend.get("sslVerify"), "required" if "--tls" in options else None)
                for action in ("apply", "verify"):
                    plays = load(package / "playbooks" / (action + ".yml"))
                    self.assertTrue(plays[0]["import_playbook"].endswith("check-service-placement.yml"))
                    self.assertIn(f"platform.{role}.{role}", str(plays))
                    self.assertEqual(plays[0]["vars"]["platform_placement_verify_only"], action == "verify")
                    self.assertEqual({p["hosts"] for p in plays if "hosts" in p}, {"localhost", "platform_service_targets"})
                    self.assertEqual("install_service_rpms" in str(plays), action == "apply" and "--rpm" in options)
                    self.assertEqual("select_consumer_plan.yml" in str(plays), "--tls" in options)
                    self.assertEqual("pki-apply.yml" in str(plays), action == "apply" and "--tls" in options)
                    self.assertEqual("pki-resolve.yml" in str(plays), action == "verify" and "--tls" in options)
                    self.assertEqual("apply-endpoint.yml" in str(plays), "--haproxy" in options)
                    if "--haproxy" in options:
                        op = dict(operation="SERVICE_" + action.upper(), serviceType=sid, targets=["node3"],
                                  integrationTargets=["node1", "node2"])
                        self.assertEqual(_service_limit(op, package / "playbooks" / (action + ".yml")),
                                         ["node1", "node2", "node3"])
                        self.assertEqual(plays[-1].get("vars", {}), {"platform_endpoint_verify_only": True}
                                         if action == "verify" else {})
                self.assertNotIn(sid, load(self.root / "examples/catalog/service-catalog.yml")["definitions"])
                self.assertEqual(controller.read_bytes(), before)
                priorities = load(self.root / "config/application.yml")["serviceExecutionPriorities"]
                self.assertEqual(sum(row["serviceType"] == sid for row in priorities), 1)

    def test_fixture_update_is_opt_in_for_new_and_existing_services(self):
        catalog = self.root / "examples/catalog/service-catalog.yml"
        builder = self.root / "ansible-core/tools/build_fixture_catalog.py"
        projects = []
        for relative in ("examples/valid/empty/project.yml", "examples/invalid/unknown-mode/project.yml",
                         "ansible-core/examples/valid/project.yml"):
            project = self.root / relative
            project.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / relative, project)
            projects.append(project)
        paths = [builder, catalog, *projects]
        initial = [path.read_bytes() for path in paths]
        self.run_import("--id", "sample")
        package = self.root / "services/sample"
        self.run_import("--id", "sample", "--package", package)
        self.assertEqual([path.read_bytes() for path in paths], initial)
        self.run_import("--id", "sample", "--package", package, "--update-fixtures")
        updated = load(catalog)
        self.assertIn("sample", updated["definitions"])
        self.assertIn('("sample", REPOSITORY', builder.read_text())
        for project in projects:
            self.assertEqual(load(project)["catalogLock"]["digest"], updated["digest"])
        subprocess.run([sys.executable, builder, "--check"], check=True, capture_output=True)

    def test_default_import_works_without_fixtures(self):
        (self.root / "examples").rename(self.root.parent / "unused-examples")
        (self.root / "ansible-core/tools/build_fixture_catalog.py").unlink()
        self.run_import("--id", "isolated")
        self.assertTrue((self.root / "services/isolated/configuration.schema.json").is_file())
        self.assertFalse((self.root / "examples").exists())

    def test_scaffold_backend_and_edited_tasks(self):
        config = self.root.parent / "backend.yml"
        config.write_text("balance: leastconn\ncheckInterval: 3s\nmaxconn: 125\ntimeoutConnect: 4s\n"
                          "timeoutServer: 30s\nhttpCheck: {method: GET, path: /ready, expectedStatus: 200}\n")
        command = ["--id", "sample-service", "--tls-profile", "--publish-endpoint", "--port", "8443",
                   "--haproxy-backend", config, "--update-fixtures"]
        self.run_import(*command)
        self.run_import(*command)
        catalog = load(self.root / "examples/catalog/service-catalog.yml")
        topology = {"serviceDeployments": {
            "api": {"serviceType": "sample-service", "endpointGroup": "g", "configuration": {"port": 9443},
                    "haproxy": {"backend": {"maxconn": 225}}},
            "vip": {"serviceType": "keepalived", "endpointGroupRef": "g"},
            "proxy": {"serviceType": "haproxy", "endpointGroup": "g"}}}
        resolved = resolve_haproxy_backends(
            topology, catalog, {"host": {"ansible_host": "192.0.2.1"}},
            {"host": {"api": {}, "vip": {}, "proxy": {}}}, {"endpoints": {"api": {"fqdn": "api.example.org"}}})
        self.assertEqual(resolved["findings"], [])
        backend = resolved["backends"]["proxy"][0]
        self.assertEqual(set(backend["settings"]), BACKEND_FIELDS)
        self.assertEqual(backend["settings"]["maxconn"], 225)
        self.assertEqual(backend["settings"]["httpCheck"]["path"], "/ready")
        self.assertEqual(backend["targets"][0]["port"], 9443)
        task = self.root / "services/sample-service/ansible_collections/platform/sample_service/roles/sample_service/tasks/main.yml"
        authored = "- ansible.builtin.debug: {msg: 'custom'}\n"
        task.write_text(authored)
        self.assertIn("already in use", self.run_import(*command, success=False).stderr)
        self.assertEqual(task.read_text(), authored)

    def test_scaffold_bad_options_leave_no_service(self):
        backend = self.root.parent / "backend.yml"
        for args in (["--haproxy"], ["--port", "0"], ["--port", "65536"], ["--haproxy-backend", backend],
                     ["--apply", backend], ["--package", self.stage, "--tls"]):
            self.run_import("--id", "bad", *args, success=False)
        for contents in ("maxconn: 0", "sslVerify: none", "checkInterval: 61s", "unknown: true",
                         "httpCheck: {method: GET, path: '/{{host}}', expectedStatus: 200}"):
            backend.write_text(contents)
            self.run_import("--id", "bad", "--port", "8080", "--haproxy", "--haproxy-backend", backend, success=False)
        self.assertFalse((self.root / "services/bad").exists())
        self.assertNotIn("bad", load(self.root / "examples/catalog/service-catalog.yml")["definitions"])

    def test_scaffold_playbooks_require_tasks_and_pass_runtime_values(self):
        shutil.copytree(ROOT / "ansible-core/playbooks", self.root / "ansible-core/playbooks")
        self.run_import("--id", "sample-service", "--tls", "--haproxy", "--port", "8443", "--data-directory", "--update-fixtures")
        package = self.root / "services/sample-service"
        fixture = MONITORING_INVENTORY
        desired = load(fixture / "group_vars/all/platform.yml")["platform_desired_state"]
        desired["serviceDeployments"] = {"demo": {
            "serviceType": "sample-service", "mode": "standalone",
            "configuration": {"tlsProfile": "engine-tls", "port": 9443}}}
        variables = {
            "platform_execution_service_deployment": "demo", "platform_data_root_directory": "/srv/metrics",
            "platform_desired_state": desired,
            "platform_service_catalog_path": str(self.root / "examples/catalog/service-catalog.yml"),
            "platform_execution_role_variables_by_host": {"only": {
                "platform_sample_service_tls_profile": "engine-tls", "platform_sample_service_port": 9443}},
        }
        host = {"ansible_connection": "local", "ansible_host": "192.0.2.1",
                "platform_deployments": {"demo": {"hostEndpoint": True}}}
        inventory = self.root / "inventory.yml"
        inventory.write_text(yaml.safe_dump({"all": {"vars": variables, "hosts": {"localhost": {"ansible_connection": "local"}},
                                                     "children": {"platform_targets": {"hosts": {"only": host}}}}}))
        collections = [ROOT / "ansible-core/collections"]
        collections.extend(p.parent for p in (self.root / "services").glob("*/ansible_collections"))
        env = dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible-core/ansible.cfg"),
                   ANSIBLE_COLLECTIONS_PATH=os.pathsep.join(map(str, collections)))
        command = ["ansible-playbook", "-i", inventory, "--limit", "localhost:only"]
        for action in ("apply", "verify"):
            result = subprocess.run([*command, "--check", package / f"playbooks/{action}.yml"],
                                    env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Complete services/sample-service", result.stdout, result.stdout + result.stderr)
            self.assertNotIn("platform.core.pki_materialize", result.stdout)
        task = package / "ansible_collections/platform/sample_service/roles/sample_service/tasks/verify.yml"
        task.write_text("""- name: Check the real PKI and runtime variable projections
  ansible.builtin.assert:
    that:
      - platform_sample_service_port == 9443
      - platform_sample_service_data_root == '/srv/metrics/demo'
      - platform_pki_selected_consumer_plan.targetDirectory | length > 0
    success_msg: "Selected {{ platform_sample_service_tls_profile }}"
""")
        result = subprocess.run([*command, package / "playbooks/verify.yml"], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Selected engine-tls", result.stdout)
        self.assertNotRegex(result.stdout, r"changed=[1-9]")

    def test_external_output_links_are_rejected_before_writes(self):
        external = self.root.parent / "outside"
        external.mkdir()
        marker = external / "project.yml"
        marker.write_text("external marker")
        source = self.root / "services/cadvisor"
        shutil.copytree(source, self.stage)
        controller = self.root / "ansible-core/tools/execution_controller.py"
        original = controller.read_bytes()
        project = self.root / "examples/valid/linked"
        project.parent.mkdir(parents=True)
        for link, target in ((project, external),
                             (self.root / "examples/catalog/service-catalog.yml.tmp", marker),
                             (self.root / "services", external)):
            with self.subTest(path=link):
                backup = link.with_name(link.name + "-original")
                if link.exists():
                    link.rename(backup)
                try:
                    link.symlink_to(target)
                    with self.assertRaisesRegex(ValueError, "symlink"):
                        install(self.root, self.stage, "cadvisor", update_fixtures=True)
                    self.assertEqual(marker.read_text(), "external marker")
                    self.assertEqual(list(external.iterdir()), [marker])
                    self.assertEqual(controller.read_bytes(), original)
                finally:
                    link.unlink()
                    if backup.exists():
                        backup.rename(link)


    def test_examples_are_importable(self):
        for sid in ("podman", "prometheus", "node-exporter", "cadvisor"):
            destination = self.root / "services" / sid
            source = self.stage / sid
            source.parent.mkdir(exist_ok=True)
            destination.rename(source)
            install(self.root, source, sid)
            install(self.root, source, sid)
            self.assertEqual(load(destination / "service.yml")["metadata"]["id"], sid)
            self.assertTrue((destination / "configuration.schema.json").exists())

    def test_registration_collision_rollback_and_symlink(self):
        paths = [self.root / p for p in ("ansible-core/tools/build_fixture_catalog.py",
                                         "ansible-core/tools/execution_controller.py",
                                         "config/application.yml",
                                         "examples/catalog/service-catalog.yml")]
        initial = [p.read_bytes() for p in paths]
        playbook = self.root.parent / "play.yml"
        playbook.write_text("- hosts: platform_targets\n  tasks: []\n")
        args = argparse.Namespace(id="test-api", apply=playbook, verify=playbook, rpm="test-api",
                                  port=8081, publish_endpoint=True, tls_profile=True, data_directory=True)
        simple_package(args, self.stage)
        manifest = self.stage / "service.yml"
        self.assertEqual(set(load(manifest)["configuration"]["settings"]), {"port", "tlsProfile", "dataRoot"})
        self.assertEqual(load(manifest)["x-dataDirectoryProjection"]["rootVariable"], "platform_data_root_directory")
        for package in (manifest, ROOT / "services/prometheus/service.yml"):
            backend = load(package)["x-haproxyBackendDefaults"]
            _, findings = normalize_backend_settings(backend, {}, "monitoring.haproxy")
            self.assertEqual(findings, [])
        valid = manifest.read_bytes()
        manifest.write_text(manifest.read_text() + "\ninvalidField: true\n")
        for update_fixtures, failure in ((False, ValueError), (True, subprocess.CalledProcessError)):
            with self.assertRaises(failure), import_lock(self.root):
                install(self.root, self.stage, args.id, update_fixtures=update_fixtures)
            self.assertEqual(initial, [p.read_bytes() for p in paths])
            self.assertFalse((self.root / "services/test-api").exists())
            self.assertFalse((self.root / ".platform-service-import.lock").exists())
        manifest.write_bytes(valid)
        install(self.root, self.stage, args.id)
        registered = [p.read_bytes() for p in paths]
        install(self.root, self.stage, args.id)
        self.assertEqual(registered, [p.read_bytes() for p in paths])
        manifest.write_text(manifest.read_text() + "\n# different package\n")
        with self.assertRaisesRegex(ValueError, "already in use"):
            install(self.root, self.stage, args.id)
        (self.stage / "linked").symlink_to(playbook)
        with self.assertRaisesRegex(ValueError, "unsupported entry"):
            plain_tree(self.stage)


class PackageSourceTests(unittest.TestCase):
    def test_only_approved_installation_branch_runs(self):
        # Exercise the production gate and conditionals. Replace the two
        # mutating module calls with markers in this isolated collection.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            roles = Path("ansible_collections/platform/core/roles")
            for name in ("artifact_source_gate", "install_service_rpms"):
                shutil.copytree(ROOT / "ansible-core/collections" / roles / name, root / roles / name)
            install_tasks = root / roles / "install_service_rpms/tasks/main.yml"
            tasks = load(install_tasks)
            repo = next(task for task in tasks if "ansible.builtin.dnf" in task)
            repo.pop("ansible.builtin.dnf")
            repo["ansible.builtin.debug"] = {"msg": "QA_REPOSITORY_INSTALL"}
            install_tasks.write_text(yaml.safe_dump(tasks))
            offline = root / roles / "artifact_delivery/tasks/main.yml"
            offline.parent.mkdir(parents=True)
            offline.write_text("- ansible.builtin.debug: {msg: QA_OFFLINE_DELIVERY}\n")
            env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(root))
            playbook = root / "probe.yml"
            for source, expected in (("REPOSITORY", "QA_REPOSITORY_INSTALL"),
                                     ("OFFLINE_BUNDLE", "QA_OFFLINE_DELIVERY"),
                                     ("BLOCKED", None), (None, None)):
                with self.subTest(source=source):
                    variables = {"platform_service_rpms": [{"id": "test", "name": "sample"}]}
                    if source:
                        variables["platform_resolved_artifact_sources"] = {"test": {
                            "kind": "ResolvedArtifactSource", "targetNode": "localhost", "source": source,
                            "reason": "qa", "requirement": {"name": "sample"}}}
                    playbook.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False,
                        "vars": variables, "roles": ["platform.core.install_service_rpms"]}]))
                    result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", playbook],
                                            env=env, capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, bool(expected), result.stdout + result.stderr)
                    for marker in ("QA_REPOSITORY_INSTALL", "QA_OFFLINE_DELIVERY"):
                        self.assertEqual(marker in result.stdout, marker == expected, result.stdout)


if __name__ == "__main__":
    unittest.main()
