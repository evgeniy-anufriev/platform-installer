import copy
import importlib.util
import os
import sys
import unittest
from pathlib import Path

import yaml


ROOT = os.path.join(os.path.dirname(__file__), "..", "collections", "ansible_collections", "platform", "core", "plugins", "module_utils")
sys.path.insert(0, ROOT)


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ENDPOINTS = load_module("service_endpoint_resolution", "service_endpoint_resolution.py")


def catalog():
    return {"definitions": {
        "vault": {"endpoint": {}},
        "kafka": {"listeners": {"client": {"protocol": "tcp", "defaultPort": 9092}}},
        "test-http": {"endpoint": {}},
    }}


def topology(service_type="vault", deployment_id="vault-main", group="asutp"):
    return {
        "endpointGroups": {
            "asutp": {"address": {"domain": "asutp.scada.local", "wildcard": True}},
            "dmz": {"address": {"domain": "dmz.scada.local", "wildcard": False}},
        },
        "serviceDeployments": {
            deployment_id: {"serviceType": service_type, "endpointGroup": group},
        },
    }


class ServiceEndpointResolutionTests(unittest.TestCase):
    def resolve(self, value=None):
        value = value or topology()
        return ENDPOINTS.resolve_service_endpoints(value, catalog())

    def test_vault_endpoint_uses_group(self):
        result = self.resolve()
        self.assertEqual("PASS", result["status"])
        endpoint = result["endpoints"]["vault-main"]
        self.assertEqual("vault-main.asutp.scada.local", endpoint["fqdn"])
        self.assertEqual(["vault-main.asutp.scada.local"], endpoint["sanDnsNames"])
        self.assertEqual(["*.asutp.scada.local"], endpoint["wildcardDnsNames"])
        self.assertNotIn("address", endpoint)
        self.assertNotIn("sanIpAddresses", endpoint)

    def test_certificate_wildcard_candidate_without_dns_wildcard(self):
        result = self.resolve(topology(group="dmz"))
        self.assertEqual("PASS", result["status"])
        self.assertEqual(["*.dmz.scada.local"], result["endpoints"]["vault-main"]["wildcardDnsNames"])

    def test_domain_change_changes_endpoint_fingerprint(self):
        first = self.resolve()
        value = topology()
        value["endpointGroups"]["asutp"]["address"]["domain"] = "other.scada.local"
        second = self.resolve(value)
        self.assertNotEqual(first["endpointFingerprint"], second["endpointFingerprint"])

    def test_missing_group_is_blocked(self):
        value = topology(group="missing")
        result = self.resolve(value)
        self.assertEqual("ENDPOINT_GROUP_NOT_FOUND", result["findings"][0]["code"])

    def test_invalid_domain_is_blocked(self):
        value = topology()
        value["endpointGroups"]["asutp"]["address"]["domain"] = "not a domain"
        self.assertEqual("ENDPOINT_GROUP_DOMAIN_INVALID", self.resolve(value)["findings"][0]["code"])

    def test_deployment_id_must_be_dns_label(self):
        value = topology(deployment_id="Postgres_Main")
        result = self.resolve(value)
        self.assertEqual("ENDPOINT_DEPLOYMENT_ID_NOT_DNS_LABEL", result["findings"][0]["code"])

    def test_kafka_assignment_is_explicitly_unsupported(self):
        result = self.resolve(topology(service_type="kafka"))
        self.assertEqual("ENDPOINT_SERVICE_UNSUPPORTED", result["findings"][0]["code"])

    def test_database_packages_reject_legacy_endpoint_assignments(self):
        catalog_path = Path(__file__).resolve().parents[2] / "examples/catalog/service-catalog.yml"
        with catalog_path.open(encoding="utf-8") as source:
            packages = yaml.safe_load(source)
        for service_type in ("postgresql", "redis"):
            with self.subTest(service_type=service_type):
                result = ENDPOINTS.resolve_service_endpoints(topology(service_type, service_type), packages)
                self.assertEqual("ENDPOINT_SERVICE_UNSUPPORTED", result["findings"][0]["code"])
                self.assertNotIn(service_type, result["endpoints"])

    def test_synthetic_service_proves_generic_resolution(self):
        value = topology(service_type="test-http", deployment_id="web-main", group="dmz")
        result = self.resolve(value)
        endpoint = result["endpoints"]["web-main"]
        self.assertEqual("web-main.dmz.scada.local", endpoint["fqdn"])

    def test_resolution_is_deterministic_and_does_not_mutate_inputs(self):
        value = topology()
        original_value = copy.deepcopy(value)
        self.assertEqual(self.resolve(value), self.resolve(value))
        self.assertEqual(original_value, value)


if __name__ == "__main__":
    unittest.main()
