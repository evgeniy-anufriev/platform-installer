import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import execution_lifecycle
import execution_protocol


class ExecutionPathsTests(unittest.TestCase):
    def test_installed_state_root(self):
        release = "/data/installer/runtime/releases/" + "a" * 64
        tool = "/ansible-core/tools/execution_lifecycle.py"
        self.assertEqual(execution_lifecycle._execution_state_root(release + tool),
                         "/data/installer/execution")
        self.assertEqual(execution_lifecycle._execution_state_root("/checkout" + tool),
                         "/var/lib/platform-installer/execution")

    def test_candidate_archive(self):
        with patch.dict(os.environ, {"PLATFORM_INSTALLER_TEMPORARY_ROOT": "/data/tmp"}):
            self.assertEqual(execution_protocol._candidate_archive_path("installer-1"),
                             "/data/tmp/platform-installer/execution-plan/installer-1/project.tar")
            os.environ["PLATFORM_INSTALLER_TEMPORARY_ROOT"] = "/data/../tmp"
            with self.assertRaises(execution_lifecycle.LifecycleError):
                execution_protocol._candidate_archive_path("installer-1")
