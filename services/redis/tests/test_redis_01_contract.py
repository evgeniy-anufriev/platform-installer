from pathlib import Path
import base64
import runpy
import json
import unittest

import yaml
from jinja2 import Environment
from ansible.plugins.filter.core import b64decode, regex_escape
from ansible.plugins.test.core import search


ROOT = Path(__file__).resolve().parents[3]


def manifest():
    return yaml.safe_load((ROOT / "services" / "redis" / "service.yml").read_text(encoding="utf-8"))


class RedisContractTests(unittest.TestCase):
    def test_redis_quoted_paths_preserve_exact_static_guard(self):
        role = ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls"
        tasks = yaml.safe_load((role / "tasks" / "preflight.yml").read_text(encoding="utf-8"))
        guard = next(task for task in tasks if task["name"] == "Отклонение небезопасного изменения статической конфигурации Redis")
        self.assertTrue(guard["no_log"])
        env = Environment()
        env.filters.update(b64decode=b64decode, regex_escape=regex_escape)
        env.tests["search"] = search
        directory = "/etc/platform-redis/redis-1"
        data_directory = "/var/lib/platform-redis/redis-1"
        cases = (
            ("tls-cert-file", f"{directory}/pki/certificate.pem", 2),
            ("tls-key-file", f"{directory}/pki/private-key.pem", 3),
            ("tls-ca-cert-file", f"{directory}/pki/ca-chain.pem", 4),
            ("dir", data_directory, 7),
        )
        for directive, path, index in cases:
            template = env.from_string("{{ " + guard["ansible.builtin.assert"]["that"][index] + " }}")
            for value, accepted in (
                (path, True), ('"' + path + '"', True),
                ('"' + path, False), (path + '"', False),
                ('"' + path + '" trailing', False),
                (path + ".other", False),
                (path.replace("redis-1", "foreign"), False),
            ):
                with self.subTest(directive=directive, value=value):
                    content = base64.b64encode(f"{directive} {value}\n".encode()).decode()
                    result = template.render(
                        _platform_redis_config_file={"results": [{"stat": {"exists": True}}]},
                        _platform_redis_existing_config={"results": [{"content": content}]},
                        redis_config_index=0,
                        item={"config_directory": directory, "data_directory": data_directory},
                    )
                    self.assertEqual(result, str(accepted))

    def test_sentinel_rewritten_tls_paths_preserve_exact_static_guard(self):
        role = ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls"
        tasks = yaml.safe_load((role / "tasks" / "preflight.yml").read_text(encoding="utf-8"))
        guard = next(task for task in tasks if task["name"] == "Отклонение небезопасного изменения статической конфигурации Sentinel")
        self.assertTrue(guard["no_log"])
        env = Environment()
        env.filters.update(b64decode=b64decode, regex_escape=regex_escape)
        env.tests["search"] = search
        directory = "/etc/platform-redis/redis-ha33-a"
        for expression, directive, filename in zip(guard["ansible.builtin.assert"]["that"][2:5],
                ("tls-cert-file", "tls-key-file", "tls-ca-cert-file"),
                ("certificate.pem", "private-key.pem", "ca-chain.pem")):
            path = f"{directory}/pki/{filename}"
            template = env.from_string("{{ " + expression + " }}")
            for value, accepted in ((path, True), ('"' + path + '"', True),
                    ('"' + path, False), (path + '"', False),
                    (path + ".other", False), (path.replace("redis-ha33-a", "foreign"), False),
                    (path.replace(".pem", "Xpem"), False)):
                with self.subTest(directive=directive, value=value):
                    content = base64.b64encode(f"{directive} {value}\n".encode()).decode()
                    result = template.render(
                        _platform_sentinel_config_stat={"results": [{"stat": {"exists": True}}]},
                        _platform_sentinel_existing_config={"results": [{"content": content}]},
                        sentinel_config_index=0, item={"config_directory": directory})
                    self.assertEqual(result, str(accepted))

    def test_modes_keep_member_scoped_tls_contract(self):
        value = manifest()
        settings = value["configuration"]["settings"]
        self.assertEqual(["deployment"], settings["dataRoot"]["scopes"])
        self.assertEqual(["member"], settings["dataDirectory"]["scopes"])
        self.assertNotIn("configRoot", settings)
        self.assertEqual(value["modes"]["standalone"]["placement"]["minMembers"], 1)
        ha = value["modes"]["sentinel-ha"]
        self.assertEqual(ha["placement"]["minMembers"], 3)
        self.assertNotIn("maxMembers", ha["placement"])
        self.assertFalse(ha["placement"]["distinctHosts"])
        self.assertEqual(ha["placement"]["roleCardinality"], {
            "redis": {"minimum": 2},
            "sentinel": {"minimum": 3},
        })
        self.assertEqual(value["listeners"]["client"]["scope"], "member")
        self.assertEqual(value["listeners"]["sentinel"]["scope"], "member")

    def test_redis_and_sentinel_independent_placement(self):
        collection = ROOT / "services/redis/ansible_collections/platform/redis"
        project = runpy.run_path(str(collection / "plugins/module_utils/member_projection.py"))["project_members"]
        unit = Environment().from_string((collection / "roles/redis_tls/templates/sentinel.service.j2").read_text())
        settings = dict(port=6379, sentinel_port=26379, data_root="/data")
        for paired in range(4):
            with self.subTest(paired=paired):
                members = [dict(id=f"redis-{i}", host=f"bro-0{i}", roles=["redis"]) for i in range(1, 4)]
                for i, member in enumerate(members[:paired]):
                    member["roles"].append("sentinel")
                members.extend(dict(id=f"mon-{i}", host=f"mon-0{i}", roles=["sentinel"])
                               for i in range(paired + 1, 4))
                projected = project(reversed(members), "cache", settings)
                self.assertEqual(projected[0]["id"], "redis-1")
                for role, base in (("redis", 6379), ("sentinel", 26379)):
                    selected = sorted((m for m in projected if role in m["roles"]), key=lambda m: m["id"])
                    self.assertEqual([m[role + "_port"] for m in selected], list(range(base, base + 3)))
                for member in projected:
                    self.assertEqual(member["data_directory"], "/data")
                    for role in ("redis", "sentinel"):
                        self.assertEqual(role + "_port" in member, role in member["roles"])
                    if "sentinel" in member["roles"]:
                        rendered = unit.render(redis_member=member, platform_redis_name="redis")
                        self.assertEqual("Requires=redis@" in rendered, "redis" in member["roles"])
        colocated = [dict(id=role + "-1", roles=[role], host="one") for role in ("redis", "sentinel")]
        self.assertEqual([m["data_directory"] for m in project(colocated, "cache", settings)],
                         ["/data/redis-1", "/data/sentinel-1"])
        with self.assertRaisesRegex(ValueError, "REDIS_LISTENER_PORT_INVALID"):
            project(members, "cache", dict(settings, sentinel_port=65535))

    def test_instance_units_use_numeric_member_suffix_and_preserve_legacy_guard(self):
        role = ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls"
        normalize = (role / "tasks" / "normalize.yml").read_text(encoding="utf-8")
        validate = (role / "tasks" / "validate.yml").read_text(encoding="utf-8")
        preflight = (role / "tasks" / "preflight.yml").read_text(encoding="utf-8")
        self.assertIn("platform.redis.platform_redis_members", normalize)
        self.assertIn("REDIS_UNIT_NAME_COLLISION", normalize)
        projection = (role.parents[1] / 'plugins/module_utils/member_projection.py').read_text(encoding='utf-8')
        self.assertIn("source['id'].rsplit('-', 1)[-1]", projection)
        self.assertIn("^.+-[1-9][0-9]*$", validate)
        self.assertNotIn("REDIS_LEGACY_UNIT_REQUIRES_S11_CLEANUP", preflight)
        self.assertIn("REDIS_UNIT_OWNERSHIP_UNKNOWN", preflight)
        self.assertIn("REDIS_UNIT_PATH_UNSAFE", preflight)
        self.assertIn("# {{ platform_redis_name }}-managed:", (role / "templates/redis.service.j2").read_text(encoding="utf-8"))
        self.assertIn("# {{ platform_redis_name }}-managed:", (role / "templates/sentinel.service.j2").read_text(encoding="utf-8"))

    def test_repository_source_version_matches_dnf_repoquery_identity(self):
        value = manifest()
        self.assertEqual(value["runtimeRequirements"][0]["version"], "8.6.4")
        defaults = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "defaults" / "main.yml").read_text(encoding="utf-8")
        package_source = (ROOT / "services" / "redis" / "artifacts.yml").read_text(encoding="utf-8")
        version = yaml.safe_load(defaults)["platform_redis_version"]
        self.assertIn("8.6.4-1.red80", version)
        alt = value["x-targetRequirements"]["altlinux"][0]
        self.assertEqual("redis-runtime", alt["id"])
        self.assertEqual("altlinux", alt["os"])
        self.assertIn(alt["version"] + "-alt1", version)
        self.assertIn("platform_data_root_directory | default('/var/lib')", defaults)
        self.assertIn('platform_redis_config_root: "/etc/{{ platform_redis_name }}"', defaults)
        self.assertIn('platform_redis_log_root: "/var/log/{{ platform_redis_name }}"', defaults)
        validate = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "tasks" / "validate.yml").read_text(encoding="utf-8")
        self.assertIn("platform_redis_data_root is string", validate)
        self.assertIn("platform_redis_config_root == '/etc/' ~ platform_redis_name", validate)
        self.assertIn("platform_redis_log_root == '/var/log/' ~ platform_redis_name", validate)
        self.assertIn("redis-8.6.4-1.red80", package_source)

    def test_secret_references_are_runtime_only_contract_values(self):
        settings = manifest()["configuration"]["settings"]
        self.assertEqual(settings["redisCredential"]["ui"]["x-runtimeSecretRequirement"]["requirementRef"], "redis-password")
        self.assertEqual(settings["sentinelCredential"]["ui"]["x-runtimeSecretRequirement"]["requirementRef"], "redis-sentinel-password")

    def test_sentinel_replication_seed_is_only_rendered_for_initial_ha_members(self):
        role = ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls"
        template = (role / "templates" / "redis.conf.j2").read_text(encoding="utf-8")
        sentinel_template = (role / "templates" / "sentinel.conf.j2").read_text(encoding="utf-8")
        member = (role / "tasks" / "member.yml").read_text(encoding="utf-8")
        finalize = (role / "tasks" / "finalize_bootstrap.yml").read_text(encoding="utf-8")
        main = (role / "tasks" / "main.yml").read_text(encoding="utf-8")
        env = Environment()
        env.filters["to_json"] = json.dumps
        rendered = env.from_string(template)
        for mode, slot, expected_seed, expected_auth in (
            ("sentinel-ha", 0, False, True),
            ("sentinel-ha", 1, True, True),
            ("standalone", 0, False, False),
        ):
            with self.subTest(mode=mode, slot=slot):
                config = rendered.render(
                    platform_redis_mode=mode,
                    redis_member={"slot": slot, "address": "127.0.0.1", "config_directory": "/etc/redis",
                                  "data_directory": "/var/lib/redis", "log_directory": "/var/log/redis"},
                    _platform_redis_instances=[{"address": "127.0.0.1", "redis_port": 6379}],
                    platform_redis_secret_files={"runtime:redis": "/fixture"},
                    platform_redis_credential={"passwordSecretRef": "runtime:redis"},
                    platform_redis_advanced_config={},
                    lookup=lambda *_args: "fixture-only",
                )
                self.assertEqual("\nreplicaof " in config, expected_seed)
                self.assertEqual('\nmasterauth "fixture-only"' in config, expected_auth)
        self.assertIn("- not _platform_redis_has_persistent_state", member)
        self.assertIn("sentinel monitor {{ (_platform_redis_instances | first).id }}", sentinel_template)
        self.assertIn("sentinel sentinel-user {{ platform_redis_sentinel_credential.username | default('default') }}", sentinel_template)
        self.assertIn("sentinel sentinel-pass {{ lookup('ansible.builtin.file', platform_redis_secret_files[platform_redis_sentinel_credential.passwordSecretRef]) | to_json }}", sentinel_template)
        member_tasks = yaml.safe_load(member)
        masterauth = next(task for task in member_tasks if task.get("register") == "_platform_redis_masterauth")
        self.assertTrue(masterauth["no_log"])
        self.assertIn("_platform_redis_has_persistent_state", masterauth["when"])
        self.assertIn("_platform_redis_masterauth.changed", member)
        peer_user = next(task for task in member_tasks if task.get("register") == "_platform_sentinel_peer_user")
        peer_password = next(task for task in member_tasks if task["name"] == "Настройка пароля узла Sentinel из секрета времени выполнения")
        self.assertTrue(peer_user["no_log"])
        self.assertTrue(peer_password["no_log"])
        self.assertEqual(peer_user["ansible.builtin.lineinfile"]["line"], "sentinel sentinel-user {{ platform_redis_sentinel_credential.username | default('default') }}")
        self.assertIn("platform_redis_sentinel_credential.passwordSecretRef", peer_password["ansible.builtin.lineinfile"]["line"])
        self.assertIn("_platform_sentinel_peer_user.changed or _platform_sentinel_peer_password.changed", member)
        self.assertIn("- not _platform_redis_has_persistent_state", member)
        self.assertIn("Создание начальной конфигурации нового Sentinel с поддержкой только TLS", member)
        self.assertIn("regexp: '^replicaof '\n    state: absent", finalize)
        self.assertLess(finalize.index("Удаление целевой реплики начальной загрузки из постоянной конфигурации Redis"), finalize.index("Запись постоянного маркера владения Redis после успешной начальной загрузки"))
        self.assertLess(main.index("include_tasks: member.yml"), main.index("include_tasks: finalize_bootstrap.yml"))
        verify = (role / "tasks" / "verify.yml").read_text(encoding="utf-8")
        self.assertNotIn("--tls-host", verify)

    def test_password_values_are_not_trimmed_and_are_quoted_in_redis_configuration(self):
        role = ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls"
        redis_template = (role / "templates" / "redis.conf.j2").read_text(encoding="utf-8")
        sentinel_template = (role / "templates" / "sentinel.conf.j2").read_text(encoding="utf-8")
        for template in (redis_template, sentinel_template):
            self.assertNotIn("| trim", template)
            self.assertIn("| to_json", template)

    def test_tls_ping_failure_reports_only_closed_safe_category(self):
        verify = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "tasks" / "verify.yml").read_text(encoding="utf-8")
        for code in (
            "REDIS_TLS_AUTH_REJECTED",
            "REDIS_TLS_AUTH_REQUIRED",
            "REDIS_TLS_CONNECTION_FAILED",
            "REDIS_TLS_PING_FAILED",
        ):
            self.assertIn(code, verify)
        self.assertIn("no_log: true", verify)
        self.assertIn("ignore_errors: true", verify)
        self.assertIn("_platform_redis_ping.stdout | trim == 'PONG'", verify)

    def test_replication_role_checks_accept_redis_cli_crlf_output(self):
        verify = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "tasks" / "verify.yml").read_text(encoding="utf-8")
        self.assertIn("role:(master|slave|replica)\\\\r?$", verify)
        self.assertIn("regex_search('(?m)^role:(master|slave|replica)')", verify)
        self.assertIn("regex_search('(?m)^master_link_status:up')", verify)

    def test_master_aggregation_uses_closed_role_text(self):
        verify_member = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "tasks" / "verify.yml").read_text(encoding="utf-8")
        verify_deployment = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "tasks" / "verify_deployment.yml").read_text(encoding="utf-8")
        self.assertIn("'role': (", verify_member)
        self.assertIn("default('role:unknown', true)", verify_member)
        self.assertIn("selectattr('role', 'equalto', 'master')", verify_deployment)

    def test_deployment_verify_assertions_are_bounded_and_separately_identifiable(self):
        verify = (ROOT / "services" / "redis" / "ansible_collections" / "platform" / "redis" / "roles" / "redis_tls" / "tasks" / "verify_deployment.yml").read_text(encoding="utf-8")
        self.assertIn("Проверка получения результатов от всех ожидаемых экземпляров Redis", verify)
        self.assertIn("Проверка наличия ровно одного мастера Redis", verify)
        self.assertIn("Проверка готовности всех реплик Redis в режиме Sentinel HA", verify)
        self.assertIn("Проверка того, что все Sentinel указывают на одного мастера Redis", verify)
        self.assertIn("Проверка совпадения мастера по данным Sentinel и Redis", verify)
        self.assertIn("run_once: true", verify)
