"""Execute the package with private stdin and return sanitized diagnostics."""
import json

from ansible.plugins.action import ActionBase
from ansible_collections.platform.core.plugins.module_utils.application_credentials import (
    script_command_args, script_failure, script_secret_inputs,
)


class ActionModule(ActionBase):
    TRANSFERS_FILES = False

    def run(self, tmp=None, task_vars=None):
        args = self._task.args
        if not self._task.no_log:
            return dict(diagnostic=dict(code='APPLICATION_SCRIPT_REQUIRES_NO_LOG'))
        try:
            secrets = script_secret_inputs(args['bindings'], args['files'], args['values'], args.get('account_batch'))
        except Exception:
            return dict(diagnostic=dict(code='APPLICATION_SCRIPT_RUNTIME_SECRET_REQUIRED'))
        if secrets and not self._is_pipelining_enabled('new'):
            return dict(diagnostic=dict(code='APPLICATION_SCRIPT_STDIN_PIPELINING_REQUIRED'))
        result = self._execute_module(
            module_name='ansible.builtin.command',
            module_args=script_command_args(args['argv'], args['directory'], secrets),
            task_vars=task_vars, tmp=tmp,
        )
        failure = script_failure(result, secret_values=secrets.values())
        if failure:
            return dict(diagnostic=failure)
        return dict(script_changed=json.loads(result['stdout'])['changed'])
