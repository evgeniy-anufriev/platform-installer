import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'collections', 'ansible_collections',
                              'platform', 'core', 'plugins', 'module_utils'))
from application_endpoints import placement_target, project_endpoint_sources, public_endpoint_url
from service_endpoint_resolution import resolve_service_endpoints
from haproxy_resolution import backend_directive_is_local, resolve_haproxy_backends
from service_integration_resolution import resolve_service_integrations


class ApplicationEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.desired = {'endpointGroups': {'apps': {'address': {'domain': 'apps.example.test'}}},
                        'serviceDeployments': {'vip': {'serviceType': 'keepalived', 'endpointGroupRef': 'apps'},
                                              'proxy': {'serviceType': 'haproxy', 'endpointGroup': 'apps'}}}
        self.hosts = {'node1': {'ansible_host': '192.0.2.1'}, 'node2': {'ansible_host': '192.0.2.2'}}
        self.placements = {'node1': {'vip': {}, 'proxy': {}}, 'node2': {'vip': {}, 'proxy': {}}}
        self.catalog = {'definitions': {'haproxy': {'endpoint': {}}}}
        self.rows = [{'instanceId': 'gateway-sdku', 'libraryId': 'sdku', 'hostId': host,
                      'settings': {'ports': {'http': {'published': 18081}},
                                   'endpoint': {'enabled': True, 'listener': 'http', 'endpoint_group': 'apps',
                                                'probe': {'path': '/status'}}}} for host in self.hosts]

    def resolve(self):
        sources = project_endpoint_sources(self.rows, self.desired, self.hosts)
        endpoints = resolve_service_endpoints(self.desired, self.catalog, endpoint_sources=sources)
        backends = resolve_haproxy_backends(self.desired, self.catalog, self.hosts, self.placements,
                                           endpoints, endpoint_sources=sources)
        return sources, endpoints, backends

    def test_two_hosts_one_logical_source_and_existing_backend_shape(self):
        sources, endpoints, backends = self.resolve()
        self.assertEqual('PASS', endpoints['status'])
        self.assertEqual('PASS', backends['status'])
        record = backends['backends']['proxy'][0]
        self.assertEqual('gateway-sdku-apps', record['backendName'])
        self.assertEqual([18081, 18081], [target['port'] for target in record['targets']])
        self.assertEqual(['node1', 'node2'], record['providerHostIds'])
        relation = resolve_service_integrations(self.desired, [], 'gateway-sdku', self.placements, sources)
        self.assertEqual(['proxy'], relation['integrations']['haproxyDeployments'])

    def test_custom_http_backend_directive_is_unparsed_and_identical_across_placements(self):
        directive = '  unrecognized-directive abc  '
        for row in self.rows:
            row['settings']['endpoint']['backend_directive'] = directive
        sources, _, backends = self.resolve()
        self.assertEqual(directive, sources['gateway-sdku']['backendDirective'])
        self.assertEqual(directive, backends['backends']['proxy'][0]['backendDirective'])
        self.rows[0]['settings']['endpoint']['backend_directive'] = 'different'
        with self.assertRaisesRegex(ValueError, 'APPLICATION_HOST_ENDPOINT_CONFLICT'):
            self.resolve()
        self.rows[0]['settings']['endpoint']['backend_directive'] = 'first\nsecond'
        with self.assertRaisesRegex(ValueError, 'APPLICATION_ENDPOINT_BACKEND_DIRECTIVE_INVALID'):
            self.resolve()

    def test_backend_directive_cannot_switch_sections_or_run_config_preprocessing(self):
        for line in ('backend extra', '  defaults#comment', '\tfrontend other', 'log-profile other',
                     'healthcheck other', 'namespace_list', '.if 0', '"backend" other', r'back\end other',
                     '"$KEYWORD" other', 'http-request set-header X-Test z\nbackend extra',
                     'option httplog\x00'):
            with self.subTest(line=line):
                self.assertFalse(backend_directive_is_local(line))
        for line in ('', '  # harmless comment', '  http-request set-header X-Test "frontend  extra"  ',
                     'stick-table type ip size 10k', 'unrecognized-directive invalid syntax'):
            with self.subTest(line=line):
                self.assertTrue(backend_directive_is_local(line))
        sources, endpoints, _ = self.resolve()
        sources['gateway-sdku']['backendDirective'] = 'defaults'
        backends = resolve_haproxy_backends(self.desired, self.catalog, self.hosts, self.placements,
                                           endpoints, endpoint_sources=sources)
        self.assertEqual('BLOCKED', backends['status'])
        self.assertIn('APPLICATION_ENDPOINT_BACKEND_DIRECTIVE_INVALID',
                      [issue['code'] for issue in backends['findings']])

    def test_disabled_has_no_sources(self):
        for row in self.rows:
            row['settings']['endpoint'].update(enabled=False, publish_after_ready=True)
        self.assertEqual({}, project_endpoint_sources(self.rows, self.desired, self.hosts))

    def test_publication_timing_is_shared_by_the_instance_routes(self):
        source_id = 'gateway-sdku'
        self.assertNotIn('publishAfterReady', self.resolve()[0][source_id])
        for row in self.rows:
            row['settings']['endpoint']['publish_after_ready'] = True
            row['settings']['endpoints'] = {
                'https': {'enabled': False},
                'tcp': {'enabled': True, 'listener': 'http', 'public_port': 9000},
            }
        source = self.resolve()[0][source_id]
        self.assertIs(source['publishAfterReady'], True)
        self.assertIn('tcp', source)
        self.assertNotIn('probe', source)
        self.rows[0]['settings']['endpoint']['publish_after_ready'] = False
        with self.assertRaisesRegex(ValueError, 'APPLICATION_HOST_ENDPOINT_CONFLICT'):
            self.resolve()

    def test_tcp_is_independent_from_public_https_and_preserves_direct_placement(self):
        for row in self.rows:
            row['settings']['ports']['raw'] = {'published': 19000}
            row['settings']['endpoints'] = {'tcp': {'enabled': True, 'listener': 'raw', 'public_port': 9000}}
        sources, endpoints, backends = self.resolve()
        self.assertEqual(1, len(sources))
        self.assertEqual('gateway-sdku.apps.example.test', endpoints['endpoints']['gateway-sdku']['fqdn'])
        record = backends['backends']['proxy'][0]
        self.assertEqual([18081, 18081], [target['port'] for target in record['targets']])
        self.assertEqual([19000, 19000], [target['port'] for target in record['tcp']['targets']])

        for row in self.rows:
            row['settings']['endpoints']['https'] = {'enabled': False}
        sources, _, backends = self.resolve()
        self.assertNotIn('probe', sources['gateway-sdku'])
        self.assertEqual([], backends['backends']['proxy'][0]['targets'])
        self.assertEqual(9000, backends['backends']['proxy'][0]['tcp']['publicPort'])
        with self.assertRaisesRegex(ValueError, 'APPLICATION_ENDPOINT_INVALID'):
            public_endpoint_url('gateway-sdku', self.rows[0]['settings'], self.desired)
        self.assertEqual(18081, placement_target(self.rows[0]['settings'], 'node1', self.hosts)['port'])

    def test_tcp_collision_with_an_unselected_application_on_same_proxy(self):
        for row in self.rows:
            row['settings']['endpoints'] = {'tcp': {'enabled': True, 'listener': 'http', 'public_port': 9000}}
        copy_row = copy.deepcopy(self.rows[0])
        copy_row['instanceId'] = 'second-gateway'
        self.rows.append(copy_row)
        sources, endpoints, _ = self.resolve()
        result = resolve_haproxy_backends(self.desired, self.catalog, self.hosts, self.placements,
                                         endpoints, target_deployment_ids=['gateway-sdku'], endpoint_sources=sources)
        self.assertEqual('BLOCKED', result['status'])
        self.assertIn('HAPROXY_TCP_PORT_CONFLICT', [finding['code'] for finding in result['findings']])

    def test_different_host_ports_allowed_but_settings_mismatch_blocked(self):
        self.rows[1]['settings']['ports']['http']['published'] = 18082
        self.assertEqual([18081, 18082], [t['port'] for t in self.resolve()[0]['gateway-sdku']['targets']])
        self.rows[1]['settings']['endpoint']['probe']['path'] = '/other'
        with self.assertRaisesRegex(ValueError, 'HOST_ENDPOINT_CONFLICT'):
            self.resolve()

    def test_service_identity_collision_blocks_before_mutation(self):
        self.desired['serviceDeployments']['gateway-sdku'] = {'serviceType': 'other'}
        self.assertEqual('BLOCKED', self.resolve()[1]['status'])

    def test_shared_domain_routes_libraries_to_their_own_proxy_hosts(self):
        self.desired['endpointGroups']['other'] = {'address': {'domain': 'apps.example.test', 'wildcard': True}}
        self.desired['serviceDeployments'].update({
            'vip-szi': {'serviceType': 'keepalived', 'endpointGroupRef': 'other'},
            'proxy-szi': {'serviceType': 'haproxy', 'endpointGroup': 'other'}})
        self.placements['node2'] = {'vip-szi': {}, 'proxy-szi': {}}
        self.rows[1].update(libraryId='szi', instanceId='gateway-szi')
        self.rows[1]['settings']['endpoint']['endpoint_group'] = 'other'
        for row in self.rows:
            row['settings']['endpoints'] = {'tcp': {'enabled': True, 'listener': 'http', 'public_port': 9000}}
        sources, endpoints, backends = self.resolve()
        self.assertEqual('PASS', backends['status'], backends['findings'])
        for proxy, source, host in [('proxy', 'gateway-sdku', 'node1'), ('proxy-szi', 'gateway-szi', 'node2')]:
            self.assertEqual(source + '.apps.example.test', endpoints['endpoints'][source]['fqdn'])
            backend, = backends['backends'][proxy]
            self.assertEqual(source, backend['targetDeploymentId'])
            self.assertEqual([host], backend['providerHostIds'])
            self.assertEqual(9000, backend['tcp']['publicPort'])
            projection = resolve_service_integrations(self.desired, [], source, self.placements, sources)
            self.assertEqual([proxy], projection['integrations']['haproxyDeployments'])

    def test_duplicate_normalized_wildcard_blocked_parent_child_allowed(self):
        self.desired['endpointGroups']['apps']['address']['wildcard'] = True
        self.desired['endpointGroups']['other'] = {'address': {'domain': 'APPS.EXAMPLE.TEST.', 'wildcard': True}}
        self.assertEqual('BLOCKED', self.resolve()[1]['status'])
        self.desired['endpointGroups']['other']['address']['domain'] = 'example.test'
        self.assertEqual('PASS', self.resolve()[1]['status'])

    def test_backend_override_and_typed_bounds(self):
        for row in self.rows:
            row['settings']['endpoint']['haproxy'] = {'backend': {'balance': 'leastconn', 'timeoutServer': '60s'}}
        self.assertEqual('leastconn', self.resolve()[2]['backends']['proxy'][0]['settings']['balance'])
        self.rows[0]['settings']['endpoint']['haproxy']['backend']['timeoutServer'] = '301s'
        with self.assertRaisesRegex(ValueError, 'BACKEND_INVALID'):
            self.resolve()

    def test_unsupported_protocol_and_unverified_tls_blocked(self):
        self.rows[0]['settings']['endpoint']['protocol'] = 'tcp'
        with self.assertRaisesRegex(ValueError, 'ENDPOINT_INVALID'):
            self.resolve()
        self.rows[0]['settings']['endpoint'].update(protocol='https', haproxy={'backend': {'sslVerify': 'none'}})
        with self.assertRaisesRegex(ValueError, 'BACKEND_INVALID'):
            self.resolve()

    def test_provider_input_rejects_target_config_injection(self):
        sources, endpoints, _ = self.resolve()
        sources['gateway-sdku']['targets'][0]['serverName'] = 'node1\nbackend injected'
        result = resolve_haproxy_backends(self.desired, self.catalog, self.hosts, self.placements,
                                         endpoints, endpoint_sources=sources)
        self.assertEqual('BLOCKED', result['status'])
        self.assertEqual({}, result['backends'])


if __name__ == '__main__':
    unittest.main()
