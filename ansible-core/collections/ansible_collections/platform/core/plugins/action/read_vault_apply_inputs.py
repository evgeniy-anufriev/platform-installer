"""Read an operation's approved Vault inputs in the Ansible controller."""
import json
import os
import re

from ansible.plugins.action import ActionBase
from ansible_collections.platform.core.plugins.module_utils.vault_apply_inputs import ApplyInputs


class ActionModule(ActionBase):
    TRANSFERS_FILES = False

    def run(self, tmp=None, task_vars=None):
        if not self._task.no_log:
            return dict(failed=True, msg='VAULT_APPLY_REQUIRES_NO_LOG')
        try:
            fd = int(os.environ['PLATFORM_VAULT_APPLY_INPUTS_FD'])
            if fd < 3:
                raise ValueError()
            maximum = 512 * 1024
            raw = os.pread(fd, maximum + 1, 0)
            if len(raw) > maximum:
                raise ValueError()
            groups = json.loads(raw)
            if not isinstance(groups, list) or not 1 <= len(groups) <= 16:
                raise ValueError()
            values = {}
            for group in groups:
                scope, aliases = group['scope'], group['aliases']
                if (set(group) != {'scope', 'aliases'} or set(aliases) != set(scope['requirements'])
                        or any(not isinstance(alias, str) or
                               re.fullmatch(r'[a-z][a-z0-9._:-]{0,255}', alias) is None for alias in aliases.values())
                        or len(set(aliases.values())) != len(aliases) or values.keys() & set(aliases.values())):
                    raise ValueError()
                inputs = ApplyInputs(**scope)
                values.update({aliases[ref]: value for ref, value in inputs.read_batch(scope['requirements']).items()})
            return dict(changed=False, ansible_facts={'_platform_vault_secret_values': values}, _ansible_no_log=True)
        except (KeyError, TypeError, ValueError, OSError):
            return dict(failed=True, msg='VAULT_APPLY_ANSIBLE_INPUTS_FAILED', _ansible_no_log=True)
