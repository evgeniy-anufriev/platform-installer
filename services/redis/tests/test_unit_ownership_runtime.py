import copy
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


TASKS = Path(__file__).resolve().parents[1] / "ansible_collections/platform/redis/roles/redis_tls/tasks/preflight.yml"


class RedisUnitOwnershipRuntimeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ansible-playbook"), "Ansible runtime required")
    def test_current_os_must_agree_with_distribution_before_redis_apply(self):
        guard = next(task for task in yaml.safe_load((TASKS.parent / "main.yml").read_text())
                     if task.get("ansible.builtin.assert", {}).get("fail_msg") == "REDIS_TARGET_OS_MISMATCH")
        with tempfile.TemporaryDirectory() as directory:
            defaults, _, play = self.placement_play(directory)
            defaults.update(platform_artifact_source_authorities_by_deployment={},
                            platform_artifact_source_target_os={"stdout": "altlinux"})
            self.check_play(play, defaults, [{"set_fact": {"ansible_facts": {"distribution": "RedOS"}}},
                                             guard], "REDIS_TARGET_OS_MISMATCH")

    def placement_play(self, directory):
        defaults = yaml.safe_load((TASKS.parent.parent / "defaults/main.yml").read_text())
        fixture = Path(directory) / "fixture"
        fixture.write_text("test-only")
        defaults.update(platform_redis_mode="sentinel-ha", platform_redis_tls_profile="test",
                        platform_redis_credential={"passwordSecretRef": "data"},
                        platform_redis_sentinel_credential={"passwordSecretRef": "watch"},
                        platform_redis_secret_files={"data": str(fixture), "watch": str(fixture)})
        tasks = [{"ansible.builtin.include_tasks": str(TASKS.parent / name)}
                 for name in ("validate.yml", "normalize.yml")]
        return defaults, tasks, Path(directory) / "check.yml"

    def check_play(self, play, variables, tasks, error):
        play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, connection="local",
                                              vars=variables, tasks=tasks)]))
        run = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)], text=True,
                             capture_output=True, timeout=60,
                             env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(TASKS.parents[6])))
        self.assertEqual(run.returncode, 2 if error else 0, run.stdout + run.stderr)
        if error:
            self.assertIn(error, run.stdout)

    def test_sentinel_ha_role_counts_and_shared_host_ports(self):
        if not shutil.which("ansible-playbook"):
            self.skipTest("Ansible runtime required")
        instances = [dict(id=f"{role}-{i}", host=f"{host}-0{i}", address=f"10.0.{net}.{i}", roles=[role])
                     for role, host, net in [("redis", "bro", 1), ("sentinel", "mon", 2)] for i in range(1, 4)]
        with tempfile.TemporaryDirectory() as directory:
            defaults, tasks, play = self.placement_play(directory)
            colocated = [dict(m, host="localhost") for m in instances]
            minimum_error = "REDIS_SENTINEL_HA_REQUIRES_AT_LEAST_TWO_REDIS_AND_THREE_SENTINELS"
            for members, port, error in [
                (instances, 26379, None), (colocated, 26379, None),
                (instances[2:], 26379, minimum_error), (instances[:-1], 26379, minimum_error),
                (colocated, 6379, "REDIS_LISTENER_PORT_COLLISION"),
            ]:
                variables = dict(defaults, platform_redis_instances=members, platform_redis_sentinel_port=port)
                self.check_play(play, variables, tasks, error)

    @unittest.skipUnless(shutil.which("ansible-playbook"), "Ansible runtime required")
    def test_ha_quorum_and_deployment_health(self):
        template = TASKS.parent.parent / "templates/sentinel.conf.j2"
        with tempfile.TemporaryDirectory() as directory:
            defaults, tasks, play = self.placement_play(directory)
            tasks += [
                {"ansible.builtin.assert": {"that": "monitor in rendered.splitlines()"},
                 "vars": {"redis_member": "{{ _platform_redis_instances | selectattr('sentinel_port', 'defined') | first }}",
                          "rendered": "{{ lookup('ansible.builtin.template', '" + str(template) + "') }}"}},
                {"ansible.builtin.set_fact": {"_platform_redis_observed_members": "{{ observed }}",
                                              "_platform_redis_observed_sentinel_masters": "{{ reports }}"}},
                {"ansible.builtin.include_tasks": str(TASKS.parent / "verify_deployment.yml")},
            ]
            for data, sentinels, quorum, error in [
                (2, 3, 2, None), (3, 3, 2, None), (9, 4, 3, None), (9, 5, 3, None), (9, 9, 5, None),
                (5, 3, 2, "REDIS_DEPLOYMENT_REPLICA_SET_INVALID"),
                (2, 5, 3, "REDIS_DEPLOYMENT_SENTINEL_AGREEMENT_INVALID"),
            ]:
                members = [dict(id=f"redis-{i}", host="localhost", address="127.0.0.1", roles=["redis"])
                           for i in range(1, data + 1)]
                observed = [dict(id=m["id"], role="slave" if i else "master", replicaReady=bool(i),
                                 address=m["address"], port=6379 + i) for i, m in enumerate(members)]
                for i in range(sentinels):
                    if i < data and sentinels != 9:  # Nine pairs use separate member IDs.
                        members[i]["roles"].append("sentinel")
                    else:
                        members.append(dict(id=f"sentinel-{i+1}", host="localhost", address="127.0.0.1",
                                            roles=["sentinel"]))
                reports = ["127.0.0.1:6379"] * sentinels
                if error == "REDIS_DEPLOYMENT_REPLICA_SET_INVALID":
                    observed[-1]["replicaReady"] = False
                if error == "REDIS_DEPLOYMENT_SENTINEL_AGREEMENT_INVALID":
                    reports.pop()
                variables = dict(defaults, platform_redis_instances=members, observed=observed, reports=reports,
                                 monitor=f"sentinel monitor redis-1 127.0.0.1 6379 {quorum}")
                self.check_play(play, variables, tasks, error)

    def test_owned_units_repeat_when_current_and_former_names_coincide(self):
        executable = shutil.which("ansible-playbook")
        if not executable:
            self.skipTest("Ansible runtime required")
        source = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
        end = next(index for index, task in enumerate(source) if task.get("name") ==
                   "Проверка существующего маркера состояния экземпляра службы Redis")
        with tempfile.TemporaryDirectory(prefix="platform-redis-repeat-") as directory:
            root = Path(directory)
            headers = {"redis@redis-3.service": "# redis-managed: redis/redis-3/redis\n",
                       "redis-sentinel@redis-3.service": "# redis-managed: redis/redis-3/sentinel\n"}
            for name, header in headers.items():
                (root / name).write_text(header + "[Unit]\n", encoding="utf-8")
            checks = yaml.safe_load(yaml.safe_dump(source[:end]).replace("/etc/systemd/system", str(root)))
            normalize = {"ansible.builtin.include_tasks": str(TASKS.parent / "normalize.yml")}
            tasks = [normalize, {"ansible.builtin.set_fact": {
                "_platform_redis_local_instances": "{{ _platform_redis_instances }}"}}] + checks + checks
            variables = dict(platform_redis_name="redis", platform_redis_deployment_id="redis",
                             platform_redis_port=6379, platform_redis_sentinel_port=26379,
                             platform_redis_data_root=str(root / "data"),
                             platform_redis_config_root=str(root / "config"),
                             platform_redis_log_root=str(root / "logs"),
                             platform_redis_instances=[dict(id="redis-3", host="localhost", roles=["redis", "sentinel"])])
            play = root / "repeat.yml"
            play.write_text(yaml.safe_dump([dict(hosts="localhost", connection="local", gather_facts=False,
                                                vars=variables, tasks=tasks)]), encoding="utf-8")
            result = subprocess.run([executable, "-i", "localhost,", str(play)],
                                    capture_output=True, text=True, timeout=60,
                                    env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(TASKS.parents[6])))
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn("changed=0", result.stdout)
            for name, header in headers.items():
                self.assertEqual(header + "[Unit]\n", (root / name).read_text(encoding="utf-8"))

    def test_services_have_no_legacy_installation_blockers(self):
        repository = TASKS.parents[7]
        roles = {"redis": "redis_tls/tasks/preflight.yml", "vault": "vault_tls/tasks/preflight.yml",
                 "clickhouse": "clickhouse_tls/tasks/preflight.yml", "kafka": "kafka_kraft/tasks/apply.yml",
                 "postgresql": "postgresql/tasks/main.yml"}
        for service, role in roles.items():
            path = repository / service / "ansible_collections/platform" / service / "roles" / role
            text = path.read_text(encoding="utf-8")
            with self.subTest(service=service):
                self.assertNotIn("LEGACY_UNIT_REQUIRES_S11_CLEANUP", text)
                self.assertNotIn("_legacy_unit", text)

    def test_acl_overwrite_gate_requires_all_markers_and_exact_deployment_units(self):
        executable = shutil.which("ansible-playbook")
        if not executable:
            self.skipTest("Ansible runtime required")
        source = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
        authorize = next(task for task in source if task.get("name") ==
                         "Разрешение перезаписи ACL только для развёртывания с маркерами владения и управляемыми службами")
        show = {"ansible.builtin.debug": {"var": "_platform_redis_acl_overwrite_allowed"}}
        owned_redis = {"content": "# platform-redis-managed: qa/member-1/redis"}
        owned_sentinel = {"content": "# platform-redis-managed: qa/member-1/sentinel"}
        scenarios = [
            ("same deployment", True, {"results": [owned_redis]},
             {"results": [owned_sentinel]}, True),
            ("no state marker", False, {"results": [owned_redis]},
             {"results": [owned_sentinel]}, False),
            ("missing redis unit", True, {"results": [{"skipped": True}]},
             {"results": [owned_sentinel]}, False),
            ("missing sentinel unit", True, {"results": [owned_redis]},
             {"results": [{"skipped": True}]}, False),
        ]
        with tempfile.TemporaryDirectory(prefix="platform-redis-acl-gate-") as directory:
            root = Path(directory)
            for label, marked, redis_units, sentinel_units, expected in scenarios:
                with self.subTest(scenario=label):
                    variables = {
                        "_platform_redis_all_have_persistent_state": marked,
                        "_platform_redis_local_instances": [{"roles": ["redis", "sentinel"]}],
                        "_platform_redis_existing_unit_headers": redis_units,
                        "_platform_sentinel_existing_unit_headers": sentinel_units,
                    }
                    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                             "vars": variables, "tasks": [copy.deepcopy(authorize), show]}]
                    path = root / "gate.yml"
                    path.write_text(yaml.safe_dump(play), encoding="utf-8")
                    result = subprocess.run([executable, "-i", "localhost,", str(path)],
                                            capture_output=True, text=True, timeout=60)
                    self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                    self.assertIn("_platform_redis_acl_overwrite_allowed\": " + str(expected).lower(), result.stdout)

    def test_missing_owned_and_foreign_redis_and_sentinel_units(self):
        executable = shutil.which("ansible-playbook")
        if not executable:
            self.skipTest("Ansible runtime required")
        source = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
        names = {
            "redis": ["Проверка путей служб экземпляра Redis перед формированием файлов",
                      "Отклонение небезопасных существующих путей службы systemd экземпляра службы Redis",
                      "Чтение заголовков владения из существующих системных служб экземпляра службы Redis",
                      "Запрет замены неуправляемых служб экземпляра Redis"],
            "sentinel": ["Проверка путей службы Sentinel перед формированием файлов",
                         "Отклонение небезопасных существующих путей службы systemd Sentinel",
                         "Чтение заголовков владения из существующих системных служб Sentinel",
                         "Запрет замены неуправляемых служб Sentinel"],
        }
        with tempfile.TemporaryDirectory(prefix="platform-redis-ownership-") as directory:
            root = Path(directory)
            for kind, task_names in names.items():
                checks = copy.deepcopy([next(task for task in source if task.get("name") == name)
                                        for name in task_names])
                marker = "# platform-redis-managed: qa/member-1/" + kind
                for scenario, header, expected in [("missing", None, 0), ("owned", marker, 0),
                                                  ("foreign", "# foreign", 2)]:
                    with self.subTest(kind=kind, scenario=scenario):
                        unit = root / (kind + "-" + scenario + ".service")
                        if header is not None:
                            unit.write_text(header + "\n[Unit]\n", encoding="utf-8")
                        tasks = copy.deepcopy(checks)
                        tasks[0]["ansible.builtin.stat"]["path"] = str(unit)
                        tasks[2]["ansible.builtin.slurp"]["src"] = str(unit)
                        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                                 "vars": {"platform_redis_deployment_id": "qa",
                                          "platform_redis_name": "platform-redis",
                                          "_platform_redis_local_instances": [{"id": "member-1",
                                              "instance_name": "qa-1", "roles": ["redis", "sentinel"]}]},
                                 "tasks": tasks}]
                        path = root / "test.yml"
                        path.write_text(yaml.safe_dump(play), encoding="utf-8")
                        result = subprocess.run([executable, "-i", "localhost,", str(path)],
                                                capture_output=True, text=True, timeout=60)
                        self.assertEqual(expected, result.returncode, result.stdout + result.stderr)
                        if header is None:
                            self.assertFalse(unit.exists())
                        else:
                            self.assertEqual(header + "\n[Unit]\n", unit.read_text(encoding="utf-8"))
                        if expected:
                            self.assertIn("REDIS_UNIT_OWNERSHIP_UNKNOWN", result.stdout)


if __name__ == "__main__":
    unittest.main()
