#!/usr/bin/python
"""Run Docker and Compose operations under the account selected by the playbook."""
import json

from ansible.module_utils.basic import AnsibleModule


def restart_changed_container(module, job):
    rc, output, _ = module.run_command(['docker', 'container', 'inspect', job['container']])
    if rc:
        module.fail_json(msg='APPLICATION_CONTAINER_INSPECT_FAILED', rc=rc)
    try:
        container = json.loads(output)[0]
        unchanged = (container['Id'] == job['previous_id'] and
                     container['State']['StartedAt'] == job['previous_started_at'])
    except (ValueError, KeyError, TypeError, IndexError):
        module.fail_json(msg='APPLICATION_CONTAINER_INSPECT_INVALID')
    if not unchanged:
        module.exit_json(changed=False)
    rc, _, _ = module.run_command(job['compose_argv'] + ['restart', '--no-deps', job['instance']])
    if rc:
        module.fail_json(msg='APPLICATION_CONTAINER_RESTART_FAILED', rc=rc)
    module.exit_json(changed=True)


def main():
    module = AnsibleModule(argument_spec=dict(
        compose=dict(type='list', elements='dict'),
        restart_changed=dict(type='dict', options=dict(
            container=dict(type='str', required=True),
            compose_argv=dict(type='list', elements='str', required=True),
            instance=dict(type='str', required=True),
            previous_id=dict(type='str', required=True),
            previous_started_at=dict(type='str', required=True)))),
        required_one_of=[('compose', 'restart_changed')],
        mutually_exclusive=[('compose', 'restart_changed')],
        supports_check_mode=True)
    if module.params['restart_changed'] is not None:
        if module.check_mode:
            module.exit_json(changed=False, skipped=True)
        restart_changed_container(module, module.params['restart_changed'])
    configurations = {}
    for job in module.params['compose']:
        rc, output, _ = module.run_command(job['argv'] + ['config', '--format', 'json'])
        if rc:
            module.fail_json(msg='APPLICATION_CORE_COMPOSE_PROJECTION_INVALID', instance=job['id'], rc=rc)
        try:
            configurations[job['id']] = json.loads(output)
        except ValueError:
            module.fail_json(msg='APPLICATION_CORE_COMPOSE_PROJECTION_INVALID', instance=job['id'])
    module.exit_json(changed=False, configurations=configurations)


if __name__ == '__main__':
    main()
