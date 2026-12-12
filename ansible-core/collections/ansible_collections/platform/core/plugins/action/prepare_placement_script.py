"""Stage one placement invocation with the standard Ansible copy action."""
from ansible.plugins.action import ActionBase
from ansible_collections.platform.core.plugins.module_utils.application_credentials import protected_secret_files


class ActionModule(ActionBase):
    TRANSFERS_FILES = True

    def run(self, tmp=None, task_vars=None):
        args = self._task.args
        try:
            protected_secret_files(args['files'], args['refs'])
            changed = False
            for path, state in ((args['directory'], 'directory'), (args['private'], 'absent'),
                                (args['inputs'], 'directory')):
                if not path:
                    continue
                params = dict(path=path, state=state)
                if state == 'directory':
                    params.update(owner=args['account'], mode='0700')
                result = self._execute_module(module_name='ansible.builtin.file', module_args=params,
                                              task_vars=task_vars, tmp=tmp)
                if result.get('failed'):
                    return dict(failed=True, msg='APPLICATION_SCRIPT_DIRECTORY_FAILED')
                if path == args['directory']:
                    changed = result['changed']
            for item in args['delivery']:
                task = self._task.copy()
                task.action = 'ansible.builtin.copy'
                task.args = {key: item[key] for key in ('src', 'dest', 'mode', 'content', 'decrypt') if key in item}
                task.args['owner'] = args['account']
                copy_action = self._shared_loader_obj.action_loader.get(
                    task.action, task=task, connection=self._connection, play_context=self._play_context,
                    loader=self._loader, templar=self._templar, shared_loader_obj=self._shared_loader_obj)
                result = copy_action.run(task_vars=task_vars)
                if result.get('failed'):
                    return dict(failed=True, msg='APPLICATION_SCRIPT_DELIVERY_FAILED')
                if not item['temporary']:
                    changed |= result['changed']
            return dict(changed=changed)
        except Exception:
            return dict(failed=True, msg='APPLICATION_SCRIPT_INPUT_STAGING_FAILED')
