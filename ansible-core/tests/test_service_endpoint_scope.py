"""Run real source and endpoint plays on isolated inventory, with inert role bodies."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ansible-core/tools'))
sys.path.insert(0, str(ROOT / 'ansible-core/collections'))
import execution_controller as controller
from ansible_collections.platform.core.plugins.module_utils import deployment_plan as plan
from ansible_collections.platform.core.plugins.module_utils.service_integration_resolution import service_integration_relations


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(value))


def fixture(service, source_hosts):
    deployments = {
        'app': {'serviceType': service, 'endpointGroup': 'ops', 'mode': 'standalone'},
        'lb': {'serviceType': 'haproxy', 'endpointGroup': 'ops'},
        'vip': {'serviceType': 'keepalived', 'endpointGroupRef': 'ops'},
    }
    desired = {'endpointGroups': {'ops': {'address': {'domain': 'ops.example.org'}}},
               'serviceDeployments': deployments}
    placements = {'node1': {'vip': {}, 'lb': {}}, 'node2': {'vip': {}, 'lb': {}}, 'node3': {}}
    for node in source_hosts:
        placements[node]['app'] = {}
    return desired, placements


def build(service, source_hosts, dns=False, skip=False):
    desired, placements = fixture(service, source_hosts)
    if dns:
        desired['serviceDeployments']['dns'] = {'serviceType': 'bind', 'configuration': {'zone': 'example.org'}}
        placements['node4'] = {'dns': {'roles': ['primary']}}
        placements['node5'] = {'dns': {'roles': ['secondary']}}
    relations = service_integration_relations(desired, source_deployment_id='app', inventory_deployments=placements)
    digest = 'sha256:' + 'a' * 64
    snapshot = dict(desired, project={'id': 'demo', 'identitySource': 'PROJECT_MANIFEST'},
                    projectRevision=digest, validation={'status': 'PASS'}, findings=[],
                    integrations={'relations': relations}, hosts={h: {} for h in placements},
                    topology={'placementsByHost': placements})
    defs = {}
    for deployment in desired['serviceDeployments'].values():
        sid = deployment['serviceType']
        item = yaml.safe_load((ROOT / 'services' / sid / 'service.yml').read_text())
        defs[sid] = {'roleEntrypoints': item['roleEntrypoints'], 'x-definitionDigest': digest,
                     'metadata': {'version': '1'}, 'artifacts': []}
    return plan.build_deployment_plan(
        snapshot, {'digest': digest, 'definitions': defs},
        {'bundleDigest': digest, 'coreVersion': '0.1.0', 'catalogDigest': digest, 'planningProtocol': 'v1alpha1'},
        deployment_order=(['dns'] if dns else []) + ['vip', 'lb', 'app'],
        skip_service_deployments=['dns', 'vip', 'lb'] if skip else None,
        execution_configuration={'services': {'app': {'mode': 'standalone'}}} if skip else None,
        execution_connections={h: {'address': h, 'port': 22} for h in placements})


class EndpointScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ('services/integrations', 'services/haproxy/playbooks', 'services/bind/playbooks',
                          'services/prometheus/playbooks', 'services/vault/playbooks'):
            shutil.copytree(ROOT / directory, self.root / directory)
        plays = self.root / 'ansible-core/playbooks'
        plays.mkdir(parents=True)
        shutil.copyfile(ROOT / 'ansible-core/playbooks/check-service-placement.yml', plays / 'check-service-placement.yml')
        for filename in ('validate-infrastructure', 'pki-resolve'):
            save(plays / (filename + '.yml'), [{'hosts': 'localhost', 'gather_facts': False, 'tasks': []}])
        pki = yaml.safe_load((ROOT / 'ansible-core/playbooks/pki-apply.yml').read_text())
        save(plays / 'pki-apply.yml', [
            {'hosts': play['hosts'], 'gather_facts': False,
             'tasks': [{'ansible.builtin.debug': {'msg': 'VISIT-pki-{{ inventory_hostname }}'}}]}
            for play in pki if play['hosts'] != 'localhost'])
        self.env = dict(os.environ, ANSIBLE_CONFIG=str(ROOT / 'ansible-core/ansible.cfg'),
                        ANSIBLE_COLLECTIONS_PATH=os.pathsep.join(map(str, [self.root, ROOT / 'ansible-core/collections',
                                                                         ROOT / 'services/bind'])),
                        ANSIBLE_NOCOLOR='1')
        for collection, role, tasks in (
                ('vault', 'vault_tls', ['main']),
                ('prometheus', 'prometheus', ['main', 'verify']),
                ('haproxy', 'haproxy', ['partial_prepare', 'activate', 'partial_reload', 'endpoint_verify'])):
            for task in tasks:
                save(self.root / f'ansible_collections/platform/{collection}/roles/{role}/tasks/{task}.yml',
                     [{'ansible.builtin.debug': {'msg': 'VISIT-' + collection + '-' + task + '-{{ inventory_hostname }}'}}])

    def command(self, service, source, action):
        desired, placements = fixture(service, source)
        hosts = {h: {'ansible_connection': 'local', 'platform_deployments': p} for h, p in placements.items()}
        save(self.root / 'project/inventory/hosts.yml', {'all': {
            'hosts': {'localhost': {'ansible_connection': 'local'}},
            'vars': {'platform_desired_state': desired, 'ansible_become': False},
            'children': {'platform_targets': {'hosts': hosts}}}})
        result = build(service, source)
        key = action + ':app'
        operations = [op for op in result['executionManifest']['operations'] if op['operationId'] == key]
        self.assertEqual(len(operations), 1)
        op = operations[0]
        self.assertEqual(op['targets'], source)
        projection = self.root / ('.runtime-projection-' + hashlib.sha256(key.encode()).hexdigest() + '.json')
        projection.write_text(json.dumps({'platform_execution_service_targets': source,
                                          'platform_execution_integration_targets': op.get('integrationTargets', [])}))
        return controller._command(str(self.root), SimpleNamespace(directory=str(self.root)), op)

    def test_separate_providers(self):
        for service in ('vault', 'prometheus'):
            for action in ('apply', 'verify'):
                with self.subTest(service=service, action=action):
                    self.check_run(service, ['node3'], action)

    def test_overlap(self):
        self.check_run('vault', ['node1', 'node3'], 'apply')
        for source in (['node1', 'node3'], ['node1', 'node2']):
            self.check_run('prometheus', source, 'apply')

    def check_run(self, service, source, action):
        cmd = self.command(service, source, action)
        started = time.monotonic()
        result = subprocess.run(cmd, env=self.env, text=True, capture_output=True, timeout=90)
        print(service, source, action, cmd[cmd.index('--limit') + 1], result.stdout.count('TASK ['),
              'tasks', round(time.monotonic() - started, 2), 's', flush=True)
        self.assertEqual(result.returncode, 0, (result.stderr + result.stdout)[-2200:])
        visits = [line.split('VISIT-')[1].split('"')[0] for line in result.stdout.splitlines() if '"msg": "VISIT-' in line]
        task = 'main' if service == 'vault' or action == 'apply' else 'verify'
        phases = ['partial_prepare', 'activate', 'partial_reload'] if action == 'apply' else ['endpoint_verify']
        expected = [f'{service}-{task}-{host}' for host in source]
        if service == 'vault' and action == 'apply':
            expected += [f'pki-{host}' for host in source] * 2
        expected += [f'haproxy-{phase}-{host}' for phase in phases for host in ('node1', 'node2')]
        self.assertCountEqual(visits, expected)
        self.assertNotRegex(result.stdout, r'changed=[1-9]')

    def test_incomplete_limit_fails_before_role(self):
        cmd = self.command('vault', ['node3'], 'apply')
        for limit in ('localhost:node3', 'localhost:node1:node3'):
            cmd[cmd.index('--limit') + 1] = limit
            result = subprocess.run(cmd, env=self.env, text=True, capture_output=True, timeout=45)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('SERVICE_PLACEMENT_LIMIT_INVALID', result.stdout)
            self.assertNotIn('VISIT-', result.stdout)

    def test_source_failure_stops_publication(self):
        cmd = self.command('prometheus', ['node3'], 'apply')
        save(self.root / 'ansible_collections/platform/prometheus/roles/prometheus/tasks/main.yml',
             [{'ansible.builtin.fail': {'msg': 'SOURCE_FAILED'}}])
        result = subprocess.run(cmd, env=self.env, text=True, capture_output=True, timeout=45)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SOURCE_FAILED', result.stdout)
        self.assertNotIn('VISIT-haproxy-', result.stdout)

    def test_provider_failure_stops_activation(self):
        cmd = self.command('vault', ['node3'], 'apply')
        save(self.root / 'ansible_collections/platform/haproxy/roles/haproxy/tasks/partial_prepare.yml',
             [{'ansible.builtin.assert': {'that': "inventory_hostname != 'node2'", 'fail_msg': 'PROVIDER_FAILED'}}])
        result = subprocess.run(cmd, env=self.env, text=True, capture_output=True, timeout=45)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PROVIDER_FAILED', result.stdout)
        self.assertNotIn('VISIT-haproxy-activate', result.stdout)

    def test_extra_or_substituted_hosts_rejected(self):
        cmd = self.command('prometheus', ['node1'], 'verify')
        for change in (['--limit', 'localhost:node1:node2:node3'],
                       ['-e', '{"platform_execution_service_targets":["node2"]}'],
                       ['-e', '{"platform_execution_integration_targets":["node1"]}']):
            result = subprocess.run(cmd + change, env=self.env, text=True, capture_output=True, timeout=45)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('SERVICE_PLACEMENT_LIMIT_INVALID', result.stdout)
            self.assertNotIn('VISIT-', result.stdout)

    def test_controller_rejects_broad_or_legacy_scope(self):
        path = self.root / 'services/vault/playbooks/apply.yml'
        op = dict(operation='SERVICE_APPLY', serviceType='vault', targets=['node3'],
                  roleVariablesByHost={'node3': {'platform_vault_mode': 'standalone'}},
                  roleVariablesPrefix='platform_vault_', integrationTargets=['node1', 'node2'])
        self.assertEqual(controller._service_limit(op, path), ['node1', 'node2', 'node3'])
        for bad in ([], ['localhost'], ['all'], ['node2', 'node1'], ['node1:node2']):
            with self.assertRaises(controller.LifecycleError):
                controller._service_limit(dict(op, integrationTargets=bad), path)
        path.write_text(path.read_text().replace('hosts: platform_service_targets', 'hosts: platform_targets'))
        with self.assertRaisesRegex(controller.LifecycleError, 'SERVICE_ENDPOINT_SCOPE_UNSUPPORTED'):
            controller._service_limit(op, path)

    def test_plan_and_ssh_scope(self):
        scoped = build('prometheus', ['node3'], dns=True, skip=True)['executionManifest']
        self.assertEqual(set(scoped['targetConnections']), {'node1', 'node2', 'node3', 'node4'})
        for op in scoped['operations']:
            if op.get('serviceDeployment') == 'app':
                self.assertEqual(set(op['roleVariablesByHost']), {'node3'})
        result = build('prometheus', ['node3'], dns=True)
        actions = {a['id']: a for phase in result['deploymentPlan']['phases'] for a in phase['actions']}
        self.assertEqual(actions['apply:app']['targets'], ['node1', 'node2', 'node3', 'node4'])
        self.assertEqual(actions['verify:app']['targets'], ['node1', 'node2', 'node3'])
        manifest = result['executionManifest']
        self.assertEqual(set(manifest['targetConnections']), {'node1', 'node2', 'node3', 'node4', 'node5'})
        for op in manifest['operations']:
            if op.get('serviceDeployment') == 'app':
                self.assertEqual(op['targets'], ['node3'])
            else:
                self.assertNotIn('integrationTargets', op)


if __name__ == '__main__':
    unittest.main()
