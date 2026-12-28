#!/usr/bin/python
"""Preserve named users while locking infrastructure ACL writes with app hooks."""
import errno
import hashlib
import os
import re
import shlex
import stat
import tempfile

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.platform.redis.plugins.module_utils.application_acl import Client, ACLFailure, member_lock, private_info

DOCUMENTATION = r'''
module: acl_file
short_description: Preserve named ACL users during infrastructure reconciliation
description:
  - Shares the member lock with application hooks and saves only changed native ACL state.
  - Verify is read-only; default-user credential repair requires explicit overwrite_default.
options:
  directory: {type: path, required: true}
  listener: {type: str, choices: [redis, sentinel], required: true}
  phase: {type: str, choices: [prepare, save, verify], required: true}
  password: {type: str, required: true}
  username: {type: str, default: default}
  overwrite_default: {type: bool, default: false}
  address: {type: str}
  port: {type: int}
  timeout: {type: int, default: 15}
author: Platform Installer
'''


def checked_lines(content, password, overwrite=False, username='default'):
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    names, defaults = set(), []
    for line in lines:
        tokens = shlex.split(line)
        if len(tokens) < 3 or tokens[0] != 'user' or tokens[1] in names:
            raise ACLFailure('REDIS_ACL_CONTENT_INVALID')
        names.add(tokens[1])
        if any(token.startswith(('>', '<')) or (token.startswith('#') and not re.fullmatch(r'#[a-f0-9]{64}', token)) for token in tokens[2:]):
            raise ACLFailure('REDIS_ACL_CONTENT_INVALID')
        if tokens[1] == 'default' and username != 'default':
            if 'off' not in tokens[2:] or set(tokens[2:]) - {'off', 'sanitize-payload', 'resetkeys', 'resetchannels', '-@all', 'resetpass'}:
                raise ACLFailure('REDIS_ACL_STATE_MIGRATION_REQUIRED')
        if tokens[1] == username:
            hashes = [token for token in tokens[2:] if token.startswith('#')]
            flags = set(tokens[2:]) - set(hashes)
            if len(hashes) != 1 or flags - {'on', 'sanitize-payload', '~*', '&*', '+@all'} or not {'on', '~*', '&*', '+@all'} <= flags:
                raise ACLFailure('REDIS_ACL_CONTENT_INVALID')
            if not overwrite and hashes != ['#' + hashlib.sha256(password.encode()).hexdigest()]:
                raise ACLFailure('REDIS_ACL_STATE_MIGRATION_REQUIRED')
            defaults.append(line)
    if len(defaults) != 1 or 'default' not in names:
        raise ACLFailure('REDIS_ACL_CONTENT_INVALID' if username == 'default' else 'REDIS_ACL_STATE_MIGRATION_REQUIRED')
    return lines


def read_file(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, 'r', encoding='utf-8') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 1048576:
            raise ACLFailure('REDIS_ACL_PATH_UNSAFE')
        return stream.read(1048577)


def comparable(lines, username='default'):
    result = []
    for line in lines:
        tokens = shlex.split(line)
        if tokens[1] == 'default' and username != 'default':
            tokens = ['user', 'default', 'off']
        elif tokens[1] == username:
            # Redis adds this default flag on ACL SAVE; it does not change the
            # credential or unrestricted default-user permission policy.
            tokens = tokens[:2] + sorted(token for token in tokens[2:] if token != 'sanitize-payload')
        result.append(tuple(tokens))
    return sorted(result)


def main():
    module = AnsibleModule(argument_spec={
        'directory': {'type': 'path', 'required': True}, 'listener': {'choices': ['redis', 'sentinel'], 'required': True},
        'phase': {'choices': ['prepare', 'save', 'verify'], 'required': True},
        'password': {'type': 'str', 'no_log': True, 'required': True}, 'overwrite_default': {'type': 'bool', 'default': False},
        'username': {'type': 'str', 'default': 'default'},
        'address': {'type': 'str'}, 'port': {'type': 'int'}, 'timeout': {'type': 'int', 'default': 15}})
    args, client, changed = module.params, None, False
    stage = 'inputs'
    try:
        username = args['username']
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,62}', username):
            raise ACLFailure('REDIS_ACL_USERNAME_INVALID')
        directory = args['directory']
        stage = 'lock'
        with member_lock(directory, args['timeout']):
            stage = 'inspect'
            path = os.path.join(directory, args['listener'] + '.users.acl')
            exists = os.path.lexists(path)
            content = ''
            if exists:
                private_info(path)
                stage = 'read'
                content = read_file(path)
                stage = 'validate'
                checked_lines(content, args['password'], args['phase'] == 'prepare' and args['overwrite_default'], username)
            elif args['phase'] != 'prepare':
                raise ACLFailure('REDIS_ACL_FILE_INVALID')
            if args['phase'] == 'prepare':
                if not exists or args['overwrite_default']:
                    stage = 'compose'
                    admin = 'user ' + username + ' on #' + hashlib.sha256(args['password'].encode()).hexdigest() + ' ~* &* +@all'
                    for line in content.splitlines():
                        tokens = shlex.split(line)
                        if tokens and tokens[1] == username and '#' + hashlib.sha256(args['password'].encode()).hexdigest() in tokens:
                            admin = line
                    retained = [line for line in content.splitlines() if line.strip() and shlex.split(line)[1] not in {'default', username}]
                    disabled = ['user default off resetpass resetkeys resetchannels -@all'] if username != 'default' else []
                    proposed = '\n'.join(disabled + [admin] + retained) + '\n'
                    # ACL SAVE orders users itself and adds default-user flags.
                    # Keep that serialization when the effective ACL is unchanged.
                    if not exists or comparable(checked_lines(proposed, args['password'], username=username), username) != comparable(checked_lines(content, args['password'], True, username), username):
                        stage = 'create'
                        descriptor, temporary = tempfile.mkstemp(prefix='.users-acl-', dir=directory)
                        try:
                            stage = 'write'
                            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                                stream.write(proposed)
                                stream.flush()
                                stage = 'sync'
                                os.fsync(stream.fileno())
                            stage = 'replace'
                            os.replace(temporary, path)
                        finally:
                            if os.path.exists(temporary):
                                previous_stage, stage = stage, 'cleanup'
                                os.unlink(temporary)
                                stage = previous_stage
                        changed = True
                stage = 'unlock'
            else:
                client = Client(args['address'], args['port'], directory + '/pki/ca-chain.pem',
                                directory + '/pki/certificate.pem', directory + '/pki/private-key.pem', args['timeout'])
                if client.command('AUTH', username, args['password']) != 'OK':
                    raise ACLFailure('REDIS_ACL_LOGIN_FAILED')
                live = client.command('ACL', 'LIST')
                checked_lines('\n'.join(live), args['password'], username=username)
                if args['listener'] == 'redis' and client.command('CONFIG', 'GET', 'aclfile') != ['aclfile', path]:
                    raise ACLFailure('REDIS_ACL_CONFIGURATION_INVALID')
                if comparable(checked_lines(content, args['password'], username=username), username) != comparable(live, username):
                    if args['phase'] == 'verify':
                        raise ACLFailure('REDIS_ACL_PERSISTENCE_DRIFT')
                    if client.command('ACL', 'SAVE') != 'OK':
                        raise ACLFailure('REDIS_ACL_SAVE_FAILED')
                    private_info(path)
                    saved = checked_lines(read_file(path), args['password'], username=username)
                    if comparable(saved, username) != comparable(live, username):
                        raise ACLFailure('REDIS_ACL_PERSISTENCE_DRIFT')
                    changed = True
        module.exit_json(changed=changed)
    except Exception as error:
        if args['phase'] != 'prepare':
            if isinstance(error, ACLFailure):
                module.fail_json(msg=str(error))
            if isinstance(error, (OSError, ValueError, TypeError, KeyError)):
                module.fail_json(msg='REDIS_ACL_OPERATION_FAILED')
            raise
        # Do not serialize exception text, traceback, file names or arguments.
        number = error.errno if isinstance(error, OSError) else None
        code = {
            errno.EACCES: 'REDIS_ACL_PERMISSION_DENIED',
            errno.EPERM: 'REDIS_ACL_PERMISSION_DENIED',
            errno.EROFS: 'REDIS_ACL_READ_ONLY',
            errno.ENOSPC: 'REDIS_ACL_DISK_FULL',
            errno.EDQUOT: 'REDIS_ACL_DISK_FULL',
            errno.ENOENT: 'REDIS_ACL_PATH_MISSING',
            errno.ENOTDIR: 'REDIS_ACL_PATH_MISSING',
        }.get(number, 'REDIS_ACL_OPERATION_FAILED')
        if isinstance(error, ACLFailure):
            code = str(error)
        module.fail_json(msg=code, acl_stage=stage, acl_exception=type(error).__name__, acl_errno=number)
    finally:
        if client:
            client.close()


if __name__ == '__main__':
    main()
