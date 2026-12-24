"""Native Ansible scheduling and real timeout process tests in isolated paths."""
import copy
import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]
SERVICE = ROOT / 'services/postgresql'
ROLE = SERVICE / 'ansible_collections/platform/postgresql/roles/postgresql'


@unittest.skipUnless(shutil.which('ansible-playbook'), 'RED OS Ansible required')
class FailoverOrderRuntimeTests(unittest.TestCase):
    def run_order(self, monitor='node3', fail_monitor=False, limit=None, standalone=False):
        with tempfile.TemporaryDirectory(prefix='pg-monitor-order-') as folder:
            base = Path(folder)
            fixture_role = base / 'collections/ansible_collections/platform/postgresql/roles/postgresql/tasks'
            fixture_role.mkdir(parents=True)
            # Replace service effects only. The actual apply play scheduling,
            # role invocation, group_by and fatal barrier run unchanged.
            fixture_role.joinpath('main.yml').write_text(yaml.safe_dump([
                {'ansible.builtin.assert': {'that': "not (inventory_hostname == qa_monitor and qa_fail_monitor)"}},
                {'ansible.builtin.assert': {'that': "qa_standalone or inventory_hostname == qa_monitor or lookup('file', qa_root ~ '/monitor-ready', errors='ignore') == qa_monitor"}},
                {'ansible.builtin.copy': {'content': '{{ inventory_hostname }}', 'dest': '{{ qa_root }}/monitor-ready'},
                 'when': 'not qa_standalone and inventory_hostname == qa_monitor'},
                {'ansible.builtin.copy': {'content': 'done', 'dest': '{{ qa_root }}/{{ inventory_hostname }}'}}
            ], sort_keys=False))
            plays = [copy.deepcopy(p) for p in yaml.safe_load((SERVICE / 'playbooks/apply.yml').read_text())
                     if 'hosts' in p]
            for play in plays:
                play['become'] = False
                play['gather_facts'] = False
            base.joinpath('play.yml').write_text(yaml.safe_dump(plays, sort_keys=False))
            inventory = {'all': {'vars': {
                'ansible_connection': 'local', 'qa_root': str(base), 'qa_monitor': monitor,
                'qa_fail_monitor': fail_monitor, 'qa_standalone': standalone,
                'platform_postgresql_instances': [] if standalone else [
                    dict(host=h, roles=['monitor' if h == monitor else 'database'])
                    for h in ('node1', 'node2', 'node3')]},
                'children': {'platform_targets': {'hosts': {h: {} for h in ('node1', 'node2', 'node3')}}}}}
            base.joinpath('inventory.yml').write_text(yaml.safe_dump(inventory, sort_keys=False))
            args = ['ansible-playbook', '-i', str(base / 'inventory.yml'), str(base / 'play.yml')]
            if limit:
                args += ['--limit', limit]
            result = subprocess.run(args, env=dict(os.environ,
                ANSIBLE_COLLECTIONS_PATH=str(base / 'collections') + ':' + str(ROOT / 'ansible-core/collections')),
                capture_output=True, text=True, timeout=60)
            self.assertEqual(not fail_monitor, result.returncode == 0, (result.stdout + result.stderr)[-2600:])
            expected = set() if fail_monitor else set(limit.split(',') if limit else ['node1', 'node2', 'node3'])
            self.assertEqual(expected, {h for h in ('node1', 'node2', 'node3') if (base / h).exists()})

    def test_monitor_precedes_data_at_every_inventory_position(self):
        for monitor in ('node3', 'node1', 'node2'):
            with self.subTest(monitor=monitor):
                self.run_order(monitor=monitor)

    def test_monitor_failure_stops_subsequent_data_plays(self):
        self.run_order(fail_monitor=True)

    def test_limit_does_not_apply_unselected_data_host(self):
        self.run_order(limit='node1,node3')

    def test_standalone_retains_serial_application(self):
        self.run_order(standalone=True)

    def test_create_commands_bound_and_terminate_hung_processes(self):
        production = yaml.safe_load((ROLE / 'tasks/pg_auto_failover.yml').read_text())
        task, = [p for p in production if p.get('register') == 'platform_postgresql_pg_autoctl_create']
        task.pop('become_user')
        with tempfile.TemporaryDirectory(prefix='pg-create-timeout-') as folder:
            base = Path(folder)
            binary = base / 'pg_autoctl'
            binary.write_text("""#!/usr/bin/python3
import json, os, pathlib, signal, sys, time
log = pathlib.Path(os.environ['QA_CALLS'])
first = not log.exists()
with log.open('a') as out:
    print(json.dumps([os.getpid(), sys.argv[1:]]), file=out)
if os.environ['QA_SCENARIO'] == 'timeout':
    if sys.argv[2] == 'monitor':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)
sys.exit(1 if first else 0)
""")
            binary.chmod(0o755)
            user = getpass.getuser()
            uri = 'postgres://test@localhost/test'
            variables = dict(platform_postgresql_binary_directory=str(base),
                platform_postgresql_data_directory=str(base / 'data'), _platform_postgresql_effective_port=15432,
                platform_postgresql_user=user, platform_postgresql_failover_auth='scram-sha-256',
                _platform_postgresql_tls_directory=str(base), _platform_postgresql_monitor_uri=uri,
                platform_postgresql_pgpass_file=str(base / 'synthetic-passfile'),
                platform_postgresql_pg_autoctl_pg_version={'stat': {'exists': False}})
            for role, command in [('monitor', 'monitor'), ('database', 'postgres')]:
                variables['_platform_postgresql_member'] = dict(address='127.0.0.1', roles=[role])
                expected = ['create', command, '--pgctl', str(base / 'pg_ctl'), '--pgdata', str(base / 'data'),
                            '--pgport', '15432', '--hostname', '127.0.0.1', '--auth', 'scram-sha-256',
                            '--ssl-mode=verify-full', '--ssl-ca-file', str(base / 'ca-chain.pem'),
                            '--server-cert', str(base / 'certificate.pem'), '--server-key', str(base / 'private-key.pem')]
                if role == 'database':
                    expected += ['--username', user, '--monitor', uri]
                for scenario in ('timeout', 'transient'):
                    with self.subTest(role=role, scenario=scenario):
                        calls = base / f'{role}-{scenario}.jsonl'
                        task['environment'].update(QA_CALLS=str(calls), QA_SCENARIO=scenario)
                        variables['platform_postgresql_pg_autoctl_create_timeout'] = 1 if scenario == 'timeout' else 10
                        play = [dict(hosts='localhost', connection='local', gather_facts=False, vars=variables, tasks=[task])]
                        base.joinpath('timeout.yml').write_text(yaml.safe_dump(play))
                        started = time.monotonic()
                        result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(base / 'timeout.yml')],
                            env=dict(os.environ, PATH=str(base) + ':' + os.environ['PATH']),
                            capture_output=True, text=True, timeout=25)
                        retry = role == 'database' and scenario == 'transient'
                        self.assertEqual(result.returncode == 0, retry, result.stdout[-1500:])
                        self.assertLess(time.monotonic() - started, 20)
                        self.assertTrue(calls.exists(), result.stdout[-1500:])
                        attempts = [json.loads(line) for line in calls.read_text().splitlines()]
                        self.assertEqual([args for _, args in attempts], [expected] * (2 if retry else 1))
                        for pid, _ in attempts:
                            self.assertFalse(Path(f'/proc/{pid}').exists(), 'pg_autoctl still running')


if __name__ == '__main__':
    unittest.main()
