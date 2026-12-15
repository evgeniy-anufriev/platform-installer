"""Validate a completed script without templating or publishing its raw result."""
from ansible.plugins.action import ActionBase


class ActionModule(ActionBase):
    _requires_connection = False

    def run(self, tmp=None, task_vars=None):
        result = task_vars['platform_script_result']
        failure = result.get('diagnostic')
        if failure:
            return dict(failed=True, changed=False, msg=failure)
        return dict(changed=bool(result.get('script_changed')), msg='APPLICATION_SCRIPT_RECONCILED')
