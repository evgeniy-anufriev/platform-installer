"""Run production update rendering/guards with isolated observations; no target writes."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import yaml

ROLE = Path(__file__).resolve().parents[1] / 'ansible_collections/platform/bind/roles/bind'
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'ansible-core/collections'))
from ansible_collections.platform.core.plugins.module_utils.dns_resolution import resolve_dns_zones
sys.path.insert(0, str(ROLE.parents[1] / 'plugins/modules'))
from a_record_observations import distinguish_wildcard_answers


class ZoneBatchRuntimeTests(unittest.TestCase):
    def test_chroot_wildcard_probe_and_write_use_same_local_key(self):
        from ansible.parsing.dataloader import DataLoader
        from ansible.template import Templar
        tasks = yaml.safe_load((ROLE / 'tasks/update_a_records.yml').read_text())
        write = next(task['ansible.builtin.command'] for task in tasks if 'ansible.builtin.command' in task)
        for alt in (True, False):
            module = Mock()
            module.run_command.return_value = (0, ';; ->>HEADER<<- opcode: UPDATE, status: NOERROR, id: 1\n', '')
            with patch('a_record_observations.os.path.isfile', return_value=alt):
                distinguish_wildcard_answers(module, [self.observed('api.example.test.', ['192.0.2.2'])],
                                             ['example.test'])
            expected = ['nsupdate', '-l', '-v'] + (['-k', '/etc/bind/installer-session/session.key'] if alt else [])
            self.assertEqual(expected, module.run_command.call_args.args[0])
            templar = Templar(loader=DataLoader(), variables={'_platform_bind_zone_read': {'alt_chroot': alt}})
            self.assertEqual(expected, templar.template(write['argv']))

    def test_verification_checks_exact_owner_even_when_wildcard_matches(self):
        tasks = yaml.safe_load((ROLE / 'tasks/update_a_records.yml').read_text())
        before, after = [task['platform.bind.a_record_observations'] for task in tasks
                         if 'platform.bind.a_record_observations' in task]
        self.assertTrue(after['verify'])
        self.assertEqual(before['wildcard_domains'], after['wildcard_domains'])
        module = Mock()
        module.run_command.return_value = (0, ';; ->>HEADER<<- opcode: UPDATE, status: NOERROR, id: 1\n', '')
        row = dict(self.observed('api.example.test.', ['192.0.2.2']), changed=False)
        distinguish_wildcard_answers(module, [row], ['example.test'])
        self.assertTrue(row['changed'])
        self.assertTrue(row['absentOwner'])

    def test_synthesized_answers_are_checked_in_one_read_only_batch(self):
        module = Mock()
        rows = [self.observed(name + '.example.test.', ['192.0.2.2']) for name in ('new', 'existing', '*')]
        for row in rows:
            row['changed'] = False
        distinguish_wildcard_answers(module, rows, [])
        module.run_command.assert_not_called()
        module.run_command.return_value = (2, ''.join(
            ';; ->>HEADER<<- opcode: UPDATE, status: %s, id: 1\n' % status
            for status in ('NOERROR', 'YXDOMAIN')), '')
        distinguish_wildcard_answers(module, rows, ['example.test'])
        module.run_command.assert_called_once()
        query = module.run_command.call_args.kwargs['data']
        self.assertEqual(2, query.count('prereq nxdomain'))
        self.assertNotIn('update ', query)
        self.assertNotIn('*.example.test.', query)
        self.assertEqual([True, False, False], [row['changed'] for row in rows])
        self.assertTrue(rows[0]['absentOwner'])
        self.assertEqual([], rows[0]['currentAddresses'])
        module.run_command.return_value = (2, ';; ->>HEADER<<- opcode: UPDATE, status: REFUSED, id: 2\n', '')
        with self.assertRaisesRegex(ValueError, 'BIND_DNS_A_RECORD_READ_FAILED'):
            distinguish_wildcard_answers(module, rows, ['example.test'])

    def test_base_records_nested_includes_and_repeat(self):
        executable = shutil.which('ansible-playbook')
        if not executable:
            self.skipTest('Ansible runtime required')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dig = root / 'dig'
            dig.write_text('#!/bin/sh\nprintf "REAL_DIG_STUB\\n" >> "$BIND_TEST_CALLS"\n'
                           'while read -r owner type; do\n'
                           '  printf ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1\\n'
                           ';; flags: qr aa;\\n;%s IN A\\n%s 60 IN A 192.0.2.2\\n" "$owner" "$owner"\n'
                           'done\n')
            dig.chmod(0o755)
            resolved = resolve_dns_zones(
                dict(serviceDeployments={
                    'dns': dict(serviceType='bind', configuration=dict(zone='example.test', defaultTtl=60)),
                    'vip': dict(serviceType='keepalived', endpointGroupRef='apps',
                                virtualAddresses=[dict(address='192.0.2.2', interface='eth1')])},
                     endpointGroups={'apps': dict(address=dict(domain='example.test', wildcard=True))}),
                dict(definitions={'bind': dict(endpoint=None), 'keepalived': dict(endpointProvider={})}),
                {name: dict(ansible_host='192.0.2.2') for name in ('first', 'second')},
                {'first': {'dns': dict(roles=['primary'])}},
                include_service_endpoints=False, include_group_wildcards=True)
            self.assertEqual('PASS', resolved['status'], resolved['findings'])
            zone = resolved['zones']['dns']
            self.assertEqual(['*.example.test.', 'first.example.test.', 'second.example.test.'],
                             [record['owner'] for record in zone['records']])
            include = {'ansible.builtin.include_tasks': str(ROLE / 'tasks/update_base_zone_records.yml')}
            tasks = [include, include, {'ansible.builtin.assert': {'that': [
                '_platform_bind_zone_observations | length == 1',
                '_platform_bind_zone_observations[0].record.owner == "second.example.test."',
                'not _platform_bind_zone_observations[0].changed']}}]
            play = [dict(hosts='localhost', connection='local', gather_facts=False,
                         vars=dict(platform_bind_base_zone=dict(value=zone)), tasks=tasks)]
            source = root / 'play.yml'
            source.write_text(yaml.safe_dump(play))
            calls = root / 'calls'
            result = subprocess.run([executable, '-i', 'localhost,', str(source)],
                                    env=dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                                             ANSIBLE_COLLECTIONS_PATH=str(ROLE.parents[4]),
                                             BIND_TEST_CALLS=str(calls)),
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(6, len(calls.read_text().splitlines()))
            self.assertIn('changed=0', result.stdout)

    def run_tasks(self, observations, success=True):
        if not shutil.which('ansible-playbook'):
            self.skipTest('Ansible runtime required')
        tasks = yaml.safe_load((ROLE / 'tasks/update_a_records.yml').read_text())
        selected = [task for task in tasks if task['name'] in (
            'Проверка непустой зоны и уникальности владельцев обновляемых записей BIND',
            'Создание одного обновления зоны с проверками наличия записей и исходных RDATA',
            'Привязка всего запроса DNS перед его первой модификацией')]
        selected.append({'ansible.builtin.copy': {'content': '{{ _platform_bind_zone_update }}', 'dest': '{{ result_path }}'}})
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / 'update.txt'
            path = Path(directory) / 'play.yml'
            path.write_text(yaml.safe_dump([dict(hosts='localhost', connection='local', gather_facts=False,
                                                vars=dict(platform_bind_a_records=[row['record'] for row in observations],
                                                          _platform_bind_zone_observations=observations, result_path=str(result_path)), tasks=selected)]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path)], capture_output=True, text=True, timeout=40)
            self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
            return result_path.read_text() if result_path.exists() else ''

    def test_invalid_wildcard_owners_fail_before_dns_commands(self):
        if not shutil.which('ansible-playbook'):
            self.skipTest('Ansible runtime required')
        guard = {'platform.bind.a_record_observations': {'records': ['{{ platform_bind_a_record }}']}}
        for owner in ('foo.*.example.test.', '**.example.test.', '*.*.example.test.',
                      '*.other.test.', '*.Example.test.', '*.example.test',
                      '*-node.example.test.', '*.example.test.\nupdate delete other.example.test. A'):
            with self.subTest(owner=owner), tempfile.TemporaryDirectory() as directory:
                play = [dict(hosts='localhost', connection='local', gather_facts=False,
                             vars=dict(platform_bind_a_record=self.observed(owner)['record']),
                             tasks=[guard])]
                source = Path(directory) / 'guard.yml'
                source.write_text(yaml.safe_dump(play))
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(source)],
                                        env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(ROLE.parents[4])),
                                        capture_output=True, text=True, timeout=40)
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertIn('BIND_DNS_A_RECORD_UPDATE_INPUT_INVALID', result.stdout)

    @staticmethod
    def observed(owner, current=(), absent=False, zone='example.test', addresses=None):
        return dict(record=dict(zone=zone, owner=owner, addresses=addresses or ['192.0.2.2'], ttl=60),
                    currentAddresses=list(current), absentOwner=absent, changed=True)

    def test_one_send_covers_all_owners_and_exact_prerequisites(self):
        text = self.run_tasks([self.observed('existing.example.test.', ['192.0.2.1']),
                               self.observed('new.example.test.', absent=True),
                               self.observed('*.example.test.', absent=True),
                               self.observed('empty.example.test.')])
        self.assertEqual(1, text.splitlines().count('send'))
        self.assertIn('prereq yxrrset existing.example.test. A 192.0.2.1', text)
        self.assertIn('prereq nxdomain new.example.test.', text)
        self.assertIn('prereq nxrrset empty.example.test. A', text)
        self.assertIn('prereq nxrrset empty.example.test. CNAME', text)
        self.assertIn('prereq nxdomain *.example.test.', text)
        self.assertIn('update add *.example.test. 60 A 192.0.2.2', text)
        self.assertEqual(4, text.count('update delete '))

    def test_duplicate_owner_and_mixed_zones_fail_before_mutation(self):
        row = self.observed('one.example.test.')
        self.run_tasks([row, row], False)
        self.run_tasks([row, self.observed('two.other.test.', zone='other.test')], False)

    def test_thirty_owners_fit_and_oversize_is_rejected(self):
        rows = [self.observed('app%d.example.test.' % number, absent=True) for number in range(30)]
        self.assertEqual(30, self.run_tasks(rows).count('update delete '))
        self.run_tasks([self.observed('large.example.test.', addresses=['192.0.2.2'] * 1500)], False)
