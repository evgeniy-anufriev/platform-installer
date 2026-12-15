"""Real Ansible process boundaries for PKI single-pass resolution.

Only synthetic local hosts and temporary roots are used. No Vault, system
services, credentials, privilege escalation or installed PKI are touched.
The standalone boundary test deliberately stops at the missing-secret guard;
it proves real mutation/include execution without issuing certificates.
"""

import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pki_test_fixture import isolated_deploy_role

import yaml

if os.name == "posix":
    import grp
    import pwd


CORE = Path(__file__).resolve().parents[1]
TAG = "platform_installer_pki_materialization"
ROLE = "platform.core.pki_materialize"
MATCH_TASK = "Проверка соответствия заново рассчитанных планов PKI ранее применённым"


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is required")
class PKISinglePassResolutionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pki-single-pass-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.deploy_role = isolated_deploy_role(self.root)
        self.sequence = 0
        self.desired = {
            "certificateAuthorities": {"qa-ca": {"mode": "MANAGED", "commonName": "QA CA"}},
            "certificateProfiles": {"qa-cert": {"authorityRef": "qa-ca"}},
            "tlsProfiles": {"qa-tls": {
                "certificateProfileRef": "qa-cert", "scope": "DEPLOYMENT",
                "storePasswordSecretRef": "runtime:qa-missing-password",
            }},
            "serviceDeployments": {
                "alpha": {"serviceType": "kafka", "configuration": {"tlsProfile": "qa-tls"}},
                "bravo": {"serviceType": "kafka", "configuration": {"tlsProfile": "qa-tls"}},
            },
        }
        self.variables = {
            "platform_project_id": "single-pass-qa",
            "platform_pki_resolve_managed": True,
            "platform_pki_project_path": str(self.root / "absent-project.yml"),
            "platform_pki_inventory_path": str(self.root / "hosts.json"),
            "platform_desired_state": self.desired,
            "platform_pki_target_root": str(self.root / "pki-target"),
            "platform_pki_state_root": str(self.root / "pki-state"),
            "platform_pki_runtime_root": str(self.root / "pki-runtime"),
            "platform_pki_owner": pwd.getpwuid(os.getuid()).pw_name,
            "platform_pki_group": grp.getgrgid(os.getgid()).gr_name,
            "platform_pki_secret_files": {},
            "ansible_become": False,
        }
        local = {"ansible_connection": "local", "ansible_host": "127.0.0.1",
                 "ansible_python_interpreter": sys.executable}
        self.inventory = self.write_json("hosts.json", {"all": {
            "hosts": {"localhost": local},
            "children": {"platform_targets": {"hosts": {
                "qa-a": dict(local, platform_deployments={
                    "alpha": {"members": {"alpha-a": {"roles": ["server"]}}},
                    "bravo": {"members": {"bravo-a": {"roles": ["server"]}}},
                }),
                "qa-b": dict(local, platform_deployments={
                    "alpha": {"members": {"alpha-b": {"roles": ["server"]}}},
                }),
            }}},
        }})
        config = self.root / "ansible.cfg"
        config.write_text(
            "[defaults]\ncollections_path = " + str(CORE / "collections") +
            "\nretry_files_enabled = False\nhash_behaviour = merge\n"
            "fact_caching = memory\nstdout_callback = default\n"
            "forks = 1\n[privilege_escalation]\nbecome = False\n", encoding="utf-8")
        # Inherited tags, inventory, callbacks and persistent fact caches must
        # not silently turn these assertions into skipped tasks or remote work.
        self.environment = {key: value for key, value in os.environ.items()
                            if not key.startswith("ANSIBLE_")}
        self.environment.update({"ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1",
                                 "ANSIBLE_LOCAL_TEMP": str(self.root / "local-tmp"),
                                 "ANSIBLE_REMOTE_TEMP": str(self.root / "remote-tmp")})

    def write_json(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    @staticmethod
    def role(tasks_from=None):
        definition = {"name": ROLE}
        if tasks_from:
            definition["tasks_from"] = tasks_from
        return {"ansible.builtin.include_role": definition}

    @staticmethod
    def play(tasks, hosts="localhost"):
        return {"hosts": hosts, "connection": "local", "gather_facts": False,
                "become": False, "tasks": tasks}

    def run_play(self, plays, *, skip=False, tags=None, extra=None, success=True):
        self.sequence += 1
        variables = copy.deepcopy(self.variables)
        variables.update(extra or {})
        variable_file = self.write_json(f"vars-{self.sequence}.json", variables)
        playbook = self.write_json(f"play-{self.sequence}.json", plays)
        command = [shutil.which("ansible-playbook"), "-i", str(self.inventory),
                   "--forks", "1", "--timeout", "10", "-e", "@" + str(variable_file), str(playbook)]
        if skip:
            command += ["--skip-tags", TAG]
        if tags:
            command += ["--tags", tags]
        result = subprocess.run(command, cwd=self.root, env=self.environment,
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                # RED OS real PEM/PKCS12 runs reach truststore
                                # verification after 180s under the QA workload.
                                # Bound the whole native play, including repeated
                                # Ansible modules and keytool calls, to ten minutes.
                                timeout=600, check=False)
        if success:
            self.assertEqual(0, result.returncode, result.stdout[-12000:])
        else:
            self.assertNotEqual(0, result.returncode, result.stdout[-12000:])
        return result.stdout

    def resolve_in_fresh_process(self):
        """Export only the ordinary derived projection, never cached facts."""
        projection = self.root / "projection.json"
        self.run_play([self.play([
            self.role("resolve.yml"),
            {"ansible.builtin.copy": {"dest": str(projection), "mode": "0600",
                                      "content": "{{ platform_pki_managed_resolution.pki | to_json }}"}},
        ])])
        resolved = json.loads(projection.read_text(encoding="utf-8"))
        self.assertEqual("PASS", resolved["status"])
        return resolved

    def assert_no_pki_mutation(self):
        for name in ("pki-state", "pki-runtime", "pki-target", "service-mutation"):
            self.assertFalse((self.root / name).exists(), name)

    def mutation_marker(self):
        return {"ansible.builtin.file": {"path": str(self.root / "service-mutation"), "state": "touch"}}

    def test_new_process_publishes_requests_and_selects_exact_consumer(self):
        resolved = self.resolve_in_fresh_process()
        self.assertEqual(2, len(resolved["requests"]))
        self.assertEqual(3, len(resolved["materializationPlans"]))
        ids = [request["id"] for request in resolved["requests"]]
        wanted = next(request["id"] for request in resolved["requests"]
                      if any(consumer["deploymentId"] == "bravo"
                             for consumer in request["consumers"]))
        expected = next(plan for plan in resolved["materializationPlans"]
                        if plan["requestId"] == wanted and plan["hostId"] == "qa-a")
        output = self.run_play([
            self.play([
                {"ansible.builtin.assert": {"that": ["platform_pki_requests is not defined"]}},
                self.role(),
                {"ansible.builtin.assert": {"that": [
                    "platform_pki_requests | map(attribute='id') | sort | list == expected_ids | sort",
                    "platform_pki_material_changed is not defined",
                ]}},
            ]),
            self.play([
                self.role("select_consumer_plan.yml"),
                {"ansible.builtin.assert": {"that": [
                    "platform_pki_selected_consumer_plan == expected_plan",
                    "hostvars['localhost'].platform_pki_requests | length == 2",
                ]}},
            ], hosts="qa-a"),
        ], skip=True, extra={"platform_pki_materialization_plans": list(reversed(resolved["materializationPlans"])),
                             "platform_pki_consumer_tls_profile_id": "qa-tls",
                             "platform_execution_service_deployment": "bravo",
                             "expected_ids": ids, "expected_plan": expected})
        self.assertIn(MATCH_TASK, output)
        self.assertNotIn("Определение путей файлов запроса PKI", output)
        self.assertRegex(output, r"localhost\s+:.*changed=0.*failed=0")
        self.assertRegex(output, r"qa-a\s+:.*changed=0.*failed=0")
        self.assert_no_pki_mutation()

    def test_frozen_extra_vars_mismatch_fails_before_any_mutation(self):
        resolved = self.resolve_in_fresh_process()
        # Same IDs and fingerprints: complete plan equality must still catch
        # drift in another field, despite extra-vars shadowing set_fact.
        frozen = copy.deepcopy(resolved["materializationPlans"])
        frozen[0]["targetDirectory"] += "-tampered"
        output = self.run_play([self.play([self.role(), self.mutation_marker()])],
                               skip=True, success=False,
                               extra={"platform_pki_materialization_plans": frozen})
        self.assertRegex(output, re.escape(MATCH_TASK) + r"[^\n]*\n[^\n]*fatal:")
        self.assertNotIn("Подготовка защищенных корней выполнения PKI", output)
        self.assert_no_pki_mutation()

    def test_default_managed_mode_remains_valid_after_requests_are_published(self):
        # Production relies on the role default, which is an expression over
        # request count. It becomes false after successful resolution.
        self.variables.pop("platform_pki_resolve_managed")
        resolved = self.resolve_in_fresh_process()
        output = self.run_play([self.play([
            self.role(),
            {"ansible.builtin.assert": {"that": [
                "platform_pki_requests | length == 2",
            ]}},
        ])], skip=True, extra={
            "platform_pki_materialization_plans": resolved["materializationPlans"],
        })
        self.assertIn(MATCH_TASK, output)
        self.assert_no_pki_mutation()

    def test_runtime_assert_remains_active_under_skip(self):
        resolved = self.resolve_in_fresh_process()
        output = self.run_play([self.play([self.role(), self.mutation_marker()])],
                               skip=True, success=False, extra={
                                   "platform_pki_materialization_plans": resolved["materializationPlans"],
                                   "platform_pki_reissue_request_ids": ["not-a-resolved-request"],
                               })
        self.assertIn("PKI_MATERIALIZATION_RUNTIME_INVALID", output)
        self.assert_no_pki_mutation()

    def test_missing_consumer_fails_before_service_mutation(self):
        resolved = self.resolve_in_fresh_process()
        output = self.run_play([
            self.play([self.role()]),
            self.play([self.role("select_consumer_plan.yml"), self.mutation_marker()], hosts="qa-a"),
        ], skip=True, success=False, extra={
            "platform_pki_materialization_plans": resolved["materializationPlans"],
            "platform_pki_consumer_tls_profile_id": "qa-tls",
            "platform_execution_service_deployment": "missing-deployment",
        })
        self.assertIn("PKI_CONSUMER_PLAN_REQUIRED", output)
        self.assert_no_pki_mutation()

    def test_skip_keeps_deploy_integrity_guard_for_missing_source(self):
        resolved = self.resolve_in_fresh_process()
        output = self.run_play([
            self.play([self.role()]),
            self.play([{"ansible.builtin.include_role": {"name": self.deploy_role}},
                       self.mutation_marker()], hosts="qa-a"),
        ], skip=True, success=False,
            extra={"platform_pki_materialization_plans": resolved["materializationPlans"]})
        self.assertIn("Проверка доступности исходных PKI-файлов для чтения и отсутствия символических ссылок", output)
        self.assertIn("fatal:", output)
        self.assertNotIn("Атомарное развёртывание PKI-файлов целевого узла", output)
        self.assert_no_pki_mutation()

    def test_skip_reuses_matching_target_and_repairs_corrupt_target(self):
        """Real Ansible repeat does not redeploy matching PKI, but repairs drift."""
        resolved = self.resolve_in_fresh_process()
        plan = next(item for item in resolved["materializationPlans"]
                    if item["hostId"] == "qa-a")
        state = self.root / "pki-state" / "single-pass-qa"
        for source in (
            f"authorities/{plan['authorityId']}/ca.crt",
            f"requests/{plan['requestId']}/leaf.crt",
            f"requests/{plan['requestId']}/leaf.key",
            f"requests/{plan['requestId']}/keystore.p12",
            f"requests/{plan['requestId']}/truststore.p12",
        ):
            file = state / source
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"synthetic PKI material for integrity test")
        deploy = self.play([{"ansible.builtin.include_role": {"name": self.deploy_role}}], hosts="qa-a")
        variables = {"platform_pki_materialization_plans": [plan],
                     "platform_pki_project_id": "single-pass-qa"}
        first = self.run_play([deploy], extra=variables)
        self.assertEqual([b"synthetic PKI material for integrity test"],
                         [p.read_bytes() for p in (self.root / 'trust-anchors').glob('*.crt')])
        refresh_mtime = (self.root / 'trust-refreshed').stat().st_mtime_ns
        self.assertIn("Запись контрольного отпечатка развёрнутых PKI-файлов без секретов", first)
        second = self.run_play([deploy], skip=True, extra=variables)
        self.assertRegex(second, r"qa-a\s+:.*changed=0.*failed=0")
        self.assertRegex(second, r"Восстановление PKI-файлов в соответствии с применённым планом[^\n]*\n[^\n]*skipping:")
        target = Path(plan["targetDirectory"]) / "certificate.pem"
        target.write_bytes(b"tampered target")
        third = self.run_play([deploy], skip=True, extra=variables)
        self.assertIn("Развертывание неизменяемого материала PEM и Java PKI", third)
        self.assertRegex(third, r"qa-a\s+:.*changed=[1-9][0-9]*.*failed=0")
        self.assertEqual(b"synthetic PKI material for integrity test", target.read_bytes())
        for drift in ("missing", "mode", "fingerprint"):
            with self.subTest(drift=drift):
                if drift == "missing":
                    target.unlink()
                elif drift == "mode":
                    target.chmod(0o600)
                else:
                    (target.parent / "materialization-fingerprint").write_text("stale\n")
                repaired = self.run_play([deploy], skip=True, extra=variables)
                self.assertRegex(repaired, r"qa-a\s+:.*changed=[1-9][0-9]*.*failed=0")
                self.assertEqual(b"synthetic PKI material for integrity test", target.read_bytes())
                self.assertEqual(0o644, target.stat().st_mode & 0o777)
                clean = self.run_play([deploy], skip=True, extra=variables)
                self.assertRegex(clean, r"qa-a\s+:.*changed=0.*failed=0")
        self.assertEqual(refresh_mtime, (self.root / 'trust-refreshed').stat().st_mtime_ns)

    def test_standalone_without_skip_enters_real_mutation_and_request_include(self):
        output = self.run_play([self.play([self.role(), self.mutation_marker()])], success=False)
        self.assertIn("Определение путей файлов запроса PKI", output)
        self.assertRegex(output, r"Проверка наличия runtime-файла пароля по ссылке SecretRef[^\n]*\n[^\n]*fatal:")
        state = self.root / "pki-state" / "single-pass-qa"
        self.assertTrue((state / "authorities").is_dir())
        self.assertTrue((state / "requests").is_dir())
        self.assertTrue((self.root / "pki-runtime").is_dir())
        self.assertEqual([], list(state.rglob("*.*")))
        self.assertFalse((self.root / "service-mutation").exists())

    @unittest.skipUnless(shutil.which("openssl") and shutil.which("keytool"), "OpenSSL and Java required")
    def test_pem_stage_delivers_without_password_then_applies_stores_only(self):
        del self.desired["serviceDeployments"]["bravo"]
        inventory = json.loads(self.inventory.read_text(encoding="utf-8"))
        hosts = inventory["all"]["children"]["platform_targets"]["hosts"]
        del hosts["qa-b"]
        del hosts["qa-a"]["platform_deployments"]["bravo"]
        self.write_json("hosts.json", inventory)
        resolved = self.resolve_in_fresh_process()
        plan = resolved["materializationPlans"][0]
        self.variables["platform_pki_materialization_plans"] = resolved["materializationPlans"]
        pem = ("ca-chain.pem", "certificate.pem", "private-key.pem")
        target = Path(plan["targetDirectory"])
        plays = yaml.safe_load((CORE / "playbooks/pki-apply.yml").read_text(encoding="utf-8"))
        plays[0]["import_playbook"] = str(CORE / "playbooks" / plays[0]["import_playbook"])
        plays[-1]["roles"] = [{"role": self.deploy_role}]
        first = self.run_play(plays, tags="all,platform_pki_reuse",
                              extra={"platform_pki_pem_stage": True})
        self.assertRegex(first, r"Проверка доступности keytool перед установкой Java[^\n]*\n[^\n]*skipping:")
        self.assertEqual(set(pem), {item.name for item in target.iterdir()})
        # Vault Apply imports this same PKI prologue with materialization skipped.
        vault_apply = CORE.parent / "services/vault/playbooks/apply.yml"
        vault_imports = yaml.safe_load(vault_apply.read_text(encoding="utf-8"))
        self.assertEqual(CORE / "playbooks/pki-apply.yml",
                         (vault_apply.parent / vault_imports[1]["import_playbook"]).resolve())
        prologue = self.run_play(plays, skip=True, extra={"platform_pki_pem_stage": True})
        self.assertIn("Проверка доступности исходных PKI-файлов", prologue)
        self.assertRegex(prologue, r"qa-a\s+:.*changed=0.*failed=0")
        self.assertEqual(set(pem), {item.name for item in target.iterdir()})
        self.run_play(plays, skip=True, success=False)

        original = {name: (target / name).read_bytes() for name in pem}
        trust_marker = self.root / "trust-refreshed"
        trust_mtime = trust_marker.stat().st_mtime_ns

        late = yaml.safe_load((CORE / "playbooks/pki-stores-apply.yml").read_text(encoding="utf-8"))
        late[0]["import_playbook"] = str(CORE / "playbooks" / late[0]["import_playbook"])
        late[-1]["roles"] = [{"role": self.deploy_role}]
        password = "test-only-password"
        operation_values = {"runtime:qa-missing-password": password}
        late_inputs = {"_platform_vault_secret_values": operation_values}
        missing = self.run_play(late, success=False)
        self.assertNotIn("Создание хранилищ PKCS12", missing)
        (target / pem[0]).write_bytes(b"drift")
        rejected = self.run_play(late, extra=late_inputs, success=False)
        self.assertIn("PKI_STORES_TARGET_PEM_INVALID", rejected)
        self.assertEqual(set(pem), {item.name for item in target.iterdir()})
        self.assertEqual([], list((self.root / "pki-state").rglob("*.p12")))
        (target / pem[0]).write_bytes(original[pem[0]])

        request = self.root / "pki-state/single-pass-qa/requests" / plan["requestId"]
        marker = request / "request-fingerprint"
        fingerprint = marker.read_bytes()
        marker.write_bytes(b"stale\n")
        rejected = self.run_play(late, extra=late_inputs, success=False)
        self.assertIn("PKI_STORES_SOURCE_PEM_INVALID", rejected)
        marker.write_bytes(fingerprint)

        pem_paths = [target / name for name in pem] + [request / "leaf.crt", request / "leaf.key", marker]
        mtimes = {path: path.stat().st_mtime_ns for path in pem_paths}
        output = self.run_play(late, extra=late_inputs)
        self.assertNotIn(password, output)
        self.assertNotIn("Определение путей файлов запроса PKI", output)
        self.assertEqual(original, {name: (target / name).read_bytes() for name in pem})
        self.assertEqual(mtimes, {path: path.stat().st_mtime_ns for path in pem_paths})
        self.assertEqual(trust_mtime, trust_marker.stat().st_mtime_ns)
        self.assertTrue((target / "keystore.p12").is_file())
        self.assertTrue((target / "truststore.p12").is_file())
        self.assertEqual(plan["materializationFingerprint"], (target / "materialization-fingerprint").read_text().strip())
        checked = self.run_play(plays, skip=True)
        self.assertRegex(checked, r"qa-a\s+:.*changed=0.*failed=0")
        (target / "keystore.p12").unlink()
        repaired = self.run_play(plays, skip=True)
        self.assertRegex(repaired, r"qa-a\s+:.*changed=[1-9][0-9]*.*failed=0")
        self.assertTrue((target / "keystore.p12").is_file())
        probe = {"platform.core.pki_reuse_probe": {
            "plans": [plan], "project_id": "single-pass-qa",
            "source_root": str(self.root / "pki-state/single-pass-qa"),
            "owner": self.variables["platform_pki_owner"], "group": self.variables["platform_pki_group"],
            "secret_values": operation_values,
        }, "register": "probe", "no_log": True}
        self.run_play([self.play([probe, {"ansible.builtin.assert": {"that": "probe.ready | bool"}}])])

    def _pki_store_apply(self, password, *, success=True, reissue_ids=None):
        password_file = self.root / "runtime-password"
        password_file.write_text(password, encoding="utf-8")
        password_file.chmod(0o600)
        variables = {
            "platform_pki_secret_files": {"runtime:qa-missing-password": str(password_file)},
            "platform_pki_state_root": str(self.root / "pki-state"),
            "platform_pki_runtime_root": str(self.root / "pki-runtime"),
            "platform_pki_target_root": str(self.root / "pki-target"),
        }
        if reissue_ids is not None:
            variables["platform_pki_reissue_request_ids"] = reissue_ids
        output = self.run_play([self.play([self.role()])], extra=variables, success=success)
        self.assertNotIn(password, output)
        return output

    def test_managed_apply_reuses_current_material_and_repairs_target_drift(self):
        del self.desired["serviceDeployments"]["bravo"]
        # Local inventory aliases share a filesystem. Use one target so
        # the per-host markers cannot overwrite one another.
        inventory = json.loads(self.inventory.read_text(encoding="utf-8"))
        del inventory["all"]["children"]["platform_targets"]["hosts"]["qa-b"]
        self.write_json("hosts.json", inventory)
        resolved = self.resolve_in_fresh_process()
        password = self.root / "store-password"
        password.write_text("qa-fixture-store-password", encoding="ascii")
        password.chmod(0o600)
        self.variables.update(platform_pki_materialization_plans=resolved["materializationPlans"],
                              platform_pki_secret_files={"runtime:qa-missing-password": str(password)})

        # Exercise production plays and roles while redirecting only the OS
        # trust boundary so the QA VM's installed CAs are never modified.
        plays = yaml.safe_load((CORE / "playbooks/pki-apply.yml").read_text(encoding="utf-8"))
        plays[0]["import_playbook"] = str(CORE / "playbooks" / plays[0]["import_playbook"])
        plays[-1]["roles"] = [self.deploy_role]
        module = CORE / "collections/ansible_collections/platform/core/plugins/modules/pki_reuse_probe.py"
        library = self.root / "library"
        library.mkdir()
        (library / module.name).write_text(
            module.read_text(encoding="utf-8")
            .replace("Path('/etc/pki/ca-trust/source/anchors')", "Path(" + repr(str(self.root / "trust-anchors")) + ")")
            .replace(" / anchor, 0, 0, 0o644", " / anchor, uid, gid, 0o644")
            .replace("run('openssl', 'verify', directory / 'certificate.pem')",
                     "run('openssl', 'verify', '-CAfile', directory / 'ca-chain.pem', directory / 'certificate.pem')"),
            encoding="utf-8")
        for play in plays[1:3]:
            task = play["tasks"][0]
            task["pki_reuse_probe"] = task.pop("platform.core.pki_reuse_probe")
        playbook = self.write_json("approved-pki.json", plays)
        variables = self.write_json("approved-vars.json", self.variables)

        def apply(label, reuse, expected_materialization):
            command = ["ansible-playbook", "-i", str(self.inventory), "-e", "@" + str(variables), str(playbook)]
            if reuse:
                command += ["--tags", "all,platform_pki_reuse"]
            start = time.monotonic()
            result = subprocess.run(command, cwd=self.root, env=self.environment, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
            self.assertEqual(0, result.returncode, result.stdout[-12000:])
            self.assertEqual(expected_materialization,
                             result.stdout.count("TASK [platform.core.pki_materialize : Определение путей файлов запроса PKI]"))
            print(f"{label}: {result.stdout.count('TASK [')} task headings, {time.monotonic() - start:.3f}s",
                  flush=True)

        apply("fresh", reuse=True, expected_materialization=1)
        for index in range(2):
            apply(f"baseline repeat {index + 1}", reuse=False, expected_materialization=1)
            apply(f"optimized repeat {index + 1}", reuse=True, expected_materialization=0)
        key = Path(resolved["materializationPlans"][0]["targetDirectory"]) / "private-key.pem"
        original = key.read_bytes()
        key.write_bytes(b"corrupted fixture")
        apply("corrupted target", reuse=True, expected_materialization=1)
        self.assertTrue(original == key.read_bytes(), "PKI key was not restored")
        apply("repaired repeat", reuse=True, expected_materialization=0)

    def test_changed_request_reissues_once_and_stale_recovery_only_finalizes(self):
        self.desired["certificateProfiles"]["qa-cert"]["usages"] = ["serverAuth"]
        self._pki_store_apply("qa-reissue-store-password")
        state = self.root / "pki-state" / "single-pass-qa"
        old_certificates = {path.parent.name: path.read_bytes()
                            for path in (state / "requests").glob("*/leaf.crt")}
        self.desired["certificateProfiles"]["qa-cert"]["usages"] = ["serverAuth", "clientAuth"]
        resolved = self.resolve_in_fresh_process()
        desired = {item["id"]: item["certificateRequestFingerprint"] for item in resolved["requests"]}
        self.assertEqual(set(old_certificates), set(desired))
        blocked = self._pki_store_apply("qa-reissue-store-password", success=False)
        self.assertIn("CERTIFICATE_REISSUE_REQUIRED", blocked)
        for request_id, old in old_certificates.items():
            self.assertEqual(old, (state / "requests" / request_id / "leaf.crt").read_bytes())

        self._pki_store_apply("qa-reissue-store-password", reissue_ids=sorted(desired))
        for request_id, old in old_certificates.items():
            request = state / "requests" / request_id
            self.assertNotEqual(old, (request / "leaf.crt").read_bytes())
            self.assertEqual(desired[request_id], (request / "request-fingerprint").read_text(encoding="ascii").strip())
            self.assertFalse((state / "reissues" / (request_id + ".fingerprint")).exists())
        repeated = self._pki_store_apply("qa-reissue-store-password")
        self.assertRegex(repeated, r"localhost\s+:.*changed=0.*failed=0")

        request_id = sorted(desired)[0]
        recovery = state / "reissues" / (request_id + ".fingerprint")
        recovery.write_text(desired[request_id] + "\n", encoding="ascii")
        recovery.chmod(0o600)
        current = (state / "requests" / request_id / "leaf.crt").read_bytes()
        self._pki_store_apply("qa-reissue-store-password", reissue_ids=[request_id])
        self.assertFalse(recovery.exists())
        self.assertEqual(current, (state / "requests" / request_id / "leaf.crt").read_bytes())

    def test_changed_authority_blocks_reissue_without_deleting_prior_material(self):
        self._pki_store_apply("qa-authority-change-password")
        request, authority = self._pki_request_material_paths()
        prior = {name: (request / name).read_bytes() for name in
                 ("leaf.key", "leaf.crt", "request-fingerprint", "keystore.p12", "truststore.p12")}
        prior_ca = (authority / "authority-fingerprint").read_bytes()
        self.desired["certificateProfiles"]["qa-cert"]["usages"] = ["serverAuth", "clientAuth"]
        self.desired["certificateAuthorities"]["qa-ca"]["validityDays"] = 3651
        selected = [item["id"] for item in self.resolve_in_fresh_process()["requests"]]
        blocked = self._pki_store_apply("qa-authority-change-password", success=False, reissue_ids=selected)
        self.assertIn("CERTIFICATE_REISSUE_REQUIRED", blocked)
        self.assertEqual(prior_ca, (authority / "authority-fingerprint").read_bytes())
        for name, content in prior.items():
            self.assertEqual(content, (request / name).read_bytes())

    def test_changed_request_with_missing_derived_store_reissues(self):
        self._pki_store_apply("qa-missing-store-password")
        request, _ = self._pki_request_material_paths()
        old_cert = (request / "leaf.crt").read_bytes()
        (request / "truststore.p12").unlink()
        self.desired["certificateProfiles"]["qa-cert"]["usages"] = ["serverAuth", "clientAuth"]
        selected = [item["id"] for item in self.resolve_in_fresh_process()["requests"]]
        self._pki_store_apply("qa-missing-store-password", reissue_ids=selected)
        self.assertTrue((request / "truststore.p12").is_file())
        self.assertNotEqual(old_cert, (request / "leaf.crt").read_bytes())

    def _pki_request_material_paths(self):
        state = self.root / "pki-state" / "single-pass-qa"
        requests = sorted((state / "requests").iterdir())
        self.assertGreaterEqual(len(requests), 1)
        request = requests[0]
        authority = next((state / "authorities").iterdir())
        return request, authority

    def _single_request(self):
        self.desired["serviceDeployments"].pop("bravo")

    def _public_key(self, path, certificate=False, csr=False):
        if certificate:
            argv = ["openssl", "x509", "-in", str(path), "-pubkey", "-noout"]
        elif csr:
            argv = ["openssl", "req", "-in", str(path), "-pubkey", "-noout"]
        else:
            argv = ["openssl", "pkey", "-in", str(path), "-pubout", "-passin", "pass:"]
        result = subprocess.run(argv, capture_output=True, timeout=15)
        self.assertEqual(0, result.returncode, "synthetic public-key extraction failed")
        return result.stdout

    def test_stale_csr_is_replaced_before_first_certificate_and_repeat_preserves_identity(self):
        self._single_request()
        request_id = self.resolve_in_fresh_process()["requests"][0]["id"]
        runtime = self.root / "pki-runtime" / "single-pass-qa" / request_id
        runtime.mkdir(parents=True)
        stale_key = self.root / "stale-fixture.key"
        subprocess.run(["openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes",
                        "-keyout", str(stale_key), "-out", str(runtime / "leaf.csr"),
                        "-subj", "/CN=stale-csr.example"], capture_output=True, check=True, timeout=30)
        old_public = self._public_key(runtime / "leaf.csr", csr=True)
        stale_key.unlink()
        self._pki_store_apply("qa-stale-csr-password")
        request, _ = self._pki_request_material_paths()
        current_public = self._public_key(request / "leaf.key")
        self.assertNotEqual(old_public, current_public)
        self.assertEqual(current_public, self._public_key(runtime / "leaf.csr", csr=True))
        self.assertEqual(current_public, self._public_key(request / "leaf.crt", certificate=True))
        before = {name: (request / name).read_bytes() for name in ("leaf.key", "leaf.crt", "keystore.p12", "truststore.p12")}
        repeated = self._pki_store_apply("qa-stale-csr-password")
        self.assertRegex(repeated, r"localhost\s+:.*changed=0.*failed=0")
        self.assertTrue(before == {name: (request / name).read_bytes() for name in before}, "repeat must retain PEM/store bytes")

    def test_current_apply_recovers_missing_or_mismatching_key_once(self):
        password = "qa-current-apply-repair-password"
        self._pki_store_apply(password)
        request, authority = self._pki_request_material_paths()
        ca_before = {name: (authority / name).read_bytes() for name in ("ca.key", "ca.crt", "authority-fingerprint")}
        state = self.root / "pki-state" / "single-pass-qa"
        other_requests = {path: path.read_bytes() for path in (state / "requests").rglob("*")
                          if path.is_file() and path.parent != request}
        self.assertTrue(other_requests, "fixture must include an unaffected request")
        for failure in ("missing", "mismatch"):
            with self.subTest(failure=failure):
                cert_before = (request / "leaf.crt").read_bytes()
                if failure == "missing":
                    (request / "leaf.key").unlink()
                else:
                    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                                    "-out", str(request / "leaf.key")], capture_output=True, check=True, timeout=30)
                healed = self._pki_store_apply(password)
                reissues = re.findall(r"Запуск явно авторизованного повторного выпуска PKI после полного резервного копирования[^\n]*\n([^\n]*)", healed)
                self.assertEqual(1, sum(line.startswith("changed:") for line in reissues), "only the damaged request may be reissued")
                self.assertNotEqual(cert_before, (request / "leaf.crt").read_bytes())
                self.assertEqual(self._public_key(request / "leaf.key"), self._public_key(request / "leaf.crt", certificate=True))
                self.assertTrue(list((state / "reissue-backups").glob(request.name + "*/leaf.crt")))
                self.assertFalse((state / "reissues" / (request.name + ".fingerprint")).exists())
                self.assertTrue(ca_before == {name: (authority / name).read_bytes() for name in ca_before}, "automatic leaf repair must preserve CA")
                repeated = self._pki_store_apply(password)
                self.assertRegex(repeated, r"localhost\s+:.*changed=0.*failed=0")
        self.assertTrue(other_requests == {path: path.read_bytes() for path in other_requests}, "unaffected requests must retain all bytes")

    def test_comparison_tool_failure_does_not_trigger_leaf_reissue(self):
        self._single_request()
        binary = self.root / "bin"
        binary.mkdir()
        fake_cmp = binary / "cmp"
        fake_cmp.write_text("#!/bin/sh\nexit 2\n", encoding="ascii")
        fake_cmp.chmod(0o700)
        self.environment["PATH"] = str(binary) + os.pathsep + os.environ["PATH"]
        output = self._pki_store_apply("qa-comparison-tool-password", success=False)
        self.assertIn("Проверка успешного выполнения сравнения открытых ключей", output)
        reissues = re.findall(r"Запуск явно авторизованного повторного выпуска PKI после полного резервного копирования[^\n]*\n([^\n]*)", output)
        self.assertTrue(all(line.startswith("skipping:") for line in reissues), "comparison failure must not reissue")
        request, _ = self._pki_request_material_paths()
        self.assertEqual(self._public_key(request / "leaf.key"), self._public_key(request / "leaf.crt", certificate=True))
        self.assertFalse((self.root / "pki-state" / "single-pass-qa" / "reissue-backups").exists())

    def test_completed_reissue_requires_a_readable_matching_leaf_pair(self):
        tasks = yaml.safe_load((CORE / "collections/ansible_collections/platform/core/roles/pki_materialize/tasks/request.yml").read_text())
        selected = next(task for task in tasks if "_platform_pki_reissue_materialized" in task.get("ansible.builtin.set_fact", {}))
        fingerprint = "sha256:" + "a" * 64
        for key_rc, cert_rc, cert_public, expected in ((0, 0, "public", True), (1, 0, "public", False),
                                                       (0, 1, "public", False), (0, 0, "different", False)):
            with self.subTest(key_rc=key_rc, cert_rc=cert_rc, expected=expected):
                variables = {
                    "_platform_pki_reissue_resumable": True,
                    "platform_pki_request_marker": {"stat": {"exists": True}},
                    "platform_pki_request": {"certificateRequestFingerprint": fingerprint},
                    "platform_pki_existing_request_fingerprint": {"stdout": fingerprint},
                    "platform_pki_request_files": {"results": [{"stat": {"isreg": True}}, {"stat": {"isreg": True}}]},
                    "_platform_pki_existing_key_public": {"rc": key_rc, "stdout": "public"},
                    "_platform_pki_existing_certificate_public": {"rc": cert_rc, "stdout": cert_public},
                }
                self.run_play([self.play([selected, {"ansible.builtin.assert": {
                    "that": "_platform_pki_reissue_materialized == " + str(expected).lower()}}])], extra=variables)

    def test_store_password_rotation_preserves_pem_identity_and_repeat_is_clean(self):
        self._pki_store_apply("qa-initial-store-password")
        request, authority = self._pki_request_material_paths()
        unchanged = self._pki_store_apply("qa-initial-store-password")
        self.assertRegex(unchanged, r"localhost\s+:.*changed=0.*failed=0")
        authoritative = {
            path.name: path.read_bytes()
            for path in (request / "leaf.key", request / "leaf.crt",
                         request / "request-fingerprint", authority / "ca.crt")
        }

        changed = self._pki_store_apply("qa-replacement-store-password")
        self.assertRegex(changed, r"localhost\s+:.*changed=[1-9][0-9]*.*failed=0")
        for name, content in authoritative.items():
            path = authority / name if name == "ca.crt" else request / name
            self.assertEqual(content, path.read_bytes(), name)
        self.assertTrue((request / "keystore.p12").is_file())
        self.assertTrue((request / "truststore.p12").is_file())

        repeated = self._pki_store_apply("qa-replacement-store-password")
        self.assertRegex(repeated, r"localhost\s+:.*changed=0.*failed=0")
        old_password_file = self.root / "old-password"
        old_password_file.write_text("qa-initial-store-password", encoding="utf-8")
        old_password_file.chmod(0o600)
        old_password_check = subprocess.run([
            shutil.which("keytool"), "-list", "-storetype", "PKCS12",
            "-keystore", str(request / "keystore.p12"), "-storepass:file", str(old_password_file),
        ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        self.assertNotEqual(0, old_password_check.returncode)

    def test_missing_or_mixed_password_store_repairs_the_complete_pair(self):
        self._pki_store_apply("qa-original-store-password")
        request, authority = self._pki_request_material_paths()
        # Model the durable state left by interruption between the two atomic
        # replacements: one store uses the new password, the other the old.
        password_file = self.root / "replacement-password"
        password_file.write_text("qa-next-store-password", encoding="utf-8")
        password_file.chmod(0o600)
        (self.root / "replacement-truststore.p12").unlink(missing_ok=True)
        trust_alias = self.resolve_in_fresh_process()["materializationPlans"][0]["trustAlias"]
        subprocess.run([
            shutil.which("keytool"), "-importcert", "-noprompt", "-storetype", "PKCS12",
            "-alias", trust_alias, "-file", str(authority / "ca.crt"),
            "-keystore", str(self.root / "replacement-truststore.p12"),
            "-storepass:file", str(password_file),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (self.root / "replacement-truststore.p12").chmod(0o600)
        (self.root / "replacement-truststore.p12").replace(request / "truststore.p12")
        chain = subprocess.run([
            shutil.which("openssl"), "verify", "-CAfile", str(authority / "ca.crt"),
            str(request / "leaf.crt"),
        ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        self.assertEqual(0, chain.returncode, "synthetic authoritative PEM fixture must remain valid")

        healed = self._pki_store_apply("qa-next-store-password")
        self.assertRegex(healed, r"localhost\s+:.*changed=[1-9][0-9]*.*failed=0")
        repeated = self._pki_store_apply("qa-next-store-password")
        self.assertRegex(repeated, r"localhost\s+:.*changed=0.*failed=0")
        (request / "truststore.p12").unlink()
        repaired = self._pki_store_apply("qa-next-store-password")
        self.assertRegex(repaired, r"localhost\s+:.*changed=[1-9][0-9]*.*failed=0")
        for filename in ("keystore.p12", "truststore.p12"):
            check = subprocess.run([
                shutil.which("keytool"), "-list", "-storetype", "PKCS12",
                "-keystore", str(request / filename), "-storepass:file", str(self.root / "runtime-password"),
            ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
            self.assertEqual(0, check.returncode, filename)

    def test_missing_or_invalid_leaf_certificate_is_reissued_in_current_apply(self):
        self._single_request()
        password = "qa-leaf-certificate-recovery-password"
        self._pki_store_apply(password)
        request, _ = self._pki_request_material_paths()
        for failure in ("missing", "invalid", "signature"):
            with self.subTest(failure=failure):
                if failure == "missing":
                    (request / "leaf.crt").unlink()
                elif failure == "invalid":
                    (request / "leaf.crt").write_text("not a certificate\n", encoding="ascii")
                else:
                    encoded = subprocess.run(["openssl", "x509", "-in", str(request / "leaf.crt"), "-outform", "DER"],
                                             capture_output=True, check=True, timeout=15).stdout
                    damaged = encoded[:-1] + bytes([encoded[-1] ^ 1])
                    subprocess.run(["openssl", "x509", "-inform", "DER", "-out", str(request / "leaf.crt")],
                                   input=damaged, capture_output=True, check=True, timeout=15)
                self._pki_store_apply(password)
                self.assertEqual(self._public_key(request / "leaf.key"), self._public_key(request / "leaf.crt", certificate=True))
        repeated = self._pki_store_apply(password)
        self.assertRegex(repeated, r"localhost\s+:.*changed=0.*failed=0")

    def test_no_consumers_stays_empty_and_clean_with_and_without_skip(self):
        for skip in (False, True):
            with self.subTest(skip=skip):
                output = self.run_play([self.play([
                    self.role(),
                    {"ansible.builtin.assert": {"that": [
                        "platform_pki_requests == []", "platform_pki_materialization_plans == []",
                    ]}},
                ]), self.play([{"ansible.builtin.include_role": {"name": self.deploy_role}}],
                              hosts="platform_targets")], skip=skip, extra={
                                  "platform_desired_state": {"serviceDeployments": {}},
                                  "platform_pki_materialization_plans": [],
                              })
                self.assertRegex(output, r"localhost\s+:.*changed=0.*failed=0")
                self.assert_no_pki_mutation()

    def test_five_consumers_real_file_change_signals_and_activation_decisions(self):
        """Reuse real tasks; replace only service actions with observations.

        This proves file-change propagation and activation decisions, not a
        running daemon's reload, TLS handshake or full service acceptance.
        """
        import yaml

        roles = {
            "kafka": "kafka_kraft", "redis": "redis_tls", "vault": "vault_tls",
            "postgresql": "postgresql", "haproxy": "haproxy",
        }

        def tasks(service, filename):
            path = (CORE.parent / "services" / service / "ansible_collections" /
                    "platform" / service / "roles" / roles[service] / "tasks" / filename)
            return yaml.safe_load(path.read_text(encoding="utf-8"))

        def named(source, name):
            return copy.deepcopy(next(task for task in source if task.get("name") == name))

        for service in roles:
            with self.subTest(service=service):
                root = self.root / service
                source = root / "source"
                target = root / "member-a" / "pki"
                second = root / "member-b" / "pki"
                for directory in (source, target, second):
                    directory.mkdir(parents=True)
                filenames = ["ca-chain.pem", "certificate.pem", "private-key.pem",
                             "keystore.p12", "truststore.p12", "materialization-fingerprint"]
                for filename in filenames:
                    (source / filename).write_text("synthetic fixture " + filename, encoding="utf-8")
                variables = {
                    "platform_pki_selected_consumer_plan": {"targetDirectory": str(source)},
                    "platform_kafka_verify_only": False,
                    "platform_postgresql_verify_only": False,
                    "platform_redis_mode": "sentinel",
                    "redis_member": {"config_directory": str(target.parent), "roles": ["sentinel"]},
                    "_platform_kafka_tls_runtime": {"targetDirectory": str(source),
                                                    "consumerDirectory": str(target),
                                                    "storeType": "PKCS12"},
                    "_platform_postgresql_tls_directory": str(target),
                    "platform_haproxy_pki_directory": str(source),
                    "_platform_vault_local_instances": [
                        {"id": "a", "host": "localhost", "instance_name": "qa-a", "config_directory": str(target.parent)},
                        {"id": "b", "host": "localhost", "instance_name": "qa-b", "config_directory": str(second.parent)},
                    ],
                    "_platform_vault_active_units": ["qa-a", "qa-b"],
                }
                for prefix in ("platform_kafka_member_config", "platform_kafka_member_environment",
                               "_platform_redis_config", "_platform_redis_unit",
                               "_platform_redis_acl_config", "_platform_redis_acl_file",
                               "_platform_redis_acl_legacy_password",
                               "_platform_sentinel_config", "_platform_sentinel_unit",
                               "_platform_sentinel_acl_config", "_platform_sentinel_acl_legacy_password",
                               "_platform_sentinel_peer_user", "_platform_sentinel_peer_password"):
                    variables[prefix] = {"changed": False}
                for owner_service in roles:
                    variables[f"platform_{owner_service}_user"] = self.variables["platform_pki_owner"]
                    variables[f"platform_{owner_service}_group"] = self.variables["platform_pki_group"]
                handlers = []
                if service == "kafka":
                    member = tasks(service, "member.yml")
                    listener = tasks(service, "prepare_member_tls.yml")
                    selected = [named(member, "Инициализация сигнала изменения экземпляра службы Kafka PKI"),
                                named(listener, "Копирование PKI-файлов в каталог потребителя с владельцем Kafka"),
                                named(listener, "Объединение сигнала изменения экземпляра службы Kafka PKI")]
                    restart = next(task for task in member
                                   if task.get("ansible.builtin.systemd", {}).get("state") == "restarted")
                    observations = [{"ansible.builtin.set_fact": {"activation": True}, "when": restart["when"]}]
                elif service == "redis":
                    member = tasks(service, "member.yml")
                    selected = [named(member, "Подготовка файлов экземпляра Redis TLS")]
                    restarts = [task for task in member
                                if task.get("ansible.builtin.systemd", {}).get("state") == "restarted"]
                    self.assertEqual(2, len(restarts))
                    observations = [{"ansible.builtin.set_fact": {"activation_" + str(index): True},
                                     "when": task["when"]} for index, task in enumerate(restarts)]
                elif service == "vault":
                    provision = tasks(service, "provision.yml")
                    selected = [named(provision, "Инициализация списка изменённых экземпляров Vault для перезапуска на узле"),
                                named(provision, "Подготовка сертификата API, закрытого ключа и CA для каждой службы Vault"),
                                named(provision, "Запись экземпляров службы, файлы PKI которых изменились")]
                    state = tasks(service, "bootstrap_follower.yml")[0]["ansible.builtin.systemd"]["state"]
                    observations = [{"ansible.builtin.set_fact": {"activation_state": state},
                                     "vars": {"vault_member": variables["_platform_vault_local_instances"][0]}}]
                elif service == "postgresql":
                    selected = [named(tasks(service, "install_tls.yml"),
                                      "Подготовка PEM-файлов PostgreSQL по проекции PKI-01")]
                    handlers = [{"name": selected[0]["notify"],
                                 "ansible.builtin.set_fact": {"activation": True}}]
                    observations = [{"ansible.builtin.meta": "flush_handlers"}]
                else:
                    for index, filename in enumerate(filenames[:3], 1):
                        name = {1: "02-ca-chain.pem", 2: "01-certificate.pem", 3: "03-private-key.pem"}[index]
                        (source / name).write_text("synthetic " + filename, encoding="utf-8")
                    prepare = tasks(service, "prepare.yml")
                    selected = [named(prepare, "Атомарная сборка пакета HAProxy PEM без регистрации ключевых данных"),
                                named(prepare, "Фиксация изменения TLS-файлов HAProxy")]
                    # Only test ownership differs from the production assemble task.
                    selected[0]["ansible.builtin.assemble"].update(
                        owner=self.variables["platform_pki_owner"], group=self.variables["platform_pki_group"])
                    state = named(tasks(service, "start.yml"), "Запуск HAProxy или перезапуск при изменении конфигурации, TLS или настроек systemd")["ansible.builtin.systemd"]["state"]
                    observations = [{"ansible.builtin.set_fact": {"activation_state": state}}]

                # Fresh processes exclude stale aggregate facts. Corrupt one
                # consumer file after the clean repeat to require activation.
                for phase in range(3):
                    changed = phase != 1
                    if phase == 2:
                        destination = source / "haproxy.pem" if service == "haproxy" else target / "private-key.pem"
                        destination.write_text("synthetic drift", encoding="utf-8")
                    assertions = ["platform_pki_material_changed is not defined"]
                    if service == "vault":
                        expected = ["a", "b"] if phase == 0 else (["a"] if changed else [])
                        assertions += ["_platform_vault_restart_member_ids == " + repr(expected)]
                    if service in ("vault", "haproxy"):
                        assertions += ["activation_state == '" + ("restarted" if changed else "started") + "'"]
                    elif service == "redis":
                        assertions += [f"activation_{index} == {changed}" for index in range(2)]
                    else:
                        assertions += [f"activation == {changed}"]
                    play = self.play([
                        {"ansible.builtin.set_fact": {"activation": False, "activation_0": False, "activation_1": False}},
                        *copy.deepcopy(selected), *copy.deepcopy(observations),
                        {"ansible.builtin.assert": {"that": assertions}},
                    ])
                    play["handlers"] = handlers
                    self.run_play([play], extra=variables, skip=True)


if __name__ == "__main__":
    unittest.main()
