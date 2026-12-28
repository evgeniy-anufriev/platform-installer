"""Exercise the ALT adapter without changing the execution node resolver."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / 'ansible_collections/platform/dns_client/plugins/modules/alt_split_dns.py'
spec = importlib.util.spec_from_file_location('alt_split_dns', SOURCE)
dns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dns)
PARAMS = dict(servers=['192.0.2.10', '192.0.2.11'], zone='example.test',
              host='ns1.example.test', prefix='', verify=False)


class AltSplitDnsTests(unittest.TestCase):
    def test_release_scope(self):
        for branch in ['c10f2', 'p11']:
            dns.check_release(f'ID=altlinux\nALT_BRANCH_ID="{branch}"\n')
        for release in ['ID=redos', 'ID=altlinux\nALT_BRANCH_ID=p10', 'ID=altlinux']:
            with self.assertRaises(dns.Conflict):
                dns.check_release(release)

    def test_foreign_links_regular_file_and_late_substitution(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(dns, 'LINK', Path(temp) / 'resolv.conf'):
            dns.LINK.write_text('foreign')
            with self.assertRaises(dns.Conflict):
                dns.link_state()
            dns.LINK.unlink()
            dns.LINK.symlink_to('/tmp/other')
            with self.assertRaises(dns.Conflict):
                dns.link_state()
            with patch.object(dns, 'link_state', return_value=('/tmp/other', 1, 2)):
                with self.assertRaisesRegex(dns.Conflict, 'RESOLV_CONF_CONFLICT'):
                    dns.switch_link((dns.UPLINK, 1, 1), dns.STUB)
            self.assertEqual('/tmp/other', dns.os.readlink(dns.LINK))

    def test_stub_requires_resolved_listener(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(dns, 'STUB', str(Path(temp) / 'stub')):
            Path(dns.STUB).write_text('nameserver 127.0.0.53\n')
            with patch.object(dns, 'run', return_value='127.0.0.53:53 users:(("foreign",pid=10))'):
                with self.assertRaisesRegex(dns.Conflict, 'STUB_UNAVAILABLE'):
                    dns.stub_ready()

    def test_shared_network_file_blocked(self):
        status = '\n'.join(f'* {i}: eth{i}\n  Network File: /etc/systemd/network/main.network' for i in [1, 2])
        with patch.object(dns, 'run', return_value=status), self.assertRaisesRegex(dns.Conflict, 'AMBIGUOUS'):
            dns.uplink_file('eth1')

    def test_later_reset_overrides_root(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(dns, 'NETWORK', Path(temp)):
            unit = Path(temp) / 'test.network'
            unit.write_text('[Network]\nDomains=~.\n')
            route = Path(temp) / 'test.network.d/installer-dns.conf'
            route.parent.mkdir()
            reset = route.with_name('zz-reset.conf')
            reset.write_text('[Network]\nDomains=\n')
            self.assertFalse(dns.persistent_root(unit, route, '[Network]\nDomains=~.\n'))
            reset.rename(route.with_name('00-reset.conf'))
            self.assertFalse(dns.persistent_root(unit, route, None))
            self.assertTrue(dns.persistent_root(unit, route, '[Network]\nDomains=~.\n'))

    def test_apply_and_rollback(self):
        for case in ('success', 'failure', 'verify', 'conflict', 'persistent', 'interrupted',
                     'lost_domain', 'changed_dns'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                unit = root / 'uplink.network'
                unit.write_text('[Network]\nDomains=~.\n' if case == 'persistent' else '[Network]\n')
                original = ('..' + dns.UPLINK, 1, 1)
                state = dict(link=original, files={}, calls=[], servers=['192.0.2.53'],
                             domains=['corp.test'] + (['~.'] if case == 'persistent' else []))
                if case == 'conflict':
                    state['domains'].append('~example.test')
                if case == 'interrupted':
                    state['files'][root / 'uplink.network.d/installer-dns.conf'] = (
                        dns.HEADER + '[Network]\nDomains=~.\n')

                def properties(name):
                    configured = root / 'installer.conf' in state['files']
                    return {'dns': {'eth0': state['servers'], 'global': PARAMS['servers'] if configured else []},
                            'domain': {'eth0': state['domains'], 'global': ['~example.test'] if configured else []},
                            'default-route': {'eth0': ['yes']}}[name]

                def command(*args):
                    state['calls'].append(args)
                    if 'restart' in args and root / 'installer.conf' in state['files']:
                        if case == 'lost_domain':
                            state['domains'] = ['~.']
                        if case == 'changed_dns':
                            state['servers'] = ['192.0.2.54']
                    if args[0] == 'resolvectl':
                        state['domains'] = list(args[3:])
                    if args[0] == 'getent':
                        self.assertEqual(dns.STUB, state['link'][0])
                        return '192.0.2.99 STREAM wrong' if case == 'failure' else '192.0.2.10 STREAM ns1'
                    return 'active'

                def write(path, old, new):
                    self.assertEqual(old, state['files'].get(path))
                    if new is None:
                        del state['files'][path]
                    else:
                        state['files'][path] = new

                def switch(old, new):
                    self.assertEqual(old, state['link'])
                    state['link'] = (new, 1, old[2] + 1)
                    return state['link']

                with patch.multiple(dns, NETWORK=root, RESOLVED=root, run=command, properties=properties,
                                    link_state=lambda: state['link'], switch_link=switch, stub_ready=lambda: None,
                                    uplink_file=lambda dev: unit, write=write, snapshot=state['files'].get):
                    if case in ('failure', 'verify', 'conflict', 'lost_domain', 'changed_dns'):
                        drift = case in ('lost_domain', 'changed_dns')
                        with self.assertRaisesRegex(dns.Conflict, 'ALT_ROUTE_MISMATCH' if drift else 'DNS_CLIENT'):
                            dns.reconcile(dict(PARAMS, verify=case == 'verify'))
                        if drift:
                            self.assertEqual(original, state['link'])
                        self.assertEqual({}, state['files'])
                        self.assertEqual(original[0], state['link'][0])
                        if case == 'failure' or drift:
                            self.assertEqual(['corp.test'], state['domains'])
                            self.assertEqual(2, sum('restart' in call for call in state['calls']))
                        else:
                            self.assertEqual([('systemctl', 'is-active', 'systemd-networkd.service')], state['calls'])
                    else:
                        self.assertTrue(dns.reconcile(PARAMS))
                        self.assertEqual(1 if case == 'persistent' else 2, len(state['files']))
                        self.assertEqual(['corp.test', '~.'], state['domains'])
                        self.assertFalse(dns.reconcile(PARAMS))
                        self.assertFalse(dns.reconcile(dict(PARAMS, verify=True)))
                        self.assertEqual(1, sum('restart' in call for call in state['calls']))
