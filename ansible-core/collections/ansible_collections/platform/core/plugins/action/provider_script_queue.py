"""Run ordered, controller-only provider scripts within one Ansible task."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

from ansible.plugins.action import ActionBase
from ansible_collections.platform.core.plugins.action.package_script_inputs import stage_inputs
from ansible_collections.platform.core.plugins.module_utils.application_credentials import protected_secret_files, script_failure


def component(name):
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name):
        raise ValueError()
    return name


def private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise ValueError()
    if stat.S_IMODE(info.st_mode) != 0o700:
        path.chmod(0o700)


def prepare_inputs(job, files, directory, account_batch=None):
    inputs = []
    environment = {}
    argv = list(job['argv'])
    for name, ref in job['secretInputs'].items():
        destination = directory / component(name)
        if account_batch and ref == account_batch['id']:
            requests = account_batch['requests']
            protected_secret_files(files, [item['passwordRef'] for item in requests])
            passwords = {item['id']: Path(files[item['passwordRef']]).read_bytes().decode('utf-8')
                         for item in requests}
            source = dict(content=json.dumps(dict(accounts=account_batch['accounts'], passwords=passwords)))
        else:
            protected_secret_files(files, [ref])
            source = dict(src=files[ref])
        inputs.append(dict(source, dest=str(destination), mode='0600'))
        environment['PLATFORM_SCRIPT_SECRET_' + name.upper() + '_FILE'] = str(destination)
    for index in job.get('fileArgumentIndexes', []):
        destination = directory / ('.argument-%d.json' % index)
        inputs.append(dict(dest=str(destination), mode='0600', content=argv[index]))
        argv[index] = str(destination)
    if job.get('invocations'):
        destination = directory / '.batch.json'
        inputs.append(dict(dest=str(destination), mode='0600', content=json.dumps(job['invocations'])))
        environment['PLATFORM_SCRIPT_BATCH_FILE'] = str(destination)
    if inputs:
        stage_inputs(directory, inputs)
    return argv, environment


def run_job(root, job, files, account_batch, execute):
    if job.get('runOn') != 'execution_node' or job.get('assetFiles'):
        raise ValueError()
    scripts = root / '.scripts'
    private_directory(scripts)
    private_directory(scripts / '.secrets')
    name = component(job['id'])
    executable = scripts / name
    directory = scripts / '.secrets' / name
    if directory.exists():
        shutil.rmtree(directory)
    try:
        subprocess.run(['install', '-C', '-T', '-m', '0700', '--', job['path'], str(executable)],
                       check=True, capture_output=True)
        argv, environment = prepare_inputs(job, files, directory, account_batch)
        timeout = 300 * max(1, len(job.get('invocations', [])))
        result = execute(['timeout', '--kill-after=2s', str(timeout) + 's', str(executable), *argv], environment)
        failure = script_failure(result, [directory / key for key in job['secretInputs']])
        if failure:
            return dict(failed=True, diagnostic=failure, script=name)
        return dict(changed=bool(json.loads(result['stdout'])['changed']))
    finally:
        if directory.exists():
            shutil.rmtree(directory)


class ActionModule(ActionBase):
    TRANSFERS_FILES = False
    _requires_connection = False

    def run(self, tmp=None, task_vars=None):
        if self._task.check_mode:
            return dict(changed=False, skipped=True)
        args = self._task.args
        changed = False
        try:
            root = Path(args['project_root'])
            if not root.is_absolute() or root.resolve() != root:
                raise ValueError()
            def execute(argv, environment):
                original = self._task.environment
                try:
                    self._task.environment = list(original or []) + [environment]
                    return self._execute_module(
                        module_name='ansible.builtin.command',
                        module_args=dict(argv=argv, chdir=str(root)),
                        task_vars=task_vars, tmp=tmp)
                finally:
                    self._task.environment = original

            queue = [(job, None) for job in args['hooks']]
            account = args.get('account')
            if account:
                queue.append((account['script'], dict(account, id=args['batch_id'])))
            for job, batch in queue:
                result = run_job(root, job, args['files'], batch, execute)
                if result.get('failed'):
                    return dict(changed=changed, diagnostic=result['diagnostic'], script=result['script'])
                changed |= result['changed']
            return dict(changed=changed, stdout=json.dumps(dict(status='ok', changed=result['changed'])))
        except Exception:
            return dict(changed=changed, failed=True, msg='APPLICATION_PROVIDER_SCRIPT_QUEUE_FAILED')
