"""Deliver Docker-save TARs over the current Ansible connection without hashing."""
import os
import posixpath
import re
import shlex
import time

from ansible.errors import AnsibleActionFail
from ansible.plugins.action import ActionBase


class ActionModule(ActionBase):
    TRANSFERS_FILES = True
    _supports_check_mode = False

    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        directory = self._task.args['directory']
        if (not posixpath.isabs(directory) or posixpath.normpath(directory) != directory
                or not posixpath.basename(directory).startswith('.application-image-')):
            raise AnsibleActionFail('APPLICATION_IMAGE_ARCHIVE_PATH_INVALID')
        if 'src' in self._task.args:
            self._send(self._task.args['src'], posixpath.join(directory, 'image.tar'))
        else:
            self._deliver(directory, task_vars)
        result['changed'] = True
        return result

    def _send(self, source, destination):
        if not os.path.isabs(source) or os.path.islink(source) or not os.path.isfile(source):
            raise AnsibleActionFail('APPLICATION_IMAGE_ARCHIVE_PATH_INVALID')
        self._transfer_file(source, destination)

    def _ssh(self, script):
        if self._low_level_execute_command(script, sudoable=False)['rc'] != 0:
            raise AnsibleActionFail('APPLICATION_IMAGE_ARCHIVE_INVALID')

    def _deliver(self, directory, task_vars):
        args = self._task.args
        sources, sizes = args['archives'], args['sizes']
        account = args['account']
        timeout = int(args['timeout'])
        jobs = self.get_shell_option('async_dir')
        if (not isinstance(sources, list) or not isinstance(sizes, list)
                or not sources or len(sources) != len(sizes) or timeout <= 0
                or not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_.-]*[$]?', account)
                or posixpath.dirname(jobs) != directory or not re.fullmatch(r'jobs-[0-9]+', posixpath.basename(jobs))):
            raise AnsibleActionFail('APPLICATION_IMAGE_ARCHIVE_INVALID')

        # File transfer uses the SSH account. A different Docker account only
        # needs traversal, read access to its TAR and its own async results.
        user = shlex.quote(account)
        self._ssh(f'''set -eu
mkdir -m 700 -- {shlex.quote(jobs)}
if [ "$(id -un)" != {user} ]; then
  setfacl -m u:{user}:--x -- {shlex.quote(directory)}
  setfacl -m u:{user}:rwx -- {shlex.quote(jobs)}
fi''')
        paths = [posixpath.join(directory, f'image-{i}.tar') for i in range(2)]
        self._send(sources[0], paths[0])
        for i, size in enumerate(sizes):
            current, following = paths[i % 2], paths[1 - i % 2]
            # The previous load is complete. Free its slot before prefetch.
            self._ssh(f'''set -eu
rm -f -- {shlex.quote(following)}
file={shlex.quote(current)}
[ -f "$file" ] && [ ! -L "$file" ] && [ "$(stat -c %s -- "$file")" = {int(size)} ] || exit 1
chmod 600 -- "$file"
if [ "$(id -un)" != {user} ]; then
  setfacl -m u:{user}:r-- -- "$file"
fi''')
            more = i + 1 < len(sources)
            # Only the target command runs asynchronously. Keep all Ansible
            # connection I/O on this worker and drain the job on transfer error.
            saved = self._task.async_val
            try:
                self._task.async_val = timeout if more else 0
                load = self._execute_module(module_name='ansible.builtin.command',
                    module_args=dict(argv=['docker', 'load', '--input', current]),
                    task_vars=task_vars, wrap_async=more)
            finally:
                self._task.async_val = saved
            if load.get('failed') or load.get('rc', 0) or (more and not load.get('ansible_job_id')):
                raise AnsibleActionFail('APPLICATION_IMAGE_LOAD_FAILED')
            if more:
                try:
                    self._send(sources[i + 1], following)
                finally:
                    self._wait(load['ansible_job_id'], jobs, timeout, task_vars)
        self._ssh('rm -f -- ' + shlex.quote(current))

    def _wait(self, jid, directory, timeout, task_vars):
        deadline = time.monotonic() + timeout + 5
        while True:
            status = self._execute_module(module_name='ansible.legacy.async_status',
                module_args=dict(jid=jid, mode='status', _async_dir=directory), task_vars=task_vars)
            if status.get('failed') or status.get('rc', 0):
                raise AnsibleActionFail('APPLICATION_IMAGE_LOAD_FAILED')
            if status.get('finished'):
                return
            if time.monotonic() >= deadline:
                raise AnsibleActionFail('APPLICATION_IMAGE_LOAD_TIMEOUT')
            time.sleep(1)
