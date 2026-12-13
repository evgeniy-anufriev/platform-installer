"""Validate a completed script without templating or publishing its raw result."""
import json

from ansible.plugins.action import ActionBase
from ansible_collections.platform.core.plugins.module_utils.application_credentials import script_failure


class ActionModule(ActionBase):
    _requires_connection = False

    def run(self, tmp=None, task_vars=None):
        result = task_vars['platform_script_result']
        failure = script_failure(result, self._task.args['secret_paths'])
        if failure:
            return dict(failed=True, changed=False, msg=failure)
        return dict(changed=bool(json.loads(result['stdout'])['changed']), msg='APPLICATION_SCRIPT_RECONCILED')
