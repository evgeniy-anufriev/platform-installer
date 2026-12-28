import errno
import getpass
import os
from pathlib import Path
import runpy
import secrets
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
COLLECTION = ROOT / 'ansible_collections/platform/redis'
diagnose = runpy.run_path(str(COLLECTION / 'plugins/filter/acl_diagnostics.py'))['acl_prepare_failure']


class ACLDiagnosticsTests(unittest.TestCase):
    def test_unknown_failure_exposes_only_typed_metadata(self):
        secret = secrets.token_hex(24)
        row = dict(failed=True, item='redis', msg=secret, exception=secret, module_stderr=secret,
                   acl_stage='replace', acl_exception='OSError', acl_errno=errno.EIO, rc=17)
        output = diagnose(dict(results=[row]))
        for field in ('REDIS_ACL_PREPARE_FAILED', 'замена файла ACL', 'OSError',
                      f'errno={errno.EIO}', 'EIO', os.strerror(errno.EIO), 'rc=17'):
            self.assertIn(field, output)
        self.assertNotIn(secret, output)
        for invalid in (secret, True, 999999, [secret], None):
            output = diagnose(dict(row, acl_stage=secret, acl_exception=secret, acl_errno=invalid, rc=invalid))
            self.assertNotIn(secret, output)
            self.assertNotIn('rc=', output)
            self.assertNotIn('errno=', output)

    def test_only_fixed_reasons_are_public(self):
        secret = secrets.token_hex(20)
        for message, code in [
            ('Timeout (12s) waiting for privilege escalation prompt: ', 'BECOME_TIMEOUT'),
            ('sudo: a password is required ', 'BECOME_FAILED'),
            ('Failed to set permissions on the temporary files ', 'TEMP_PERMISSIONS'),
            ('The file lookup failed ', 'SECRET_LOOKUP'),
            ("The 'file' lookup had an issue accessing the file ", 'SECRET_LOOKUP'),
            ('MODULE FAILURE ', 'MODULE_FAILED'),
            ('REDIS_ACL_PERMISSION_DENIED_', 'PREPARE_FAILED'),
        ]:
            result = diagnose(dict(msg=message + secret, item=secret, exception=secret))
            self.assertIn('[REDIS_ACL_' + code + ']', result)
            self.assertNotIn(secret, result)
        result = diagnose(dict(results=[dict(item='redis', failed=True, msg='REDIS_ACL_DISK_FULL'),
                                        dict(item='sentinel', failed=True, msg='REDIS_ACL_READ_ONLY')]))
        self.assertIn('Redis [REDIS_ACL_DISK_FULL]', result)
        self.assertIn('Sentinel [REDIS_ACL_READ_ONLY]', result)

    @unittest.skipUnless(shutil.which('ansible-playbook'), 'Ansible runtime required')
    def test_real_acl_rescue_hides_password_and_reports_failed_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = secrets.token_hex(24)
            path = root / 'credential'
            path.write_text(secret)
            path.chmod(0o600)
            # Redis succeeds. The existing Sentinel file must be rejected.
            acl = root / 'sentinel.users.acl'
            acl.write_text('user default on >' + secret + ' ~* &* +@all\n')
            acl.chmod(0o600)
            variables = dict(redis_member=dict(config_directory=tmp, roles=['redis', 'sentinel']),
                             platform_redis_user=getpass.getuser(),
                             platform_redis_credential=dict(passwordSecretRef='data'),
                             platform_redis_sentinel_credential=dict(passwordSecretRef='watch'),
                             platform_redis_secret_files=dict(data=str(path), watch=str(path)),
                             _platform_redis_has_persistent_state=False)
            play = root / 'check.yml'
            tasks = COLLECTION / 'roles/redis_tls/tasks/acl_files.yml'
            play.write_text(yaml.safe_dump([dict(hosts='localhost', connection='local', gather_facts=False,
                                                 vars=variables, tasks=[{'import_tasks': str(tasks)}])]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], timeout=60,
                                    env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(ROOT)),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertTrue(secret not in result.stdout, 'ACL secret disclosed')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertTrue((root / 'redis.users.acl').exists())
            self.assertIn('Sentinel [REDIS_ACL_CONTENT_INVALID]', result.stdout)
            self.assertNotIn('Redis [REDIS_ACL_', result.stdout)

            # A decoder exception can contain bytes from the ACL in its arguments.
            acl.write_bytes(secret.encode() + b'\xff')
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], timeout=60,
                                    env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(ROOT)),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertTrue(secret not in result.stdout, 'ACL secret disclosed')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('Sentinel [REDIS_ACL_OPERATION_FAILED]', result.stdout)
            self.assertIn('чтение ACL', result.stdout)
            self.assertIn('UnicodeDecodeError', result.stdout)
            self.assertNotIn(str(acl), result.stdout)

            path.unlink()
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], timeout=60,
                                    env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(ROOT)),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertTrue(secret not in result.stdout, 'ACL secret disclosed')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('[REDIS_ACL_SECRET_LOOKUP]', result.stdout)
            self.assertNotIn(str(path), result.stdout)
