"""Apply ALT's resolved stub and its upstream route as one guarded operation."""
import ipaddress
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from ansible.module_utils.basic import AnsibleModule


LINK = Path('/etc/resolv.conf')
STUB = '/run/systemd/resolve/stub-resolv.conf'
UPLINK = '/run/systemd/resolve/resolv.conf'
NETWORK = Path('/etc/systemd/network')
RESOLVED = Path('/etc/systemd/resolved.conf.d')
HEADER = '# Managed by Platform Installer V2 NET-03.1. Do not edit.\n'
LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'


class Conflict(Exception):
    pass


def require(ok, code):
    if not ok:
        raise Conflict('DNS_CLIENT_' + code)


def run(*argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=15,
                            env=dict(os.environ, LC_ALL='C', SYSTEMD_COLORS='0'))
    require(result.returncode == 0, 'ALT_COMMAND_FAILED_' + argv[0].upper())
    return result.stdout.strip()


def link_state():
    info = LINK.lstat()
    require(stat.S_ISLNK(info.st_mode) and info.st_uid == 0, 'RESOLV_CONF_CONFLICT')
    target = os.readlink(LINK)
    require(target in (STUB, UPLINK, '..' + STUB, '..' + UPLINK), 'RESOLV_CONF_CONFLICT')
    return target, info.st_dev, info.st_ino, info.st_ctime_ns


def check_release(text):
    fields = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    require(fields.get('ID', '').strip('"') == 'altlinux'
            and fields.get('ALT_BRANCH_ID', '').strip('"') in ('p11', 'c10f2'),
            'ALT_RELEASE_UNSUPPORTED')


def switch_link(expected, target):
    with tempfile.TemporaryDirectory(dir=LINK.parent, prefix='.installer-dns-') as tmp:
        staged = Path(tmp) / 'new'
        staged.symlink_to(target)
        inode = staged.lstat().st_ino
        require(link_state() == expected, 'RESOLV_CONF_CONFLICT')
        os.replace(staged, LINK)
    installed = link_state()
    require(installed[0] == target and installed[2] == inode, 'RESOLV_CONF_CONFLICT')
    return installed


def stub_ready():
    stub = Path(STUB)
    require(not stub.is_symlink() and stub.is_file() and
            re.findall(r'^nameserver\s+(\S+)', stub.read_text(), re.M) == ['127.0.0.53'],
            'ALT_STUB_UNAVAILABLE')
    require(re.search(r'\b127[.]0[.]0[.]53(?:%lo)?:53\s.*"systemd-resolve[d]?"', run('ss', '-H', '-lunp')),
            'ALT_STUB_UNAVAILABLE')


def snapshot(path):
    # Neither a foreign fragment nor a link in its parent chain is ours to update.
    for directory in path.parents:
        if directory.exists() or directory.is_symlink():
            info = directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                    'ALT_CONFIG_CONFLICT')
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_gid == 0
            and stat.S_IMODE(info.st_mode) == 0o644 and info.st_nlink == 1 and info.st_size < 8192,
            'ALT_CONFIG_CONFLICT')
    data = path.read_text()
    require(data.startswith(HEADER), 'ALT_CONFIG_CONFLICT')
    return data


def write(path, previous, content):
    if content is None:
        require(snapshot(path) == previous, 'ALT_CONFIG_CHANGED')
        path.unlink()
        return
    path.parent.mkdir(mode=0o755, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix='.installer-dns-') as tmp:
        staged = Path(tmp) / 'new'
        staged.write_text(content)
        staged.chmod(0o644)
        require(snapshot(path) == previous, 'ALT_CONFIG_CHANGED')
        os.replace(staged, path)


def properties(name):
    result = {}
    for line in run('resolvectl', name).splitlines():
        match = re.fullmatch(r'(?:Global|Link \d+ \(([^)]+)\)):\s*(.*)', line)
        require(match, 'ALT_RESOLVER_OUTPUT_INVALID')
        result[match[1] or 'global'] = match[2].split()
    return result


def uplink_file(device):
    output = run('networkctl', '--no-pager', '--all', 'status')
    files = {}
    link = None
    for line in output.splitlines():
        match = re.match(r'^\S?\s*\d+: (\S+)', line)
        if match:
            link = match[1]
        if line.strip().startswith('Network File:'):
            files[link] = line.split(':', 1)[1].strip()
    path = Path(files.get(device, ''))
    require(path.parent in (NETWORK, Path('/run/systemd/network'), Path('/usr/lib/systemd/network'))
            and re.fullmatch(r'[A-Za-z0-9_.-]+[.]network', path.name)
            and list(files.values()).count(str(path)) == 1 and path.is_file() and not path.is_symlink(),
            'ALT_NETWORK_FILE_AMBIGUOUS')
    return path


def persistent_root(network, route, managed):
    # Same-name drop-ins mask lower-priority copies. An empty Domains= resets the list.
    fragments = {}
    for base in (Path('/usr/lib/systemd/network'), Path('/run/systemd/network'), NETWORK):
        for path in (base / (network.name + '.d')).glob('*.conf'):
            fragments[path.name] = path
    if managed is not None:
        fragments[route.name] = route
    root = False
    for path in [network] + [fragments[name] for name in sorted(fragments)]:
        section = ''
        if path != route and path.resolve() == Path('/dev/null'):
            continue
        require(path == route or path.is_file(), 'ALT_NETWORK_FILE_AMBIGUOUS')
        content = managed if path == route else path.read_text()
        for line in content.splitlines():
            line = line.strip()
            if line.startswith(('#', ';')):
                continue
            require(not line.endswith('\\'), 'ALT_NETWORK_FILE_AMBIGUOUS')
            if line.startswith('['):
                section = line
            key, sep, value = line.partition('=')
            if section == '[Network]' and sep and key.strip() == 'Domains':
                if not value.strip():
                    root = False
                elif '~.' in value.split():
                    root = True
    return root


def check_routes(device, servers, zone, prior_dns, prior_domains):
    dns = properties('dns')
    domains = properties('domain')
    require(dns.get('global') == servers and domains.get('global') == ['~' + zone]
            and dns.get(device) == prior_dns and set(servers).isdisjoint(prior_dns)
            and set(domains.get(device, [])) == set(prior_domains) | {'~.'}, 'ALT_ROUTE_MISMATCH')


def validate(params):
    zone = params['zone']
    servers = params['servers']
    require(re.fullmatch(LABEL + r'(?:\.' + LABEL + r')+', zone) and len(zone) <= 253 and
            params['host'].rstrip('.').endswith('.' + zone) and
            re.fullmatch(LABEL + r'(?:\.' + LABEL + r')+\.?', params['host']) and
            re.fullmatch(r'[A-Za-z0-9_-]*', params['prefix']) and
            len(set(servers)) >= 2 and all(str(ipaddress.IPv4Address(s)) == s for s in servers),
            'RESOLVED_INPUT_INVALID')

def reconcile(params, check_mode=False):
    validate(params)
    servers, zone = params['servers'], params['zone']
    original = link_state()
    require(run('systemctl', 'is-active', 'systemd-networkd.service') == 'active', 'ALT_NETWORKD_REQUIRED')
    stub_ready()
    dns, domains = properties('dns'), properties('domain')
    defaults = [name for name, value in properties('default-route').items() if value == ['yes']]
    require(len(defaults) == 1 and re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', defaults[0]),
            'ALT_UPLINK_AMBIGUOUS')
    device = defaults[0]
    require(dns.get(device) and device in domains and set(servers).isdisjoint(dns[device]), 'ALT_UPLINK_DNS_INVALID')
    for link, values in domains.items():
        if link == 'global':
            continue
        for value in values:
            suffix = value.lstrip('~').lower().rstrip('.')
            require((not suffix and link == device) or
                    (suffix and suffix != zone and not suffix.endswith('.' + zone)
                     and not zone.endswith('.' + suffix)), 'ALT_DOMAIN_CONFLICT')
    network = uplink_file(device)
    prefix = params['prefix'] + '-' if params['prefix'] else ''
    route = NETWORK / (network.name + '.d') / (prefix + 'installer-dns.conf')
    config = RESOLVED / (prefix + 'installer.conf')
    old_route, old_config = snapshot(route), snapshot(config)
    desired = HEADER + '[Resolve]\nDNS=' + ' '.join(servers) + '\nDomains=~' + zone + '\n'
    require(not dns.get('global') or (old_config and
            'DNS=' + ' '.join(dns['global']) in old_config.splitlines()), 'ALT_GLOBAL_DNS_CONFLICT')
    require(not domains.get('global') or (old_config and
            'Domains=' + ' '.join(domains['global']) in old_config.splitlines()), 'ALT_GLOBAL_DOMAIN_CONFLICT')
    original_domains = domains.get(device, [])
    add_domain = '~.' not in original_domains
    require(all(re.fullmatch(r'~?[a-zA-Z0-9_.-]+', v) and not v.startswith('-')
                for v in original_domains), 'ALT_DOMAIN_CONFLICT')
    route_text = HEADER + '[Network]\nDomains=~.\n'
    need_route = not persistent_root(network, route, old_route)
    if need_route:
        require(persistent_root(network, route, route_text), 'ALT_UPLINK_ROUTE_MASKED')
    reload_dns = old_config != desired or dns.get('global') != servers or domains.get('global') != ['~' + zone]
    need_link = original[0] in (UPLINK, '..' + UPLINK)
    changed = need_route or add_domain or reload_dns or need_link
    require(not params['verify'] or not changed, 'ALT_VERIFY_DRIFT')
    if check_mode and not params['verify']:
        return changed

    rollback = []
    try:
        if need_route:
            write(route, old_route, route_text)
            rollback.append((write, (route, route_text, old_route)))
        if add_domain:
            rollback.append((run, ('resolvectl', 'domain', device, *(original_domains or ['']))))
            run('resolvectl', 'domain', device, *original_domains, '~.')
            require('~.' in properties('domain').get(device, []), 'ALT_UPLINK_ROUTE_MISSING')
        if reload_dns:
            if old_config != desired:
                write(config, old_config, desired)
            rollback.append((run, ('systemctl', 'restart', 'systemd-resolved.service')))
            if old_config != desired:
                rollback.append((write, (config, desired, old_config)))
            run('systemctl', 'restart', 'systemd-resolved.service')
            stub_ready()
        if changed:
            check_routes(device, servers, zone, dns[device], original_domains)
        if need_link:
            installed = switch_link(original, STUB)
            rollback.append((switch_link, (installed, original[0])))
        require(link_state()[0] in (STUB, '..' + STUB), 'RESOLV_CONF_CONFLICT')
        answer = run('getent', 'ahostsv4', params['host'])
        require({line.split()[0] for line in answer.splitlines() if line} == {servers[0]},
                'ALT_HOST_MISMATCH')
        return changed
    except Exception:
        failed = False
        for action, args in reversed(rollback):
            try:
                action(*args)
            except Exception:
                failed = True
        require(not failed, 'ALT_ROLLBACK_FAILED')
        raise


def main():
    module = AnsibleModule(argument_spec=dict(
        servers=dict(type='list', elements='str', required=True),
        zone=dict(type='str', required=True), host=dict(type='str', required=True),
        prefix=dict(type='str', default=''), verify=dict(type='bool', default=False)),
        supports_check_mode=True)
    try:
        check_release(Path('/etc/os-release').read_text())
        changed = reconcile(module.params, module.check_mode)
    except Conflict as exc:
        module.fail_json(msg=str(exc))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        module.fail_json(msg='DNS_CLIENT_ALT_OPERATION_FAILED', error_type=type(exc).__name__)
    module.exit_json(changed=changed)


if __name__ == '__main__':
    main()
