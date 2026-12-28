from pathlib import Path
import unittest

import yaml


ROLE = (
    Path(__file__).resolve().parents[1]
    / "ansible_collections/platform/postgresql/roles/postgresql"
)


class PostgreSQLHaLifecycleContractTests(unittest.TestCase):
    def setUp(self):
        self.entrypoint = (ROLE / "tasks/main.yml").read_text(encoding="utf-8")
        reconcile = (ROLE / "tasks/reconcile.yml").read_text(encoding="utf-8")
        # Reconciliation moved out of main; keep the contract's execution order.
        self.main = self.entrypoint.rstrip() + "\n\n" + reconcile.split("---\n", 1)[-1]
        self.resolve_packages = (ROLE / "tasks/resolve_packages.yml").read_text(encoding="utf-8")
        self.resolve = (ROLE / "tasks/resolve_instance.yml").read_text(encoding="utf-8")
        self.failover = (ROLE / "tasks/pg_auto_failover.yml").read_text(
            encoding="utf-8"
        )
        self.hba = (ROLE / "templates/pg_hba.conf.j2").read_text(encoding="utf-8")
        self.tls = (ROLE / "tasks/resolve_tls.yml").read_text(encoding="utf-8")
        self.handlers = (ROLE / "handlers/main.yml").read_text(encoding="utf-8")

    def test_reconciliation_contract_is_reached_by_the_guarded_entrypoint(self):
        dispatch = next(task for task in yaml.safe_load(self.entrypoint)
                        if isinstance(task.get("ansible.builtin.include_tasks"), dict)
                        if "reconcile.yml" in task["ansible.builtin.include_tasks"].get("file", ""))
        from ansible.parsing.dataloader import DataLoader
        from ansible.template import Templar
        for verify, expected in ((False, "reconcile.yml"), (True, "verify.yml")):
            templar = Templar(loader=DataLoader(), variables={"platform_postgresql_verify_only": verify})
            self.assertEqual(expected, templar.template(dispatch["ansible.builtin.include_tasks"]["file"]))
        self.assertIn("platform_postgresql_verify_only | bool", dispatch["when"])
        self.assertIn("platform_postgresql_clean_install | bool and platform_postgresql_clear_only | bool", dispatch["when"])

        reconcile = yaml.safe_load((ROLE / "tasks/reconcile.yml").read_text())
        guard = reconcile[0]["ansible.builtin.assert"]
        self.assertEqual(guard["fail_msg"], "POSTGRES_APPLY_REQUIRED")
        for value in (True, False):
            templar = Templar(loader=DataLoader(), variables={"platform_postgresql_verify_only": value})
            self.assertIs(templar.template("{{ " + guard["that"] + " }}"), not value)

    def test_default_data_directory_is_nested_under_deployment_postgres(self):
        defaults = (ROLE / "defaults/main.yml").read_text(encoding="utf-8")
        self.assertIn(
            "platform_postgresql_data_directory: \"{{ platform_data_root_directory | default('/var/lib') }}/{{ platform_postgresql_deployment_id }}/postgres\"",
            defaults,
        )

    def test_standalone_retains_platform_initdb(self):
        self.assertIn("Инициализация PostgreSQL ровно один раз", self.main)
        self.assertIn("platform_postgresql_mode == 'standalone'", self.main)

    def test_postgresql_unit_is_member_scoped_without_legacy_blocker(self):
        for entry in ("main.yml", "recovery_check.yml"):
            tasks = yaml.safe_load((ROLE / "tasks" / entry).read_text(encoding="utf-8"))
            self.assertIn("resolve_instance.yml", [task.get("ansible.builtin.include_tasks") for task in tasks])
        resolve = (ROLE / "tasks/resolve_instance.yml").read_text(encoding="utf-8")
        self.assertIn("platform_postgresql_name ~ '@' ~ platform_postgresql_deployment_id", resolve)
        self.assertIn("dest: \"/etc/systemd/system/{{ _platform_postgresql_unit_name }}\"", self.main)
        self.assertIn('name: "{{ _platform_postgresql_unit_name }}"', self.main)
        self.assertNotIn("POSTGRES_LEGACY_UNIT_REQUIRES_S11_CLEANUP", self.main)
        self.assertIn("POSTGRES_UNIT_NAME_COLLISION", (ROLE / "tasks/validate.yml").read_text(encoding="utf-8"))
        self.assertIn("{{ platform_postgresql_name }}-managed:", (ROLE / "templates/postgresql.service.j2").read_text(encoding="utf-8"))

    def test_pg_auto_failover_is_not_required_by_standalone(self):
        gate = self.main[: self.main.index("Проверка входных данных службы PostgreSQL")]
        self.assertIn("platform_postgresql_mode == 'pg_auto_failover'", gate)
        package = self.main[
            self.main.index("Установка одобренных пакетов PostgreSQL из настроенного системного репозитория") :
            self.main.index("Проверка того, что учетная запись службы PostgreSQL существует")
        ]
        self.assertIn("platform_postgresql_mode == 'pg_auto_failover'", package)
        tasks = yaml.safe_load(self.main)
        failover_package_tasks = [task for task in tasks
                                  if "pg_auto_failover" in task.get("name", "")]
        self.assertTrue(failover_package_tasks)
        for task in failover_package_tasks:
            self.assertIn("platform_postgresql_mode == 'pg_auto_failover'", str(task["when"]))

    def test_repository_package_selection_probes_exact_version_masks(self):
        tasks = yaml.safe_load(self.resolve_packages)
        legacy_probe = next(task for task in tasks
                            if task.get("name") == "Проверка имён пакетов PostgreSQL старого формата по маскам версии")
        major_probe = next(task for task in tasks
                           if task.get("name") == "Проверка имён пакетов PostgreSQL с указанием основной версии")
        legacy_argv = legacy_probe["ansible.builtin.command"]["argv"]
        major_argv = major_probe["ansible.builtin.command"]["argv"]
        self.assertIn("--latest-limit=1", legacy_argv)
        self.assertIn("postgresql-{{ platform_postgresql_version }}-*.x86_64", legacy_argv)
        self.assertIn("postgresql-server-{{ platform_postgresql_version }}-*.x86_64", legacy_argv)
        self.assertIn("postgresql-contrib-{{ platform_postgresql_version }}-*.x86_64", legacy_argv)
        self.assertTrue(any("postgresql{{ platform_postgresql_version.split('.')[0] }}-" in item
                            for item in major_argv))
        install = next(task for task in yaml.safe_load(self.main)
                       if task.get("name") == "Установка одобренных пакетов PostgreSQL из настроенного системного репозитория")
        self.assertIn("_platform_postgresql_repository_packages", str(install["ansible.builtin.package"]["name"]))
        self.assertIn("POSTGRES_PACKAGE_FAMILY_UNAVAILABLE", str(tasks))

    def test_pg_auto_failover_package_selection_supports_major_scoped_names(self):
        tasks = yaml.safe_load(self.resolve_packages)
        major_probe = next(task for task in tasks
                           if task.get("name") == "Проверка имени пакета pg_auto_failover с указанием основной версии PostgreSQL")
        legacy_probe = next(task for task in tasks
                            if task.get("name") == "Проверка имени устаревшего пакета pg_auto_failover по маске версии")
        self.assertIn("pg_auto_failover-{{ platform_postgresql_version.split('.')[0] }}-",
                      str(major_probe["ansible.builtin.command"]["argv"]))
        self.assertIn("pg_auto_failover-{{ platform_postgresql_pg_auto_failover_version }}-*.x86_64",
                      legacy_probe["ansible.builtin.command"]["argv"])
        install = next(task for task in yaml.safe_load(self.main)
                       if task.get("name") == "Установка одобренных пакетов PostgreSQL из настроенного системного репозитория")
        self.assertIn("_platform_postgresql_failover_repository_package",
                      str(install["vars"]["_platform_postgresql_failover_packages_to_install"]))
        self.assertIn("POSTGRES_FAILOVER_PACKAGE_UNAVAILABLE", str(tasks))

    def test_ha_reads_write_role_and_version_once_per_instance(self):
        tasks = yaml.safe_load(self.main) + yaml.safe_load(self.failover)
        reads = [task for task in tasks if task.get("register") == "platform_postgresql_data_write_state"]
        self.assertEqual(len(reads), 1)
        versions = [task for task in tasks if task.get("ansible.builtin.stat", {}).get("path", "").endswith("/PG_VERSION")]
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0]["when"], "platform_postgresql_mode == 'standalone'")
        self.assertEqual(versions[1]["register"], "platform_postgresql_pg_autoctl_pg_version")

    def test_ha_data_members_do_not_run_platform_initdb(self):
        initdb = next(task for task in yaml.safe_load(self.main)
                      if task.get("name") == "Инициализация PostgreSQL ровно один раз")
        self.assertIn("platform_postgresql_mode == 'standalone'", initdb["when"])

    def test_pg_autoctl_owns_empty_data_member_bootstrap(self):
        create, = [task for task in yaml.safe_load(self.failover)
                   if task.get("register") == "platform_postgresql_pg_autoctl_create"]
        self.assertIn("not platform_postgresql_pg_autoctl_pg_version.stat.exists", create["when"])
        self.assertIn("pg_autoctl", create["vars"]["_pg_create_args"])
        self.assertNotIn("Start temporary PostgreSQL bootstrap instance", self.failover)
        self.assertNotIn("initdb", self.failover)
        self.assertNotIn("pg_basebackup", self.failover)

    def test_existing_monitor_uri_is_reconciled_only_for_initialized_data(self):
        self.assertIn("Чтение существующего URI монитора pg_autoctl", self.failover)
        self.assertIn("platform_postgresql_pg_autoctl_pg_version.stat.exists", self.failover)
        self.assertIn(
            "platform_postgresql_pg_autoctl_monitor_uri.stdout | trim != _platform_postgresql_monitor_uri",
            self.failover,
        )

    def test_monitor_uri_is_secret_free_and_uses_the_resolved_endpoint(self):
        self.assertIn("_platform_postgresql_monitor_uri", self.failover)
        self.assertIn("'postgres://' ~ platform_postgresql_monitor_credential.username ~ '@'", self.resolve)
        self.assertNotIn("password", self.resolve)
        self.assertIn("{{ platform_postgresql_pg_autoctl_config_root }}{{ platform_postgresql_data_directory }}/pg_autoctl.cfg", self.failover)
        self.assertIn("PGPASSFILE", self.failover)

    def test_data_node_uses_local_postgres_user_not_monitor_identity(self):
        create = yaml.safe_load(self.failover)[-1]
        self.assertEqual(create["vars"]["_pg_data_args"][:2], ["--username", "{{ platform_postgresql_user }}"])

    def test_slot_convergence_retries_stop_on_create_timeout(self):
        create = yaml.safe_load(self.failover)[-1]
        self.assertEqual(create["until"], create["register"] + ".rc in [0, 124, 137]")
        self.assertEqual(create["retries"], "{{ 0 if _pg_create_monitor else 20 }}")

    def test_pgpass_covers_pg_autoctl_replication_database(self):
        self.assertIn(":*:{{ platform_postgresql_replication_credential.username }}:", self.failover)

    def test_monitor_healthcheck_uses_upstream_probe_identity_and_monitor_scoped_tls_trust(self):
        self.assertIn("hostssl postgres pgautofailover_monitor", self.hba)
        self.assertIn("{{ monitor.address }}/32 trust", self.hba)
        self.assertNotIn("host postgres pgautofailover_monitor", self.hba)
        self.assertNotIn("pgautofailover_monitor", self.failover)

    def test_monitor_healthcheck_role_is_least_privilege_and_has_no_password(self):
        self.assertIn("Согласование роли контроля работоспособности pg_auto_failover без пароля", self.main)
        self.assertIn("NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION", self.main)
        self.assertIn("SELECT FROM pg_authid WHERE rolname = 'pgautofailover_monitor'", self.main)
        self.assertNotIn("SELECT FROM pg_roles WHERE rolname = 'pgautofailover_monitor' AND rolcanlogin", self.main)
        self.assertIn("rolpassword IS NULL", self.main)
        self.assertIn("PASSWORD NULL", self.main)
        self.assertNotIn("healthcheckCredential", self.main + self.failover)

    def test_postgres_login_shell_has_pg_autoctl_environment(self):
        self.assertIn("Сохранение среды pg_autoctl для оболочки входа PostgreSQL", self.failover)
        self.assertIn('export PGDATA="{{ platform_postgresql_data_directory }}"', self.failover)
        self.assertIn('export PGPASSFILE="{{ platform_postgresql_pgpass_file }}"', self.failover)

    def test_monitor_credential_is_set_after_monitor_start(self):
        self.assertIn("Согласование учетных данных монитора после инициализации монитора pg_autoctl", self.main)
        self.assertLess(
            self.main.index("Включение и запуск службы PostgreSQL на уровне экземпляра"),
            self.main.index("Согласование учетных данных монитора после инициализации монитора pg_autoctl"),
        )

    def test_primary_secondary_are_not_desired_inputs(self):
        self.assertNotIn("primary", self.failover.lower())
        self.assertNotIn("secondary", self.failover.lower())

    def test_credential_reconciliation_targets_only_the_runtime_writable_member(self):
        self.assertIn("Определение доступности экземпляра pg_auto_failover для записи", self.main)
        self.assertIn("platform_postgresql_data_write_state.stdout | trim == 'primary'", self.main)

    def test_replication_credential_reconcile_is_gated_by_a_read_only_probe(self):
        self.assertIn("Проверка учетных данных репликации через TLS на экземпляре службы данных с возможностью записи", self.main)
        self.assertIn("platform_postgresql_replication_login.rc | default(1) != 0", self.main)

    def test_tls_credential_probes_run_as_the_owner_of_the_private_pgpass_file(self):
        task_names = (
            "Проверка учетных данных для мониторинга данных через TLS",
            "Проверка учетных данных репликации через TLS на экземпляре службы данных с возможностью записи",
        )
        for task_name in task_names:
            start = self.main.index(task_name)
            end = self.main.find("\n- name:", start + len(task_name))
            task = self.main[start:] if end == -1 else self.main[start:end]
            self.assertIn('become_user: "{{ platform_postgresql_user }}"', task)

    def test_monitor_tls_probe_uses_the_resolved_defaultable_monitor_port(self):
        start = self.main.index("Проверка учетных данных для мониторинга данных через TLS")
        end = self.main.find("\n- name:", start + len("Проверка учетных данных для мониторинга данных через TLS"))
        task = self.main[start:] if end == -1 else self.main[start:end]
        self.assertIn("{{ _platform_postgresql_monitor_port }}", task)
        self.assertNotIn("{{ _platform_postgresql_monitor.port }}", task)

    def test_tls_material_is_reloaded_by_the_pg_autoctl_owned_postgres_process(self):
        install_tls = (ROLE / "tasks/install_tls.yml").read_text(encoding="utf-8")
        self.assertIn("notify: Перечитывание конфигурации PostgreSQL для применения TLS-файлов", install_tls)
        reload_handler = next(task for task in yaml.safe_load(self.handlers)
                              if task["name"] == "Перечитывание конфигурации PostgreSQL для применения TLS-файлов")
        arguments = reload_handler["ansible.builtin.command"]["argv"]
        self.assertTrue(arguments[0].endswith("/pg_ctl"))
        self.assertEqual(["reload", "-D", "{{ platform_postgresql_data_directory }}"], arguments[1:])
        handlers = yaml.safe_load(self.handlers)
        wait = next(task for task in handlers if task.get("listen") == reload_handler["name"])
        self.assertLess(handlers.index(wait), handlers.index(reload_handler))
        self.assertEqual([arguments[0], "status", *arguments[2:]], wait["ansible.builtin.command"]["argv"])
        self.assertEqual(wait["until"], wait["register"] + ".rc == 0")
        probe = next(t for t in yaml.safe_load(self.main)
                     if t.get("register") == "_platform_postgresql_serving_leaf_before_reload")
        self.assertEqual(probe["until"], probe["register"] + ".rc == 0")
        self.assertLess(
            self.main.index("Применение изменённых TLS-файлов PostgreSQL перед проверкой учётных данных"),
            self.main.index("Проверка учетных данных для мониторинга данных через TLS"),
        )

    def test_service_account_and_base_directories_precede_owned_tls_materialization(self):
        names = [task.get("name") for task in yaml.safe_load(self.main)]
        self.assertLess(
            names.index("Выбор плана PKI для PostgreSQL до внесения изменений"),
            names.index("Установка одобренных пакетов PostgreSQL из настроенного системного репозитория"),
        )
        self.assertLess(
            names.index("Установка одобренных пакетов PostgreSQL из настроенного системного репозитория"),
            names.index("Проверка того, что учетная запись службы PostgreSQL существует"),
        )
        self.assertLess(
            names.index("Проверка того, что учетная запись службы PostgreSQL существует"),
            names.index("Создание каталогов развертывания и экземпляра службы PostgreSQL"),
        )
        self.assertLess(
            names.index("Создание каталогов развертывания и экземпляра службы PostgreSQL"),
            names.index("Установка TLS-файлов PostgreSQL после создания учётной записи и каталогов"),
        )
        install_tls = yaml.safe_load((ROLE / "tasks/install_tls.yml").read_text(encoding="utf-8"))
        tls_directory = next(task for task in install_tls
                             if task.get("name") == "Создание каталога TLS с владельцем PostgreSQL после настройки учётной записи")
        self.assertEqual("{{ platform_postgresql_user }}", tls_directory["ansible.builtin.file"]["owner"])
        self.assertEqual("{{ platform_postgresql_group }}", tls_directory["ansible.builtin.file"]["group"])

    def test_tls_verification_failure_blocks_credential_ddl(self):
        self.assertIn("Блокировка сверки учетных данных монитора при сбое проверки TLS", self.main)
        self.assertIn("Блокировка согласования учетных данных репликации при сбое проверки TLS", self.main)
        self.assertNotIn("healthcheck_login", self.main)
        self.assertIn("certificate verify failed", self.main)

    def test_healthcheck_password_is_not_a_catalog_or_runtime_secret(self):
        service_root = Path(__file__).resolve().parents[1]
        manifest = (service_root / "service.yml").read_text(encoding="utf-8")
        schema = (service_root / "configuration.schema.json").read_text(encoding="utf-8")
        self.assertNotIn("healthcheckCredential", manifest)
        self.assertNotIn("healthcheck-password", manifest)
        self.assertNotIn("healthcheckCredential", schema)
        self.assertNotIn("healthcheck-password", schema)

    def test_serving_certificate_guard_reloads_only_on_a_network_fingerprint_mismatch(self):
        self.assertIn("Получение отпечатка TLS-сертификата, предъявляемого PostgreSQL", self.main)
        self.assertIn("Перечитывание TLS-конфигурации PostgreSQL при несовпадении сертификата", self.main)
        self.assertIn("pg_ctl, reload, -D", self.main)
        self.assertIn("POSTGRES_TLS_SERVING_CERTIFICATE_MISMATCH", self.main)
        retry = next(t for t in yaml.safe_load(self.main)
                     if t.get("register") == "_platform_postgresql_serving_leaf_after_reload")
        self.assertEqual(retry["when"], "_platform_postgresql_serving_leaf_reload is changed")
        self.assertLess(
            self.main.index("Проверка использования подготовленного TLS-сертификата сервером PostgreSQL"),
            self.main.index("Проверка учетных данных для мониторинга данных через TLS"),
        )

    def test_pg_autoctl_basebackup_has_tls_only_hba_access(self):
        self.assertIn("hostssl replication {{ platform_postgresql_replication_credential.username }}", self.hba)
        self.assertIn("hostssl postgres {{ platform_postgresql_replication_credential.username }}", self.hba)


if __name__ == "__main__":
    unittest.main()
