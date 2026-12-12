#!/usr/bin/python
"""Private bind files for the actual rootless container UID, without secret output."""
import os
import base64
import hashlib
import json
import pwd
import re
import secrets
import stat
import tempfile
from contextlib import ExitStack, contextmanager
from ansible.module_utils.basic import AnsibleModule


def read_map(path):
    with open(path, encoding='ascii') as stream:
        return [list(map(int, line.split())) for line in stream]


def mapped(path, identity):
    return map_identity(read_map(path), identity)


def map_identity(rows, identity):
    for inside, outside, length in rows:
        if inside <= identity < inside+length:
            return outside+identity-inside
    raise ValueError()


def custody(path, owners, directory=False):
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or info.st_uid not in owners or info.st_mode & 0o022:
        raise ValueError()
    if directory and not stat.S_ISDIR(info.st_mode):
        raise ValueError()
    return info


def write(path, content, uid, gid, exact_mode=False):
    if os.path.lexists(path):
        info = custody(path, {uid})
        if not stat.S_ISREG(info.st_mode) or (not exact_mode and info.st_mode & 0o077):
            raise ValueError()
        with open(path, 'rb') as stream:
            if stream.read() == content and (not exact_mode or stat.S_IMODE(info.st_mode) == 0o600):
                return False
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        os.fchmod(fd, 0o600)
        os.fchown(fd, uid, gid)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return True


def relative_parts(path):
    if not isinstance(path, str) or '\x00' in path or any(part in ('', '.', '..') for part in path.split('/')):
        raise ValueError()
    return tuple(path.split('/'))


@contextmanager
def open_directory(parent, name):
    descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def prune_config(parent, prefix, allowed, opaque, check_mode, changed):
    with os.scandir(parent) as entries:
        for entry in entries:
            path = prefix + (entry.name,)
            if path in allowed:
                if entry.is_dir(follow_symlinks=False) and path not in opaque:
                    with open_directory(parent, entry.name) as child:
                        prune_config(child, path, allowed, opaque, check_mode, changed)
                continue
            changed.append(path)
            if check_mode:
                continue
            if entry.is_dir(follow_symlinks=False):
                with open_directory(parent, entry.name) as child:
                    if os.fstat(child).st_dev != os.fstat(parent).st_dev:
                        raise ValueError()
                    prune_config(child, path, (), (), False, changed)
                os.rmdir(entry.name, dir_fd=parent)
            else:
                os.unlink(entry.name, dir_fd=parent)


def reconcile_config_layout(account_name, root, layout, check_mode=False):
    account = pwd.getpwnam(account_name)
    if not isinstance(root, str) or not root.startswith('/'):
        raise ValueError()
    parts = relative_parts(root[1:])
    modes, scopes = {(): 0o700}, set()
    archives = {relative_parts(path) for path in layout['archives']}
    files = {relative_parts(path) for path in layout['files']}
    for path in sorted(files | archives):
        modes[path[:-1]] = 0o700
    for directory in layout['directories']:
        path = relative_parts(directory['destination'])
        scopes.add(path)
        mode = int(directory.get('directory_mode', '0755'), 8)
        if mode not in (0o700, 0o750, 0o755):
            raise ValueError()
        for relative in directory['subdirectories']:
            child = relative_parts(relative)
            if len(child) <= len(path) or child[:len(path)] != path:
                raise ValueError()
            modes[child] = mode
        modes[path] = mode
        for member in directory['members']:
            child = relative_parts(member['destination'])
            if len(child) <= len(path) or child[:len(path)] != path:
                raise ValueError()
            files.add(child)
            for length in range(len(path) + 1, len(child)):
                modes.setdefault(child[:length], mode)
    for path in list(modes):
        for length in range(1, len(path)):
            modes.setdefault(path[:length], None)
    if (archives | files) & modes.keys() or archives & files:
        raise ValueError()
    allowed = modes.keys() | files | archives
    children = {}
    config = parts + ('config',)
    for relative, mode in modes.items():
        path = config + relative
        for length in range(1, len(path) + 1):
            children.setdefault(path[:length - 1], {}).setdefault(path[length - 1], None)
        children[path[:-1]][path[-1]] = mode
    changed, removed = [], []

    def reconcile(parent, path, name, mode):
        owned = len(path) >= len(parts)
        try:
            info = None if parent is None else os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            info = None
        if info is None:
            if not owned:
                raise ValueError()
            if check_mode:
                if len(path) >= len(config):
                    changed.append('/' + '/'.join(path))
                for child, child_mode in children.get(path, {}).items():
                    reconcile(None, path + (child,), child, child_mode)
                return
            os.mkdir(name, 0o700, dir_fd=parent)
        with open_directory(parent, name) as descriptor:
            current = os.fstat(descriptor)
            if owned:
                if info is None:
                    os.fchown(descriptor, account.pw_uid, -1)
                elif current.st_uid != account.pw_uid or (mode is None and current.st_mode & 0o022):
                    raise ValueError()
                if mode is not None and stat.S_IMODE(current.st_mode) != mode and not check_mode:
                    os.fchmod(descriptor, mode)
                if len(path) >= len(config) and (info is None or
                        mode is not None and stat.S_IMODE(current.st_mode) != mode):
                    changed.append('/' + '/'.join(path))
            for child, child_mode in children.get(path, {}).items():
                reconcile(descriptor, path + (child,), child, child_mode)

    with open_directory(None, '/') as parent:
        reconcile(parent, parts[:1], parts[0], None)
        for scope in sorted(scopes):
            if any(scope[:length] in scopes for length in range(1, len(scope))):
                continue
            with ExitStack() as directories:
                descriptor = parent
                try:
                    for name in config + scope:
                        descriptor = directories.enter_context(open_directory(descriptor, name))
                except FileNotFoundError:
                    if check_mode:
                        continue
                    raise
                prune_config(descriptor, scope, allowed, files | archives, check_mode, removed)
    return sorted(changed + [root + '/config/' + '/'.join(path) for path in removed])


def write_configs(account_name, root, files, check_mode=False):
    """Install the preflight bytes in one module call, with guarded atomic writes."""
    account = pwd.getpwnam(account_name)
    if not os.path.isabs(root) or root == '/' or os.path.realpath(root) != root:
        raise ValueError()
    current = root
    boundary = account.pw_dir if root.startswith(account.pw_dir + '/') else '/'
    while current != boundary:
        if os.path.lexists(current):
            if current == root or boundary == account.pw_dir:
                custody(current, {account.pw_uid}, directory=True)
            else:
                info = os.lstat(current)
                if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
                    raise ValueError()
        elif not check_mode:
            raise ValueError()
        current = os.path.dirname(current)
    prepared, destinations = [], set()
    for item in files:
        relative = '/'.join(relative_parts(item['destination']))
        if relative in destinations:
            raise ValueError()
        destinations.add(relative)
        raw = (base64.b64decode(item['content'], validate=True) if item.get('encoding') == 'base64'
               else item['content'].encode('utf-8'))
        if hashlib.sha256(raw).hexdigest() != item['sha256']:
            raise ValueError()
        mode = int(item.get('mode', '0644'), 8)
        if mode & ~0o777 or mode & 0o022:
            raise ValueError()
        prepared.append((relative, raw, mode))
    changed = []
    for relative, raw, mode in prepared:
        path = root + '/config/' + relative
        if check_mode and not os.path.exists(os.path.dirname(path)):
            if os.path.realpath(os.path.dirname(path)) != os.path.dirname(path):
                raise ValueError()
            changed.append(path)
            continue
        parts = (root + '/config/' + relative).split('/')[1:]
        parent = os.open('/', os.O_DIRECTORY | os.O_NOFOLLOW)
        gid = account.pw_gid
        try:
            for part in parts[:-1]:
                child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
            if os.fstat(parent).st_uid != account.pw_uid:
                raise ValueError()
            try:
                fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            except FileNotFoundError:
                same = False
            else:
                with os.fdopen(fd, 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != account.pw_uid:
                        raise ValueError()
                    gid = info.st_gid
                    same = (stat.S_IMODE(info.st_mode) == mode and stream.read() == raw)
            if same:
                continue
            changed.append(root + '/config/' + relative)
            if check_mode:
                continue
            temporary = '.platform-config-' + secrets.token_hex(16)
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=parent)
                with os.fdopen(fd, 'wb') as stream:
                    os.fchown(stream.fileno(), account.pw_uid, gid)
                    stream.write(raw)
                    stream.flush()
                    os.fchmod(stream.fileno(), mode)
                    os.fsync(stream.fileno())
                os.replace(temporary, parts[-1], src_dir_fd=parent, dst_dir_fd=parent)
            finally:
                try:
                    os.unlink(temporary, dir_fd=parent)
                except FileNotFoundError:
                    pass
        finally:
            os.close(parent)
    return changed


def inspect_identity(args, accounts):
    name = args['account']
    if name not in accounts:
        account = pwd.getpwnam(name)
        with open('/run/user/%s/docker.pid' % account.pw_uid, encoding='ascii') as stream:
            pid = int(stream.read().strip())
        uid_map = read_map('/proc/%s/uid_map' % pid)
        gid_map = read_map('/proc/%s/gid_map' % pid)
        if map_identity(uid_map, 0) != account.pw_uid:
            raise ValueError()
        accounts[name] = account, uid_map, gid_map
    account, uid_map, gid_map = accounts[name]
    if not re.fullmatch(r'[0-9]+:[0-9]+', args['user']):
        raise ValueError()
    inside_uid, inside_gid = map(int, args['user'].split(':'))
    uid = map_identity(uid_map, inside_uid)
    gid = map_identity(gid_map, inside_gid)
    root = args['instance_path']
    if not root.startswith(account.pw_dir+'/') or os.path.realpath(root) != root:
        raise ValueError()
    current = root
    while current != account.pw_dir:
        if os.path.lexists(current):
            custody(current, {account.pw_uid}, directory=True)
        current = os.path.dirname(current)
    payloads = {}
    if args['agent_required'] or args['agent'] or args['role_id'] or args['ca']:
        payloads['vault'] = {'role-id': args['role_id'].encode(), 'agent.hcl': args['agent'].encode(), 'ca.pem': args['ca'].encode()}
    if args['pki_plans']:
        if len(args['pki_plans']) != 1:
            raise ValueError()
        plan = args['pki_plans'][0]
        source = plan['targetDirectory']
        if not source.startswith('/etc/platform-installer/pki/') or os.path.realpath(source) != source:
            raise ValueError()
        payloads['pki'] = {}
        for name in ('keystore.p12', 'truststore.p12', 'ca-chain.pem', 'certificate.pem', 'private-key.pem'):
            path = source+'/'+name
            info = custody(path, {0})
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1048576:
                raise ValueError()
            with open(path, 'rb') as stream:
                payloads['pki'][name] = stream.read(1048577)
    for name, contents in payloads.items():
        directory = root+'/'+name
        if os.path.lexists(directory):
            info = custody(directory, {uid}, directory=True)
            if info.st_mode & 0o077:
                raise ValueError()
            for filename in contents:
                path = directory+'/'+filename
                if os.path.lexists(path):
                    info = custody(path, {uid})
                    if info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
                        raise ValueError()
    return uid, gid, payloads


def deliver_identity(args, accounts, check_mode=False):
    uid, gid, payloads = inspect_identity(args, accounts)
    if args['preflight'] or check_mode:
        return uid, gid, []
    changed_volumes = []
    for name, contents in payloads.items():
        volume_changed = False
        directory = args['instance_path']+'/'+name
        if not os.path.exists(directory):
            os.mkdir(directory, 0o700)
            os.chown(directory, uid, gid)
            volume_changed = True
        for filename, content in contents.items():
            if not content:
                raise ValueError()
            volume_changed = write(directory+'/'+filename, content, uid, gid) or volume_changed
        if volume_changed:
            changed_volumes.append(directory)
    return uid, gid, changed_volumes


def prepare_instance(job, inherited, accounts, check_mode=False):
    root, name = job['instancePath'], job['account']
    if os.path.realpath(root) != root:
        raise ValueError()
    account = pwd.getpwnam(name)
    owner = dict(project=job['projectId'], library=job['libraryId'], instance=job['instanceId'], host=job['hostId'])
    marker = root + '/.owner.json'
    if os.path.lexists(marker):
        custody(marker, {account.pw_uid})
        with os.fdopen(os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or json.loads(stream.read(8193)) != owner:
                raise ValueError()
    paths = reconcile_config_layout(name, root, dict(
        files=[item['destination'] for item in job['configs']],
        directories=job['directoryConfigs'], archives=[item['destination'] for item in job['archiveConfigs']]), check_mode)
    # The ownership marker is published before any configuration file.
    metadata_changed = False
    if not check_mode:
        gid = os.stat(root).st_gid
        metadata_changed = write(marker, json.dumps(owner, sort_keys=True).encode(), account.pw_uid, gid, exact_mode=True)
    paths.extend(write_configs(name, root, job['configContents'], check_mode))
    if not check_mode:
        metadata_changed |= write(root+'/compose.yml', job['composeContent'].encode(), account.pw_uid, gid, exact_mode=True)
    if job.get('agentTemplate') or job.get('pkiPlans'):
        _, _, volumes = deliver_identity(dict(inherited, **job['identity_inputs']), accounts, check_mode)
        paths.extend(volumes)
    return metadata_changed, paths


def main():
    module = AnsibleModule(argument_spec=dict(account=dict(), user=dict(default='0:0'),
        instance_path=dict(), role_id=dict(default='', no_log=True), ca=dict(default=''),
        agent=dict(default=''), agent_required=dict(type='bool', default=False),
        pki_plans=dict(type='list', elements='dict', default=[]), preflight=dict(type='bool', default=False),
        placements=dict(type='list', elements='dict'), config_files=dict(type='list', elements='dict'),
        config_layout=dict(type='dict'), prepare_instances=dict(type='list', elements='dict', no_log=True)),
        supports_check_mode=True)
    try:
        args = module.params
        if args['prepare_instances'] is not None:
            changed, paths, accounts = False, {}, {}
            for index, job in enumerate(args['prepare_instances']):
                try:
                    metadata, edited = prepare_instance(job, args, accounts, module.check_mode)
                except (ValueError, KeyError, OSError, TypeError):
                    module.fail_json(msg='APPLICATION_INSTANCE_PREPARATION_FAILED', placement_index=index)
                changed |= bool(metadata or edited)
                paths[job['instanceId']] = edited
            module.exit_json(changed=changed, changed_paths=paths)
        if args['config_layout'] is not None:
            changed = reconcile_config_layout(args['account'], args['instance_path'], args['config_layout'], module.check_mode)
            module.exit_json(changed=bool(changed), changed_paths=changed)
        if args['config_files'] is not None:
            changed = write_configs(args['account'], args['instance_path'], args['config_files'], module.check_mode)
            module.exit_json(changed=bool(changed), changed_paths=changed)
        if args['placements'] is not None:
            if not args['preflight']:
                raise ValueError()
            accounts = {}
            for index, placement in enumerate(args['placements']):
                try:
                    inspect_identity(dict(args, **placement), accounts)
                except (ValueError, KeyError, OSError, TypeError):
                    module.fail_json(msg='APPLICATION_PRIVATE_IDENTITY_MATERIALIZATION_INVALID',
                                     placement_index=index)
            module.exit_json(changed=False)
        if not args['account'] or not args['instance_path']:
            raise ValueError()
        uid, gid, changed_volumes = deliver_identity(args, {}, module.check_mode)
        module.exit_json(changed=bool(changed_volumes), changed_volumes=changed_volumes, host_uid=uid, host_gid=gid)
    except (ValueError, KeyError, OSError):
        module.fail_json(msg='APPLICATION_PRIVATE_IDENTITY_MATERIALIZATION_INVALID')


if __name__ == '__main__':
    main()
