"""Target-free RED OS coverage for the optional applications timing sidecar."""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import yaml

from test_execution_task_observability import _active_journal, TOOLS, COLLECTIONS
import ansible_gap_profile as profile
from ansible.template import Templar

REPORT = TOOLS.parents[1] / 'scripts/profile_execution_run.sh'


class GapProfileTests(unittest.TestCase):
    def test_marker_permissions_expiration_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = _active_journal(tmp)
            flag = Path(tmp) / profile.FLAG
            self.assertIsNone(profile.start(j))
            flag.touch(mode=0o600)
            flag.chmod(0o644)
            self.assertFalse(profile.enabled(tmp))
            flag.chmod(0o600)
            expired = time.time() - 7 * 3600
            os.utime(flag, (expired, expired))
            self.assertFalse(profile.enabled(tmp))
            flag.unlink()
            flag.symlink_to(j.events_path)
            self.assertFalse(profile.enabled(tmp))
            flag.unlink()
            flag.touch(mode=0o600)
            original = Templar.template
            session = profile.start(j)
            try:
                self.assertIsNot(original, Templar.template)
                with mock.patch.object(os, 'write', side_effect=OSError('private-write-error')):
                    session.record('TASK_STARTED', 'invalid-secret-uuid')
                self.assertFalse(session.writable)
            finally:
                session.close()
            self.assertIs(original, Templar.template)
            self.assertEqual(b'', (Path(j.directory) / profile.OUTPUT).read_bytes())

    def test_exclusive_nested_wall_time_across_boundaries(self):
        with mock.patch.object(time, 'monotonic_ns', side_effect=[0, 10, 20, 55, 65, 75]):
            meter = profile.Meter()
            meter.switch('vars')
            meter.switch('jinja')
            self.assertEqual(meter.take()[3], {'other': 10, 'vars': 10, 'jinja': 35})
            meter.switch('vars')
            self.assertEqual(meter.take()[3], {'jinja': 10, 'vars': 10})

    def test_include_without_result_and_parallel_workers_do_not_distort_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = _active_journal(tmp)
            rows = []
            for kind, uid, name, begin, end, key in (
                    ('TASK_STARTED', 'a', 'A', 0, 1, 'vars'),
                    ('TASK_COMPLETED', 'a', 'A', 1, 2, 'wait'),
                    ('TASK_COMPLETED', 'a', 'A', 2, 5, 'wait'),
                    ('TASK_STARTED', 'include', 'branch', 5, 12, 'role'),
                    ('worker', 'a', 'A', 1, 4, 'jinja'),
                    ('TASK_STARTED', 'b', 'B', 12, 16, 'jinja'),
                    ('TASK_COMPLETED', 'b', 'B', 16, 17, 'wait')):
                if kind != 'worker':
                    j.task_event(kind, 'RUNNING' if kind == 'TASK_STARTED' else 'SUCCESS', uid,
                                 name=name, actionId='applications:apply', serviceDeployment='consumer')
                rows.append([kind, uid, begin * 10**9, end * 10**9, 10**9, {key: (end - begin) * 10**9}])
            dest = Path(j.directory) / profile.OUTPUT
            dest.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            report = subprocess.run(['sh', str(REPORT), '--events', j.events_path, '--ansible-gaps'],
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(report.returncode, 0, report.stderr)
            self.assertIn('11.0000 с, CPU 2.0000 с | A → B', report.stdout)
            self.assertIn('раскрытие ролей 7.0000 с, Jinja 4.0000 с', report.stdout)
            self.assertIn('Профиль неполный', report.stdout)

    def test_gc_pause_is_exclusive_and_patches_are_restored(self):
        import gc
        from ansible.vars import manager
        with tempfile.TemporaryDirectory() as tmp:
            j = _active_journal(tmp)
            (Path(tmp) / profile.FLAG).touch(mode=0o600)
            original = manager.combine_vars
            session = profile.start(j)
            try:
                meter = session.meter
                meter.vars_source = 'direct'
                meter.switch('vars')
                manager.combine_vars({'a': 1}, {'b': 2})
                gc.collect()
                begin, end, _, parts = meter.take()
                self.assertEqual(end - begin, sum(parts.values()))
                self.assertGreater(parts['vars_gc'], 0)
                self.assertGreater(parts['vars_merge'], 0)
            finally:
                session.close()
            self.assertNotIn(session.collection, gc.callbacks)
            self.assertIs(manager.combine_vars, original)

    def test_live_callback(self):
        for mode in ('off', 'other', 'occupied', 'on', 'failed'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                j = _active_journal(tmp)
                dest = Path(j.directory) / profile.OUTPUT
                if mode != 'off':
                    (Path(tmp) / profile.FLAG).touch(mode=0o600)
                if mode == 'occupied':
                    dest.symlink_to(Path(tmp) / 'missing')
                play = Path(tmp) / 'test.yml'
                def marker(state):
                    return {'ansible.builtin.debug': {'msg': {'id': 'applications:library:demo', 'state': state}},
                            'run_once': True, 'tags': ['platform_application_progress']}
                tasks = [marker('started'), dict(name='first', debug=dict(msg='{{ hostvars[inventory_hostname].inventory_hostname | length }}')),
                         dict(name='private', no_log=True, debug=dict(msg='private-probe-value')),
                         dict(name='skip', debug=dict(msg='ignore'), when=False),
                         dict(name='last', fail=dict(msg='private-probe-value'), no_log=True)
                         if mode == 'failed' else marker('completed')]
                play.write_text(yaml.safe_dump([dict(hosts='all', connection='local',
                                                      gather_facts=False, tasks=tasks)]))
                env = dict(os.environ, ANSIBLE_CONFIG=str(TOOLS.parent / 'ansible.cfg'),
                           ANSIBLE_COLLECTIONS_PATH=str(COLLECTIONS),
                           ANSIBLE_CALLBACKS_ENABLED='platform.core.execution_events_json',
                           PLATFORM_EXECUTION_STATE_ROOT=tmp, PLATFORM_EXECUTION_RUN_ID=j.run_id,
                           PLATFORM_EXECUTION_PHASE_ID='applications',
                           PLATFORM_EXECUTION_ACTION_ID='applications:verify' if mode == 'other' else 'applications:apply')
                result = subprocess.run(['ansible-playbook', '-i', 'app1,app2,', str(play)],
                                        env=env, text=True, capture_output=True, timeout=90)
                self.assertEqual(result.returncode != 0, mode == 'failed', result.stderr[-500:])
                journal = Path(j.events_path).read_text()
                self.assertIn('TASK_COMPLETED', journal)
                self.assertNotIn('private-probe-value', journal)
                if mode in ('off', 'other', 'occupied'):
                    self.assertFalse(dest.exists())
                    continue
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
                raw = dest.read_text()
                for value in ('private-probe-value', 'app1', 'app2', tmp, 'first'):
                    self.assertNotIn(value, raw)
                rows = list(map(json.loads, raw.splitlines()))
                self.assertEqual(rows[-1][0], 'end')
                self.assertEqual(sum(row[0] == 'TASK_STARTED' for row in rows), 5)
                self.assertEqual(sum(row[0] == 'worker' for row in rows), 9 if mode == 'failed' else 8)
                for kind, uid, begin, end, cpu, parts in rows:
                    self.assertEqual(sum(parts.values()), end - begin)
                    self.assertGreaterEqual(cpu, 0)
                    if kind != 'end':
                        self.assertIn(uid, journal)
                report = subprocess.run(['sh', str(REPORT), '--events', j.events_path,
                                         '--library', 'demo', '--ansible-gaps'],
                                        text=True, capture_output=True, timeout=20)
                self.assertEqual(report.returncode, 0, report.stderr[-500:])
                self.assertNotIn('private-probe-value', report.stdout)
                self.assertIn('Jinja', report.stdout)
                self.assertIn('Из них get_vars напрямую', report.stdout)
                self.assertIn('Из них get_vars через hostvars', report.stdout)
                self.assertIn('объединение словарей', report.stdout)
                self.assertIn('запусков 2', report.stdout)
                self.assertIn('first → private', report.stdout)
