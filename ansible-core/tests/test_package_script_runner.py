"""Native proof that the package script runner needs no container context."""
import os
import json
from hashlib import sha256
from pathlib import Path
import pwd
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('ansible-playbook'), 'native Ansible required')
class PackageScriptRunnerTests(unittest.TestCase):
    def test_execution_node_callback_never_contacts_provider_host(self):
        with tempfile.TemporaryDirectory(prefix='script-controller-') as directory:
            root = Path(directory)
            script = root / 'callback.sh'
            script.write_text('#!/bin/sh\n'
                              '[ "$(jq -er .token)" = private-probe-value ] || exit 1\n'
                              '[ -f "$1" ] && [ "$(wc -c < "$1")" -eq 300000 ] || exit 2\n'
                              '[ "$(stat -c %a "$1")" = 600 ] || exit 3\n'
                              'printf \'{"status":"ok","changed":false}\\n\'\n')
            token = root / 'token'
            token.write_text('private-probe-value')
            inventory = root / 'inventory.yml'
            inventory.write_text(yaml.safe_dump({'all': {'hosts': {
                'localhost': {'ansible_connection': 'local',
                              'application_runtime_inputs': {'scriptContexts': [{'libraryId': 'provider', 'instanceId': 'server', 'hostId': 'node2'}]},
                              'platform_application_secret_files': {'token': str(token)},
                              'platform_application_secret_root': str(root)},
                'node2': {'ansible_host': 'unreachable.invalid', 'platform_application_preflight_jobs': [{
                    'libraryId': 'provider', 'instanceId': 'server',
                    'account': 'must-not-be-used', 'instancePath': '/must-not-be-used'}]}}}}))
            playbook = root / 'play.yml'
            playbook.write_text(yaml.safe_dump([{
                'hosts': 'localhost', 'gather_facts': False,
                'vars': {'platform_project_root': str(root),
                         'platform_application_secret_files': {'token': str(token)},
                         'platform_application_secret_root': str(root),
                         'application_provider_batch': {'providerLibraryId': 'provider', 'providerInstanceId': 'server'},
                         'application_provider_script_host': 'node2',
                         'application_provider_script': {'id': 'controller-probe', 'path': str(script),
                             'runOn': 'execution_node', 'argv': ['x' * 300000],
                             'fileArgumentIndexes': [0], 'secretInputs': {'token': 'token'}}},
                'tasks': [{'ansible.builtin.include_tasks': str(ROOT / 'ansible-core/playbooks/applications/tasks/provider-script.yml')}]}
            ], sort_keys=False))
            env = dict(os.environ, ANSIBLE_PIPELINING='true', ANSIBLE_COLLECTIONS_PATH=str(ROOT / 'ansible-core/collections'))
            result = subprocess.run(['ansible-playbook', '-i', str(inventory), str(playbook)],
                                    capture_output=True, text=True, timeout=90, env=env)
            self.assertEqual(0, result.returncode, result.stdout[-3000:] + result.stderr[-1000:])
            self.assertNotIn('private-probe-value', result.stdout + result.stderr)
            self.assertFalse((root / '.scripts/.secrets/controller-probe').exists())

    def test_plain_shell_script_receives_argv_and_private_stdin(self):
        with tempfile.TemporaryDirectory(prefix='package-script-runner-') as directory:
            root = Path(directory)
            work = root / 'work'
            secrets = root / 'secrets'
            work.mkdir(mode=0o700)
            secrets.mkdir(mode=0o700)
            token = secrets / 'token'
            token.write_text('private-probe-value', encoding='utf-8')
            token.chmod(0o600)
            script = root / 'probe.sh'
            script.write_text(
                '#!/bin/sh\nset -eu\n'
                '[ "$#" -eq 2 ] && [ "$1" = "--name" ] && [ "$2" = "probe" ]\n'
                '[ -z "${PLATFORM_SCRIPT_COMPOSE_ARGV:-}" ]\n'
                '[ -z "${PLATFORM_SCRIPT_CONTAINER_NAME:-}" ]\n'
                '[ -z "${PLATFORM_SCRIPT_LIBRARY_ID:-}" ]\n'
                '[ -z "${PLATFORM_SCRIPT_SECRET_TOKEN_FILE:-}" ]\n'
                '[ ! -e "$PWD/.scripts/.secrets/probe/token" ]\n'
                '[ "$(jq -er .token)" = "private-probe-value" ]\n'
                'printf \'{"status":"ok","changed":false}\\n\'\n',
                encoding='utf-8')
            playbook = root / 'playbook.yml'
            playbook.write_text(yaml.safe_dump([{
                'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'tasks': [{'ansible.builtin.include_role': {'name': 'platform.core.package_script'},
                           'vars': {
                               'platform_script_job': {
                                   'id': 'probe', 'path': str(script), 'workingDirectory': str(work),
                                   'account': pwd.getpwuid(os.getuid()).pw_name, 'argv': ['--name', 'probe'],
                                   'secretInputs': {'token': 'probe-token'}},
                               'platform_script_secret_files': {'probe-token': str(token)}}}]
            }], sort_keys=False), encoding='utf-8')
            env = dict(os.environ, ANSIBLE_PIPELINING='true', ANSIBLE_COLLECTIONS_PATH=str(ROOT / 'ansible-core/collections'))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)],
                                    capture_output=True, text=True, timeout=90, env=env)
            self.assertEqual(0, result.returncode, result.stdout[-3000:] + result.stderr[-1000:])
            self.assertNotIn('private-probe-value', result.stdout + result.stderr)
            self.assertFalse((work / '.scripts/.secrets/probe').exists())
            script.write_text(
                '#!/bin/sh\n'
                "printf 'client conflict: private-probe-value' >&2\n"
                'printf \'{"status":"error","step":12,"http_status":409,"curl_exit":0,"raw":"private-probe-value"}\\n\'\n'
                'exit 1\n', encoding='utf-8')
            failed = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)],
                                    capture_output=True, text=True, timeout=90, env=env)
            self.assertNotEqual(0, failed.returncode)
            self.assertIn('APPLICATION_SCRIPT_EXECUTION_FAILED', failed.stdout)
            self.assertIn('409', failed.stdout)
            payload = failed.stdout.split('FAILED! =>', 1)[1].lstrip()
            diagnostic = json.JSONDecoder().raw_decode(payload)[0]['msg']
            self.assertEqual('APPLICATION_SCRIPT_EXECUTION_FAILED', diagnostic['code'])
            self.assertIsInstance(diagnostic, dict)
            self.assertEqual(409, diagnostic['http_status'])
            self.assertEqual(1, diagnostic['rc'])
            self.assertEqual(12, diagnostic['step'])
            self.assertEqual(0, diagnostic['curl_exit'])
            self.assertNotIn('private-probe-value', failed.stdout + failed.stderr)
            self.assertEqual('client conflict: [REDACTED]', diagnostic['stderr'])
            self.assertEqual('[REDACTED]', json.loads(diagnostic['stdout'])['raw'])
            self.assertFalse((work / '.scripts/.secrets/probe').exists())

    @unittest.skipUnless(shutil.which('vault'), 'HashiCorp Vault CLI required')
    def test_native_vault_reference_reaches_stdin_without_secret_file(self):
        with tempfile.TemporaryDirectory(prefix='package-script-vault-') as directory:
            root = Path(directory)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                address = '127.0.0.1:%s' % sock.getsockname()[1]
            url = 'https://' + address
            token = uuid.uuid4().hex
            secret = 'fixture-vault-%s ' % uuid.uuid4().hex
            ca = root / 'vault-ca.pem'
            server = subprocess.Popen(
                ['vault', 'server', '-dev', '-dev-tls', '-dev-tls-san=127.0.0.1',
                 '-dev-tls-cert-dir=' + str(root), '-dev-listen-address=' + address],
                env=dict(os.environ, HOME=str(root), VAULT_DEV_ROOT_TOKEN_ID=token),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(100):
                    try:
                        context = ssl.create_default_context(cafile=str(ca))
                        request = urllib.request.Request(url + '/v1/secret/data/script', method='POST',
                            data=json.dumps({'data': {'password': secret}}).encode(),
                            headers={'X-Vault-Token': token, 'Content-Type': 'application/json'})
                        with urllib.request.urlopen(request, context=context, timeout=1):
                            pass
                        break
                    except (FileNotFoundError, ssl.SSLError, urllib.error.URLError):
                        if server.poll() is not None:
                            self.fail('Vault stopped before it accepted the fixture')
                        time.sleep(.1)
                else:
                    self.fail('Vault HTTPS fixture did not start')
                (root / 'vault-fixture-ca.pem').write_bytes(ca.read_bytes())
                # The script verifies the exact value without putting it into argv or output.
                digest = sha256(secret.encode()).hexdigest()
                script = root / 'probe.sh'
                script.write_text(
                    '#!/bin/sh\nset -eu\n'
                    '[ ! -e "$PWD/vault-ref" ]\n'
                    '[ ! -e "$PWD/.scripts/.secrets/vault-probe/token" ]\n'
                    '[ -z "${PLATFORM_SCRIPT_SECRET_TOKEN_FILE:-}" ]\n'
                    '[ "$(jq -ej .token | sha256sum | cut -d " " -f 1)" = "' + digest + '" ]\n'
                    'printf \'{"status":"ok","changed":false}\\n\'\n'.replace('\$', '$'))
                playbook = root / 'play.json'
                playbook.write_text(json.dumps([dict(hosts='localhost', connection='local', gather_facts=False,
                    vars=dict(platform_application_secret_root=str(root),
                        platform_application_vault_runtime={'fixture': dict(url=url, token=token,
                            mounts={'secret/': dict(type='kv', options=dict(version='2'))})},
                        application_vault_source=dict(providerId='fixture', mount='secret',
                            document='script', field='password', passwordRef='vault-ref', scriptOnly=True)),
                    tasks=[
                        {'ansible.builtin.include_role': dict(name='platform.vault.application_provider', tasks_from='sources')},
                        {'ansible.builtin.include_role': dict(name='platform.core.package_script'),
                         'vars': dict(platform_script_job=dict(id='vault-probe', path=str(script),
                            workingDirectory=str(root), account=pwd.getpwuid(os.getuid()).pw_name,
                            argv=[], secretInputs={'token': 'vault-ref'}), platform_script_on_controller=True)},
                    ])]))
                collections = os.pathsep.join(str(path) for path in (ROOT / 'ansible-core/collections',
                    ROOT / 'services/vault'))
                env = dict(os.environ, ANSIBLE_PIPELINING='true', ANSIBLE_COLLECTIONS_PATH=collections)
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)],
                    capture_output=True, text=True, timeout=60, env=env)
                self.assertNotIn(secret, result.stdout + result.stderr)
                self.assertNotIn(token, result.stdout + result.stderr)
                self.assertEqual(0, result.returncode, result.stdout[-3000:] + result.stderr[-1000:])
                self.assertFalse((root / 'vault-ref').exists())
                self.assertFalse((root / '.scripts/.secrets/vault-probe').exists())
                blocked = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)],
                    capture_output=True, text=True, timeout=60, env=dict(env, ANSIBLE_PIPELINING='false'))
                self.assertNotIn(secret, blocked.stdout + blocked.stderr)
                self.assertNotEqual(0, blocked.returncode)
                self.assertIn('APPLICATION_SCRIPT_STDIN_PIPELINING_REQUIRED', blocked.stdout)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == '__main__':
    unittest.main()
