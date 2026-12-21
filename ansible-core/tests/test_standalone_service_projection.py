"""Read-only Prometheus entrypoint parity against controller-prepared service operations."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "ansible-core/tools"), str(ROOT / "ansible-core/collections")]
import execution_controller as controller
from execution_lifecycle import Journal, digest
from test_execution_lifecycle import metadata
from service_catalog import build_catalog


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(value))


class SourceCatalogTests(unittest.TestCase):
    def test_source_catalog_loads_registry_once(self):
        from unittest.mock import patch
        from ansible_collections.platform.core.plugins.module_utils import service_catalog
        from ansible_collections.platform.core.plugins.lookup.resolve_services import LookupModule
        types = {"prometheus", "node-exporter", "cadvisor"}
        with patch.object(service_catalog, "SchemaValidator", wraps=service_catalog.SchemaValidator) as validator:
            _, _, catalog = LookupModule()._catalog({}, types)
            self.assertEqual(set(catalog["definitions"]), types)
            self.assertEqual(validator.call_count, 1)


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        shutil.copytree(ROOT / "contracts", root / "contracts")
        services = ["prometheus", "node-exporter", "cadvisor"]
        catalog_file = root / "catalog/service-catalog.yml"
        sources = []
        for sid in services:
            package = root / "services" / sid
            shutil.copytree(ROOT / "services" / sid, package)
            sources.append((sid, package / "service.yml"))
        catalog = build_catalog(root, sources, catalog_file)
        save(catalog_file, catalog)
        for folder in ("services/integrations", "services/haproxy/playbooks", "services/bind/playbooks", "ansible-core/playbooks"):
            shutil.copytree(ROOT / folder, root / folder)
        deployments = {
            "qa-node": {"serviceType": "node-exporter", "configuration": {"port": 19100}},
            "qa-cadvisor": {"serviceType": "cadvisor", "configuration": {"port": 18080}},
            "other": {"serviceType": "node-exporter"},
            "metrics": {"serviceType": "prometheus"},
        }
        for item in deployments.values():
            item["mode"] = "standalone"
        hosts = {"one": {"qa-node": {}, "qa-cadvisor": {}}, "two": {"other": {}}, "three": {"metrics": {}}}
        addresses = {"one": "192.0.2.1", "two": "192.0.2.2", "three": "192.0.2.3"}
        desired = {"serviceDeployments": deployments}
        journal = Journal(str(root), "run-1")
        self.inventory = Path(journal.directory) / "project/inventory"
        save(self.inventory / "hosts.yml", {"all": {"hosts": {"localhost": {"ansible_connection": "local"}},
             "children": {"platform_targets": {"hosts": {h: {"ansible_connection": "local",
                 "platform_deployments": entries} for h, entries in hosts.items()}}}}})
        for h, addr in addresses.items():
            save(self.inventory / ("host_vars/" + h + ".yml"), {"ansible_host": addr})
        save(self.inventory / "group_vars/all.yml", {"platform_desired_state": desired,
             "platform_data_root_directory": "/data", "ansible_become": False,
             "platform_service_catalog_path": str(catalog_file)})
        self.cache = root / "fact-cache"
        self.cache.mkdir()
        self.env = dict(os.environ, ANSIBLE_CACHE_PLUGIN="jsonfile", ANSIBLE_CACHE_PLUGIN_CONNECTION=str(self.cache),
                        ANSIBLE_CONFIG=str(ROOT / "ansible-core/ansible.cfg"),
                        ANSIBLE_COLLECTIONS_PATH=os.pathsep.join(map(str, [root / "services/prometheus",
                            ROOT / "ansible-core/collections", ROOT / "services/haproxy", ROOT / "services/bind"])))

        save(self.inventory.parent / "project.yml", {
            "apiVersion": "platform.installer/v2alpha1", "kind": "PlatformProject", "metadata": {"id": "test"},
            "desiredStateContract": "platform.installer/project-desired-state/v2alpha1",
            "catalogLock": {"apiVersion": catalog["apiVersion"], "digest": catalog["digest"],
                            "services": {sid: {"definitionVersion": d["metadata"]["version"],
                                               "digest": d["x-definitionDigest"]}
                                         for sid, d in catalog["definitions"].items()}},
            "artifactLock": {"apiVersion": "platform.installer/artifacts/v1alpha1", "digest": catalog["digest"]},
        })
        test = root / "plan.yml"
        save(test, [{"hosts": "localhost", "gather_facts": False, "tasks": [
            {"platform.core.project_snapshot": {"service_catalog_path": str(catalog_file)}, "register": "computed"},
            {"platform.core.build_deployment_plan": {
                "execution_mode": "FULL_PROJECT",
                "snapshot": "{{ computed.snapshot }}", "execution_configuration": "{{ computed.execution_configuration }}",
                "execution_connections": "{{ computed.execution_connections }}",
                "service_catalog": catalog, "runtime_release": {"bundleDigest": catalog["digest"], "coreVersion": "0.1.0",
                  "catalogDigest": catalog["digest"], "planningProtocol": "v1alpha1"},
                "deployment_order": list(deployments), "skip_service_deployments": ["qa-node", "qa-cadvisor", "other"]},
                "register": "built"},
            {"ansible.builtin.assert": {"that": ["computed.snapshot.validation.status == 'PASS'",
                                                 "built.deployment_plan.status == 'EXECUTABLE'"]}},
        ]}])
        dst = root / "manifest.json"
        plan = subprocess.run(["ansible-playbook", "-i", self.inventory / "hosts.yml", test],
                              env=dict(self.env, PLATFORM_EXECUTION_MANIFEST_OUTPUT=str(dst)),
                              text=True, capture_output=True, timeout=90)
        self.assertEqual(plan.returncode, 0, (plan.stdout + plan.stderr)[-1000:])
        manifest = json.loads(dst.read_text())
        shared = manifest["resolvedServices"]
        self.assertEqual(shared["metrics"]["configuration"]["dataRoot"], "/data/metrics")
        current = dict(metadata(), manifestDigest=digest(manifest))
        journal.initialize(current)
        controller._materialize_runtime_projection(journal, current, manifest)
        self.commands = controller._operation_commands(str(root), journal, manifest)
        # Only exercise the real template and entrypoints, never RPM, systemd or target writes.
        role = root / "services/prometheus/ansible_collections/platform/prometheus/roles/prometheus"
        self.role = role
        tasks = [{"name": "Compare full projection and scrape targets", "ansible.builtin.assert": {"that": [
            "(platform_resolved_services | to_json(sort_keys=true) | hash('sha256')) == '" +
            hashlib.sha256(json.dumps(shared, sort_keys=True).encode()).hexdigest() + "'",
            "jobs | map(attribute='job_name') | list == ['other', 'qa-cadvisor', 'qa-node']",
            "jobs | map(attribute='static_configs') | flatten | map(attribute='targets') | flatten == "
            "['192.0.2.2:9100', '192.0.2.1:18080', '192.0.2.1:19100']"]},
            "vars": {"jobs": "{{ (lookup('ansible.builtin.template', 'prometheus.yml.j2') | from_yaml).scrape_configs }}"}}]
        for task in ("main", "verify"):
            save(role / ("tasks/" + task + ".yml"), tasks)

    def check(self, command):
        started = time.monotonic()
        result = subprocess.run(command, env=self.env, text=True, capture_output=True, timeout=90)
        print(Path(command[3]).name, result.stdout.count("TASK ["), round(time.monotonic() - started, 3), flush=True)
        self.assertEqual(result.returncode, 0, (result.stderr + result.stdout)[-1500:])
        self.assertNotRegex(result.stdout, r"changed=[1-9]")

    def test_prometheus(self):
        self.assertEqual([op["operation"] for op, _ in self.commands], ["SERVICE_APPLY", "SERVICE_VERIFY"])
        for _, cmd in self.commands:
            self.check(cmd)
            self.check(cmd[:4] + ["--limit", "localhost:three", "-e", "platform_execution_service_deployment=metrics"])
        settings = self.inventory / "group_vars/all.yml"
        values = yaml.safe_load(settings.read_text())
        del values["platform_service_catalog_path"]
        save(settings, values)
        # In a source checkout there is no runtime catalog to pass to Ansible.
        self.check(self.commands[0][1][:4] + ["--limit", "localhost:three", "-e",
                                              "platform_execution_service_deployment=metrics"])

        self.assertFalse(any("platform_resolved_services" in p.read_text() for p in self.cache.glob("*")))
        values["platform_desired_state"]["serviceDeployments"]["qa-node"]["configuration"]["port"] = 19101
        save(settings, values)
        save(self.role / "tasks/main.yml", [{"ansible.builtin.assert": {"that": [
            "platform_resolved_services['qa-node'].configuration.port == 19101"]}}])
        self.check(self.commands[0][1][:4] + ["--limit", "localhost:three", "-e",
                                              "platform_execution_service_deployment=metrics"])

    def test_explicit_empty_and_invalid_catalog(self):
        cmd = self.commands[0][1]
        args = cmd[:4] + ["--limit", "localhost:three", "-e", "platform_execution_service_deployment=metrics",
                          "-e", "platform_service_catalog_path=/missing-catalog"]
        # The controller must not need the catalog at execution time.
        self.check(cmd + args[-2:])
        save(self.role / "tasks/main.yml", [{"ansible.builtin.assert": {"that": ["platform_resolved_services == {}"]}}])
        self.check(args + ["-e", '{"platform_resolved_services":{}}'])
        result = subprocess.run(args, env=self.env, text=True, capture_output=True, timeout=90)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SERVICE_PROJECTION_INVALID", result.stdout + result.stderr)
