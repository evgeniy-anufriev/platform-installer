"""Exercise the actual ALT tasks with a local manifest and a recording RPM stub."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROLE = Path(__file__).resolve().parents[1] / 'ansible_collections/platform/clickhouse/roles/clickhouse_tls'


class AltBundleTests(unittest.TestCase):
    def test_gate_and_transaction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'manifest.yaml').write_bytes(b'qa')
            rpm = root / 'rpm'
            rpm.write_text('#!/bin/sh\necho "$@" >> "$TRACE"\n[ "$FAIL" != yes ]\n')
            rpm.chmod(0o700)
            defaults = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
            pins = defaults['platform_clickhouse_expected_rpm_digests']
            names = list(pins)
            authorities, decisions = {}, {}
            for name in names:
                artifact = dict(sha256='sha256:' + pins[name],
                                ref='runtime/artifacts/clickhouse/' + name + '-26.4.4.38.x86_64.rpm')
                authorities[name] = dict(requirement=dict(serviceDeployment='db', serviceType='clickhouse', version='26.4.4.38'),
                                         offlineBundle=dict(artifact, bundleDigest='sha256:' + hashlib.sha256(b'qa').hexdigest()))
                decisions[name] = dict(source='OFFLINE_BUNDLE', artifacts=[artifact])
            installed = [name + '\t26.4.4.38-1.x86_64' for name in names]
            variables = dict(platform_artifact_source_authorities_by_deployment=dict(db=authorities),
                             platform_execution_service_deployment='db', platform_execution_bundle_root=directory,
                             platform_artifact_source_target_os=dict(stdout_lines=['altlinux', 'c10f2']),
                             platform_clickhouse_package_version='26.4.4.38', platform_clickhouse_rpm_paths={},
                             platform_clickhouse_package_architecture='x86_64',
                             platform_clickhouse_package_releases=dict.fromkeys(names, '1'),
                             platform_clickhouse_expected_rpm_digests=pins,
                             platform_resolved_artifact_sources=decisions,
                             platform_offline_artifact_paths={n: ['/' + n + '.rpm'] for n in names})
            trace = root / 'calls'
            tasks = [dict(include_tasks=str(ROLE / 'tasks/alt_sources.yml'))]
            p11 = dict(stdout_lines=['altlinux', 'p11'])
            tasks.append(dict(include_tasks=str(ROLE / 'tasks/alt_sources.yml'),
                              vars=dict(_clickhouse_bundle_branch='p11', platform_artifact_source_target_os=p11)))
            for overrides in [
                dict(_clickhouse_bundle_branch='p11'),
                dict(_clickhouse_bundle_branch='c10f2', platform_artifact_source_target_os=p11),
                dict(_clickhouse_bundle_branch='p10', platform_artifact_source_target_os=dict(stdout_lines=['altlinux', 'p10'])),
                dict(platform_artifact_source_target_os=dict(stdout_lines=['altlinux', 'p11'])),
                dict(platform_clickhouse_rpm_paths={'clickhouse-server': '/tmp/untrusted.rpm'}),
                dict(platform_execution_service_deployment='missing'),
                dict(platform_clickhouse_expected_rpm_digests=dict(pins, **{names[-1]: '0' * 64})),
            ]:
                tasks.append(dict(
                    block=[dict(include_tasks=str(ROLE / 'tasks/alt_sources.yml'), vars=overrides),
                           dict(fail=dict(msg='unexpected acceptance'))],
                    rescue=[{'assert': dict(that=[
                        "ansible_failed_result.msg.startswith('CLICKHOUSE_ALT_BUNDLE_') or "
                        "'CLICKHOUSE_ALT_BUNDLE_MISMATCH' in (ansible_failed_result.results | default([]) | map(attribute='msg') | list)"
                    ])}]))
            for lines, fail in [([], 'no'), (installed, 'no'), (installed[:1], 'yes')]:
                tasks.append(dict(include_tasks=str(ROLE / 'tasks/alt_install.yml'),
                                  vars=dict(_platform_clickhouse_installed_packages=dict(stdout_lines=lines)),
                                  **{'args': {'apply': {'environment': {'FAIL': fail}}}}))
            play = root / 'play.yml'
            play.write_text(yaml.safe_dump([dict(hosts='localhost', connection='local', gather_facts=False,
                                                 vars=variables, tasks=tasks)]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(play)], timeout=120,
                                    env=dict(os.environ, PATH=directory + ':' + os.environ['PATH'], TRACE=str(trace)),
                                    capture_output=True, text=True)
            self.assertEqual(2, result.returncode, result.stdout[-900:] + result.stderr[-400:])
            self.assertTrue(trace.exists(), result.stdout[-900:])
            paths = ['/' + n + '.rpm' for n in names]
            self.assertEqual(['-i --test -- ' + ' '.join(paths), '-i -- ' + ' '.join(paths),
                              '-i --test -- ' + ' '.join(paths[1:])], trace.read_text().splitlines())
