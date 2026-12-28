"""Exercise production preflight and APT pinning without installing host RPMs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]
SERVICE = ROOT / "services/postgresql"
TASKS = SERVICE / "ansible_collections/platform/postgresql/roles/postgresql/tasks"


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires Ansible")
class AltPackages(unittest.TestCase):
    def test_recovery_prefers_packaged_alt_tools(self):
        plays = yaml.safe_load((SERVICE / "playbooks/apply.yml").read_text())
        environments = [p["environment"] for p in plays if "environment" in p]
        self.assertEqual(3, len(environments))
        self.assertEqual(1, len(set(environments)))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("psql", "pg_autoctl"):
                tool = root / name
                tool.write_text("#!/bin/sh\nexit 1\n")
                tool.chmod(0o700)
            play = dict(hosts="localhost", gather_facts=False, connection="local", environment=environments[0],
                        tasks=[{"set_fact": {"_pg_alt": True}},
                               {"shell": 'echo "$PATH"; command -v psql || true; command -v pg_autoctl || true',
                                "register": "paths", "changed_when": False},
                               {"assert": {"that": ["paths.stdout_lines[0].startswith('/usr/bin:')",
                                                    "shadow not in paths.stdout"]}}], vars={"shadow": temp})
            path = root / "play.yml"
            path.write_text(yaml.safe_dump([play]))
            result = subprocess.run(["ansible-playbook", "-i", "localhost,", str(path)],
                                    env=dict(os.environ, PATH=temp + os.pathsep + os.environ["PATH"]),
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_sp_manual_standalone_ha_and_wrong_branch(self):
        packages = yaml.safe_load((SERVICE / "service.yml").read_text())["x-targetRequirements"]["altlinux"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, script in {
                "apt-cache": 'echo query >> "$QA/calls"; cat "$QA/index"',
                "rpm": 'if test -f "$QA/installed"; then cat "$QA/installed"; fi',
                "apt-get": 'echo "$@" >> "$QA/calls"; cp "$QA/expected" "$QA/installed"',
            }.items():
                tool = root / name
                tool.write_text("#!/bin/sh\n" + script + "\n")
                tool.chmod(0o700)
            env = dict(os.environ, QA=temp, PATH=temp + os.pathsep + os.environ["PATH"],
                       ANSIBLE_COLLECTIONS_PATH=str(ROOT / "ansible-core/collections"))
            for ha, branch in ((False, "c10f2"), (True, "c10f2"), (True, "p11")):
                with self.subTest(ha=ha, branch=branch):
                    versions = {}
                    for item in packages:
                        if not ha and item["id"] == "pg-auto-failover":
                            continue
                        release = {"pg-auto-failover": "2.1-alt1",
                                   "postgresql-openssl": "1.1.1w-alt0.p10.4"}.get(item["id"], "15.20-alt0.c10f2.1")
                        versions[item["name"]] = f"{release}:{branch}+123.1.1@1234567890"
                    (root / "calls").write_text("")
                    (root / "installed").unlink(missing_ok=True)
                    if not ha:
                        (root / "installed").write_text("postgresql15-pg-auto-failover.x86_64=2.1-alt1:c10f2+1@123\n")
                    (root / "index").write_text("".join(
                        f"Package: {name}\nArchitecture: x86_64\nVersion: {v}\nFilename: {name}.rpm\n\n"
                        for name, v in versions.items()))
                    (root / "expected").write_text("".join(f"{n}.x86_64={v}\n" for n, v in versions.items()))
                    variables = dict(_pg_sp=True, _pg_release={"stdout_lines": ["ID=altlinux", "ALT_BRANCH_ID=c10f2"]},
                                     platform_postgresql_binary_directory="", platform_postgresql_advanced_config={},
                                     platform_postgresql_mode="pg_auto_failover" if ha else "standalone")
                    install = yaml.safe_load((TASKS / "alt_install.yml").read_text())
                    tasks = [{"include_tasks": str(TASKS / "alt_preflight.yml")}]
                    tasks.extend(t for t in install if "ansible.builtin.command" in t)
                    play = root / "play.yml"
                    play.write_text(yaml.safe_dump([dict(hosts="localhost", connection="local", gather_facts=False,
                                                        vars=variables, tasks=tasks)]))
                    result = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)], env=env,
                                            capture_output=True, text=True, timeout=120)
                    calls = (root / "calls").read_text().splitlines()
                    self.assertEqual(0 if branch == "c10f2" else 2, result.returncode, result.stdout + result.stderr)
                    self.assertEqual("query", calls[0])
                    self.assertEqual(2 if branch == "c10f2" else 1, len(calls))
                    if branch == "c10f2":
                        args = calls[1].split()
                        self.assertEqual(["-y", "--no-remove", "install", "--"], args[:4])
                        self.assertCountEqual([n + "=" + v.split("@")[0] for n, v in versions.items()], args[4:])
