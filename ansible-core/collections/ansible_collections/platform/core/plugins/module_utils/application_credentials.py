"""Runtime credential input availability; no secret values returned."""
import os
import json
from ansible.errors import AnsibleFilterError


def script_failure(result):
    """Return the failing script's original output alongside existing diagnostics."""
    rc = result.get('rc')
    raw = result.get('stdout', '')
    try:
        value = json.loads(raw) if isinstance(raw, str) and len(raw) <= 2048 else {}
    except (ValueError, TypeError, RecursionError):
        value = {}
    if rc == 0 and isinstance(value, dict) and value.get('status') == 'ok' and value.get('changed') in (True, False):
        return {}
    diagnostic = {'code': 'APPLICATION_SCRIPT_RESULT_INVALID' if rc == 0 else 'APPLICATION_SCRIPT_EXECUTION_FAILED'}
    if type(rc) is int and -255 <= rc <= 65535:
        diagnostic['rc'] = rc
    if isinstance(value, dict) and value.get('status') == 'error':
        for key, maximum in (('step', 65535), ('http_status', 599), ('curl_exit', 255)):
            item = value.get(key)
            if type(item) is int and 0 <= item <= maximum:
                diagnostic[key] = item
    for key in ('stdout', 'stderr', 'msg'):
        output = result.get(key)
        if isinstance(output, str) and output:
            diagnostic[key] = output
    return diagnostic


def protected_secret_files(files, refs, runtime_root=None, maximum=None):
    """Require readable, nonempty regular files for explicitly bound references."""
    try:
        for ref in set(refs):
            path = files[ref]
            if not os.path.isfile(path):
                raise ValueError()
            with open(path, 'rb') as stream:
                if not stream.read(1):
                    raise ValueError()
        return True
    except (ValueError, OSError, KeyError, TypeError):
        raise AnsibleFilterError('APPLICATION_PROVIDER_SECRET_FILE_INVALID')
