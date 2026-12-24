import importlib.util
import os
import sys
import unittest


ROOT = os.path.join(os.path.dirname(__file__), "..", "collections", "ansible_collections", "platform", "core", "plugins", "module_utils")
sys.path.insert(0, ROOT)
spec = importlib.util.spec_from_file_location("pki_resolution", os.path.join(ROOT, "pki_resolution.py"))
pki = importlib.util.module_from_spec(spec)
sys.modules["pki_resolution"] = pki
spec.loader.exec_module(pki)


class PkiResolutionTests(unittest.TestCase):
    defaults = {
        "authorityValidityDays": 3650,
        "leafValidityDays": 365,
        "keyAlgorithm": "RSA",
        "keySize": 3072,
        "usages": ["serverAuth"],
        "scope": "HOST",
        "targetRoot": "/etc/platform-installer/pki",
        "sanPolicy": {"includeHostDns": True, "includeHostIp": True, "includeEndpointFqdns": True, "includeEndpointWildcard": False, "includeEndpointVip": False},
        "subject": {"C": "", "ST": "", "L": "", "O": "", "OU": ""},
    }

    def topology(self, scope="HOST"):
        return {
            "certificateAuthorities": {"platform-ca": {"mode": "MANAGED", "commonName": "Platform CA"}},
            "certificateProfiles": {"infrastructure": {"authorityRef": "platform-ca", "sanPolicy": {}}},
            "tlsProfiles": {"platform-tls": {"certificateProfileRef": "infrastructure", "storePasswordSecretRef": "runtime:pki-password", "scope": scope}},
            "serviceDeployments": {
                "service-a": {"serviceType": "kafka", "endpointGroup": "asutp", "configuration": {"tlsProfile": "platform-tls"}, "members": {
                    "member-1": {"host": "node1", "roles": ["server"]},
                    "member-2": {"host": "node2", "roles": ["server"]},
                }},
                "keepalived-asutp": {"endpointGroupRef": "asutp", "virtualAddresses": [
                    {"address": "192.0.2.70", "interface": "eth0"},
                    {"address": "192.0.2.71", "interface": "eth1"},
                ]},
            },
        }

    def test_host_scope_is_default_and_deterministic(self):
        hosts = {"node1": {"ansible_host": "192.0.2.11"}, "node2": {"ansible_host": "192.0.2.12"}}
        first = pki.resolve_certificate_requests("project-a", self.topology(), hosts, self.defaults)
        second = pki.resolve_certificate_requests("project-a", self.topology(), hosts, self.defaults)
        self.assertEqual("PASS", first["status"])
        self.assertEqual(first, second)
        self.assertEqual(2, len(first["requests"]))
        self.assertEqual(["192.0.2.11"], first["requests"][0]["ipAddresses"])
        self.assertIn("certificateRequestFingerprint", first["requests"][0])
        self.assertIn("materializationFingerprint", first["materializationPlans"][0])
        self.assertEqual("runtime:pki-password", first["materializationPlans"][0]["storePasswordSecretRef"])

    def test_member_and_deployment_scopes_are_distinct(self):
        hosts = {"node1": {"ansible_host": "192.0.2.11"}, "node2": {"ansible_host": "192.0.2.12"}}
        self.assertEqual(2, len(pki.resolve_certificate_requests("p", self.topology("MEMBER"), hosts, self.defaults)["requests"]))
        deployment = pki.resolve_certificate_requests("p", self.topology("DEPLOYMENT"), hosts, self.defaults)
        self.assertEqual(1, len(deployment["requests"]))
        self.assertEqual(["192.0.2.11", "192.0.2.12"], deployment["requests"][0]["ipAddresses"])

    def test_service_and_application_endpoint_names_use_same_san_policy(self):
        topology = self.topology()
        topology["endpointGroups"] = {"installer-endpoint": {"address": {"domain": "installer.scada.local"}}}
        policy = topology["certificateProfiles"]["infrastructure"]["sanPolicy"]
        hosts = {"node1": {}, "node2": {}}
        rows = [{
            "instanceId": "keycloak", "hostId": "node1",
            "bindings": {"pki": {"profileRef": "platform-tls"}},
            "settings": {"endpoint": {"enabled": True, "protocol": "https", "endpoint_group": "installer-endpoint"}},
        }]
        topology["serviceDeployments"]["vault"] = topology["serviceDeployments"].pop("service-a")
        endpoints = {"endpoints": {"vault": {
            "sanDnsNames": ["vault.installer.scada.local"],
            "wildcardDnsNames": ["*.installer.scada.local"],
        }}}
        for fqdns, wildcard in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(fqdns=fqdns, wildcard=wildcard):
                policy.update(includeEndpointFqdns=fqdns, includeEndpointWildcard=wildcard)
                baseline = pki.resolve_certificate_requests("p", topology, hosts, self.defaults, endpoints)
                result = pki.resolve_certificate_requests("p", topology, hosts, self.defaults, endpoints,
                                                          application_rows=rows)
                projected = pki.application_pki_bindings(rows, topology)
                self.assertEqual(result, pki.resolve_certificate_requests(
                    "p", topology, hosts, self.defaults, endpoints, application_bindings=projected))
                self.assertEqual("PASS", result["status"])
                expected = ["node1"]
                if fqdns:
                    expected.extend(["keycloak.installer.scada.local", "vault.installer.scada.local"])
                if wildcard:
                    expected.append("*.installer.scada.local")
                self.assertEqual(sorted(expected), result["requests"][0]["dnsNames"])
                self.assertEqual(baseline["requests"][1], result["requests"][1])

        application_names = pki.resolve_certificate_requests("p", topology, hosts, self.defaults,
                                                             application_rows=rows)
        self.assertEqual(["*.installer.scada.local", "keycloak.installer.scada.local", "node1"],
                         application_names["requests"][0]["dnsNames"])
        rows[0]["bindings"]["pki"]["profileRef"] = "different-tls"
        unbound = pki.resolve_certificate_requests("p", topology, hosts, self.defaults, endpoints,
                                                   application_rows=rows)
        self.assertEqual(baseline["requests"], unbound["requests"])

    def test_project_scope_shares_one_request_and_respects_san_policy(self):
        topology = self.topology("PROJECT")
        topology["serviceDeployments"]["service-b"] = topology["serviceDeployments"]["service-a"]
        topology["endpointGroups"] = {"asutp": {"address": {"domain": "asutp.scada.local"}}}
        policy = topology["certificateProfiles"]["infrastructure"]["sanPolicy"]
        policy.update(includeEndpointWildcard=True, includeEndpointVip=True)
        hosts = {f"node{i}": {"ansible_host": f"192.0.2.{i}"} for i in range(1, 5)}
        endpoints = {"endpoints": {name: {"sanDnsNames": [name + ".asutp.scada.local"]}
                                   for name in ("service-a", "service-b")}}
        apps = [{
            "instanceId": "web", "hostId": "node3",
            "bindings": {"tls": {"profileRef": "platform-tls"}},
            "settings": {"endpoint": {"enabled": True, "protocol": "https", "endpoint_group": "asutp"}},
        }]
        result = pki.resolve_certificate_requests("p", topology, hosts, self.defaults, endpoints, application_rows=apps)
        self.assertEqual(result, pki.resolve_certificate_requests(
            "p", topology, hosts, self.defaults, endpoints,
            application_bindings=pki.application_pki_bindings(apps, topology)))
        self.assertEqual("PASS", result["status"])
        request, = result["requests"]
        self.assertEqual("PROJECT", request["scope"])
        self.assertEqual(["*.asutp.scada.local", "node1", "node2", "node3", "service-a.asutp.scada.local",
                          "service-b.asutp.scada.local", "web.asutp.scada.local"], request["dnsNames"])
        self.assertEqual(["192.0.2.1", "192.0.2.2", "192.0.2.3", "192.0.2.70", "192.0.2.71"], request["ipAddresses"])
        self.assertEqual({("node1", request["id"]), ("node2", request["id"]), ("node3", request["id"])},
                         {(plan["hostId"], plan["requestId"]) for plan in result["materializationPlans"]})
        policy.update(dict.fromkeys(self.defaults["sanPolicy"], False))
        request, = pki.resolve_certificate_requests("p", topology, hosts, self.defaults, endpoints,
                                                    application_rows=apps)["requests"]
        self.assertEqual([], request["dnsNames"])
        self.assertEqual([], request["ipAddresses"])

    def test_project_scope_can_materialize_on_an_application_only_host(self):
        topology = self.topology("PROJECT")
        topology["serviceDeployments"] = {}
        apps = [{"hostId": "node3", "bindings": {"tls": {"profileRef": "platform-tls"}},
                 "settings": {"endpoint": {"enabled": False}}}]
        result = pki.resolve_certificate_requests("p", topology, {"node3": {}}, self.defaults,
                                                  application_rows=apps)
        self.assertEqual(result, pki.resolve_certificate_requests(
            "p", topology, {"node3": {}}, self.defaults,
            application_bindings=pki.application_pki_bindings(apps, topology)))
        self.assertEqual("PASS", result["status"])
        request, = result["requests"]
        plan, = result["materializationPlans"]
        self.assertEqual("platform-tls", request["tlsProfileId"])
        self.assertEqual(["node3"], request["dnsNames"])
        self.assertEqual(request["id"], plan["requestId"])
        self.assertEqual("node3", plan["hostId"])

    def test_project_scope_rejects_a_second_project_profile(self):
        topology = self.topology("PROJECT")
        topology["tlsProfiles"]["another"] = topology["tlsProfiles"]["platform-tls"]
        result = pki.resolve_certificate_requests("p", topology, {}, self.defaults)
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual("PROJECT_TLS_PROFILE_CONFLICT", result["findings"][0]["code"])

    def test_unknown_tls_profile_blocks_without_partial_plan(self):
        topology = self.topology()
        topology["serviceDeployments"]["service-a"]["configuration"]["tlsProfile"] = "unknown"
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}}, self.defaults)
        self.assertEqual("BLOCKED", out["status"])
        self.assertEqual([], out["requests"])
        self.assertEqual("TLS_PROFILE_NOT_FOUND", out["findings"][0]["code"])

    def test_service_tls_profile_is_used_for_ssl_listeners(self):
        topology = self.topology()
        deployment = topology["serviceDeployments"]["service-a"]
        deployment["configuration"]["listeners"] = {
            "CLIENT_SSL": {"purpose": "client", "securityProtocol": "SSL", "port": 9092}
        }
        out = pki.resolve_certificate_requests("p", topology, {"node1": {"ansible_host": "192.0.2.11"}, "node2": {"ansible_host": "192.0.2.12"}}, self.defaults)
        self.assertEqual("PASS", out["status"])
        self.assertEqual("platform-tls", out["materializationPlans"][0]["tlsProfileId"])

    def test_request_change_has_a_new_fingerprint(self):
        hosts = {"node1": {"ansible_host": "192.0.2.11"}, "node2": {"ansible_host": "192.0.2.12"}}
        first = pki.resolve_certificate_requests("p", self.topology(), hosts, self.defaults)["requests"][0]
        changed = self.topology()
        changed["certificateProfiles"]["infrastructure"]["validityDays"] = 90
        second = pki.resolve_certificate_requests("p", changed, hosts, self.defaults)["requests"][0]
        self.assertNotEqual(first["certificateRequestFingerprint"], second["certificateRequestFingerprint"])

    def test_resolver_requires_role_supplied_policy_defaults(self):
        out = pki.resolve_certificate_requests("p", self.topology(), {"node1": {}, "node2": {}})
        self.assertEqual("BLOCKED", out["status"])
        self.assertEqual("PKI_DEFAULTS_INVALID", out["findings"][0]["code"])

    def test_endpoint_sans_are_selected_by_existing_profile_policy(self):
        topology = self.topology("DEPLOYMENT")
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"] = {
            "includeHostDns": False,
            "includeHostIp": False,
            "includeEndpointFqdns": True,
            "includeEndpointWildcard": True,
            "includeEndpointVip": True,
        }
        endpoints = {"endpoints": {"service-a": {
            "endpointGroupId": "asutp",
            "sanDnsNames": ["service-a.asutp.scada.local"],
            "wildcardDnsNames": ["*.asutp.scada.local"],
        }}}
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}}, self.defaults, endpoints)
        request = out["requests"][0]
        self.assertEqual(["*.asutp.scada.local", "service-a.asutp.scada.local"], request["dnsNames"])
        self.assertEqual(["192.0.2.70", "192.0.2.71"], request["ipAddresses"])

    def test_deployment_scope_covers_all_host_endpoints_on_shared_tls_entrypoint(self):
        topology = self.topology("DEPLOYMENT")
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"] = {
            "includeHostDns": False,
            "includeHostIp": False,
            "includeEndpointFqdns": True,
            "includeEndpointWildcard": False,
            "includeEndpointVip": False,
        }
        endpoints = {
            "endpoints": {"service-a": {"sanDnsNames": ["service-a.asutp.scada.local"]}},
            "hostEndpoints": {
                "service-a--node1": {
                    "serviceDeploymentId": "service-a", "hostId": "node1",
                    "sanDnsNames": ["service-a-node1.asutp.scada.local"],
                },
                "service-a--node2": {
                    "serviceDeploymentId": "service-a", "hostId": "node2",
                    "sanDnsNames": ["service-a-node2.asutp.scada.local"],
                },
            },
        }
        out = pki.resolve_certificate_requests(
            "p", topology, {"node1": {}, "node2": {}}, self.defaults, endpoints
        )
        self.assertEqual(
            [
                "service-a-node1.asutp.scada.local",
                "service-a-node2.asutp.scada.local",
                "service-a.asutp.scada.local",
            ],
            out["requests"][0]["dnsNames"],
        )

    def test_same_host_tls_identity_is_shared_across_service_consumers(self):
        topology = self.topology("HOST")
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"] = {
            "includeHostDns": False,
            "includeHostIp": False,
            "includeEndpointFqdns": True,
            "includeEndpointWildcard": False,
            "includeEndpointVip": False,
        }
        topology["serviceDeployments"]["haproxy"] = {
            "serviceType": "haproxy",
            "endpointGroup": "asutp",
            "configuration": {"tlsProfile": "platform-tls"},
            "members": {"member-3": {"host": "node1", "roles": ["server"]}},
        }
        endpoints = {"endpoints": {
            "service-a": {"endpointGroupId": "asutp", "sanDnsNames": ["postgres.asutp.scada.local"]},
            "haproxy": {"endpointGroupId": "asutp", "sanDnsNames": ["haproxy.asutp.scada.local"]},
        }}
        out = pki.resolve_certificate_requests(
            "p", topology,
            {"node1": {"ansible_host": "192.0.2.11"}, "node2": {"ansible_host": "192.0.2.12"}},
            self.defaults, endpoints,
        )
        self.assertEqual("PASS", out["status"])
        self.assertEqual(2, len(out["requests"]))
        node1 = next(request for request in out["requests"] if request["id"] == "platform-tls--node1")
        self.assertEqual({"service-a", "haproxy"}, {consumer["deploymentId"] for consumer in node1["consumers"]})
        self.assertEqual(["haproxy.asutp.scada.local", "postgres.asutp.scada.local"], node1["dnsNames"])
        self.assertEqual(1, len([plan for plan in out["materializationPlans"] if plan["requestId"] == "platform-tls--node1"]))

    def test_pki_wildcard_policy_is_independent_from_dns_wildcard_publication(self):
        import copy
        import service_endpoint_resolution
        topology = self.topology("DEPLOYMENT")
        topology["endpointGroups"] = {"asutp": {"address": {"domain": "asutp.scada.local", "wildcard": False}}}
        endpoints = service_endpoint_resolution.resolve_service_endpoints(
            topology, {"definitions": {"kafka": {"endpoint": {}}}})
        self.assertEqual("PASS", endpoints["status"])
        defaults = copy.deepcopy(self.defaults)
        defaults["sanPolicy"]["includeEndpointWildcard"] = True
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}}, defaults, endpoints)
        self.assertIn("*.asutp.scada.local", out["requests"][0]["dnsNames"])
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"]["includeEndpointWildcard"] = False
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}}, defaults, endpoints)
        self.assertNotIn("*.asutp.scada.local", out["requests"][0]["dnsNames"])

    def test_explicit_pki_wildcard_candidates(self):
        topology = self.topology("DEPLOYMENT")
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"] = {
            "includeHostDns": False,
            "includeHostIp": False,
            "includeEndpointFqdns": True,
            "includeEndpointWildcard": True,
            "includeEndpointVip": False,
        }
        endpoints = {"endpoints": {"service-a": {
            "endpointGroupId": "asutp", "sanDnsNames": ["service-a.asutp.scada.local"],
            "wildcardDnsNames": ["*.asutp.scada.local"],
        }}}
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}}, self.defaults, endpoints)
        self.assertIn("*.asutp.scada.local", out["requests"][0]["dnsNames"])

    def test_dns_wildcard_does_not_add_a_certificate_wildcard_without_pki_policy(self):
        topology = self.topology("DEPLOYMENT")
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"] = {
            "includeHostDns": False,
            "includeHostIp": False,
            "includeEndpointFqdns": True,
            "includeEndpointWildcard": False,
            "includeEndpointVip": False,
        }
        endpoints = {"endpoints": {"service-a": {
            "endpointGroupId": "asutp", "sanDnsNames": ["service-a.asutp.scada.local"],
            "wildcardDnsNames": ["*.asutp.scada.local"],
        }}}
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}}, self.defaults, endpoints)
        self.assertNotIn("*.asutp.scada.local", out["requests"][0]["dnsNames"])

    def test_same_domain_pki_wildcards_are_valid_for_distinct_exact_endpoint_groups(self):
        topology = self.topology("DEPLOYMENT")
        topology['serviceDeployments']['keepalived-asutp']['endpointGroupRef'] = 'asutp-a'
        topology['serviceDeployments']['keepalived-b'] = {
            'endpointGroupRef': 'asutp-b', 'virtualAddresses': [{'address': '192.0.2.72'}]}
        topology["serviceDeployments"]["service-b"] = {
            "serviceType": "postgresql", "configuration": {"tlsProfile": "platform-tls"},
            "members": {"member-3": {"host": "node3", "roles": ["server"]}},
        }
        topology["certificateProfiles"]["infrastructure"]["sanPolicy"] = {
            "includeHostDns": False,
            "includeHostIp": False,
            "includeEndpointFqdns": True,
            "includeEndpointWildcard": True,
            "includeEndpointVip": True,
        }
        endpoints = {"endpoints": {
            "service-a": {"endpointGroupId": "asutp-a", "sanDnsNames": ["service-a.asutp.scada.local"], "wildcardDnsNames": ["*.asutp.scada.local"]},
            "service-b": {"endpointGroupId": "asutp-b", "sanDnsNames": ["service-b.asutp.scada.local"], "wildcardDnsNames": ["*.asutp.scada.local"]},
        }}
        out = pki.resolve_certificate_requests("p", topology, {"node1": {}, "node2": {}, "node3": {}}, self.defaults, endpoints)
        self.assertEqual("PASS", out["status"])
        self.assertEqual(2, len(out["requests"]))
        self.assertTrue(all("*.asutp.scada.local" in request["dnsNames"] for request in out["requests"]))
        by_name = {tuple(request['dnsNames']): request['ipAddresses'] for request in out['requests']}
        self.assertEqual(['192.0.2.70', '192.0.2.71'], by_name[('*.asutp.scada.local', 'service-a.asutp.scada.local')])
        self.assertEqual(['192.0.2.72'], by_name[('*.asutp.scada.local', 'service-b.asutp.scada.local')])
        topology['tlsProfiles']['platform-tls']['scope'] = 'PROJECT'
        shared = pki.resolve_certificate_requests('p', topology, {'node1': {}, 'node2': {}, 'node3': {}}, self.defaults, endpoints)
        request, = shared['requests']
        self.assertEqual(1, request['dnsNames'].count('*.asutp.scada.local'))

if __name__ == "__main__":
    unittest.main()
