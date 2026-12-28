"""Exercise the actual ALT source gate without installing packages."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml
from jinja2 import Template


ROOT = Path(__file__).resolve().parents[3]
ROLE = ROOT / 'services/docker/ansible_collections/platform/docker/roles/docker_rootless'
PROFILES = yaml.safe_load((ROLE / 'vars/alt.yml').read_text())['_docker_alt_profiles']


class AltPackages(unittest.TestCase):
    def test_restart_before_ensuring_bridge_started(self):
        tasks = yaml.safe_load((ROLE / 'tasks/provision.yml').read_text())
        units = [task.get('ansible.builtin.systemd', {}) for task in tasks]
        ready = next(i for i, unit in enumerate(units) if unit.get('name', '').endswith('-lxc-ready.target'))
        flush = next(i for i, task in enumerate(tasks) if task.get('ansible.builtin.meta') == 'flush_handlers')
        starts = [i for i, unit in enumerate(units) if '-rootless-' in unit.get('name', '')
                  and unit.get('state') == 'started']
        self.assertLess(ready, flush)
        self.assertEqual(1, len(starts))
        self.assertLess(flush, starts[0])
        self.assertTrue(units[starts[0]]['enabled'])

    def test_compose_init_path(self):
        template = Template((ROLE / 'templates/docker.service.j2').read_text())
        for alt in (True, False):
            unit = template.render(_docker_alt=alt)
            command = next(line for line in unit.splitlines() if line.startswith('ExecStart='))
            self.assertEqual(['--init-path=/usr/bin/tini'] if alt else [],
                             [arg for arg in command.split() if arg.startswith('--init-path')])

    def test_namespace_probe_respects_host_policy(self):
        source = (ROLE / 'tasks/alt_access.yml').read_text()
        self.assertNotIn('sysctl', source)
        self.assertFalse((ROLE / 'tasks/alt_userns.yml').exists())
        tasks = yaml.safe_load(source)
        probe = next(i for i, t in enumerate(tasks) if t.get('register') == '_docker_userns')
        self.assertIn('ansible.builtin.assert', tasks[probe + 1])
        self.assertIn('ansible.builtin.user', tasks[probe + 2])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'probe.yml'
            play = dict(hosts='localhost', connection='local', gather_facts=False,
                        vars=dict(platform_docker_account_name='docker'), tasks=tasks[probe:probe + 2])
            path.write_text(yaml.safe_dump([play]))
            runner = Path(folder) / 'runuser'
            runner.write_text('#!/bin/sh\n[ "$*" = "-u docker -- unshare -Ur true" ] || exit 99\nexit "$QA_RC"\n')
            runner.chmod(0o700)
            for rc in (0, 1):
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path)],
                                        env=dict(os.environ, PATH=folder + ':' + os.environ['PATH'], QA_RC=str(rc)),
                                        capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 2 if rc else 0, result.stdout[-800:])
                self.assertEqual('DOCKER_ALT_USERNS_UNAVAILABLE' in result.stdout, bool(rc))
                self.assertIn('changed=0', result.stdout)

    def probe(self, branch, candidate, managed=True, missing=False):
        pins = PROFILES[branch]
        self.assertEqual(len(pins), 10)
        self.assertEqual([p['name'] for p in pins if p['architecture'] == 'noarch'], ['lxc-net'])
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            records = ''.join('Package: {name}\nVersion: {build}\nArchitecture: {architecture}\n'
                              'Filename: {name}.rpm\n\n'.format(**p) for p in PROFILES[candidate])
            (temp / 'records').write_text(records)
            probe = temp / 'apt-cache'
            probe.write_text('#!/bin/sh\necho query >> "$QA/count"\ncat "$QA/records"\n')
            probe.chmod(0o700)
            release = f'ID=altlinux\nALT_BRANCH_ID="{branch}"\n'
            variables = dict(_platform_docker_os_release=dict(content=base64.b64encode(release.encode()).decode()))
            if managed:
                authorities = {}
                for p in pins:
                    req = dict(p, requirementId=p['id'], serviceDeployment='db', serviceType='docker', os='altlinux')
                    authorities[p['id']] = dict(apiVersion='platform.installer/artifact-source-authority/v1alpha1',
                                                kind='ArtifactSourceAuthority', sourcePolicy='REPOSITORY_THEN_OFFLINE',
                                                requirement=req)
                if missing:
                    authorities.pop('docker-lxc')
                variables.update(platform_execution_service_deployment='db', platform_artifact_source_authority_active=True,
                                 platform_artifact_source_authorities_by_deployment=dict(db=authorities))
            # Only replace the target OS discovery in an isolated copy of the Core role.
            core = Path('ansible_collections/platform/core')
            shutil.copytree(ROOT / 'ansible-core/collections' / core, temp / core)
            tasks = temp / core / 'roles/artifact_source_resolution/tasks/main.yml'
            source = yaml.safe_load(tasks.read_text())
            read_os = next(t for t in source if t.get('register') == 'platform_artifact_source_target_os')
            read_os['ansible.builtin.command']['argv'] = ['printf', 'altlinux\\n' + branch + '\\n']
            tasks.write_text(yaml.safe_dump(source))
            play = dict(hosts='localhost', connection='local', gather_facts=False, vars=variables,
                        tasks=[dict(include_role=dict(name='platform.docker.docker_rootless', tasks_from='alt_sources'))])
            (temp / 'probe.yml').write_text(yaml.safe_dump([play]))
            env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=folder + ':' + str(ROOT / 'services/docker'),
                       PATH=folder + ':' + os.environ['PATH'], QA=folder)
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(temp / 'probe.yml')],
                                    env=env, text=True, capture_output=True, timeout=100)
            self.assertEqual(0 if branch == candidate and not missing else 2, result.returncode,
                             (result.stdout + result.stderr)[-900:])
            counter = temp / 'count'
            self.assertEqual([] if missing else ['query'], counter.read_text().splitlines() if counter.exists() else [])

    def test_sp(self):
        self.probe('c10f2', 'c10f2')

    def test_p11_manual(self):
        self.probe('p11', 'p11', managed=False)

    def test_wrong_branch(self):
        self.probe('c10f2', 'p11')

    def test_missing_lxc(self):
        self.probe('c10f2', 'c10f2', missing=True)
