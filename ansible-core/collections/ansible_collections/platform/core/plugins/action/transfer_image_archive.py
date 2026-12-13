"""Transfer a Docker-save archive without the two SHA-1 passes of builtin.copy."""
import os
import posixpath

from ansible.errors import AnsibleActionFail
from ansible.plugins.action import ActionBase


class ActionModule(ActionBase):
    TRANSFERS_FILES = True
    _supports_check_mode = False

    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        source = self._task.args['src']
        directory = self._task.args['directory']
        if (not os.path.isabs(source) or os.path.islink(source) or not os.path.isfile(source)
                or not posixpath.isabs(directory) or posixpath.normpath(directory) != directory
                or not posixpath.basename(directory).startswith('.application-image-')):
            raise AnsibleActionFail('APPLICATION_IMAGE_ARCHIVE_PATH_INVALID')
        self._transfer_file(source, posixpath.join(directory, 'image.tar'))
        result['changed'] = True
        return result
