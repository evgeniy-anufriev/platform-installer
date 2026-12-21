"""Native script phase dispatch and context-free delivery/repeat proof."""
import copy
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / 'ansible-core/playbooks/applications/tasks'


@unittest.skipUnless(shutil.which('ansible-playbook'), 'native Ansible required')
class ScriptDispatchRuntimeTests(unittest.TestCase):
    def run_play(self, root, tasks, variables=None, success=True, role_path=None,
                 hosts='localhost', inventory='localhost,'):
        play = root / 'play.yml'
        play.write_text(yaml.safe_dump([dict(hosts=hosts, connection='local', gather_facts=False,
            vars=variables or {}, tasks=tasks)], sort_keys=False))
        result = subprocess.run(['ansible-playbook', '-i', inventory, str(play)],
            env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(ROOT / 'ansible-core/collections'),
                     **({'ANSIBLE_ROLES_PATH': str(role_path)} if role_path else {})),
            capture_output=True, text=True, timeout=120)
        self.assertEqual(success, result.returncode == 0, (result.stdout + result.stderr)[-3500:])
        self.assertNotIn('private-probe-value', result.stdout + result.stderr)
        return result

    def test_batch_ready_consumers_and_activate_each_placement(self):
        account = pwd.getpwuid(os.geteuid())
        with tempfile.TemporaryDirectory(dir=account.pw_dir) as folder:
            root = Path(folder)
            for path in TASKS.glob('*.yml'):
                shutil.copyfile(path, root / path.name)
            cli = root / 'docker'
            cli.write_text('''#!/usr/bin/env python3
import json,sys,pathlib
args=sys.argv[1:]
inspect=args[:2]==['container','inspect']
name=args[-1] if inspect else args[2]
op='inspect' if inspect else args[3]
with pathlib.Path(__file__).with_name('calls').open('a') as f:print(op,name,file=f)
labels={'platform.installer.'+k:v for k,v in dict(project='p',library='l',instance=name,host='localhost',**{'config-digest':'fixture'}).items()}
if inspect:
 print(json.dumps([dict(Id=name,Image='sha256:qa',Config=dict(Labels=labels),State=dict(Running=True))]))
elif op=='config':
 service=dict(image='qa:test',container_name=name,command=['test'],labels=labels)
 print(json.dumps(dict(name=name,services={name:service})))
elif op!='up':sys.exit(1)
''')
            cli.chmod(0o755)
            names = ['plain', 'first', 'second', 'pending']
            jobs = [dict(instanceId=name, libraryId='l', projectId='p', hostId='localhost',
                account=account.pw_name, instancePath=str(root/name), configDigest='fixture',
                configs=[], identityNames=[], directoryConfigs=[], archiveConfigs=[], configContents=[],
                composeContent='fixture', agentTemplate=False, scripts=[],
                dockerEnvironment=dict(PATH=str(root)+':'+os.environ['PATH']),
                settings=dict(image='qa:test', command=['test'], readiness=dict(mode='container', retries=1, delay=0)),
                placement=dict(composeProject=name, containerName=name), composeArgv=['docker','compose','-p',name],
                authority=dict(requirement=dict(imageId='sha256:qa'))) for name in names]
            inputs = dict(integrations=dict(batches=[], dependencies={
                'l/first': ['done'], 'l/second': ['done'], 'l/pending': ['done','later']}))
            facts = dict(application_library_id='l', application_library_runtime_jobs=jobs,
                application_library_instance_ids=names[:3], application_library_changed_paths=[],
                application_prepared_instance_ids=['plain'], platform_application_completed_batches=['done'],
                application_runtime_inputs=inputs)
            source = yaml.safe_load((TASKS / 'ordered-library.yml').read_text())
            select = next(t for t in source if 'application_library_extended_instance_ids' in t.get('ansible.builtin.set_fact', {}))
            dispatch = next(t for t in source if t.get('loop') == '{{ application_library_instance_ids }}')
            result = self.run_play(root, [{'ansible.builtin.set_fact': facts, 'no_log': True}, select, dispatch])
            calls = (root / 'calls').read_text().splitlines()
            self.assertFalse((root / 'pending').exists())
            self.assertEqual(['up plain','up first','up second'], [c for c in calls if c.startswith('up ')])
            self.assertEqual(['config first','config second'], [c for c in calls if c.startswith('config ')])
            for name in names[:3]:
                self.assertEqual(2, calls.count('inspect '+name))
            self.assertEqual(1, result.stdout.count('Пакетная подготовка файлов размещений на узле'))
            self.assertNotIn('Подготовка и замена объявленных архивов', result.stdout)

    def test_manual_outer_default_loop_keeps_each_job_context(self):
        with tempfile.TemporaryDirectory(prefix='script-caller-loop-') as folder:
            root = Path(folder)
            script = root / 'loop.sh'
            script.write_text('#!/bin/sh\nset -eu\nprintf "%s\\n" "$1" >> "$PWD/seen"\n'
                              'printf \'{"status":"ok","changed":false}\\n\'\n')
            jobs = [dict(id=name, path=str(script), workingDirectory=str(root),
                         account=pwd.getpwuid(os.getuid()).pw_name, argv=[name], secretInputs={})
                    for name in ('first', 'second')]
            self.run_play(root, [{'ansible.builtin.include_role': {'name': 'platform.core.package_script'},
                'loop': jobs, 'vars': {'platform_script_job': '{{ item }}'}}])
            self.assertEqual(['first', 'second'], (root / 'seen').read_text().splitlines())

    def test_empty_phases_do_not_enter_runtime_and_active_phases_keep_order(self):
        library = yaml.safe_load((TASKS / 'ordered-library.yml').read_text())
        instance = yaml.safe_load((TASKS / 'instance-placement.yml').read_text())
        def phase(source, scope, selected):
            return copy.deepcopy(next(t for t in source
                if t.get('ansible.builtin.include_role', {}).get('tasks_from') == 'run_scripts'
                and t['vars']['application_script_scope'] == scope
                and t['vars']['application_script_phase'] == selected))
        with tempfile.TemporaryDirectory(prefix='script-dispatch-') as folder:
            root = Path(folder)
            script = root / 'phase.sh'
            script.write_text('#!/bin/sh\nset -eu\nprintf "%s\\n" "$1" >> "$PWD/seen"\n'
                              'printf \'{"status":"ok","changed":false}\\n\'\n')
            scripts = [dict(id=scope + '-' + p, path=str(script), phase=p, scope=scope,
                            argv=[scope + '-' + p], secretInputs={})
                       for scope in ('library', 'instance') for p in ('before_start', 'after_ready')]
            jobs = [dict(libraryId='sample', instanceId='active', account=pwd.getpwuid(os.getuid()).pw_name,
                         instancePath=str(root), scripts=scripts),
                    dict(libraryId='sample', instanceId='empty', scripts=[])]
            tasks = [phase(library, 'library', 'before_start'),
                     phase(instance, 'instance', 'before_start'),
                     phase(instance, 'instance', 'after_ready'),
                     phase(library, 'library', 'after_ready')]
            self.run_play(root, tasks, dict(platform_application_preflight_jobs=jobs,
                application_library_id='sample', application_library_runtime_jobs=jobs,
                application_library_job_order=['active', 'empty'],
                application_instance_runtime_jobs=jobs,
                platform_application_secret_files={}))
            self.assertEqual(['library-before_start', 'instance-before_start',
                              'instance-after_ready', 'library-after_ready'], (root / 'seen').read_text().splitlines())
            self.assertFalse((root / '.scripts/.secrets').exists())

    def test_ordered_library_passes_only_its_placements_to_each_instance(self):
        with tempfile.TemporaryDirectory(prefix='ordered-script-selection-') as folder:
            root = Path(folder)
            roles = root / 'roles/probe_runtime/tasks'
            roles.mkdir(parents=True)
            # External container actions are observations; production ordering,
            # conditions, set_fact and include-task variables remain unchanged.
            for step in ('apply_library', 'apply_instance', 'run_scripts', 'activate_instance', 'activate_simple', 'verify_container'):
                observation = "{{ seen + [{'step': '" + step + "', 'library': application_library_id, 'instance': application_runtime_job.instanceId | default('library')}] }}"
                (roles / (step + '.yml')).write_text(yaml.safe_dump([
                    {'ansible.builtin.set_fact': {'seen': observation}},
                    *([{'ansible.builtin.set_fact': {'application_prepared_instance_ids':
                        "{{ application_library_runtime_jobs | map(attribute='instanceId') | list }}"}}]
                      if step == 'apply_library' else [])]))
            (roles / 'image_delivery_library.yml').write_text(yaml.safe_dump([{
                'ansible.builtin.set_fact': {
                    'seen': "{{ seen + [{'step': 'image_delivery', 'library': application_library_id, 'instance': job.instanceId}] }}"},
                'loop': "{{ application_image_delivery.tags }}", 'loop_control': {'loop_var': 'job'}}]))
            docker = root / 'docker'
            docker.write_text('#!/bin/sh\nprintf "%s\\n" "[]"\nexit 1\n')
            docker.chmod(0o700)
            for file in ('ordered-library.yml', 'ordered-instance.yml', 'instance-placement.yml', 'instance-activate.yml'):
                source = yaml.safe_load((TASKS / file).read_text())
                for task in source:
                    role = task.get('ansible.builtin.include_role', {})
                    if role.get('name') in ('platform.core.application_runtime', 'platform.core.package_script'):
                        role['name'] = 'probe_runtime'
                (root / file).write_text(yaml.safe_dump(source, sort_keys=False))
            jobs = [dict(libraryId=lib, instanceId=name, startupPriority=priority, scripts=[],
                         settings={'image': f'qa:{name}'}, source={'source': 'OFFLINE_BUNDLE'},
                         account=pwd.getpwuid(os.getuid()).pw_name,
                         dockerEnvironment={'PATH': str(root) + ':' + os.environ['PATH']},
                         authority={'requirement': {'imageId': f'sha256:{name}',
                                     'platform': {'os': 'linux', 'architecture': 'amd64'}}})
                    for lib, name, priority in [('a', 'second', 20), ('b', 'other', 1), ('a', 'first', 10)]]
            variables = dict(seen=[], platform_application_preflight_jobs=jobs,
                platform_endpoint_sources={}, platform_application_completed_batches=[],
                application_selection={'scope': {'installLibraries': ['a', 'b'], 'skippedLibraries': [], 'providerLibraries': []}},
                application_runtime_inputs=dict(jobs=jobs, integrationScripts=[], integrations=dict(batches=[], dependencies={})))
            tasks = [{'ansible.builtin.set_fact': variables},
                     {'ansible.builtin.include_tasks': str(root / 'ordered-library.yml'),
                      'loop': ['a', 'b'], 'loop_control': {'loop_var': 'application_library_id'}},
                     {'ansible.builtin.copy': {'content': '{{ seen | to_json }}', 'dest': str(root / 'seen.json')}}]
            result = self.run_play(root, tasks, variables, role_path=root / 'roles')
            self.assertNotIn('Подготовка отложенных файлов агента', result.stdout)
            self.assertNotIn('Выполнение сценариев pre_start экземпляра', result.stdout)
            self.assertNotIn('Запуск готовых сценариев только после', result.stdout)
            seen = json.loads((root / 'seen.json').read_text())
            self.assertEqual([('a', 'first'), ('a', 'second'), ('b', 'other')],
                [(row['library'], row['instance']) for row in seen if row['step'] == 'activate_instance'])
            self.assertEqual([('a', 'second'), ('a', 'first'), ('b', 'other')],
                [(row['library'], row['instance']) for row in seen if row['step'] == 'image_delivery'])
            self.assertFalse(any(row['step'] == 'run_scripts' for row in seen))
            self.assertFalse(any(row['step'] == 'verify_container' for row in seen))

    def test_preparation_once_per_invocation_with_late_dependencies(self):
        library = yaml.safe_load((ROOT / 'ansible-core/collections/ansible_collections/platform/core/roles/application_runtime/tasks/apply_library.yml').read_text())
        placement = yaml.safe_load((TASKS / 'ordered-instance.yml').read_text())
        with tempfile.TemporaryDirectory(prefix='application-preparation-') as folder:
            root = Path(folder)
            probe = root / 'prepare.yml'
            probe.write_text(yaml.safe_dump([{'ansible.builtin.set_fact': {
                'prepared': '{{ prepared + [application_runtime_job.instanceId] }}'}}]))
            select_jobs = next(task for task in library[-2]['block']
                               if 'application_bulk_jobs' in task.get('ansible.builtin.set_fact', {}))
            initial = {'ansible.builtin.include_tasks': str(probe), 'loop': '{{ application_bulk_jobs }}',
                       'loop_control': {'loop_var': 'application_runtime_job'}}
            deferred = copy.deepcopy(placement[1])
            del deferred['ansible.builtin.include_role']
            deferred['ansible.builtin.include_tasks'] = str(probe)
            deferred['vars']['application_runtime_job'] = "{{ platform_application_preflight_jobs | selectattr('instanceId', 'equalto', 'late') | first }}"
            jobs = [dict(libraryId='sample', instanceId=name, archiveConfigs=[{}]) for name in ('early', 'late')]
            variables = dict(prepared=[], application_library_id='sample', application_instance_id='late',
                application_library_unprepared_ids=['late'], application_bulk_compose_check={'changed_instances': []},
                platform_application_preflight_jobs=jobs, application_instance_runtime_jobs=jobs,
                platform_application_completed_batches=['previous'], application_runtime_inputs=dict(integrations=dict(
                    dependencies={'sample/early': ['previous'], 'sample/late': ['next']})))
            tasks = [{'ansible.builtin.set_fact': variables}, library[0], select_jobs, initial, library[-1],
                     {'ansible.builtin.assert': {'that': "application_prepared_instance_ids == ['early']"}},
                     {'ansible.builtin.set_fact': {'platform_application_completed_batches': ['previous', 'next']}},
                     deferred,
                     {'ansible.builtin.assert': {'that': "prepared == ['early', 'late']"}},
                     # Another operation must prepare both again, despite retained host facts.
                     library[0], select_jobs, initial, library[-1], deferred,
                     {'ansible.builtin.assert': {'that': "prepared == ['early', 'late', 'early', 'late']"}}]
            self.run_play(root, tasks, variables)

    def test_coordination_keeps_endpoint_hosts_without_local_placements(self):
        with tempfile.TemporaryDirectory(prefix='application-coordination-') as folder:
            root = Path(folder)
            source = yaml.safe_load((TASKS / 'ordered-instance.yml').read_text())
            endpoint = root / 'endpoint.yml'
            endpoint.write_text(yaml.safe_dump([{'ansible.builtin.copy': {
                'content': 'endpoint', 'dest': str(root / 'endpoint-{{ inventory_hostname }}')}}]))
            placement = root / 'instance-placement.yml'
            placement.write_text(yaml.safe_dump([{'ansible.builtin.copy': {
                'content': 'placement', 'dest': str(root / 'placement-{{ inventory_hostname }}')}}]))
            (root / 'complete-provider.yml').write_text(yaml.safe_dump([
                {'ansible.builtin.assert': {'that': 'application_ready_provider_batches | length == 1'}},
                {'ansible.builtin.include_tasks': str(endpoint)},
                {'ansible.builtin.copy': {'content': 'batch', 'dest': str(root / 'batch-{{ inventory_hostname }}')}, 'run_once': True},
            ]))
            shutil.copyfile(placement, root / 'instance-activate.yml')
            batch = dict(providerLibraryId='sample', providerInstanceId='one')
            context = {'ansible.builtin.set_fact': dict(platform_application_completed_batches=[],
                application_runtime_inputs=dict(integrations=dict(dependencies={}, batches=[batch]))),
                'delegate_to': 'localhost', 'delegate_facts': True, 'run_once': True}
            variables = dict(application_library_id='sample', application_instance_id='one',
                application_library_extended_instance_ids=[], application_library_provider_batches={'one': [batch]},
                application_instance_runtime_jobs="{{ [{'instanceId': 'one'}] if inventory_hostname == 'node2' else [] }}")
            self.run_play(root, [context] + source, variables,
                hosts='all', inventory='node1,node2,node3,')
            self.assertEqual(['placement-node2'], [path.name for path in root.glob('placement-*')])
            self.assertEqual(3, len(list(root.glob('endpoint-*'))))
            self.assertEqual(1, len(list(root.glob('batch-*'))))

    def test_early_endpoint_publishes_once_before_the_next_instance(self):
        with tempfile.TemporaryDirectory(prefix='application-early-endpoint-') as folder:
            root = Path(folder)
            shutil.copyfile(TASKS / 'ordered-instance.yml', root / 'ordered-instance.yml')
            library = yaml.safe_load((TASKS / 'ordered-library.yml').read_text())
            keys = ('application_library_extended_instance_ids',
                    'application_library_deferred_endpoint_ids')
            select, deferred = [next(task for task in library if key in
                                    (task.get('ansible.builtin.set_fact', {}) | task.get('vars', {})))
                                for key in keys]
            select['no_log'] = False  # Synthetic inputs contain only test IDs.
            deferred['ansible.builtin.include_tasks'] = 'endpoint.yml'
            complete = yaml.safe_load((TASKS / 'complete-provider.yml').read_text())
            complete[0]['ansible.builtin.include_tasks'] = 'endpoint.yml'
            (root / 'complete-provider.yml').write_text(yaml.safe_dump(complete))
            stubs = {
                'endpoint.yml': "['publish:' ~ (platform_endpoint_source_ids | join(','))]",
                'instance-activate.yml': "['ready:' ~ application_instance_id]",
                'provider-batch.yml': "['provider:' ~ application_instance_id]",
                'deliver-ready.yml': "['deliver:' ~ application_instance_id]",
            }
            for name, entries in stubs.items():
                (root / name).write_text(yaml.safe_dump([{'ansible.builtin.set_fact': {
                    'trace': '{{ trace + ' + entries + ' }}'}}]))
            instances = ['early', 'provider', 'consumer']
            batch = dict(providerLibraryId='sample', providerInstanceId='provider')
            for flagged in (False, True):
                with self.subTest(flagged=flagged):
                    context = {'ansible.builtin.set_fact': {
                        'platform_application_completed_batches': [],
                        'application_runtime_inputs': {'integrations': {'dependencies': {}, 'batches': [batch]}},
                        'platform_endpoint_sources': {
                            'early': {'publishAfterReady': flagged},
                            'provider': {'publishAfterReady': flagged},
                            'consumer': {},
                            'different-library': {'publishAfterReady': True},
                        }},
                        'delegate_to': 'localhost', 'delegate_facts': True}
                    expected = ['ready:early']
                    if flagged:
                        expected.append('publish:early')
                    expected += ['ready:provider', 'publish:provider', 'provider:provider',
                                 'deliver:provider', 'ready:consumer',
                                 'publish:consumer' if flagged else 'publish:consumer,early']
                    variables = dict(application_library_id='sample', application_library_instance_ids=instances,
                                     application_instance_runtime_jobs=[{'instanceId': 'placeholder'}],
                                     trace=[], expected=expected)
                    local_context = {'ansible.builtin.set_fact': {
                        'application_library_runtime_jobs': [], 'application_prepared_instance_ids': []}}
                    self.run_play(root, [context, local_context, select,
                        {'ansible.builtin.include_tasks': 'ordered-instance.yml', 'loop': instances,
                         'loop_control': {'loop_var': 'application_instance_id'}},
                        deferred, {'ansible.builtin.assert': {'that': 'trace == expected'}}], variables)

    @unittest.skipUnless(shutil.which('curl'), 'curl required')
    def test_library_slot_after_ready_stages_and_cleans_workbook(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        assets = ROOT / 'examples/sdku/library-packages/cspa/1.0.0/assets'
        workbook = assets / 'impexp/demo_cspa_meta.xlsx'
        uploads = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                uploads.append((self.command, self.path, self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200)
                self.end_headers()

            do_PUT = do_POST

        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            root = Path(folder)
            script = dict(id='import-cspa-impexp', path=str(assets / 'scripts/import-cspa-impexp.sh'),
                          phase='after_ready', scope='instance', secretInputs={}, assetFiles=[str(workbook)],
                          argv=[f'http://127.0.0.1:{server.server_port}'])
            job = dict(libraryId='cspa', instanceId='impexp', hostId='localhost', scripts=[script],
                       account=pwd.getpwuid(os.getuid()).pw_name, instancePath=folder)
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                self.run_play(root, [
                    {'ansible.builtin.set_fact': {'application_runtime_inputs': {'jobs': [job]}}, 'no_log': True},
                    {'ansible.builtin.include_role': {'name': 'platform.core.application_runtime',
                                                      'tasks_from': 'run_scripts'}}],
                    dict(application_runtime_job=job, application_script_phase='after_ready',
                         application_script_scope='instance'))
            finally:
                server.shutdown()
                thread.join()
            self.assertEqual([('POST', '/cspa-config'), ('PUT', '/tag-value/file')],
                             [(method, path) for method, path, _ in uploads])
            for _, _, body in uploads:
                self.assertIn(workbook.read_bytes(), body)
            self.assertFalse((root / '.scripts/.secrets/import-cspa-impexp').exists())

    def test_each_target_has_one_shared_task_and_distinct_private_inputs(self):
        with tempfile.TemporaryDirectory(prefix='application-parallel-scripts-') as folder:
            root = Path(folder)
            script = root / 'routes.sh'
            script.write_text(
                '#!/bin/sh\nset -eu\n'
                'test "$(cat "$PLATFORM_SCRIPT_SECRET_TOKEN_FILE")" = "private-$1"\n'
                'printf "%s\\n" "$1" >> seen\n'
                'printf \'{"status":"ok","changed":false}\\n\'\n')
            jobs, paths = {}, {}
            for host in ('app1', 'app2'):
                work = root / host
                work.mkdir()
                token = root / ('token-' + host)
                token.write_text('private-' + host)
                paths[host] = str(token)
                jobs[host] = dict(libraryId='szi', instanceId='nginx', hostId=host,
                                  account=pwd.getpwuid(os.getuid()).pw_name, instancePath=str(work),
                                  scripts=[dict(id='prepare-routes', phase='before_start', scope='instance',
                                                path=str(script), argv=[host], secretInputs={'token': host})])
            schedule = yaml.safe_load((TASKS.parent / 'apply.yml').read_text())[-1]['tasks'][1]['block'][0]
            runtime = dict(jobs=[dict(job, startupPriority=10) for job in jobs.values()],
                           integrations=dict(dependencies={}))
            result = self.run_play(root, [
                {'ansible.builtin.set_fact': {'application_runtime_inputs': runtime,
                                              'application_selection': {'scope': {'libraryOrder': ['szi']}}},
                 'delegate_to': 'localhost', 'delegate_facts': True, 'run_once': True, 'no_log': True},
                schedule,
                {'ansible.builtin.assert': {'that': [
                    "application_start_schedule.scriptOrder == {'szi/nginx/before_start/instance': ['prepare-routes']}"]}},
                # A second walk of the full controller jobs would fail here.
                {'ansible.builtin.set_fact': {'application_runtime_inputs': {'jobs': [None]}},
                 'delegate_to': 'localhost', 'delegate_facts': True, 'run_once': True, 'no_log': True},
                {'ansible.builtin.include_role': {'name': 'platform.core.package_script',
                                                  'tasks_from': 'run_scripts'}}],
                dict(application_runtime_job='{{ jobs[inventory_hostname] }}', jobs=jobs,
                     platform_application_secret_files=paths, application_script_phase='before_start',
                     application_script_scope='instance'), hosts='all', inventory='app1,app2,')
            self.assertEqual(1, result.stdout.count('Выполнение точного сценария пакета'))
            self.assertEqual(1, result.stdout.count('Проверка результата сценария пакета prepare-routes'))
            for host in jobs:
                self.assertEqual([host], (root / host / 'seen').read_text().splitlines())
                self.assertFalse((root / host / '.scripts/.secrets/prepare-routes').exists())
                self.assertNotIn('private-' + host, result.stdout + result.stderr)

    def test_instance_activates_both_hosts_in_parallel_between_once_scripts(self):
        with tempfile.TemporaryDirectory(prefix='application-placement-parallel-') as folder:
            root = Path(folder)
            runtime = root / 'roles/probe_runtime/tasks'
            runtime.mkdir(parents=True)
            shutil.copyfile(TASKS / 'ordered-instance.yml', root / 'ordered-instance.yml')
            shutil.copyfile(TASKS / 'instance-placement.yml', root / 'instance-placement.yml')
            activation = yaml.safe_load((TASKS / 'instance-activate.yml').read_text())
            activation[0]['ansible.builtin.include_role']['name'] = 'probe_runtime'
            (root / 'instance-activate.yml').write_text(yaml.safe_dump(activation))
            (runtime / 'activate_instance.yml').write_text(yaml.safe_dump([
                {'ansible.builtin.command': {'argv': [
                    '/bin/sh', '-c', 'date +%s%N > "$1/start"; sleep "$2"; date +%s%N > "$1/end"',
                    'probe', '{{ application_runtime_job.instancePath }}',
                    "{{ '2' if inventory_hostname == 'node1' else '3' }}",
                ]}, 'changed_when': False},
            ]))
            shutil.copyfile(runtime / 'activate_instance.yml', runtime / 'activate_simple.yml')
            script = root / 'once.sh'
            script.write_text('#!/bin/sh\nset -eu\ndate +%s%N >> "$1"\n'
                              'printf \'{"status":"ok","changed":false}\\n\'\n')
            script.chmod(0o700)
            jobs = []
            for host in ('node1', 'node2'):
                work = root / host
                work.mkdir()
                scripts = [dict(id=phase, phase=phase, scope='instance', path=str(script),
                                argv=[phase], secretInputs={})
                           for phase in ('before_start', 'after_ready')] if host == 'node1' else []
                if host == 'node1':
                    scripts[1:1] = [
                        dict(id='before_remote', phase='before_start', scope='instance', path=str(script),
                             argv=[target], secretInputs={}, target={'hostId': target})
                        for target in ('provider1', 'provider2')
                    ]
                jobs.append(dict(libraryId='szi', instanceId='keycloak', hostId=host,
                                 account=pwd.getpwuid(os.getuid()).pw_name,
                                 instancePath=str(work), scripts=scripts))
            context = {'ansible.builtin.set_fact': dict(platform_application_completed_batches=[],
                application_runtime_inputs=dict(jobs=jobs, integrations=dict(dependencies={}, batches=[]))),
                'delegate_to': 'localhost', 'delegate_facts': True, 'run_once': True}
            variables = dict(application_library_id='szi', application_instance_id='keycloak',
                application_instance_runtime_jobs="{{ hostvars['localhost'].application_runtime_inputs.jobs | selectattr('hostId', 'equalto', inventory_hostname) | list }}",
                platform_application_secret_files={})
            selection = next(task for task in yaml.safe_load((TASKS / 'ordered-library.yml').read_text())
                             if 'application_library_extended_instance_ids' in task.get('ansible.builtin.set_fact', {}))
            self.run_play(root, [context, {'ansible.builtin.set_fact': {
                'application_library_runtime_jobs': '{{ application_instance_runtime_jobs }}',
                'application_prepared_instance_ids': ['keycloak']}}, selection,
                {'ansible.builtin.assert': {'that': "application_library_extended_instance_ids == ['keycloak']"}},
                {'ansible.builtin.include_tasks': str(root / 'ordered-instance.yml')}],
                variables, role_path=root / 'roles', hosts='all', inventory='node2,node1,')
            first, second = root / 'node1', root / 'node2'
            a, b = [int((first / name).read_text()) for name in ('start', 'end')]
            c, d = [int((second / name).read_text()) for name in ('start', 'end')]
            self.assertLess(max(a, c), min(b, d))
            before, provider1, provider2 = [
                int((first / name).read_text()) for name in ('before_start', 'provider1', 'provider2')
            ]
            self.assertLess(before, provider1)
            self.assertLess(provider1, provider2)
            self.assertLessEqual(provider2, min(a, c))
            self.assertGreaterEqual(int((first / 'after_ready').read_text()), max(b, d))
            self.assertFalse((second / 'before_start').exists())
            self.assertFalse((second / 'after_ready').exists())
            self.assertFalse((second / 'provider1').exists())
            self.assertFalse((second / 'provider2').exists())

    def test_shared_delivery_coordinator_remembers_only_successful_fields(self):
        with tempfile.TemporaryDirectory(prefix='application-shared-delta-') as folder:
            root = Path(folder)
            roles = root / 'roles/probe_vault/tasks'
            roles.mkdir(parents=True)
            for step in ('preflight', 'library', 'instance'):
                (roles / (step + '.yml')).write_text(yaml.safe_dump([{
                    'ansible.builtin.set_fact': {'seen': "{{ seen + [{'step': '" + step + "', 'fields': platform_vault_application_job.documents[0].fields | list}] }}"},
                    'delegate_facts': False}]))
            source = yaml.safe_load((TASKS / 'deliver-ready.yml').read_text())
            for task in source:
                if 'ansible.builtin.include_role' in task:
                    task['ansible.builtin.include_role']['name'] = 'probe_vault'
            (root / 'deliver.yml').write_text(yaml.safe_dump(source, sort_keys=False))
            variables = dict(seen=[], platform_application_completed_batches=[], platform_application_delivered_instances=[],
                platform_application_delivered_shared_fields=[], application_runtime_inputs=dict(integrations=dict(
                    dependencies={}, sharedDependencies={'sample/late': ['ready']})),
                application_vault_inputs=dict(instanceJobs=[], libraryJobs=[dict(providerId='vault', libraryId='sample',
                    documents=[dict(mount='secret', document='shared', fields={'early': {}, 'late': {}})])]))
            for name in ('vault_runtime', 'vault_values', 'vault_documents', 'vault_identities', 'secret_files'):
                variables['platform_application_' + name] = {}
            variables['platform_application_secret_root'] = str(root)
            call = {'ansible.builtin.include_tasks': str(root / 'deliver.yml')}
            tasks = [{'ansible.builtin.set_fact': variables}, call, call, {'ansible.builtin.set_fact': {'platform_application_completed_batches': ['ready']}},
                     call, call, {'ansible.builtin.assert': {'that': [
                         "seen | map(attribute='step') | list == ['preflight', 'library', 'preflight', 'library']",
                         "seen | map(attribute='fields') | list == [['early'], ['early'], ['late'], ['late']]",
                         'platform_application_delivered_shared_fields | length == 2']}}]
            self.run_play(root, tasks, variables, role_path=root / 'roles')

    def test_copy_batch_preserves_inputs_and_repeat_changed_zero(self):
        with tempfile.TemporaryDirectory(prefix='script-delivery-') as folder:
            root = Path(folder)
            one, two = root / 'one', root / 'two'
            one.write_text('private-probe-value')
            two.write_text('second-synthetic-value')
            script = root / 'probe.sh'
            script.write_text('#!/bin/sh\nset -eu\n'
                '[ "$(cat "$PLATFORM_SCRIPT_SECRET_FIRST_FILE")" = private-probe-value ]\n'
                '[ "$(cat "$PLATFORM_SCRIPT_SECRET_SECOND_FILE")" = second-synthetic-value ]\n'
                '[ "$(stat -c %a "$PLATFORM_SCRIPT_SECRET_FIRST_FILE")" = 600 ]\n'
                '[ "$(stat -c %a "$PLATFORM_SCRIPT_BATCH_FILE")" = 600 ]\n'
                '[ "$(stat -c %a "$1")" = 600 ]\n'
                '[ "$(wc -c < "$1")" -eq 300000 ]\n'
                '[ ! -e "$PWD/.scripts/.secrets/probe/stale" ]\n'
                'cp "$PLATFORM_SCRIPT_BATCH_FILE" "$PWD/observed.json"\n'
                'changed=false\nif [ ! -f "$PWD/created" ]; then touch "$PWD/created"; changed=true; fi\n'
                'printf \'{"status":"ok","changed":%s}\\n\' "$changed"\n')
            invocations = [['first', '; touch must-not-exist'], ['second', 'line\nbreak']]
            job = dict(id='probe', path=str(script), account=pwd.getpwuid(os.getuid()).pw_name,
                       workingDirectory=str(root), argv=['x' * 300000], fileArgumentIndexes=[0],
                       secretInputs={'first': 'one', 'second': 'two'},
                       invocations=invocations)
            call = {'ansible.builtin.include_role': {'name': 'platform.core.package_script'},
                    'vars': dict(platform_script_job=job, platform_script_secret_files={'one': str(one), 'two': str(two)})}
            stale = root / '.scripts/.secrets/probe'
            stale.mkdir(parents=True)
            (stale / 'stale').write_text('obsolete')
            self.run_play(root, [call])
            repeated = self.run_play(root, [call])
            self.assertIn('changed=0', repeated.stdout)
            self.assertEqual(invocations, json.loads((root / 'observed.json').read_text()))
            self.assertFalse((root / 'must-not-exist').exists())
            self.assertFalse(stale.exists())
            bad = copy.deepcopy(call)
            bad['vars']['platform_script_job']['path'] = str(root / 'missing.sh')
            self.run_play(root, [bad], success=False)
            self.assertFalse(stale.exists())
            script.write_text('#!/bin/sh\n[ -r "$1" ] || exit 1\nexit 7\n')
            failed = self.run_play(root, [call], success=False)
            self.assertIn('APPLICATION_SCRIPT_EXECUTION_FAILED', failed.stdout)
            self.assertFalse(stale.exists())
