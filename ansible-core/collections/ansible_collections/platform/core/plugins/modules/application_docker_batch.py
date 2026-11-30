#!/usr/bin/python
"""Read separate Compose projects under the account selected by the playbook."""
import json

from ansible.module_utils.basic import AnsibleModule


def main():
    module = AnsibleModule(argument_spec=dict(
        compose=dict(type='list', elements='dict', required=True)),
        supports_check_mode=True)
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
