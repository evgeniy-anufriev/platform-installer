"""Exercise the actual APT transaction with command fixtures on the execution node."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]
TASKS = ROOT / "services/bind/ansible_collections/platform/bind/roles/bind/tasks"
BUILD = "9.18.50-alt3.8c198236bc:c10f2+123.4.5.6@123"
PACKAGES = ("bind", "bind-utils")


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires Ansible")
class BindAltPackages(unittest.TestCase):
    def test_exact_pair_before_mutation(self):
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        start = next(i for i, task in enumerate(main) if task.get("register") == "_bind_source_gate")
        end = next(i for i, task in enumerate(main) if task.get("ansible.builtin.include_tasks") == "alt_layout.yml")
        selection = main[start:end + 1]
        selection[-1]["ansible.builtin.include_tasks"] = str(TASKS / "alt_layout.yml")
        install = yaml.safe_load((TASKS / "alt_install.yml").read_text())
        transaction = next(i for i, task in enumerate(install) if "block" in task)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = dict(os.environ, QA=temp, PATH=temp + os.pathsep + os.environ["PATH"],
                       ANSIBLE_COLLECTIONS_PATH=str(ROOT / "ansible-core/collections"))
            for name, script in {
                "awk": 'echo os >> "$QA/calls"; cat "$QA/os"',
                "apt-cache": 'echo query >> "$QA/calls"; cat "$QA/index"',
                "apt-get": 'echo "$@" >> "$QA/calls"; cp "$QA/expected" "$QA/installed"',
                "rpm": 'cat "$QA/installed"',
            }.items():
                command = root / name
                command.write_text("#!/bin/sh\n" + script + "\n")
                command.chmod(0o700)
            expected = "".join(f"{p}.x86_64=(none):{BUILD}\n" for p in PACKAGES)
            (root / "expected").write_text(expected)
            for case in ("fresh", "repeat", "foreign", "mixed", "installed", "incomplete",
                         "red_empty", "red_other", "alt_empty", "alt_other", "complete"):
                with self.subTest(case=case):
                    red = case.startswith("red_")
                    (root / "os").write_text("redos\n" if red else "altlinux\nc10f2\n")
                    variables = dict(platform_bind_phase="prepare", platform_execution_service_deployment="dns",
                                     platform_desired_state=dict(serviceDeployments={}), platform_deployments={})
                    if case.endswith(("_empty", "_other")):
                        variables["platform_artifact_source_authorities_by_deployment"] = (
                            {} if case.endswith("_empty") else {"other": {}})
                    if case == "incomplete":
                        variables["platform_artifact_source_authorities_by_deployment"] = {"dns": {"bind": {}}}
                    if case == "complete":
                        variables["platform_artifact_source_authorities_by_deployment"] = {"dns": {
                            p: dict(apiVersion="platform.installer/artifact-source-authority/v1alpha1",
                                    kind="ArtifactSourceAuthority", sourcePolicy="REPOSITORY_THEN_OFFLINE",
                                    repository=dict(kind="REPOSITORY"), offlineBundle=None,
                                    requirement=dict(id="dns:" + p, serviceDeployment="dns", requirementId=p,
                                                     name=p, os="altlinux", architecture="x86_64", version="9.18.50"))
                            for p in PACKAGES}}
                    check = {"ansible.builtin.assert": {"that": "_bind_release == ['redos'] and _bind_source_gate is skipped"}}
                    play = [dict(hosts="localhost", connection="local", gather_facts=False,
                                 vars=variables, tasks=selection + ([check] if red else install[:transaction + 1]))]
                    (root / "play.yml").write_text(yaml.safe_dump(play))
                    versions = [BUILD, BUILD]
                    if case == "foreign":
                        versions = [BUILD.replace("c10f2", "p11")] * 2
                    if case == "mixed":
                        versions[1] = BUILD.replace("alt3", "alt4")
                    (root / "index").write_text("".join(
                        f"Package: {p}\nArchitecture: x86_64\nVersion: {v}\nFilename: {p}.rpm\n\n"
                        for p, v in zip(PACKAGES, versions)))
                    (root / "installed").write_text(expected if case == "repeat" else
                                                   expected.replace("alt3", "alt1") if case == "installed" else "")
                    (root / "calls").write_text("")
                    result = subprocess.run(["ansible-playbook", "-i", "localhost,", str(root / "play.yml")],
                                            capture_output=True, env=env, text=True, timeout=120)
                    self.assertEqual(0 if red or case in ("fresh", "repeat", "complete") else 2, result.returncode,
                                     result.stdout + result.stderr)
                    calls = [] if case == "incomplete" else ["os"]
                    if case.startswith("alt_"):
                        self.assertIn("BIND_ALT_SOURCE_AUTHORITY_MISSING", result.stdout)
                    if case not in ("incomplete", "alt_empty", "alt_other") and not red:
                        calls.append("query")
                    if case in ("fresh", "complete"):
                        evr = BUILD.split("@")[0]
                        calls.append(f"-y --no-remove install -- bind={evr} bind-utils={evr}")
                    self.assertEqual(calls, (root / "calls").read_text().splitlines())
