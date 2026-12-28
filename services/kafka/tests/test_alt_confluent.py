"""Exercise the ALT preflight with repository fixtures and no package transaction."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


SERVICE = Path(__file__).resolve().parents[1]
ROLE = SERVICE / 'ansible_collections/platform/kafka/roles/kafka_kraft'


class AltConfluent(unittest.TestCase):
    def test_preflight_before_clear(self):
        tasks = yaml.safe_load((ROLE / 'tasks/apply.yml').read_text())
        includes = [t.get('ansible.builtin.include_tasks') for t in tasks]
        self.assertLess(includes.index('alt_sources.yml'), includes.index('alt_prepare.yml'))
        self.assertLess(includes.index('alt_prepare.yml'), includes.index('clear.yml'))
        self.assertLess(next(i for i, t in enumerate(tasks) if t.get('register') == 'platform_kafka_artifact_stat'),
                        includes.index('clear.yml'))

    def test_standalone_sources(self):
        builds = yaml.safe_load((ROLE / 'vars/alt.yml').read_text())['_kafka_alt_profiles']
        pin = next(p for p in yaml.safe_load((SERVICE / 'artifacts.yml').read_text())['artifacts']
                   if p['id'] == 'schema-registry-binary')
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            script = path / 'apt-cache'
            script.write_text('#!/bin/sh\necho query >> "$QA/count"\ncat "$QA/records"\n')
            script.chmod(0o700)
            env = dict(os.environ, QA=work, PATH=work + ':' + os.environ['PATH'],
                       ANSIBLE_COLLECTIONS_PATH=str(SERVICE) + ':' + str(SERVICE.parents[1] / 'ansible-core/collections'))
            for branch, repo, valid in [('c10f2', 'c10f2', True), ('p11', 'p11', True),
                                        ('c10f2', 'p11', False), ('p10', 'p11', False)]:
                (path / 'records').write_text(''.join(
                    f'Package: {name}\nArchitecture: x86_64\nVersion: {builds[repo][key]}\nFilename: x.rpm\n\n'
                    for name, key in [('java-21-openjdk-headless', 'java'), ('openssl', 'openssl')]))
                (path / 'count').write_text('')
                values = dict(_kafka_os=dict(stdout_lines=['altlinux', branch]),
                              platform_kafka_version='8.3.2', platform_kafka_script_extension='',
                              platform_kafka_archive_directory='confluent-8.3.2',
                              platform_kafka_install_directory='/opt/confluent-8.3.2',
                              platform_kafka_schema_registry_use_kafka_distribution=True,
                              platform_kafka_artifact_checksum='sha256:' + pin['sha256'])
                play = dict(hosts='localhost', connection='local', gather_facts=False, vars=values,
                            tasks=[dict(include_role=dict(name='platform.kafka.kafka_kraft', tasks_from='alt_sources'))])
                (path / 'test.yml').write_text(yaml.safe_dump([play]))
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path / 'test.yml')],
                                        env=env, text=True, capture_output=True, timeout=90)
                self.assertEqual(result.returncode, 0 if valid else 2, (result.stdout + result.stderr)[-900:])
                self.assertEqual(len((path / 'count').read_text().splitlines()), int(branch in builds))
