import importlib.util
import os
import pwd
import tempfile
import subprocess
import json
import yaml
import unittest
from unittest.mock import patch
from pathlib import Path

from ansible.errors import AnsibleFilterError

spec = importlib.util.spec_from_file_location(
    "postgres_recovery",
    Path(__file__).resolve().parents[1]
    / "ansible_collections/platform/postgresql/plugins/filter/recovery.py",
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RecoveryDecisions(unittest.TestCase):
    def setUp(self):
        self.members = [
            dict(host="m", address="monitor.example", roles=["monitor"]),
            dict(host="p", address="primary.example", roles=["database"]),
            dict(host="s", address="standby.example", roles=["database"]),
        ]
        self.probes = {
            host: dict(owned=True, initialized=True, empty=False, port=5432,
                       identity={"machine": host, "config_root": "/cfg", "state_root": "/state", "data": f"/data/{host}/pg"}, sql={})
            for host in ("m", "p", "s")
        }
        self.probes["m"]["system_id"] = "9"
        self.probes["p"]["sql"] = dict(role="primary", started="1", system_id="12", data_directory="/data/p/pg",
                                          streaming_slots=["standby_slot"])
        self.probes["s"]["sql"] = dict(role="replica", started="2", system_id="12", data_directory="/data/s/pg",
                                          receiver=dict(host="primary.example", port=5432, slot="standby_slot"))
        self.registrations = [
            dict(nodeid=i, nodehost=node["address"], nodeport=5432, formation="default", group_id=0,
                 health=1, current_group_state=state, assigned_group_state=state)
            for i, node, state in zip((1, 2), self.members[1:], ("primary", "secondary"))
        ]

    def select(self, checkpoint=None):
        return module.plan_recovery(self.members, self.probes, self.registrations, checkpoint or {})

    def test_healthy_cluster_needs_no_recovery(self):
        self.assertEqual(self.select(), {})

    def test_text_port_from_ansible_must_still_match_sql_registration(self):
        self.probes["p"]["port"] = "5432"
        self.assertEqual(self.select(), {})
        for value in ("5433", "5432.0", "5432 ", None, True):
            self.probes["p"]["port"] = value
            with self.assertRaisesRegex(AnsibleFilterError, "MONITOR_MEMBERSHIP_UNPROVEN"):
                self.select()

    def test_cold_apply_and_retry_after_starting_monitor(self):
        self.registrations.clear()
        for probe in self.probes.values():
            probe.update(owned=False, initialized=False, empty=True, sql={})
        self.assertEqual(self.select(), {})
        self.probes["m"].update(owned=True, initialized=True, empty=False)
        self.assertEqual(self.select(), {})

    def test_rebuild_lost_monitor_only_with_live_streaming_pair(self):
        self.registrations = None
        self.assertEqual(self.select()["kind"], "monitor")
        self.probes["m"].update(system_id="", initialized=False)
        plan = self.select()
        self.assertEqual(plan["keepers"], ["p", "s"])
        self.probes["s"]["sql"]["receiver"] = {}
        with self.assertRaisesRegex(AnsibleFilterError, "MONITOR_CATALOG_UNPROVEN"):
            self.select(plan)

    def test_replay_rejects_different_keeper_order_and_active_old_monitor(self):
        rows, self.registrations = self.registrations, None
        plan = self.select()
        with self.assertRaisesRegex(AnsibleFilterError, "CHECKPOINT_TOPOLOGY_MISMATCH"):
            self.select(dict(plan, keepers=["s", "p"]))
        self.registrations = rows
        with self.assertRaisesRegex(AnsibleFilterError, "MONITOR_ALREADY_ACTIVE"):
            self.select(plan)

    def test_unreachable_existing_monitor_is_never_an_empty_bootstrap(self):
        self.registrations = None
        for host in ("p", "s"):
            self.probes[host].update(owned=False, initialized=False, empty=True, sql={})
        with self.assertRaisesRegex(AnsibleFilterError, "MONITOR_CATALOG_UNPROVEN"):
            self.select()

    def test_matching_system_ids_without_live_replication_are_insufficient(self):
        self.registrations = None
        self.probes["s"]["sql"]["receiver"]["slot"] = "different_slot"
        with self.assertRaisesRegex(AnsibleFilterError, "MONITOR_CATALOG_UNPROVEN"):
            self.select()

    def test_unrelated_local_primary_does_not_authorize_recovery(self):
        self.probes["p"]["sql"]["data_directory"] = "/data/other/pg"
        with self.assertRaisesRegex(AnsibleFilterError, "DATA_DIRECTORY_MISMATCH"):
            self.select()

    def test_rebuild_stopped_standby_with_monitored_primary(self):
        self.probes["s"]["sql"] = {}
        self.registrations[1]["health"] = 0
        self.assertEqual(self.select()["registration"]["nodeid"], 2)

    def test_reject_foreign_registration_for_empty_node(self):
        self.probes["s"].update(empty=True, owned=False, sql={})
        with self.assertRaisesRegex(AnsibleFilterError, "UNIT_OWNERSHIP_UNKNOWN"):
            self.select()
        self.registrations.pop()
        self.assertEqual(self.select(), {})
        self.registrations[0]["nodeport"] += 1
        with self.assertRaisesRegex(AnsibleFilterError, "UNIT_OWNERSHIP_UNKNOWN"):
            self.select()

    def test_refuse_new_primary_during_interrupted_repair(self):
        self.probes["s"]["sql"] = {}
        self.registrations[1]["health"] = 0
        checkpoint = self.select()
        self.probes["p"]["sql"]["started"] = "3"
        with self.assertRaisesRegex(AnsibleFilterError, "PRIMARY_CHANGED_DURING_RECOVERY"):
            self.select(checkpoint)

    def test_refuse_reusing_checkpoint_on_different_machine(self):
        self.probes["s"]["sql"] = {}
        self.registrations[1]["health"] = 0
        checkpoint = self.select()
        self.probes["s"]["identity"] = dict(self.probes["s"]["identity"], machine="replacement")
        with self.assertRaisesRegex(AnsibleFilterError, "CHECKPOINT_TOPOLOGY_MISMATCH"):
            self.select(checkpoint)


    def test_retry_after_drop_and_receipt(self):
        self.probes["s"]["sql"] = {}
        self.registrations[1]["health"] = 0
        saved = dict(self.select(), generation="a"*20, paths={p+"/data/s/pg": None for p in ("", "/cfg", "/state")})
        self.registrations.pop()
        self.assertEqual(self.select(saved), saved)
        self.assertEqual(self.select(dict(saved, preserved=saved["generation"]))["preserved"], saved["generation"])
        with self.assertRaisesRegex(AnsibleFilterError, "PRESERVATION_CONFLICT"):
            self.select(dict(saved, preserved="b"*20))
        with self.assertRaisesRegex(AnsibleFilterError, "TOPOLOGY_MISMATCH"):
            self.select(dict(saved, target="p"))


    def test_registration_and_quorum(self):
        primary = dict(nodeid=1, nodename="p", nodehost="a", nodeport=5432, formation="default", group_id=0,
                       current_group_state="primary", assigned_group_state="primary", health=1)
        replica = dict(primary, nodeid=2, nodename="s", nodehost="b", current_group_state="secondary",
                       assigned_group_state="secondary", replication_quorum=True)
        recovery = dict(primary_registration=primary, registration=replica)
        self.assertTrue(module.registered_replica(dict(registrations=[replica, primary]), recovery))
        self.assertFalse(module.registered_replica(dict(registrations=[primary]), recovery))
        for rows in ([], [primary, primary], [primary, dict(replica, nodeid=3)], [primary, dict(replica, group_id=1)]):
            with self.assertRaisesRegex(AnsibleFilterError, "REGISTRATION_CHANGED"):
                module.registered_replica(dict(registrations=rows), recovery)
        from ansible.parsing.dataloader import DataLoader
        from ansible.template import Templar
        tasks = Path(module.__file__).parents[2] / "roles/postgresql/tasks"
        quorum = yaml.safe_load((tasks / "quorum.yml").read_text())[0]["vars"]
        for change in ({}, dict(health=0), dict(assigned_group_state="primary"), dict(replication_quorum=False)):
            rows = [primary, dict(replica, **change)]
            templar = Templar(loader=DataLoader(), variables=dict(nodes=rows, members=self.members[1:]))
            self.assertEqual(templar.template(quorum["ready"]), not change)


class MonitorAdmission(unittest.TestCase):
    def test_only_new_recovery_steps_write_a_checkpoint(self):
        from ansible.parsing.dataloader import DataLoader
        from ansible.template import Templar
        tasks = Path(module.__file__).parents[2] / "roles/postgresql/tasks"
        prepare = yaml.safe_load((tasks / "recovery_prepare.yml").read_text())
        finalize = yaml.safe_load((tasks / "recovery_finalize.yml").read_text())
        writes = [task["when"] for task in prepare[0]["block"] + prepare + finalize[0]["block"]
                  if task.get("ansible.builtin.include_tasks") == "recovery_state.yml"]
        prior = {}
        for step in ("paths", "preserved", "new_system_id", None):
            variables = dict(inventory_hostname="m", _platform_postgresql_monitor={"host": "m"}, _pg_prior=prior)
            templar = Templar(loader=DataLoader(), variables=variables)
            self.assertEqual([templar.template("{{ " + expr + " }}") for expr in writes],
                             [key not in prior.get("checkpoint", {}) for key in ("paths", "preserved", "new_system_id")])
            if step:
                prior.setdefault("checkpoint", {})[step] = "saved"


    def test_validate_entire_catalog_before_enable(self):
        tasks = Path(__file__).resolve().parents[1] / "ansible_collections/platform/postgresql/roles/postgresql/tasks"
        finalize = yaml.safe_load((tasks/"recovery_finalize.yml").read_text())[0]["block"]
        keeper = yaml.safe_load((tasks/"recovery_keeper.yml").read_text())[0]
        addresses = {"p": dict(address="host", port=5432), "s": dict(address="host", port=5433)}
        p = dict(nodehost="host", nodeport=5432, nodeid=1, group_id=0, formation="default")
        s = dict(p, nodeport=5433, nodeid=2)
        uri = "postgres://autoctl_node@host:5500/pg_auto_failover"
        checks = []
        for rows, connected, ok in [([], 0, True), ([p], 1, True), ([s,p], 2, True),
                                    ([dict(s,nodeport=9999)], 0, False), ([p,dict(s,nodeid=3)], 2, False),
                                    ([p,p], 2, False), ([p,s,s], 2, False), ([s], 1, False)]:
            group = [finalize[2]]
            for index, (host, addr) in enumerate(addresses.items()):
                local = dict(nodehost=addr["address"], nodeport=addr["port"], group_id=0, node_id=index+1)
                values = [uri if index < connected else "PG_AUTOCTL_DISABLED", "default", json.dumps(local)]
                group.append(dict(keeper["block"][1], vars=dict(keeper["vars"], keeper=host, attach=True,
                             _pg_config=dict(results=[dict(stdout=v) for v in values]))))
            checks.append({"block": group + [{"assert":{"that":str(ok)}, "name":"accepted"}],
                           "vars": {"_pg_registry":dict(rc=0,stdout=json.dumps(dict(system_id="new",registrations=rows)))},
                           "rescue":[{"assert":{"that": ["ansible_failed_task.name != 'accepted'", str(not ok)]}}]})
        variables = dict(_pg_recovery=dict(keepers=["p","s"],placement=addresses,monitor_system_id="old",new_system_id="new"),
                         _platform_postgresql_monitor_uri=uri)
        with tempfile.TemporaryDirectory() as d:
            play = Path(d)/"play.yml"
            play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False,vars=variables,tasks=checks)]))
            run = subprocess.run(["ansible-playbook","-i","localhost,","-c","local",str(play)],capture_output=True,text=True,timeout=120)
            self.assertEqual(run.returncode,0,run.stdout[-1600:]+run.stderr[-400:])


class RecoveryFailureEvidence(unittest.TestCase):
    def test_completed_package_install_failure_is_retryable(self):
        result = dict(failed=True, rc=1, failures=["package unavailable"],
                      invocation={"module_args": {"name": ["postgresql-test"]}})
        self.assertTrue(module.confirmed_postgresql_apply_failure(result, "ansible.builtin.package"))

    def test_assertions_fail_without_outstanding_remote_work(self):
        for assertion in ("package_available", False):
            with self.subTest(assertion=assertion):
                result = dict(failed=True, assertion=assertion, evaluated_to=False)
                self.assertTrue(module.confirmed_postgresql_apply_failure(result, "ansible.builtin.assert"))

    def test_uncertain_module_results_keep_recovery_blocked(self):
        base = dict(rc=1, invocation={"module_args": {"name": ["postgresql-test"]}})
        for extra in (dict(unreachable=True), dict(ansible_job_id="test"),
                      dict(timedout=True), dict(timed_out=True),
                      dict(module_stderr="connection lost"), dict(_ansible_parsed=False)):
            with self.subTest(extra=extra):
                self.assertFalse(module.confirmed_postgresql_apply_failure(
                    dict(base, **extra), "ansible.builtin.package"))
        self.assertFalse(module.confirmed_postgresql_apply_failure(base, "ansible.builtin.package", 5))
        self.assertFalse(module.confirmed_postgresql_apply_failure(base, "ansible.builtin.command"))
        self.assertFalse(module.confirmed_postgresql_apply_failure(dict(rc=1), "ansible.builtin.package"))


class PreservationRetry(unittest.TestCase):
    def test_resume_after_each_rename_and_after_new_data_created(self):
        path = Path(__file__).resolve().parents[1] / "ansible_collections/platform/postgresql/plugins/modules/recovery_preserve.py"
        spec = importlib.util.spec_from_file_location("preserve", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp, patch.object(mod, "guard_fence") as guard:
            paths = [Path(tmp)/name for name in ("config", "state", "data", "missing")]
            for folder in paths[:-1]:
                folder.mkdir()
            uid = os.getuid()
            ids = {p: mod.identity(p, uid) for p in paths}
            node = dict(data=str(paths[2]), generation="a"*20, kind="replica", user=pwd.getpwuid(uid).pw_name)
            for n, folder in enumerate(paths):
                self.assertEqual(mod.preserve(str(folder), node, "save", ids[folder])[1], bool(ids[folder]))
                for done in paths[:n+1]:
                    self.assertFalse(mod.preserve(str(done), node, "save", ids[done])[1])
            guard.assert_called_with(node)
            monitor = dict(node, kind="monitor", data=str(Path(tmp)/"monitor"))
            original = Path(monitor["data"])
            original.mkdir()
            expected = mod.identity(original, uid)
            self.assertTrue(mod.preserve(str(original), monitor, "save", expected)[1])
            self.assertFalse(original.exists())
            original.mkdir()
            self.assertFalse(mod.preserve(str(original), monitor, "verify", expected)[1])
            self.assertTrue(original.exists())
            with self.assertRaisesRegex(ValueError, "CONFLICT"):
                mod.preserve(str(paths[0]), node, "before_drop", ids[paths[0]])
            for folder in paths:
                folder.mkdir()
                with self.assertRaisesRegex(ValueError, "CONFLICT|IDENTITY_CHANGED"):
                    mod.preserve(str(folder), node, "save", ids[folder])
                self.assertFalse(mod.preserve(str(folder), node, "verify", ids[folder])[1])
                self.assertTrue(folder.is_dir())


if __name__ == "__main__":
    unittest.main()
