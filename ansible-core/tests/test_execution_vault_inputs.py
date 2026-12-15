from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from execution_lifecycle import LifecycleError, _write, digest
import execution_vault_inputs as vault
import execution_protocol
import execution_secret_lease


class VaultApplyInputsTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {'projectRevision': digest('revision')}
        self.binding = dict(runId='installer-run', projectIdentity='project', providerDeployment='vault',
                            projectRevision=self.manifest['projectRevision'], planFingerprint=digest('plan'),
                            executionManifestDigest=digest(self.manifest))
        self.references = vault.reference_paths(self.binding, 'secret', ['registry-password'])
        self.scope = dict(binding=self.binding, mount='secret', requirements=['registry-password'],
                          endpoint='https://vault.example:8200', ca_pem='fixture-ca')

    def test_vault_lease_accepts_null_pki_store_password_but_rejects_plaintext(self):
        manifest = self.manifest
        payload = dict(apiVersion=execution_secret_lease.TYPED_RUNTIME_SECRET_PAYLOAD_VERSION,
                       kind='TargetCredentialLeasePayload', username='automation',
                       password='fixture-ssh-password', privateKey=None, sudoPassword=None,
                       pkiStorePassword=None, runtimeSecretValues={}, runtimeSecretInputs=[])
        request = dict(apiVersion='platform.installer/runtime-secret-lease/v1alpha2',
                       kind='PutRuntimeSecretLeaseRequest', requestId='request',
                       startAttemptId='attempt', projectIdentity='project',
                       projectRevision=self.binding['projectRevision'],
                       planFingerprint=self.binding['planFingerprint'],
                       executionManifestDigest=self.binding['executionManifestDigest'],
                       runtimeRelease={}, payload=payload)
        routing = {'providers': {'vault': {'references': {'pki-store-password': {}}}}}
        with patch.object(execution_secret_lease, 'resolve_plan', return_value={'stagingId': 'staged'}), \
             patch.object(execution_secret_lease, '_read', return_value=manifest), \
             patch.object(vault, 'validated_routing', return_value=routing), \
             patch.object(execution_secret_lease, 'put') as put:
            execution_protocol.put_runtime_secret_lease(request, '/unused')
            put.assert_called_once()
            self.assertTrue(put.call_args.kwargs['volatile'])
            payload['pkiStorePassword'] = 'fixture-pki-password'
            with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_PLAINTEXT_INPUT_REJECTED'):
                execution_protocol.put_runtime_secret_lease(request, '/unused')
            put.assert_called_once()

    def test_exact_reference_map_and_no_ciphertext_indirection(self):
        self.assertEqual({'registry-password': 'secret/data/platform-installer/inputs/project/installer-run/registry-password'},
                         self.references)
        with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_SCOPE_INVALID'):
            vault.reference_paths(self.binding, 'secret', ['../other'])
        with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_CONTINUATION_INVALID'):
            vault.ApplyInputs(**self.scope,
                              continuation=dict(binding=self.binding, references={'registry-password': 'foreign'}, readerToken='fixture'))

    def test_application_provider_uses_its_own_password_with_a_shared_runtime_reference(self):
        from ansible_collections.platform.core.plugins.action import prepare_application_providers as providers

        reference = 'runtime:shared-admin'
        credential = dict(state='RESOLVED', value=dict(passwordSecretRef=reference))
        configuration = dict(services={
            'cache': dict(configuration=dict(redisCredential=credential)),
            'analytics': dict(configuration=dict(defaultCredential=credential)),
        })
        jobs = [dict(providerId=provider, serviceType=kind, databases=[], candidates=[],
                     accounts=[{'listener': 'client'}]) for provider, kind in
                (('cache', 'redis'), ('analytics', 'clickhouse'))]
        action = providers.ActionModule.__new__(providers.ActionModule)
        action._task = SimpleNamespace(args=dict(project_root='.', service_catalog_path='unused'))
        action._loader = SimpleNamespace(load_from_file=lambda _: {})
        values = dict(platform_application_rows=[], platform_desired_state={},
                      application_snapshot=dict(snapshot={}, execution_configuration=configuration,
                                                pki_materialization={}),
                      platform_application_vault_service_password_refs={
                          'cache': {reference: 'runtime:cache-admin'},
                          'analytics': {reference: 'runtime:analytics-admin'}})
        with patch.object(providers, 'project_providers', return_value=dict(
                status='PASS', jobs=jobs, libraryJobs=[], instanceJobs=[])):
            result = action.run(task_vars=values)
            self.assertEqual('runtime:cache-admin', result['jobs'][0]['accounts'][0]['adminPasswordRef'])
            self.assertEqual('runtime:analytics-admin', result['jobs'][1]['adminPasswordRef'])
            self.assertEqual('runtime:analytics-admin', result['jobs'][1]['accounts'][0]['adminPasswordRef'])
            del values['platform_application_vault_service_password_refs']
            result = action.run(task_vars=values)
            self.assertEqual(reference, result['jobs'][0]['accounts'][0]['adminPasswordRef'])

    def test_socket_accepts_exact_approved_continuation_without_persisting_token(self):
        with tempfile.TemporaryDirectory() as directory:
            socket_path = os.path.join(directory, 'resume.sock')
            _write(os.path.join(directory, 'manifest.json'), self.manifest)
            ready = threading.Event()
            journal = SimpleNamespace(directory=directory, run_id=self.binding['runId'],
                metadata=lambda: {'projectIdentity': 'project', 'planFingerprint': self.binding['planFingerprint'],
                                  'manifestDigest': self.binding['executionManifestDigest']},
                event=lambda *_a, **_kw: ready.set())
            received = []
            def validate(continuation, **scope):
                if continuation['references'] != vault.reference_paths(scope['binding'], scope['mount'], scope['requirements']):
                    raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
                return continuation
            with patch.object(vault, '_socket_path', return_value=socket_path), patch.object(vault, 'ApplyInputs', side_effect=validate):
                thread = threading.Thread(target=lambda: received.append(vault.wait_for_inputs(journal, self.scope, [False], timeout=4)))
                thread.start()
                try:
                    self.assertTrue(ready.wait(2))
                    with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_CONTINUATION_INVALID'):
                        vault.describe_apply(journal, dict(self.binding, providerDeployment='other'))
                    self.assertEqual(dict(status='WAITING', binding=self.binding, mount='secret',
                                          requirements=['registry-password'], endpoint='https://vault.example:8200',
                                          caPEM='fixture-ca'), vault.describe_apply(journal, self.binding))
                    wrong = dict(binding=self.binding, references={}, readerToken='fixture-reader')
                    with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_CONTINUATION_INVALID'):
                        vault.continue_apply(journal, wrong)
                    self.assertEqual('PENDING', vault.accepted_binding(journal, self.binding)['status'])
                    correct = dict(wrong, references=self.references)
                    self.assertEqual('ACCEPTED', vault.continue_apply(journal, correct)['status'])
                finally:
                    thread.join(5)
                self.assertEqual([correct], received)
            self.assertEqual('ACCEPTED', vault.accepted_binding(journal, self.binding)['status'])
            self.assertEqual(2, len(os.listdir(directory)))
            for record in Path(directory).iterdir():
                self.assertNotIn(b'fixture-reader', record.read_bytes())

    def test_consumers_share_one_reader_and_wait_for_verified_provider(self):
        journal = SimpleNamespace(run_id=self.binding['runId'])
        manifest = {key: self.binding[key] for key in ('projectIdentity', 'projectRevision', 'planFingerprint')}
        route = {'providers': {'vault': {'gateAfter': 'verify:vault', 'references': {
            'registry': {'consumers': ['applications:apply']},
            'application': {'consumers': ['applications:apply', 'applications:post-install']},
        }}}}
        reader = Mock()
        reader.for_operation.side_effect = lambda refs: {'requirements': refs}
        trusted = Mock(return_value=dict(mount='secret', endpoint='https://vault.example', ca_pem='ca'))
        barriers = vault.ApplyBarriers(journal, manifest, route, trusted, [False])
        with patch.object(vault, 'wait_for_inputs', return_value=reader) as wait_for:
            with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_CONSUMER_BEFORE_PROVIDER'):
                barriers.prepare('applications:apply')
            barriers.complete('verify:vault')
            self.assertEqual([{'requirements': ['registry', 'application']}], barriers.prepare('applications:apply'))
            barriers.complete('applications:apply')
            self.assertEqual([{'requirements': ['application']}], barriers.prepare('applications:post-install'))
            barriers.complete('applications:post-install')
            self.assertEqual({}, barriers._inputs)
            wait_for.assert_called_once()
            trusted.assert_called_once_with('vault')
            reader.read_batch.assert_not_called()

    def test_disconnect_before_ack_keeps_accepted_continuation(self):
        with tempfile.TemporaryDirectory() as directory:
            socket_path = os.path.join(directory, 'resume.sock')
            _write(os.path.join(directory, 'manifest.json'), self.manifest)
            ready = threading.Event()
            journal = SimpleNamespace(
                directory=directory, run_id=self.binding['runId'],
                metadata=lambda: {'projectIdentity': 'project', 'planFingerprint': self.binding['planFingerprint'],
                                  'manifestDigest': self.binding['executionManifestDigest']},
                event=lambda *_a, **_kw: ready.set())
            continuation = dict(binding=self.binding, references=self.references, readerToken='fixture-reader')
            received = []
            with patch.object(vault, '_socket_path', return_value=socket_path), patch.object(
                    vault, 'ApplyInputs', return_value=continuation):
                thread = threading.Thread(target=lambda: received.append(vault.wait_for_inputs(journal, self.scope, [False], timeout=4)))
                thread.start()
                try:
                    self.assertTrue(ready.wait(2))
                    with socket.socket(socket.AF_UNIX) as connection:
                        connection.connect(socket_path)
                        connection.sendall(json.dumps(continuation).encode() + b'\n')
                        connection.shutdown(socket.SHUT_RDWR)
                finally:
                    thread.join(5)
            self.assertEqual([continuation], received)
            self.assertEqual('ACCEPTED', vault.accepted_binding(journal, self.binding)['status'])

    def test_resolve_start_reads_committed_attempt_and_never_launches(self):
        release = dict(bundleDigest=digest('release'), catalogDigest=digest('catalog'),
                       coreVersion='fixture', planningProtocol='fixture')
        attempt = dict(startAttemptId='a' * 32, projectIdentity='project',
                       projectRevision=self.binding['projectRevision'],
                       planFingerprint=self.binding['planFingerprint'],
                       executionManifestDigest=self.binding['executionManifestDigest'], runtimeRelease=release,
                       leaseId='b' * 32)
        metadata = {key: attempt[key] for key in ('projectIdentity', 'planFingerprint')}
        metadata.update(manifestDigest=attempt['executionManifestDigest'], runtimeRelease=release['bundleDigest'])
        with tempfile.TemporaryDirectory() as directory, patch.object(execution_protocol, 'owned', return_value=metadata):
            resolve = execution_protocol._resolve_vault_apply_start
            self.assertEqual('PENDING', resolve(attempt, directory, release['bundleDigest'])['status'])
            execution_secret_lease.attempt(directory, attempt['startAttemptId'],
                                           execution_protocol._start_attempt_binding(attempt), self.binding['runId'])
            self.assertEqual(self.binding['runId'], resolve(attempt, directory, release['bundleDigest'])['runId'])
            with self.assertRaisesRegex(LifecycleError, 'START_ATTEMPT_CONFLICT'):
                resolve(dict(attempt, leaseId='c' * 32), directory, release['bundleDigest'])

    @unittest.skipUnless(hasattr(os, 'memfd_create') and shutil.which('ansible-playbook') and shutil.which('openssl'),
                         'native Ansible and OpenSSL on Linux required')
    def test_native_ansible_reads_vault_and_preserves_file_fallback(self):
        requests = []
        token, secret = 'fixture-reader', 'fixture-value '
        request_path = '/v1/' + self.references['registry-password']

        class VaultHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                if self.path != request_path or self.headers.get('X-Vault-Token') != token:
                    self.send_error(403)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'data': {'data': {'value': secret}}}).encode())

            def log_message(self, *_):
                pass

        core = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            certificate, key = root / 'ca.pem', root / 'key.pem'
            subprocess.run(['openssl', 'req', '-new', '-x509', '-newkey', 'rsa:2048', '-nodes',
                            '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1',
                            '-keyout', str(key), '-out', str(certificate), '-days', '1'],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            fallback = root / 'standalone-password'
            fallback.write_text('standalone-fixture\n')
            playbook = root / 'play.json'
            playbook.write_text(json.dumps([
                {'import_playbook': str(core / 'playbooks/tasks/read-vault-apply-inputs.yml')},
                {'hosts': 'localhost', 'gather_facts': False, 'connection': 'local',
                 'vars': {'credential_sources': {'runtime:pg': str(fallback)}},
                 'tasks': [{'ansible.builtin.assert': {'that': [
                     "lookup('platform.core.runtime_credential', 'runtime:pg', credential_sources, "
                     "_platform_vault_secret_values | default({}), rstrip=false) == expected"]}, 'no_log': True}]}
            ]))
            command = ['ansible-playbook', '-i', 'localhost,', str(playbook)]
            env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(core / 'collections'))
            env.pop('PLATFORM_VAULT_APPLY_INPUTS_FD', None)
            with ThreadingHTTPServer(('127.0.0.1', 0), VaultHandler) as server:
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                tls.load_cert_chain(certificate, key)
                server.socket = tls.wrap_socket(server.socket, server_side=True)
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    scope = dict(self.scope, endpoint='https://127.0.0.1:%d' % server.server_port,
                                 ca_pem=certificate.read_text(),
                                 continuation=dict(binding=self.binding, references=self.references, readerToken=token))
                    with (vault.ansible_inputs([{'scope': scope, 'aliases': {'registry-password': 'runtime:pg'}}]) as fd,
                          vault.bootstrap_inputs({'ansible_password': 'fixture-ssh-password'}) as ssh_fd):
                        wrapped = [sys.executable, str(core / 'tools/run_with_runtime_credentials.py'),
                                   '--credentials-fd', str(ssh_fd), '--runtime-dir', str(root / 'unused-identity'),
                                   '--', *command]
                        result = subprocess.run(wrapped + ['--tags', 'all,platform_vault_inputs',
                            '-e', json.dumps({'expected': secret})],
                            cwd=root, env=dict(env, PLATFORM_VAULT_APPLY_INPUTS_FD=str(fd)), pass_fds=(fd, ssh_fd),
                            capture_output=True, text=True, timeout=30)
                finally:
                    server.shutdown()
                    thread.join(5)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertNotIn(token, result.stdout + result.stderr)
            self.assertNotIn(secret, result.stdout + result.stderr)
            self.assertFalse((root / 'unused-identity').exists())
            self.assertEqual([request_path], requests)
            standalone = subprocess.run(command + ['-e', json.dumps({'expected': 'standalone-fixture\n'})],
                cwd=root, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(0, standalone.returncode, standalone.stdout + standalone.stderr)
            self.assertNotIn('Чтение секретов Vault в памяти Ansible', standalone.stdout)

    def test_cleanup_proof_requires_terminal_status_and_inactive_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            _write(os.path.join(directory, 'manifest.json'), self.manifest)
            journal = SimpleNamespace(directory=directory, run_id=self.binding['runId'],
                metadata=lambda: {'projectIdentity': 'project', 'planFingerprint': self.binding['planFingerprint'],
                                  'manifestDigest': self.binding['executionManifestDigest'], 'unit': 'fixture'},
                status=lambda: {'state': 'CANCELLED'})
            with self.assertRaisesRegex(LifecycleError, 'VAULT_APPLY_STILL_ACTIVE'):
                vault.stopped_binding(journal, self.binding, lambda *_: True)
            self.assertEqual('STOPPED', vault.stopped_binding(journal, self.binding, lambda *_: False)['status'])
