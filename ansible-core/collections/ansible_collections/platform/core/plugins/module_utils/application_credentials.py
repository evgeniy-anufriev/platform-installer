"""Runtime credential input availability; no secret values returned."""
import os
import json
from pathlib import Path
from ansible.errors import AnsibleFilterError


def script_secret_inputs(bindings, files, values, account_batch=None):
    """Resolve named values on the controller, preserving the original text."""
    def read(ref):
        if ref in values:
            value = values[ref]
        else:
            protected_secret_files(files, [ref])
            value = Path(files[ref]).read_bytes().decode('utf-8')
        if not isinstance(value, str) or not value:
            raise ValueError()
        return value

    result = {}
    for name, ref in bindings.items():
        if account_batch and ref == account_batch['id']:
            result[name] = dict(accounts=account_batch['accounts'], passwords={
                item['id']: read(item['passwordRef']) for item in account_batch['requests']
            })
        else:
            result[name] = read(ref)
    return result


def script_command_args(argv, directory, secrets):
    args = dict(argv=argv, chdir=directory, expand_argument_vars=False)
    if secrets:
        args.update(stdin=json.dumps(secrets), stdin_add_newline=False)
    return args


def _mask_inputs(diagnostic, paths, values):
    # Read only on failure, before cleanup. Account batches contain individual passwords.
    private = set()
    pending = list(values)
    for path in paths:
        with open(path, 'rb') as stream:
            raw = stream.read().decode('utf-8')
        pending.append(raw)
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            for part in [item, *item.splitlines()]:
                if part:
                    private.update((part, json.dumps(part)[1:-1]))
            try:
                nested = json.loads(item)
            except ValueError:
                continue
            if isinstance(nested, (dict, list)):
                pending.append(nested)
    for secret in sorted(private, key=len, reverse=True):
        for key in ('stdout', 'stderr', 'msg'):
            if key in diagnostic:
                diagnostic[key] = diagnostic[key].replace(secret, '[REDACTED]')


def script_failure(result, secret_paths=(), secret_values=()):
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
    try:
        _mask_inputs(diagnostic, secret_paths, secret_values)
    except (OSError, ValueError, TypeError, RecursionError):
        for key in ('stdout', 'stderr', 'msg'):
            diagnostic.pop(key, None)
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
