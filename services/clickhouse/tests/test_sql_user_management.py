import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from jinja2 import Environment


ROLE = Path(__file__).resolve().parents[1] / "ansible_collections/platform/clickhouse/roles/clickhouse_tls"


class ClickHouseSQLUserManagementTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ansible-playbook"), "native Ansible required")
    def test_native_validation_reads_operation_values_or_native_file(self):
        repository = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "validate.json"
            password = "  fixture-clickhouse-password "
            reference = "runtime:clickhouse-password"
            source = root / "password"
            source.write_text(password, encoding="utf-8")
            source.chmod(0o600)
            common = {
                "platform_clickhouse_tls_profile": "fixture",
                "platform_clickhouse_default_credential": {"passwordSecretRef": reference},
                "platform_clickhouse_instances": [
                    {"id": "clickhouse-1", "host": "localhost", "address": "127.0.0.1", "roles": ["server"]}
                ],
                "expected": password,
            }
            play = {"hosts": "localhost", "connection": "local", "gather_facts": False,
                    "tasks": [
                {"ansible.builtin.include_role": {
                    "name": "platform.clickhouse.clickhouse_tls", "tasks_from": "validate"}},
                {"ansible.builtin.assert": {"that": "_platform_clickhouse_default_password == expected"}, "no_log": True},
            ]}
            env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=os.pathsep.join(str(repository / location) for location in
                       ("ansible-core/collections", "services/clickhouse/ansible_collections")))
            cases = (
                ("vault", {"_platform_clickhouse_vault_values": {reference: password}}, 0),
                ("native", {"platform_clickhouse_secret_files": {reference: str(source)}}, 0),
                ("wrong-reference", {"_platform_clickhouse_vault_values": {"runtime:other": "fixture-wrong"},
                                     "platform_clickhouse_secret_files": {reference: str(source)}}, 2),
            )
            for mode, variables, expected in cases:
                with self.subTest(mode=mode):
                    path.write_text(json.dumps([dict(play, vars=dict(common, **variables))]), encoding="utf-8")
                    result = subprocess.run(["ansible-playbook", "-i", "localhost,", str(path)],
                                            cwd=root, env=env, capture_output=True, text=True, timeout=30)
                    output = result.stdout + result.stderr
                    self.assertEqual(expected, result.returncode, output)
                    self.assertNotIn(password.strip(), output)

    def test_default_user_can_manage_sql_accounts_and_uses_private_member_storage(self):
        environment = Environment(autoescape=False)
        environment.filters["hash"] = lambda value, algorithm: hashlib.new(algorithm, value.encode()).hexdigest()
        user_template = environment.from_string((ROLE / "templates/users.xml.j2").read_text(encoding="utf-8"))
        user_xml = ET.fromstring(user_template.render(platform_clickhouse_default_credential={},
                                                     _platform_clickhouse_default_password="fixture-password"))
        self.assertEqual("1", user_xml.findtext("./users/default/access_management"))
        self.assertNotIn("fixture-password", ET.tostring(user_xml, encoding="unicode"))

        server_template = environment.from_string((ROLE / "templates/server.xml.j2").read_text(encoding="utf-8"))
        member = {
            "id": "clickhouse-1",
            "address": "192.0.2.10",
            "data_directory": "/var/lib/platform-clickhouse/example/clickhouse-1",
            "config_directory": "/etc/platform-clickhouse/example/clickhouse-1",
            "log_directory": "/var/log/platform-clickhouse/example/clickhouse-1",
            "https_port": 8443,
            "native_port": 9440,
            "interserver_port": 9010,
        }
        server_xml = ET.fromstring(server_template.render(
            clickhouse_member=member,
            platform_clickhouse_mode="standalone",
            _platform_clickhouse_instances=[],
        ))
        self.assertEqual(member["data_directory"] + "/access/", server_xml.findtext("access_control_path"))

    def test_raft_ha_exposes_default_cluster_for_secure_distributed_ddl(self):
        environment = Environment(autoescape=False)
        server_template = environment.from_string((ROLE / "templates/server.xml.j2").read_text(encoding="utf-8"))
        members = [
            {"id": f"clickhouse-{index}", "address": f"192.0.2.{index}", "native_port": 9440 + index}
            for index in range(1, 4)
        ]
        rendered = server_template.render(
            clickhouse_member=members[0],
            platform_clickhouse_mode="raft-ha",
            _platform_clickhouse_instances=members,
            platform_clickhouse_default_credential={},
        )
        server_xml = ET.fromstring(rendered)
        replicas = server_xml.findall("./remote_servers/default/shard/replica")
        self.assertEqual(3, len(replicas))
        self.assertEqual([member["address"] for member in members], [replica.findtext("host") for replica in replicas])
        self.assertEqual([str(member["native_port"]) for member in members], [replica.findtext("port") for replica in replicas])
        self.assertTrue(all(replica.findtext("secure") == "1" for replica in replicas))

    def test_access_control_directory_is_preflighted_and_created_private(self):
        import yaml

        provision = yaml.safe_load((ROLE / "tasks/provision.yml").read_text(encoding="utf-8"))
        task = next(item for item in provision if item.get("name") ==
                    "Создание защищённых каталогов настроек SQL-доступа")
        self.assertEqual("{{ item.data_directory }}/access", task["ansible.builtin.file"]["path"])
        self.assertEqual("0700", task["ansible.builtin.file"]["mode"])

        safety = yaml.safe_load((ROLE / "tasks/path_safety.yml").read_text(encoding="utf-8"))
        inspection = next(item for item in safety if item.get("name") ==
                          "Проверка путей экземпляра, SQL-доступа и PKI без перехода по символическим ссылкам")
        self.assertIn("access_control_directory", inspection["loop"])


if __name__ == "__main__":
    unittest.main()
