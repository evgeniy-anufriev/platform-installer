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
from ansible_collections.platform.core.plugins.module_utils.application_credentials import (script_command_args, script_failure, script_secret_inputs)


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


def prepare_inputs(job, directory):
    inputs = []
    environment = {}
    argv = list(job['argv'])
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


def run_job(root, job, files, values, account_batch, execute):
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
        argv, environment = prepare_inputs(job, directory)
        secrets = script_secret_inputs(job['secretInputs'], files, values, account_batch)
        timeout = 300 * max(1, len(job.get('invocations', [])))
        result = execute(['timeout', '--kill-after=2s', str(timeout) + 's', str(executable), *argv], environment, secrets)
        failure = script_failure(result, secret_values=secrets.values())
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
            def execute(argv, environment, secrets):
                if secrets and not self._is_pipelining_enabled('new'):
                    return dict(msg='APPLICATION_SCRIPT_STDIN_PIPELINING_REQUIRED')
                original = self._task.environment
                try:
                    self._task.environment = list(original or []) + [environment]
                    return self._execute_module(
                        module_name='ansible.builtin.command',
                        module_args=script_command_args(argv, str(root), secrets),
                        task_vars=task_vars, tmp=tmp)
                finally:
                    self._task.environment = original

            queue = [(job, None) for job in args['hooks']]
            account = args.get('account')
            if account:
                queue.append((account['script'], dict(account, id=args['batch_id'])))
            for job, batch in queue:
                result = run_job(root, job, args['files'], args.get('values', {}), batch, execute)
                if result.get('failed'):
                    return dict(changed=changed, diagnostic=result['diagnostic'], script=result['script'])
                changed |= result['changed']
            return dict(changed=changed, stdout=json.dumps(dict(status='ok', changed=result['changed'])))
        except Exception:
            return dict(changed=changed, failed=True, msg='APPLICATION_PROVIDER_SCRIPT_QUEUE_FAILED')
