"""Use the production Vault APT-RPM tasks against local package command fixtures."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml
from jinja2 import Environment, StrictUndefined


ROOT = Path(__file__).resolve().parents[3]
ROLE = ROOT / "services/vault/ansible_collections/platform/vault/roles/vault_tls"
VAULT = "1:1.13.12-alt8:c10f2+396093.100.2.1@123"
ROTATE = "3.20.1-alt2:c10f2+348656.1600.5.1@456"


class VaultTemplateTests(unittest.TestCase):
    def test_audit_api_permission_only_on_supported_alt_members(self):
        template = Environment(undefined=StrictUndefined, trim_blocks=True).from_string(
            (ROLE / "templates/vault.hcl.j2").read_text())
        option = "unsafe_allow_api_audit_creation = true"
        for slot in (0, 1):
            member = dict(slot=slot, instance_name="vault-1", config_directory="/etc/vault",
                          data_directory="/var/lib/vault", address="192.0.2.1", api_port=8200, cluster_port=8201)
            args = dict(vault_member=member, platform_vault_mode="raft-ha", _platform_vault_instances=[member])
            baseline = template.render(**args)
            self.assertNotIn("unsafe_allow", baseline)
            self.assertIn("tls_disable = false", baseline)
            self.assertIn('tls_min_version = "tls12"', baseline)
            for release in (["redos"], ["altlinux", "p10"], ["altlinux", "c10f2"], ["altlinux", "p11"]):
                rendered = template.render(**args, _vault_release=release)
                expected = int(release[-1] in ("c10f2", "p11"))
                self.assertEqual(rendered.count(option), expected)
                self.assertEqual(rendered.replace(option + "\n", ""), baseline)


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires Ansible")
class AltVaultTests(unittest.TestCase):
    def test_exact_transaction_repeat_and_conflicts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, script in {
                "apt-cache": 'echo query >> "$QA/calls"; cat "$QA/index"',
                "apt-get": 'echo "$@" >> "$QA/calls"; cp "$QA/expected" "$QA/installed"; cp "$QA/after" "$QA/unit"',
                "rpm": 'cat "$QA/installed"',
                "systemctl": 'cat "$QA/unit"',
            }.items():
                tool = root / name
                tool.write_text("#!/bin/sh\n" + script + "\n")
                tool.chmod(0o700)
            env = dict(os.environ, QA=temp, PATH=temp + os.pathsep + os.environ["PATH"],
                       ANSIBLE_COLLECTIONS_PATH=str(ROOT / "ansible-core/collections"))
            play = root / "play.yml"
            main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
            probe = next(task for group in main for task in group.get("block", [])
                         if task.get("register") == "_platform_vault_default_unit")
            play.write_text(yaml.safe_dump([dict(
                hosts="localhost", connection="local", gather_facts=False,
                vars={"_vault_release": ["altlinux", "c10f2"]},
                tasks=[probe] + [{"include_tasks": str(ROLE / "tasks" / filename)}
                       for filename in ("alt_preflight.yml", "alt_install.yml")])]))
            expected = f"vault.x86_64={VAULT}\nlogrotate.x86_64=(none):{ROTATE}\n"
            (root / "expected").write_text(expected)
            index = "".join(f"Package: {name}\nArchitecture: x86_64\nVersion: {v}\nFilename: {name}.rpm\n\n"
                            for name, v in (("vault", VAULT), ("logrotate", ROTATE)))
            disabled = "LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled\n"
            absent = "LoadState=not-found\nActiveState=inactive\nUnitFileState=\n"
            enabled = disabled.replace("disabled", "enabled")
            for case in ("fresh", "repeat", "epoch", "branch", "missing", "installed", "enabled",
                         "enabled_partial", "enabled_after"):
                with self.subTest(case=case):
                    (root / "calls").write_text("")
                    (root / "unit").write_text(enabled if case in ("enabled", "enabled_partial") else
                                               absent if case in ("fresh", "enabled_after") else disabled)
                    (root / "after").write_text(enabled if case == "enabled_after" else disabled)
                    (root / "installed").write_text(
                        expected.splitlines()[0] + "\n" if case == "enabled_partial" else
                        expected if case in ("repeat", "enabled") else
                        expected.replace("3.20.1", "3.21.1") if case == "installed" else "")
                    (root / "index").write_text({
                        "epoch": index.replace("1:1.13", "2:1.13"),
                        "branch": index.replace("c10f2+", "p11+"),
                        "missing": index.split("Package: logrotate")[0],
                    }.get(case, index))
                    result = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                                            env=env, capture_output=True, text=True, timeout=120)
                    self.assertEqual(0 if case in ("fresh", "repeat") else 2, result.returncode,
                                     result.stdout + result.stderr)
                    calls = [] if case in ("enabled", "enabled_partial") else ["query"]
                    if case in ("fresh", "enabled_after"):
                        calls.append(f"-y --no-remove install -- vault={VAULT.split('@')[0]} logrotate={ROTATE.split('@')[0]}")
                    self.assertEqual(calls, (root / "calls").read_text().splitlines())
