"""Exercise the real Core continuation and Ansible reader against the Go QA Vault."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace

CORE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CORE / 'tools'))

from execution_lifecycle import _write, digest
import execution_vault_inputs as vault


def main():
    request = json.load(sys.stdin)
    continuation = request['continuation']
    binding = continuation['binding']
    manifest = request['manifest']
    if digest(manifest) != binding['executionManifestDigest']:
        raise ValueError('fixture manifest mismatch')
    with tempfile.TemporaryDirectory(prefix='platform-vault-reader-') as directory:
        root = Path(directory)
        _write(str(root / 'manifest.json'), manifest)
        ready = threading.Event()
        journal = SimpleNamespace(
            root=str(root), directory=str(root), run_id=binding['runId'],
            metadata=lambda: {'projectIdentity': binding['projectIdentity'],
                              'planFingerprint': binding['planFingerprint'],
                              'manifestDigest': binding['executionManifestDigest']},
            event=lambda *_a, **_kw: ready.set(),
        )
        ca = root / 'pki/fixture/authorities/fixture-ca/ca.crt'
        ca.parent.mkdir(parents=True)
        ca.write_text(request['caPEM'], encoding='ascii')
        ca.chmod(0o644)
        trust = vault.verified_provider_trust(journal, manifest, binding['providerDeployment'])
        expected = {'postgres-admin': 'fixture-postgres', 'registry-password': 'fixture-registry',
                    'pkcs12': 'fixture-keystore', 'application-password': 'fixture-application'}
        aliases = {ref: 'runtime:' + ref for ref in expected}
        scope = dict(trust, binding=binding, requirements=list(expected))
        accepted = []

        def wait():
            accepted.append(vault.wait_for_inputs(journal, scope, [False], timeout=10))

        thread = threading.Thread(target=wait)
        thread.start()
        try:
            if not ready.wait(5):
                raise ValueError('Core continuation socket unavailable')
            if vault.accepted_binding(journal, binding)['status'] != 'PENDING':
                raise ValueError('unexpected acceptance before continuation')
            vault.continue_apply(journal, continuation)
        finally:
            thread.join(12)
        if not accepted or accepted[0] is None or vault.accepted_binding(journal, binding)['status'] != 'ACCEPTED':
            raise ValueError('Core did not accept the references')
        playbook = root / 'read-vault.json'
        playbook.write_text(json.dumps([
            {'import_playbook': str(CORE / 'playbooks/tasks/read-vault-apply-inputs.yml')},
            {'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
             'tasks': [{'ansible.builtin.assert': {'that': [
                 f'_platform_vault_secret_values[{aliases[ref]!r}] == {value!r}'
                 for ref, value in expected.items()
             ]}, 'no_log': True}]}
        ]))
        groups = [dict(scope=accepted[0].for_operation(scope['requirements']), aliases=aliases)]
        with vault.ansible_inputs(groups) as fd:
            env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(CORE / 'collections'),
                       PLATFORM_VAULT_APPLY_INPUTS_FD=str(fd))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook),
                                     '--tags', 'all,platform_vault_inputs'],
                                    cwd=root, env=env, pass_fds=(fd,), capture_output=True, timeout=30)
        output = result.stdout + result.stderr
        token = continuation['readerToken'].encode()
        if result.returncode or token in output or any(value.encode() in output for value in expected.values()):
            raise ValueError('Ansible failed to read or redact the approved values')
        if any(token in path.read_bytes() for path in root.glob('*.json')):
            raise ValueError('Core persisted the reader token')


if __name__ == '__main__':
    main()
