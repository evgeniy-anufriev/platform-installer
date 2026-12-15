"""Pass Kafka's two SCRAM configuration streams without named files."""

import fcntl
import os
import subprocess

from ansible.module_utils.basic import AnsibleModule


def main():
    module = AnsibleModule(argument_spec={
        'executable': {'type': 'path', 'required': True},
        'bootstrap_server': {'type': 'str', 'required': True},
        'username': {'type': 'str', 'required': True},
        'command_config': {'type': 'str', 'required': True, 'no_log': True},
        'scram_config': {'type': 'str', 'required': True, 'no_log': True},
    })
    values = module.params
    try:
        descriptor = os.memfd_create('kafka-scram-config', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        with os.fdopen(descriptor, 'wb') as config:
            os.fchmod(descriptor, 0o600)
            config.write(values['scram_config'].encode('utf-8'))
            config.flush()
            fcntl.fcntl(descriptor, fcntl.F_ADD_SEALS,
                        fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
            command = [
                values['executable'], '--bootstrap-server', values['bootstrap_server'],
                '--command-config', '/dev/stdin', '--alter', '--entity-type', 'users',
                '--entity-name', values['username'], '--add-config-file', f'/proc/self/fd/{descriptor}',
            ]
            result = subprocess.run(command, input=values['command_config'].encode('utf-8'),
                                    pass_fds=(descriptor,), stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, check=False)
    except (AttributeError, OSError):
        module.fail_json(msg='APPLICATION_KAFKA_ACCOUNT_COMMAND_UNAVAILABLE')
    module.exit_json(changed=result.returncode == 0, rc=result.returncode)


if __name__ == '__main__':
    main()
