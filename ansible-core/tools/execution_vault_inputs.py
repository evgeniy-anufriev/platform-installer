"""Verify and read KV v2 inputs for an approved Apply barrier.

The trusted run supplies the binding, endpoint, CA, mount and requirement ids.
A continuation supplies only exact paths and an expiring read credential.
No token or secret is written by this module.
"""
import json
import hashlib
import fcntl
from contextlib import contextmanager
import os
import re
import socket
import stat
import ssl
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener
import time

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'collections'))
from ansible_collections.platform.core.plugins.module_utils.vault_apply_inputs import (
    ApplyInputs as _ApplyInputs, VaultApplyError, _NoRedirect, reference_paths as _reference_paths,
)

from execution_lifecycle import LifecycleError, TERMINAL, _read, _write, digest


_SEGMENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z')
_BINDING = frozenset(('runId', 'projectIdentity', 'projectRevision', 'planFingerprint',
                      'executionManifestDigest', 'providerDeployment'))
_LIMIT = 64 * 1024
CONTINUE_VERSION = 'platform.installer/vault-apply-continuation/v1alpha1'

@contextmanager
def sealed_json(payload, name, maximum):
    """Pass a bounded JSON object through a sealed inherited descriptor."""
    data = json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode()
    if len(data) > maximum:
        raise LifecycleError('VAULT_APPLY_SCOPE_INVALID')
    try:
        fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    except (AttributeError, OSError):
        raise LifecycleError('EXECUTION_MEMORY_FILE_UNAVAILABLE') from None
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)
        stream.flush()
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                    fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
        yield fd



def ansible_inputs(groups):
    return sealed_json(groups, 'installer-vault-reader', 512 * 1024)


def bootstrap_inputs(credentials):
    return sealed_json(credentials, 'installer-bootstrap-inputs', 1024 * 1024)


def _segment(value):
    return isinstance(value, str) and _SEGMENT.fullmatch(value) is not None


def reference_paths(binding, mount, requirements):
    try:
        return _reference_paths(binding, mount, requirements)
    except VaultApplyError as error:
        raise LifecycleError(str(error)) from None


class ApplyInputs(_ApplyInputs):
    def __init__(self, **scope):
        try:
            super().__init__(**scope)
        except VaultApplyError as error:
            raise LifecycleError(str(error)) from None


def _socket_path(journal):
    root = '/run/platform-vault-%d' % os.geteuid()
    try:
        os.mkdir(root, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(root)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise LifecycleError('VAULT_APPLY_SOCKET_INVALID')
    key = hashlib.sha256(os.fsencode(journal.root) + b'\0' + journal.run_id.encode()).hexdigest()[:32]
    return os.path.join(root, key + '.sock')


def _receive(connection):
    with connection.makefile('rb') as stream:
        raw = stream.readline(_LIMIT + 1)
    if len(raw) > _LIMIT or not raw.endswith(b'\n'):
        raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
    return json.loads(raw)


def wait_for_inputs(journal, scope, stopped, timeout=300):
    """Wait for one confirmed continuation. Tokens stay in local socket buffers and RAM."""
    path = _socket_path(journal)
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX) as server:
        try:
            server.bind(path)
        except OSError:
            raise LifecycleError('VAULT_APPLY_SOCKET_INVALID') from None
        try:
            server.listen(2)
            journal.event('DIAGNOSTIC', 'RUNNING', 'diagnostic: VAULT_APPLY_INPUTS_REQUIRED',
                          serviceDeployment=scope['binding']['providerDeployment'])
            server.settimeout(0.5)
            while not stopped[0] and time.monotonic() < deadline:
                try:
                    connection, _ = server.accept()
                except socket.timeout:
                    continue
                with connection:
                    connection.settimeout(min(2, max(0.1, deadline - time.monotonic())))
                    try:
                        continuation = _receive(connection)
                        if isinstance(continuation, dict) and set(continuation) == {'describe'}:
                            if continuation['describe'] != scope['binding']:
                                raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
                            description = dict(status='WAITING', binding=scope['binding'],
                                               mount=scope['mount'], endpoint=scope['endpoint'],
                                               caPEM=scope['ca_pem'], requirements=sorted(scope['requirements']))
                            payload = json.dumps(description, ensure_ascii=True, separators=(',', ':')).encode()
                            if len(payload) >= _LIMIT:
                                raise LifecycleError('VAULT_APPLY_SCOPE_INVALID')
                            connection.sendall(payload + b'\n')
                            continue
                        inputs = ApplyInputs(continuation=continuation, **scope)
                    except (OSError, ValueError):
                        try:
                            connection.sendall(b'REJECTED\n')
                        except OSError:
                            pass
                        continue
                    try:
                        _write(_receipt_path(journal, scope['binding']), scope['binding'])
                        connection.sendall(b'ACCEPTED\n')
                    except OSError:
                        # The accepted reader remains usable despite a lost SSH reply.
                        if not _has_receipt(journal, scope['binding']):
                            raise
                    return inputs
        finally:
            os.unlink(path)
    if stopped[0]:
        return None
    raise LifecycleError('VAULT_APPLY_CONTINUATION_TIMEOUT')


def check_binding(journal, binding):
    metadata = journal.metadata()
    manifest = _read(os.path.join(journal.directory, 'manifest.json'))
    if (not isinstance(binding, dict) or set(binding) != _BINDING or not _segment(binding.get('providerDeployment'))
            or binding.get('runId') != journal.run_id
            or binding.get('projectIdentity') != metadata.get('projectIdentity')
            or digest(manifest) != metadata.get('manifestDigest')
            or binding.get('projectRevision') != manifest.get('projectRevision')
            or binding.get('planFingerprint') != metadata.get('planFingerprint')
            or binding.get('executionManifestDigest') != metadata.get('manifestDigest')):
        raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
    return metadata


def _receipt_path(journal, binding):
    return os.path.join(journal.directory, '.vault-apply-accepted-' + digest(binding).split(':')[1] + '.json')


def _has_receipt(journal, binding):
    try:
        return _read(_receipt_path(journal, binding)) == binding
    except FileNotFoundError:
        return False


def accepted_binding(journal, binding):
    check_binding(journal, binding)
    return {'status': 'ACCEPTED' if _has_receipt(journal, binding) else 'PENDING', 'binding': binding}


def stopped_binding(journal, binding, unit_active):
    metadata = check_binding(journal, binding)
    if journal.status().get('state') not in TERMINAL - {'CORRUPT_ORPHANED'} or unit_active(metadata['unit'], metadata):
        raise LifecycleError('VAULT_APPLY_STILL_ACTIVE')
    return {'status': 'STOPPED', 'binding': binding}


def describe_cleanup(journal, binding, unit_active):
    stopped_binding(journal, binding, unit_active)
    manifest = _read(os.path.join(journal.directory, 'manifest.json'))
    config = validated_routing(manifest)
    provider = binding['providerDeployment']
    if not config or provider not in config['providers']:
        raise LifecycleError('VAULT_APPLY_SCOPE_INVALID')
    trust = verified_provider_trust(journal, manifest, provider)
    references = config['providers'][provider]['references']
    return dict(status='STOPPED', binding=binding, mount=trust['mount'], endpoint=trust['endpoint'],
                caPEM=trust['ca_pem'], requirements=sorted(references),
                purposes={ref: item['purpose'] for ref, item in references.items()})


def _socket_request(journal, binding, body, read_limit):
    check_binding(journal, binding)
    payload = json.dumps(body, ensure_ascii=True, separators=(',', ':')).encode() + b'\n'
    if len(payload) > _LIMIT:
        raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
    try:
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(5)
            connection.connect(_socket_path(journal))
            connection.sendall(payload)
            with connection.makefile('rb') as stream:
                return stream.readline(read_limit)
    except OSError:
        raise LifecycleError('VAULT_APPLY_BARRIER_NOT_READY') from None


def describe_apply(journal, binding):
    payload = _socket_request(journal, binding, {'describe': binding}, _LIMIT)
    if not payload.endswith(b'\n') or payload == b'REJECTED\n':
        raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
    try:
        description = json.loads(payload)
        if description.get('binding') != binding or description.get('status') != 'WAITING':
            raise ValueError()
    except (AttributeError, ValueError):
        raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID') from None
    return description


def continue_apply(journal, continuation):
    binding = continuation.get('binding') if isinstance(continuation, dict) else None
    if _socket_request(journal, binding, continuation, 16) != b'ACCEPTED\n':
        raise LifecycleError('VAULT_APPLY_CONTINUATION_INVALID')
    return {'status': 'ACCEPTED', 'runId': journal.run_id}


def validated_routing(manifest):
    config = manifest.get('vaultApply')
    if config is None:
        return None
    if (not isinstance(config, dict) or set(config) != {'providers', 'pemOnly'}
            or type(config['pemOnly']) is not bool or not isinstance(config['providers'], dict)
            or len(config['providers']) > 16):
        raise LifecycleError('VAULT_APPLY_SCOPE_INVALID')
    from ansible_collections.platform.core.plugins.module_utils.vault_apply_routing import plan_vault_apply
    snapshot = {'serviceDeployments': {key: {'serviceType': 'vault'} for key in config['providers']}}
    try:
        rederived = plan_vault_apply(snapshot, manifest)['providers']
        for provider, route in config['providers'].items():
            if (not _segment(provider) or set(route) != {'gateAfter', 'references', 'trust', 'adminReference'}
                    or type(route['trust']) is not list or not 1 <= len(route['trust']) <= 16
                    or not isinstance(route['adminReference'], str)):
                raise ValueError()
            expected = rederived[provider]
            if any(route[key] != expected[key] for key in ('gateAfter', 'references')):
                raise ValueError()
            admin = next((item['requirementRef'] for item in manifest.get('applicationSecretRequirements', [])
                          if item['purpose'] == 'APPLICATION_VAULT_ADMIN_TOKEN'
                          and item['providerDeployment'] == provider and item.get('source') == 'RUNTIME_INPUT'), '')
            if route['adminReference'] != admin:
                raise ValueError()
            for candidate in route['trust']:
                if (set(candidate) != {'endpoint', 'authorityId'} or not _segment(candidate['authorityId'])
                        or not re.fullmatch(r'https://[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}:[0-9]{1,5}', candidate['endpoint'])):
                    raise ValueError()
        if config['pemOnly'] != any(item['operationId'] == 'pki:stores' for item in manifest['operations']):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise LifecycleError('VAULT_APPLY_SCOPE_INVALID') from None
    return config


def routed_references(config):
    if config is None:
        return set()
    return {ref for route in config['providers'].values() for ref in route['references']}


def _provider_ca(journal, manifest, candidate):
    path = Path(journal.root, 'pki', manifest['projectIdentity'], 'authorities',
                candidate['authorityId'], 'ca.crt')
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022 or not 1 <= info.st_size <= 32768):
            raise ValueError('VAULT_APPLY_TRUST_UNAVAILABLE')
        return stream.read(32769).decode('ascii')


def preview_health_targets(journal, manifest):
    """Return only the current project's resolved endpoints and public CA certificates."""
    routes = manifest["vaultApply"]["providers"]
    if len(routes) > 16 or sum(len(route["trust"]) for route in routes.values()) > 16:
        return {}
    providers = {}
    for provider, route in routes.items():
        targets = []
        for candidate in route["trust"]:
            try:
                targets.append(dict(endpoint=candidate["endpoint"], caPem=_provider_ca(journal, manifest, candidate)))
            except (OSError, ValueError):
                continue
        providers[provider] = targets
    return providers


def verified_provider_trust(journal, manifest, provider):
    """Probe only exact manifest endpoints with an existing managed CA and no token."""
    route = manifest['vaultApply']['providers'][provider]
    for candidate in route['trust']:
        try:
            ca = _provider_ca(journal, manifest, candidate)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_verify_locations(cadata=ca)
            client = build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=context))
            endpoint = candidate['endpoint']
            with client.open(Request(endpoint + '/v1/sys/health'), timeout=5) as response:
                health = json.loads(response.read(8193))
                if (response.status == 200 and health.get('initialized') is True
                        and health.get('sealed') is False and health.get('standby') is False):
                    return dict(endpoint=endpoint, mount='secret', ca_pem=ca)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    raise LifecycleError('VAULT_APPLY_PROVIDER_NOT_READY')


class ApplyBarriers:
    """Keep the per-provider reader in memory through its last planned consumer."""

    def __init__(self, journal, manifest, routing, provider_trust, stopped):
        self._journal = journal
        self._manifest = manifest
        self._routing = routing
        self._provider_trust = provider_trust
        self._stopped = stopped
        self._completed = set()
        self._inputs = {}

    def routed_references(self):
        return {reference for provider in self._routing['providers'].values()
                for reference in provider['references']}

    def prepare(self, operation_id):
        """Return references and reader credentials scoped to one operation."""
        scopes = []
        for provider_id, provider in self._routing['providers'].items():
            references = [ref for ref, spec in provider['references'].items()
                          if operation_id in spec['consumers']]
            if not references:
                continue
            if provider['gateAfter'] is not None and provider['gateAfter'] not in self._completed:
                raise LifecycleError('VAULT_APPLY_CONSUMER_BEFORE_PROVIDER')
            inputs = self._inputs.get(provider_id)
            if inputs is None:
                # This callback resolves fixed service TLS authority and must
                # verify readiness, including for Vault skipped in this Apply.
                trust = self._provider_trust(provider_id)
                binding = dict(runId=self._journal.run_id, projectIdentity=self._manifest['projectIdentity'],
                               projectRevision=self._manifest['projectRevision'],
                               planFingerprint=self._manifest['planFingerprint'],
                               executionManifestDigest=digest(self._manifest), providerDeployment=provider_id)
                inputs = wait_for_inputs(self._journal, dict(trust, binding=binding,
                                         requirements=list(provider['references'])), self._stopped)
                if inputs is None:
                    return None
                self._inputs[provider_id] = inputs
            scopes.append(inputs.for_operation(references))
        return scopes

    def complete(self, operation_id):
        self._completed.add(operation_id)
        for provider_id in list(self._inputs):
            provider = self._routing['providers'][provider_id]
            remaining = {id_ for item in provider['references'].values() for id_ in item['consumers']}
            if remaining <= self._completed:
                del self._inputs[provider_id]
