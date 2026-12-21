"""Pinned Vault KV reads shared by Core admission and controller-side Ansible."""

import json
import re
import ssl
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener


class VaultApplyError(ValueError):
    """Stable error code, independent of HTTP response contents."""


_SEGMENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z')
_DIGEST = re.compile(r'sha256:[a-f0-9]{64}\Z')
_BINDING = frozenset(('runId', 'projectIdentity', 'projectRevision', 'planFingerprint',
                      'executionManifestDigest', 'providerDeployment'))
_LIMIT = 64 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _segment(value):
    return isinstance(value, str) and _SEGMENT.fullmatch(value) is not None


def reference_paths(binding, mount, requirements):
    if (not isinstance(binding, dict) or set(binding) != _BINDING
            or not all(_segment(binding[k]) for k in ('runId', 'projectIdentity', 'providerDeployment'))
            or not all(isinstance(binding[k], str) and _DIGEST.fullmatch(binding[k])
                       for k in ('projectRevision', 'planFingerprint', 'executionManifestDigest'))
            or not _segment(mount) or not isinstance(requirements, (list, tuple))
            or not 1 <= len(requirements) <= 512 or not all(_segment(key) for key in requirements)
            or len(set(requirements)) != len(requirements)):
        raise VaultApplyError('VAULT_APPLY_SCOPE_INVALID')
    prefix = '%s/data/platform-installer/inputs/%s/%s/' % (mount, binding['projectIdentity'], binding['runId'])
    return {key: prefix + key for key in requirements}


class ApplyInputs:
    def __init__(self, *, binding, mount, endpoint, ca_pem, requirements, continuation):
        self._paths = reference_paths(binding, mount, requirements)
        if (not isinstance(continuation, dict) or set(continuation) != {'binding', 'references', 'readerToken'}
                or continuation['binding'] != binding or continuation['references'] != self._paths):
            raise VaultApplyError('VAULT_APPLY_CONTINUATION_INVALID')
        token = continuation['readerToken']
        if not isinstance(token, str) or not 1 <= len(token) <= 4096 or not re.fullmatch(r'[!-~]+', token):
            raise VaultApplyError('VAULT_APPLY_CONTINUATION_INVALID')
        try:
            url = urlsplit(endpoint)
            if (url.scheme != 'https' or not url.hostname or url.username is not None
                    or url.path not in ('', '/') or url.query or url.fragment):
                raise ValueError()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_verify_locations(cadata=ca_pem)
        except (ValueError, TypeError, OSError):
            raise VaultApplyError('VAULT_APPLY_TLS_INVALID') from None
        self._base = endpoint.rstrip('/') + '/v1/'
        self._client = build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=context))
        self._token = token
        self._scope = dict(binding=binding, mount=mount, endpoint=endpoint, ca_pem=ca_pem)

    def _check_references(self, references):
        if (not isinstance(references, (list, tuple)) or not all(_segment(ref) for ref in references)
                or len(references) != len(set(references)) or not set(references) <= self._paths.keys()):
            raise VaultApplyError('VAULT_APPLY_SCOPE_INVALID')

    def for_operation(self, references):
        self._check_references(references)
        continuation = dict(binding=self._scope['binding'], readerToken=self._token,
                            references={ref: self._paths[ref] for ref in references})
        return dict(self._scope, requirements=list(references), continuation=continuation)

    def read_batch(self, references):
        self._check_references(references)
        result = {}
        for ref in references:
            request = Request(self._base + self._paths[ref], headers={'X-Vault-Token': self._token})
            try:
                with self._client.open(request, timeout=10) as response:
                    raw = response.read(_LIMIT + 1)
                    if response.status != 200 or len(raw) > _LIMIT:
                        raise ValueError()
                data = json.loads(raw)['data']['data']
                value = data['value']
                if set(data) != {'value'} or not isinstance(value, str) or not 1 <= len(value.encode('utf-8')) <= 4096:
                    raise ValueError()
            except (OSError, ValueError, KeyError, TypeError, URLError):
                raise VaultApplyError('VAULT_APPLY_SECRET_READ_FAILED') from None
            result[ref] = value
        return result
