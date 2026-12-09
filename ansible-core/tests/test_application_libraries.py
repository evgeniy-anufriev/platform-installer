import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import yaml
from unittest.mock import patch

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
UTILS = os.path.join(REPO, "ansible-core/collections/ansible_collections/platform/core/plugins/module_utils")
sys.path.insert(0, UTILS)
import application_libraries as APP
from application_scripts import prepare_script_jobs
import project_snapshot as SNAPSHOT
from schema_validation import SchemaValidator, jsonschema

FIXTURE = os.path.join(REPO, "examples/valid/application-libraries")
CONTRACTS = os.path.join(REPO, "contracts")


def load(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


class ApplicationLibrariesTest(unittest.TestCase):
    def test_library_slot_accepts_partial_settings_while_application_defaults_stay_strict(self):
        validator = SchemaValidator(CONTRACTS)
        contract = os.path.join(CONTRACTS, 'application-libraries', 'v1alpha1')
        library = load(os.path.join(FIXTURE, 'library-packages/sdku/1.0.0/roles/library_sdku/defaults/main.yml'))['platform_library_definition']
        account = {'grants': [{'topicRef': 'events', 'operations': ['Read']}]}
        overrides = {'accounts': {'kafka': account}}
        library['slots']['gateway']['overrides'] = overrides
        self.assertEqual([], validator.validate(library, os.path.join(contract, 'library.schema.json')))
        app = load(os.path.join(FIXTURE, 'application-packages/apigateway/1.0.0/roles/application_apigateway/defaults/main.yml'))['platform_application_definition']
        app_schema = os.path.join(contract, 'application.schema.json')
        self.assertEqual([], validator.validate(app, app_schema))
        app['defaults']['accounts'] = overrides['accounts']
        self.assertTrue(validator.validate(app, app_schema))
        account['mode'] = 'managed'
        overrides['ports'] = {'web': {'published': 8080}}
        self.assertEqual([], validator.validate(library, os.path.join(contract, 'library.schema.json')))
        overrides['ports']['web']['published'] = '{{ 8080 }}'
        diagnostics = validator.validate(library, os.path.join(contract, 'library.schema.json'))
        self.assertIn('/slots/gateway/overrides/ports/web/published', [item['field'] for item in diagnostics])

    def test_library_owned_hook_is_bound_to_selected_slot_and_package(self):
        root = os.path.join(REPO, "examples/sdku")
        def package(ref, kind):
            return APP.load_package(root, ref, kind, lambda p: yaml.safe_load(open_text(p)), SchemaValidator(CONTRACTS))
        def open_text(path):
            with open(path, encoding="utf-8") as stream:
                return stream.read()
        lib = package("cspa@1.0.0", "library")
        app = package("evo-scheduler@1.0.0", "application")
        scenario = lib["userScenarios"]["demo_project"]
        action = scenario["actions"][0]
        action["slot_ref"] = "scheduler-main"
        slots = lib["definition"]["slots"]
        slots["scheduler-main"] = slots.pop("evo-scheduler")
        deployment = {"overrides": {"parameters": {scenario["setting"]: True}}}
        def select(applications):
            return APP.resolve_user_scenarios(lib, deployment, applications, package, "test")
        self.assertEqual(select({})[2][0]["code"], "APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID")
        impexp = package("cspa-impexp@1.0.0", "application")
        selected, _, findings = select({"scheduler-main": app, "cspa-impexp": impexp})
        self.assertEqual(findings, [])
        impexp_script = selected["cspa-impexp"]["import-cspa-impexp"]
        self.assertEqual((impexp_script["phase"], impexp_script["execution"]), ("after_ready", "once"))
        self.assertEqual(impexp_script["assets"], ["assets/impexp/demo_cspa_meta.xlsx"])
        self.assertEqual(impexp_script["argv"], [{"valueFrom": "parameter", "name": "IMPEXP_URL"}])
        script = selected["scheduler-main"][action["id"]]
        instance_id = "scheduler-main-site"
        instance = dict(slotId="scheduler-main", placements={"app2": {}, "app1": {}},
                        connections={"kafka": {"serviceType": "kafka", "deploymentRef": "k1"}},
                        topics={"kafka": {"main": {"name": "mapped-topic", "deploymentRef": "k1"}}})
        library = dict(instances={instance_id: instance}, topics={"main": {"name": "default", "deploymentRef": "k1"}})
        snapshot = dict(applicationLibraries={"libraries": {"site": library}}, hosts={})
        def plan(context_only=False):
            jobs = [dict(libraryId="site", instanceId=instance_id, hostId=host, projectId="test",
                         scriptContextOnly=context_only, applicationPackagePath=app["logicalPath"],
                         libraryPackagePath=lib["logicalPath"], packageApplicationScripts=[script],
                         settings={"parameters": {"METADATA_SCHEDULER_URL": "http://127.0.0.1:12080"}})
                    for host in sorted(instance["placements"])]
            return prepare_script_jobs(root, snapshot, {}, [], jobs)
        jobs = plan()
        self.assertEqual([len(j["scripts"]) for j in jobs], [1, 0])
        job = jobs[0]["scripts"][0]
        self.assertEqual((job["runOn"], job["phase"], job["scope"]), ("target", "after_ready", "instance"))
        self.assertEqual(job["path"], os.path.join(root, lib["logicalPath"], action["source"]))
        self.assertEqual(set(os.path.basename(p) for p in job["assetFiles"]),
                         {"build_zip.py", "types.json", "topics.csv", "objects.csv", "routeAttrs.csv"})
        self.assertEqual(job["fileArgumentIndexes"], [2])
        self.assertEqual(job["argv"][:2], ["http://127.0.0.1:12080", "mapped-topic"])
        self.assertEqual(json.loads(job["argv"][2]), [dict(slot="scheduler-main", instance=instance_id,
                                                           hosts=["app1", "app2"])])
        self.assertTrue(all(not job["scripts"] for job in plan(context_only=True)))
        deployment["overrides"]["parameters"].clear()
        self.assertEqual(select({"scheduler-main": app}), ({"scheduler-main": {"import-metadata": None}}, {}, []))
        for phase, execution in (("before_start", "once"), ("after_ready", "each_target")):
            incompatible = {"scripts": [{"id": "import-metadata", "phase": phase, "execution": execution}]}
            self.assertEqual(select({"scheduler-main": incompatible})[2][0]["code"],
                             "APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID")
        collision = {"scripts": app["scripts"] + [{"id": action["id"]}]}
        self.assertEqual(select({"scheduler-main": collision})[2][0]["code"], "APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID")

    def test_scenario_asset_directory_accepts_only_allowlisted_flat_files(self):
        manifest = {"files": ["assets/demo/"], "scripts": [], "user_scenarios": {
            "demo": {"setting": "demo_enabled", "actions": [
                {"kind": "library_script", "id": "demo", "slot_ref": "slot", "source": "import.sh",
                 "assets_directory": "assets/demo/"}]}}}
        definition = {"slots": {"slot": {}}}
        for members in ([], [".argument-1.json"], ["sub/nested.csv"], ["FILE.csv", "file.csv"]):
            checksums = {"import.sh": "hash", **{"assets/demo/" + name: "hash" for name in members}}
            with self.assertRaisesRegex(ValueError, "APPLICATION_SCENARIO_SCRIPT_ASSET_INVALID"):
                APP.package_user_scenarios(manifest, definition, checksums)
        with self.assertRaisesRegex(ValueError, "APPLICATION_SCENARIO_SCRIPT_ASSET_INVALID"):
            APP.package_user_scenarios(manifest, definition, {"assets/demo/objects.csv": "hash"})

    def test_cspa_demo_replaces_only_the_legacy_slot_hook(self):
        root = os.path.join(REPO, "examples/sdku")
        def load_yaml(path):
            with open(path, encoding="utf-8") as stream:
                return yaml.safe_load(stream)
        desired = load_yaml(os.path.join(root, "configuration/group_vars.yml.example"))["platform_desired_state"]
        deployment = desired["applicationLibraryDeployments"].pop("sdku-main")
        desired["applicationLibraryDeployments"]["site"] = deployment
        deployment.update(libraryRef="cspa@1.0.0", applications={"cspa-impexp": {}, "evo-scheduler": {}})
        for enabled in (True, False):
            deployment["overrides"]["parameters"] = {"demo_project_enabled": enabled}
            result = APP.prepare(root, desired, {h: {"site": {}} for h in ("host1", "host2")}, APP.CONTRACT,
                                 load_yaml, CONTRACTS)
            self.assertEqual(result["findings"], [])
            impexp = [j for j in result["jobs"] if j["slotId"] == "cspa-impexp"]
            self.assertEqual(len(impexp), 2)
            for job in impexp:
                self.assertEqual(job["application"]["definition"]["defaults"]["readiness"]["mode"], "healthcheck")
                self.assertEqual([s["id"] for s in job["application"]["scripts"] if s["phase"] == "after_ready"],
                                 ["import-cspa-impexp"] if enabled else [])
            scheduler = [j for j in result["jobs"] if j["slotId"] == "evo-scheduler"]
            self.assertEqual(len(scheduler), 2)
            for job in scheduler:
                hooks = [s["id"] for s in job["application"]["scripts"] if s["phase"] == "after_ready"]
                self.assertEqual(hooks, ["import-cspa-demo"] if enabled else [])

    def test_scenario_selects_two_standard_or_demo_restores_and_script(self):
        manifest = load(os.path.join(FIXTURE, "library-packages/sdku/1.0.0/library.yml"))
        archives = {}
        actions = []
        expected = {False: {}, True: {}}
        for resource in ("model", "ef-store"):
            action = {"kind": "resource_initialization", "resource_ref": resource}
            for enabled, key in ((False, "restore_when_disabled"), (True, "restore_on_create")):
                path = f"assets/{resource}-{'demo' if enabled else 'clean'}.dump"
                archives[path] = path.encode()
                restore = {"source": path, "format": "pg_custom",
                           "sha256": hashlib.sha256(archives[path]).hexdigest()}
                action[key] = expected[enabled][resource] = restore
            actions.append(action)
        actions.append({"kind": "package_script", "slot_ref": "gateway", "script_ref": "import-metadata"})
        manifest.update(apiVersion="platform.installer/application-package/v1alpha6",
                        files=manifest["files"] + list(archives),
                        user_scenarios={"demo": {"title": "Demo", "description": "Select database fixtures",
                                                  "setting": "demo_enabled", "actions": actions}})
        validator = SchemaValidator(CONTRACTS)
        with tempfile.TemporaryDirectory() as root:
            shutil.copytree(FIXTURE, root, dirs_exist_ok=True)
            lib = os.path.join(root, "library-packages/sdku/1.0.0")
            os.makedirs(os.path.join(lib, "assets"), exist_ok=True)
            for path, content in archives.items():
                with open(os.path.join(lib, path), "wb") as stream:
                    stream.write(content)
            manifest_path = os.path.join(lib, "library.yml")
            with open(manifest_path, "w", encoding="utf-8") as stream:
                json.dump(manifest, stream)
            library = APP.load_package(root, "sdku@1.0.0", "library", load, validator)
            applications = {"gateway": {"scripts": [{"id": "import-metadata", "phase": "after_ready",
                                                            "execution": "once"}]}}
            deployment = {"resources": {name: {"kind": "postgresql.database", "binding": "database"}
                                         for name in expected[False]},
                          "bindings": {"database": {"deploymentRef": "postgres"}}}
            for enabled in (False, True):
                deployment["overrides"] = {"parameters": {"demo_enabled": enabled}}
                scripts, restores, findings = APP.resolve_user_scenarios(
                    library, deployment, applications, None, "applicationLibraryDeployments.sdku")
                self.assertEqual(findings, [])
                self.assertEqual(restores, expected[enabled])
                self.assertEqual(scripts, {"gateway": {"import-metadata": "demo" if enabled else None}})
            deploy_without_db = dict(deployment, resources={"model": deployment["resources"]["model"]})
            deploy_without_db.pop("overrides")
            self.assertEqual(APP.resolve_user_scenarios(
                library, deploy_without_db, applications, None, "applicationLibraryDeployments.sdku"
            )[2][0]["code"], "APPLICATION_SCENARIO_RESOURCE_TARGET_INVALID")
            actions.append(copy.deepcopy(actions[0]))
            with open(manifest_path, "w", encoding="utf-8") as stream:
                json.dump(manifest, stream)
            with self.assertRaisesRegex(ValueError, "APPLICATION_SCENARIO_RESOURCE_TARGET_CONFLICT"):
                APP.load_package(root, "sdku@1.0.0", "library", load, validator)
            actions.pop()
            with open(manifest_path, "w", encoding="utf-8") as stream:
                json.dump(manifest, stream)
            with open(os.path.join(lib, expected[False]["model"]["source"]), "ab") as stream:
                stream.write(b"altered")
            with self.assertRaisesRegex(ValueError, "APPLICATION_SCENARIO_RESTORE_ASSET_INVALID"):
                APP.load_package(root, "sdku@1.0.0", "library", load, validator)

    def test_scenario_resolves_per_slot_and_only_for_managed_bound_database(self):
        library = {
            'definition': {'slots': {'data-manager': {'applicationRef': 'data-manager@1.0.0'}}},
            'userScenarios': {
                'create': {'setting': 'create_demo', 'action': {
                    'kind': 'package_script', 'slot_ref': 'data-manager', 'script_ref': 'create-project'}},
                'restore': {'setting': 'restore_demo', 'action': {
                    'kind': 'resource_initialization', 'resource_ref': 'model',
                    'restore_on_create': {'source': 'assets/demo.dump'}}},
            },
        }
        application = {'scripts': [{'id': 'create-project', 'phase': 'post_install', 'execution': 'once'}]}
        deployment = {
            'resources': {'model': {'kind': 'postgresql.database', 'mode': 'managed', 'binding': 'database'}},
            'bindings': {'database': {'deploymentRef': 'postgres'}},
        }
        apps = {'data-manager': application, 'another-slot': application}
        def resolve(applications=apps):
            return APP.resolve_user_scenarios(library, deployment, applications,
                                              lambda *_: application, 'applicationLibraryDeployments.demo')
        self.assertEqual(resolve(), ({'data-manager': {'create-project': None}}, {}, []))
        deployment['overrides'] = {'parameters': {'create_demo': True, 'restore_demo': True}}
        scripts, restores, errors = resolve()
        self.assertEqual(scripts, {'data-manager': {'create-project': 'create'}})
        self.assertEqual(restores, {'model': {'source': 'assets/demo.dump'}})
        self.assertEqual(errors, [])
        for phase in ('before_start', 'after_ready', 'provider_prepare', 'account_apply',
                      'connection_apply', 'integration_apply', 'post_install'):
            with self.subTest(phase=phase):
                application['scripts'][0]['phase'] = phase
                self.assertEqual(resolve(), (scripts, restores, []))
        application['scripts'][0]['execution'] = 'each_target'
        self.assertEqual(resolve()[2][0]['code'], 'APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID')
        application['scripts'][0]['execution'] = 'once'
        deployment['resources']['model']['mode'] = 'existing'
        self.assertEqual([item['code'] for item in resolve({})[2]], [
            'APPLICATION_SCENARIO_SCRIPT_TARGET_INVALID', 'APPLICATION_SCENARIO_RESOURCE_TARGET_INVALID'])
        deployment['overrides']['parameters']['create_demo'] = 'true'
        self.assertEqual(resolve()[2][0]['code'], 'APPLICATION_SCENARIO_SETTING_INVALID')

    def test_library_package_scenarios_validate_metadata_and_asset_digest(self):
        manifest = load(os.path.join(FIXTURE, "library-packages/sdku/1.0.0/library.yml"))
        restore = {
            "source": "assets/demo.dump",
            "sha256": hashlib.sha256(b"fixture only").hexdigest(),
            "format": "pg_custom",
        }
        manifest.update(
            apiVersion="platform.installer/application-package/v1alpha5",
            files=manifest["files"] + [restore["source"]],
            user_scenarios={
                "demo": {
                    "title": "Demo project",
                    "description": "Fill a new database",
                    "setting": "demo_enabled",
                    "action": {
                        "kind": "resource_initialization",
                        "resource_ref": "model",
                        "restore_on_create": restore,
                    },
                },
            },
        )
        validator = SchemaValidator(CONTRACTS)
        schema = os.path.join(CONTRACTS, "application-libraries/v1alpha5/package.schema.json")
        jsonschema.Draft202012Validator.check_schema(load(schema))
        self.assertEqual(validator.validate(manifest, schema), [])
        with tempfile.TemporaryDirectory() as temp:
            root = os.path.join(temp, "project")
            shutil.copytree(FIXTURE, root)
            lib = os.path.join(root, "library-packages/sdku/1.0.0")
            os.makedirs(os.path.join(lib, "assets"), exist_ok=True)
            dump = os.path.join(lib, restore["source"])
            with open(dump, "wb") as stream:
                stream.write(b"fixture only")
            with open(os.path.join(lib, "library.yml"), "w", encoding="utf-8") as stream:
                json.dump(manifest, stream)
            package = APP.load_package(root, "sdku@1.0.0", "library", load, validator)
            self.assertEqual(package["userScenarios"], manifest["user_scenarios"])
            with open(dump, "ab") as stream:
                stream.write(b"tampered")
            with self.assertRaisesRegex(ValueError, "APPLICATION_SCENARIO_RESTORE_ASSET_INVALID"):
                APP.load_package(root, "sdku@1.0.0", "library", load, validator)
        scenario = manifest["user_scenarios"]["demo"]
        scenario["$id"] = "https://example.invalid/extra"
        self.assertTrue(validator.validate(manifest, schema))
        del scenario["$id"]
        scenario["action"]["command"] = "unexpected"
        self.assertTrue(validator.validate(manifest, schema))


    def test_only_literal_connection_inputs_can_skip_native_topology(self):
        self.assertTrue(APP._literal_library_input({'resources': [{'name': 'events', 'partitions': 3}]}))
        for value in (
            {'resources': [{'name': '{{ library_instance_id }}'}]},
            {'{{ resource_id }}': 'events'},
            {'defaults': '#jinja2: variable_start_string: "[["\n[[ inventory_hostname ]]'},
        ):
            with self.subTest(value=value):
                self.assertFalse(APP._literal_library_input(value))

    def test_template_key_check_handles_yaml_aliases(self):
        aliases = yaml.safe_load('shared: &shared [value]\nfirst: *shared\nsecond: *shared')
        self.assertFalse(APP._has_template_key(aliases))
        self.assertFalse(APP._has_template_key(yaml.safe_load('recursive: &recursive [*recursive]')))
        aliases['first'].append({'{{ dynamic_key }}': 'value'})
        self.assertTrue(APP._has_template_key(aliases))

    def test_package_admission_only_defers_templated_values(self):
        validator = SchemaValidator(CONTRACTS)
        for topic_name, slot, expected_error in (
            ('{{ library_instance_id }}-events', 'gateway', None),
            ('invalid topic', 'gateway', r'defaults/main\.yml \(/resource_defaults/kafka/topics/events/name\)'),
            ('events', '{{ slot_id }}', 'Ключи YAML не могут содержать шаблоны Jinja'),
        ):
            def load_defaults(path):
                document = load(path)
                if path.endswith('defaults/main.yml'):
                    definition = document['platform_library_definition']
                    definition['resource_defaults'] = {'kafka': {'topics': {'events': {'name': topic_name}}}}
                    definition['slots'][slot] = definition['slots'].pop('gateway')
                return document
            with self.subTest(topic=topic_name, slot=slot):
                if expected_error:
                    with self.assertRaisesRegex(ValueError, expected_error):
                        APP.load_package(FIXTURE, 'sdku@1.0.0', 'library', load_defaults, validator)
                else:
                    APP.load_package(FIXTURE, 'sdku@1.0.0', 'library', load_defaults, validator)

    def test_szi_keycloak_uses_directory_and_archive_settings(self):
        package = os.path.join(REPO, "examples/szi/application-packages/keycloak/1.0.0")
        with open(os.path.join(package, "roles/application_keycloak/defaults/main.yml"), encoding="utf-8") as stream:
            definition = yaml.safe_load(stream)["platform_application_definition"]
        manifest = load(os.path.join(package, "application.yml"))
        validator = SchemaValidator(CONTRACTS)
        schema = os.path.join(CONTRACTS, "application-libraries/v1alpha1/application.schema.json")
        self.assertEqual([], validator.validate(definition, schema))
        self.assertIn("assets/providers/", manifest["files"])
        self.assertEqual("assets/providers", definition["defaults"]["config_directories"][0]["source"])
        self.assertEqual("assets/themes.tar.gz", definition["defaults"]["config_archives"][0]["source"])

    def test_application_name_identity_rejects_cross_library_collision(self):
        def row(library_id):
            return {
                "libraryId": library_id, "slotId": "keycloak", "instanceId": "keycloak",
                "instanceIdStrategy": "application-name", "applicationName": "keycloak",
                "applicationVersion": "1.0.0", "hostId": "node1", "runtimeRef": "docker",
                "libraryRef": "szi@1.0.0", "settings": {"image": "example/keycloak:1"},
                "resources": {}, "connections": {}, "bindings": {}, "sharedSecrets": {},
                "identityNames": [], "packageIdentity": {"application": "app", "library": "lib"},
            }

        desired = {"serviceDeployments": {"docker": {"serviceType": "docker", "members": {"node1": {"host": "node1"}}}}}
        hosts = {"node1": {"platformDeployments": {"docker": {}}}}
        single = APP.project([row("szi-main")], desired, {}, {}, hosts)
        self.assertFalse(any(f["code"] == "APPLICATION_IDENTITY_INVALID" for f in single["findings"]))
        duplicate = APP.project([row("szi-main"), row("other")], desired, {}, {}, hosts)
        self.assertIn("APPLICATION_IDENTITY_DUPLICATE", [f["code"] for f in duplicate["findings"]])

    def test_library_instance_id_strategy_is_explicit_and_bounded(self):
        validator = SchemaValidator(CONTRACTS)
        schema = os.path.join(CONTRACTS, "application-libraries/v1alpha1/library.schema.json")
        library = load(os.path.join(FIXTURE, "library-packages/sdku/1.0.0/roles/library_sdku/defaults/main.yml"))["platform_library_definition"]
        self.assertFalse(validator.validate(library, schema))
        for strategy in ("qualified", "application-name"):
            library["instance_id_strategy"] = strategy
            self.assertFalse(validator.validate(library, schema))
        library["instance_id_strategy"] = "arbitrary-template"
        self.assertTrue(validator.validate(library, schema))

    def test_redis_key_references_do_not_accept_data_lifecycle_fields(self):
        schema = os.path.join(CONTRACTS, 'application-libraries/v1alpha1/deployments.schema.json')
        validator = SchemaValidator(CONTRACTS)
        values = load(os.path.join(FIXTURE, 'inventory/group_vars/all/platform-installer.yml'))['platform_desired_state']['applicationLibraryDeployments']
        resource = dict(kind='redis.key', binding='cache', parameters={})
        values['sdku']['resources']['dm-meta'] = resource
        self.assertFalse(validator.validate(values, schema))
        resource['mode'] = 'existing'
        self.assertTrue(validator.validate(values, schema))
        resource.pop('mode')
        resource['parameters']['ttl'] = 30
        self.assertTrue(validator.validate(values, schema))

    def test_application_connection_keys_keep_library_declarations_complete(self):
        validator = SchemaValidator(CONTRACTS)
        app = load(os.path.join(FIXTURE, 'application-packages/apigateway/1.0.0/roles/application_apigateway/defaults/main.yml'))['platform_application_definition']
        library = load(os.path.join(FIXTURE, 'library-packages/sdku/1.0.0/roles/library_sdku/defaults/main.yml'))['platform_library_definition']
        app_schema = os.path.join(CONTRACTS, 'application-libraries/v1alpha1/application.schema.json')
        library_schema = os.path.join(CONTRACTS, 'application-libraries/v1alpha1/library.schema.json')
        declarations = app['connections']
        self.assertFalse(validator.validate(app, app_schema))
        app['connections'] = list(declarations)
        self.assertFalse(validator.validate(app, app_schema))
        library['connections'] = declarations
        self.assertFalse(validator.validate(library, library_schema))
        library['connections'] = list(declarations)
        self.assertTrue(validator.validate(library, library_schema))
        app['connections'] = ['kafka', 'kafka']
        self.assertTrue(validator.validate(app, app_schema))

    def test_topics_use_the_selected_deployment_mode_and_effective_replication_factor(self):
        deployments = {'single': {'serviceType': 'kafka', 'mode': 'kraft-standalone',
                                  'members': {'b': {'roles': ['broker', 'controller'], 'host': 'h'}}}}
        bindings = {'single': {'deploymentRef': 'single'}, 'cluster': {'deploymentRef': 'cluster'}}
        resources = {'one': {'kind': 'kafka.topic', 'binding': 'single', 'parameters': {'name': 'SDKU.events'}}}
        for count in (1, 2, 3, 4):
            deployments['cluster'] = {'serviceType': 'kafka', 'mode': 'kraft-distributed',
                                     'members': dict({'b%d' % i: {'roles': ['broker'], 'host': 'h'} for i in range(count)},
                                                     controller={'roles': ['controller'], 'host': 'other'})}
            resources['many'] = {'kind': 'kafka.topic', 'binding': 'cluster', 'parameters': {'name': 'cluster.events'}}
            values = APP.resolve_topics(resources, bindings, {'serviceDeployments': deployments})
            self.assertEqual((1, '1', 1), (values['one']['replicationFactor'], values['one']['config']['min.insync.replicas'], values['one']['partitions']))
            self.assertEqual(min(3, count), values['many']['replicationFactor'])
            self.assertEqual(str(min(2, count)), values['many']['config']['min.insync.replicas'])
        resources['many']['parameters']['replication_factor'] = 1
        self.assertEqual('1', APP.resolve_topics(resources, bindings, {'serviceDeployments': deployments})['many']['config']['min.insync.replicas'])
        resources['many']['parameters'].update(partitions=5, replication_factor=1,
                                              config={'cleanup.policy': 'compact', 'min.insync.replicas': '3'})
        result = APP.resolve_topics(resources, bindings, {'serviceDeployments': deployments})['many']
        self.assertEqual((5, 1, True), (result['partitions'], result['replicationFactor'], result['minISRWarning']))
        self.assertEqual('compact', result['config']['cleanup.policy'])
        for change in ({'replication_factor': 5}, {'partitions': 0}, {'partitions': True}, {'name': '..'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                changed = copy.deepcopy(resources)
                changed['many']['parameters'].update(change)
                APP.resolve_topics(changed, bindings, {'serviceDeployments': deployments})

    def test_registry_connection_projects_all_brokers_and_member_ports(self):
        desired = {'serviceDeployments': {'kafka': {'serviceType': 'kafka', 'members': {
            'kafka-%d' % n: {'host': 'node%d' % n, 'roles': ['broker'], 'node_id': n} for n in (1, 2, 3)}}}}
        config = {'schemaRegistryEnabled': {'state': 'RESOLVED', 'value': True},
                  'schemaRegistryHttpPort': 8081, 'schemaRegistryHttpsPort': 8082,
                  'schemaRegistryKafkaListener': 'SSL', 'tlsProfile': 'application-tls',
                  'listeners': {'SSL': {'purpose': 'interBroker', 'securityProtocol': 'SSL', 'port': 9094}}}
        config = {key: value if key == 'schemaRegistryEnabled' else {'state': 'RESOLVED', 'value': value}
                  for key, value in config.items()}
        effective = {'services': {'kafka': {'configuration': config, 'members': {
            'kafka-2': {'configuration': {'schemaRegistryHttpsPort': {'state': 'RESOLVED', 'value': 18082}}}}}}}
        hosts = {'node%d' % n: {'ansibleHost': '192.0.2.%d' % n} for n in (1, 2, 3)}
        result = APP.resolve_connection('kafka', {'purpose': 'schema-registry', 'protocol': 'https'},
                                        'CLIENT_SSL', desired, effective, {}, hosts)
        self.assertEqual([8082, 18082, 8082], [t['port'] for t in result['targets']])
        self.assertEqual(['192.0.2.1', '192.0.2.2', '192.0.2.3'], [t['address'] for t in result['targets']])
        self.assertTrue(all(t['tlsProfileRef'] == 'application-tls' for t in result['targets']))
        config['schemaRegistryEnabled'] = False
        with self.assertRaises(ValueError):
            APP.resolve_connection('kafka', {'purpose': 'schema-registry'}, 'SSL', desired, effective, {}, hosts)

    def test_account_policy_switch_is_atomic_without_replacing_credentials(self):
        base = {'accounts': {'pg': {'databaseRef': 'db', 'grants': [{'schema':'api','privileges':['USAGE']}],
                                    'credentials': {'username': 'unchanged'}}}}
        override = {'accounts': {'pg': {'databaseAccess': []}}}
        merged = copy.deepcopy(base)
        merged['accounts']['pg']['databaseAccess'] = []
        actual = APP.account_policies(merged, [base, override])
        self.assertEqual({'databaseAccess': [], 'credentials': {'username':'unchanged'}},actual['accounts']['pg'])
        self.assertIn('databaseRef',base['accounts']['pg'])
        self.assertNotIn('databaseAccess',APP.account_policies(merged,[override,base])['accounts']['pg'])
        with self.assertRaises(ValueError):
            APP.account_policies(merged,[{'accounts': {'pg': {'databaseAccess':[], 'grants':[]}}}])

    def test_explicit_credential_source_replaces_inherited_variant(self):
        username = {'source': {'kind': 'literal', 'value': 'application_user'}}
        base = {'accounts': {'pg': {'credentials': {
            'username': username,
            'password': {'source': {'kind': 'runtime_secret_ref', 'ref': 'application-password'}},
        }}}}
        generated = {'accounts': {'pg': {'credentials': {'password': {'source': {'kind': 'generated'}}}}}}
        merged = copy.deepcopy(base)
        merged['accounts']['pg']['credentials']['password']['source']['kind'] = 'generated'
        actual = APP.account_policies(merged, [base, generated])
        self.assertEqual({'kind': 'generated'}, actual['accounts']['pg']['credentials']['password']['source'])
        self.assertEqual(username, actual['accounts']['pg']['credentials']['username'])
        self.assertIn('ref', merged['accounts']['pg']['credentials']['password']['source'])
        vault = {'accounts': {'pg': {'credentials': {'password': {'source': {
            'kind': 'vault_ref', 'mount': 'secret', 'path': 'application/account', 'field': 'password',
        }}}}}}
        replaced = APP.account_policies(merged, [base, generated, vault])
        self.assertEqual(vault['accounts']['pg']['credentials']['password']['source'],
                         replaced['accounts']['pg']['credentials']['password']['source'])
        restored = APP.account_policies(merged, [generated, base])
        self.assertEqual(base['accounts']['pg']['credentials'], restored['accounts']['pg']['credentials'])

    def setUp(self):
        self.desired = load(os.path.join(FIXTURE, "inventory/group_vars/all/platform-installer.yml"))["platform_desired_state"]
        self.memberships = {host: load(os.path.join(FIXTURE, "inventory/host_vars", host, "platform-installer.yml"))["platform_application_libraries"] for host in ("node1", "node2")}

    def prepare(self, root=FIXTURE):
        return APP.prepare(root, self.desired, self.memberships, APP.CONTRACT, load, CONTRACTS)

    def test_repeated_package_slots_have_stable_distinct_ids_without_reloading_package(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            path = os.path.join(directory, 'library-packages/sdku/1.0.0/roles/library_sdku/defaults/main.yml')
            data = load(path)
            data['platform_library_definition']['slots']['gateway-copy'] = dict(applicationRef='apigateway@1.0.0')
            with open(path, 'w') as stream:
                json.dump(data, stream)
            before = self.prepare(directory)
            self.desired['applicationLibraryDeployments']['sdku']['applications']['gateway-copy'] = {
                'overrides': {'environment': {'COPY': 'second'}}}
            with patch.object(APP, 'load_package', wraps=APP.load_package) as loads:
                after = self.prepare(directory)
            self.assertEqual([], after['findings'])
            self.assertEqual(3, loads.call_count)
            self.assertEqual(5, len(after['jobs']))
            self.assertEqual({'gateway-sdku', 'gateway-copy-sdku'},
                {job['instanceId'] for job in after['jobs'] if job['libraryId'] == 'sdku'})
            self.assertEqual(next(job['instanceId'] for job in before['jobs'] if job['libraryId'] == 'sdku'),
                next(job['instanceId'] for job in after['jobs'] if job['libraryId'] == 'sdku' and job['slotId'] == 'gateway'))
            self.assertEqual('gateway', APP.application_instance_id('gateway', 'sdku', 'application-name'))

    def test_script_application_selector_prefers_slot_and_rejects_ambiguous_package(self):
        import application_scripts
        library = {'instances': {
            'first-lib': {'slotId': 'first', 'applicationName': 'shared'},
            'second-lib': {'slotId': 'second', 'applicationName': 'shared'}}}
        self.assertEqual('second-lib', application_scripts._instance(library, 'second')[0])
        with self.assertRaisesRegex(ValueError, 'APPLICATION_SCRIPT_REFERENCE_INVALID'):
            application_scripts._instance(library, 'shared')

    def test_library_endpoint_selection_rejects_missing_library_or_group(self):
        for selections in ({'missing': 'apps'}, {'sdku': 'missing'}, [], {'sdku': 42}):
            self.desired['x-applicationLibraryEndpointGroups'] = selections
            self.assertIn('APPLICATION_LIBRARY_ENDPOINT_INVALID', [row['code'] for row in self.prepare()['findings']])

    def test_library_endpoint_binding_is_validated_inside_library(self):
        self.desired['endpointGroups'] = {'apps': {'address': {'domain': 'apps.example.test', 'wildcard': True}}}
        library = self.desired['applicationLibraryDeployments']['sdku']
        library.setdefault('bindings', {})['endpoint'] = {'endpointGroupRef': 'apps'}
        self.assertEqual([], self.prepare()['findings'])
        library['bindings']['endpoint']['endpointGroupRef'] = 'missing'
        self.assertIn('APPLICATION_LIBRARY_ENDPOINT_INVALID', [row['code'] for row in self.prepare()['findings']])

    def test_szi_endpoint_defaults_resolve_incomplete_and_inherited_groups(self):
        from ansible.parsing.dataloader import DataLoader
        from ansible.template import Templar
        def definition(relative, key):
            with open(os.path.join(REPO, relative), encoding='utf-8') as stream:
                return yaml.safe_load(stream)[key]
        lib = definition('examples/szi/library-packages/szi/1.0.0/roles/library_szi/defaults/main.yml', 'platform_library_definition')
        app = definition('examples/szi/application-packages/nginx/1.0.0/roles/application_nginx/defaults/main.yml', 'platform_application_definition')
        expressions = [(lib['provided_connections']['sso']['parameters']['proxy_url'], 'https://nginx.'),
                       (app['defaults']['environment']['NGINX_HOST'], 'nginx.'),
                       (app['defaults']['environment']['GA_HOST'], 'https://grant-access.')]
        for apps, selected, expected in (({}, {}, ''), ({'nginx': {}, 'grant-access': {}}, {}, ''),
                ({'nginx': {}, 'grant-access': {}}, {'szi': 'apps'}, 'apps.example.test'),
                ({'nginx': {'overrides': {'endpoint': {'endpoint_group': 'own'}}},
                  'grant-access': {'overrides': {'endpoint': {'endpoint_group': 'own'}}}}, {'szi': 'apps'}, 'own.example.test')):
            desired = {'applicationLibraryDeployments': {'szi': {'applications': apps}},
                       'endpointGroups': {'apps': {'address': {'domain': 'apps.example.test'}}, 'own': {'address': {'domain': 'own.example.test'}}},
                       'x-applicationLibraryEndpointGroups': selected}
            nested = copy.deepcopy(desired)
            nested.pop('x-applicationLibraryEndpointGroups')
            if selected:
                nested['applicationLibraryDeployments']['szi']['bindings'] = {'endpoint': {'endpointGroupRef': selected['szi']}}
            for candidate in (desired, nested):
                templar = Templar(loader=DataLoader(), variables={'platform_desired_state': candidate, 'library_instance_id': 'szi'})
                for expression, prefix in expressions:
                    self.assertEqual(prefix + expected if expected else '', templar.template(expression, fail_on_undefined=True))

    def test_library_defaults_select_resources_without_freezing_names(self):
        definition = {'connections': {'postgres': {'library_binding': 'database'}, 'clickhouse': {'library_binding': 'analytics'}},
                      'resource_defaults': {'postgresql': {'databases': {'keycloak-db': {'name': '{{ library_instance_id }}'}}},
                                            'clickhouse': {'databases': {'archive': {'name': 'archive'}}}}}
        deployment = {'resources': {'keycloak-db': {'kind': 'postgresql.database', 'binding': 'database', 'parameters': {'name': 'custom'}}}}
        before = copy.deepcopy(deployment)
        resources = APP.library_resources(definition, deployment)
        self.assertEqual(before, deployment)
        self.assertEqual('custom', resources['keycloak-db']['parameters']['name'])
        self.assertEqual({'kind': 'clickhouse.database', 'binding': 'analytics', 'mode': 'managed', 'parameters': {}}, resources['archive'])
        empty = APP.library_resources(definition, {})
        self.assertEqual({}, empty['keycloak-db']['parameters'])
        self.assertEqual('database', empty['keycloak-db']['binding'])

    def test_kafka_and_redis_defaults_follow_provider_binding_and_explicit_overrides(self):
        definition = {
            'connections': {'kafka': {'library_binding': 'messaging'}, 'redis': {'library_binding': 'cache'}},
            'resource_defaults': {'kafka': {'topics': {'events': {'name': 'package-events'}}},
                                  'redis': {'keys': {'metadata': {'name': 'package-meta'}}}},
        }
        deployment = {
            'resource_defaults': {'redis': {'keys': {'alerts': {'name': 'project-alerts'}}}},
            'resources': {'events': {'kind': 'kafka.topic', 'binding': 'messaging', 'mode': 'existing',
                                     'parameters': {'name': 'explicit-events'}}},
        }
        resources = APP.library_resources(definition, deployment)
        self.assertEqual(deployment['resources']['events'], resources['events'])
        for name in ('metadata', 'alerts'):
            self.assertEqual({'kind': 'redis.key', 'binding': 'cache', 'parameters': {}}, resources[name])
        resources = APP.library_resources(definition, {})
        self.assertEqual({'kind': 'kafka.topic', 'binding': 'messaging', 'mode': 'managed', 'parameters': {}},
                         resources['events'])

    def test_package_closure_two_libraries_two_hosts(self):
        prepared = self.prepare()
        self.assertEqual([], prepared["findings"])
        self.assertEqual([("cspa", "node1"), ("sdku", "node1"), ("sdku", "node2")], [(job["libraryId"], job["hostId"]) for job in prepared["jobs"]])
        self.assertEqual(1, len({job["application"]["digest"] for job in prepared["jobs"]}))
        self.assertNotEqual(prepared["jobs"][0]["library"]["digest"], prepared["jobs"][1]["library"]["digest"])

    def test_preparation_scans_once_and_loads_each_shared_package_once(self):
        with patch.object(APP, "package_inputs", wraps=APP.package_inputs) as scans, \
                patch.object(APP, "load_package", wraps=APP.load_package) as loads:
            prepared = self.prepare()
        self.assertEqual([], prepared["findings"])
        self.assertEqual(1, scans.call_count)
        self.assertEqual(3, loads.call_count)  # Two libraries share one application.
        self.assertEqual(3, len({(call.args[2], call.args[1]) for call in loads.call_args_list}))

    def test_connection_keys_normalize_once_for_all_placements_of_a_package_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            app_path = os.path.join(directory,
                'application-packages/apigateway/1.0.0/roles/application_apigateway/defaults/main.yml')
            application = load(app_path)
            declarations = application['platform_application_definition']['connections']
            application['platform_application_definition']['connections'] = list(declarations)
            with open(app_path, 'w', encoding='utf-8') as stream:
                json.dump(application, stream)
            for name in ('sdku', 'cspa'):
                library_path = os.path.join(directory, 'library-packages', name, '1.0.0',
                                            'roles', 'library_' + name, 'defaults/main.yml')
                library = load(library_path)
                library['platform_library_definition']['connections'] = declarations
                with open(library_path, 'w', encoding='utf-8') as stream:
                    json.dump(library, stream)
            prepared = self.prepare(directory)
        self.assertEqual([], prepared['findings'])
        cspa, sdku_node1, sdku_node2 = (job['connections'] for job in prepared['jobs'])
        self.assertEqual(declarations, sdku_node1)
        self.assertIs(sdku_node1, sdku_node2)
        self.assertIsNot(cspa, sdku_node1)

    def test_preparation_cache_does_not_hide_changes_in_next_invocation(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            before = self.prepare(directory)
            self.assertEqual([], before["findings"])
            with open(os.path.join(directory, "library-packages/sdku/1.0.0/files/.env"), "a") as stream:
                stream.write("PASSWORD=password=synthetic-user-value\n")
            after = self.prepare(directory)
            self.assertEqual([], after["findings"])
            before_digests = {job["libraryId"]: job["library"]["digest"] for job in before["jobs"]}
            after_digests = {job["libraryId"]: job["library"]["digest"] for job in after["jobs"]}
            self.assertNotEqual(before_digests["sdku"], after_digests["sdku"])
            self.assertEqual(before_digests["cspa"], after_digests["cspa"])

    def test_explicit_version_and_legacy_compatibility(self):
        self.assertEqual("v2alpha1", APP.schema_version({"serviceDeployments": {}}, None))
        self.assertEqual("v3alpha1", APP.schema_version(self.desired, APP.CONTRACT))
        with self.assertRaises(ValueError):
            APP.schema_version(self.desired, None)

    def test_unknown_membership_and_slot_are_safe(self):
        self.memberships["node2"]["unknown"] = {}
        prepared = self.prepare()
        self.assertFalse(prepared["jobs"])
        self.assertTrue(prepared["findings"])
        self.memberships["node2"].pop("unknown")
        self.desired["applicationLibraryDeployments"]["sdku"]["applications"]["wrong"] = {}
        diagnostic = self.prepare()["findings"][0]
        self.assertEqual("APPLICATION_PACKAGE_INVALID", diagnostic["code"])
        self.assertEqual("applicationLibraryDeployments.sdku.applications.wrong", diagnostic["field"])
        self.assertIn("слот отсутствует", diagnostic["safeMessage"])

    def test_package_diagnostic_identifies_invalid_slot_setting_without_echoing_value(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            relative = "library-packages/sdku/1.0.0/roles/library_sdku/defaults/main.yml"
            path = os.path.join(directory, relative)
            document = load(path)
            slot = document["platform_library_definition"]["slots"]["gateway"]
            overrides = slot.setdefault("overrides", {})
            overrides["ports"] = {
                "http": {"container": 8080, "published": "DO-NOT-PRINT"},
            }
            overrides["environment"] = {"CUSTOM_FLAG": ["DO-NOT-PRINT"]}
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(document, stream)
            diagnostics = [item for item in self.prepare(directory)["findings"]
                           if item["field"] == "applicationLibraryDeployments.sdku"]
            self.assertEqual(["APPLICATION_PACKAGE_INVALID"] * 2, [item["code"] for item in diagnostics])
            messages = "\n".join(item["safeMessage"] for item in diagnostics)
            self.assertIn(relative, messages)
            self.assertIn("/slots/gateway/overrides/ports/http/published", messages)
            self.assertIn("/slots/gateway/overrides/environment/CUSTOM_FLAG", messages)
            self.assertNotIn("DO-NOT-PRINT", messages)

    def test_desired_schema_rejects_plaintext_password_field(self):
        self.desired["applicationLibraryDeployments"]["sdku"]["applications"]["gateway"]["password"] = "DO-NOT-PRINT"
        prepared = self.prepare()
        self.assertFalse(prepared["jobs"])
        self.assertNotIn("DO-NOT-PRINT", json.dumps(prepared["findings"]))

    def test_package_and_env_changes_affect_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            before = SNAPSHOT.project_documents(directory)[1]
            with open(os.path.join(directory, "library-packages/sdku/1.0.0/files/.env"), "a") as stream:
                stream.write("PASSWORD=password=synthetic-user-value\n")
            self.assertNotEqual(before, SNAPSHOT.project_documents(directory)[1])

    def test_symlink_escape_and_allowlist_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            app = os.path.join(directory, "application-packages/apigateway/1.0.0")
            os.symlink("/etc/passwd", os.path.join(app, "escape"))
            self.assertEqual("APPLICATION_PACKAGE_INVALID", self.prepare(directory)["findings"][0]["code"])
            os.unlink(os.path.join(app, "escape"))
            with open(os.path.join(app, "unlisted"), "w") as stream:
                stream.write("extra")
            self.assertTrue(self.prepare(directory)["findings"])

    def test_directory_allowlist_expands_members_and_changes_package_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
            app = os.path.join(directory, "application-packages/apigateway/1.0.0")
            provider = os.path.join(app, "assets/providers")
            os.makedirs(provider)
            first = os.path.join(provider, "first.jar")
            with open(first, "wb") as stream:
                stream.write(b"first")
            manifest_path = os.path.join(app, "application.yml")
            manifest = load(manifest_path)
            manifest["files"].append("assets/providers/")
            with open(manifest_path, "w", encoding="utf-8") as stream:
                json.dump(manifest, stream)
            validator = SchemaValidator(CONTRACTS)
            before = APP.load_package(directory, "apigateway@1.0.0", "application", load, validator)
            self.assertIn("assets/providers/first.jar", before["files"])
            self.assertIn("assets/providers/", before["directoryEntries"])
            with open(first, "wb") as stream:
                stream.write(b"second")
            after = APP.load_package(directory, "apigateway@1.0.0", "application", load, validator)
            self.assertNotEqual(before["digest"], after["digest"])

    def test_dotenv_reserved_identity_rejected_and_user_password_allowed(self):
        for key in ("SERVER_ID", "REDIS_PASSWORD"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                shutil.copytree(FIXTURE, directory, dirs_exist_ok=True)
                with open(os.path.join(directory, "library-packages/sdku/1.0.0/files/.env"), "a") as stream:
                    stream.write(key + "=DO-NOT-PRINT\n")
                result = self.prepare(directory)
                if key == "SERVER_ID":
                    self.assertTrue(result["findings"])
                    self.assertNotIn("DO-NOT-PRINT", json.dumps(result))
                else:
                    self.assertEqual([], result["findings"])

    def test_kafka_uses_selected_client_advertised_address_and_port(self):
        desired = {"serviceDeployments": {"kafka": {"serviceType": "kafka", "members": {"broker": {"host": "node1", "roles": ["broker"]}}}}}
        effective = {"services": {"kafka": {"configuration": {"listeners": {"state": "RESOLVED", "value": {"CLIENT_SSL": {"purpose": "client", "securityProtocol": "SSL", "port": 19094, "advertisedAddress": "kafka.example"}, "SSL": {"purpose": "interBroker", "securityProtocol": "SSL", "port": 9094}}}}}}}
        result = APP.resolve_connection("kafka", {}, "CLIENT_SSL", desired, effective, {}, {"node1": {"ansibleHost": "192.0.2.1"}})
        self.assertEqual(19094, result["targets"][0]["port"])
        self.assertTrue(result["targets"][0]["tls"])
        shared = APP.resolve_connection("kafka", {}, "SSL", desired, effective, {}, {"node1": {"ansibleHost": "192.0.2.1"}})
        self.assertEqual(9094, shared["targets"][0]["port"])
        self.assertTrue(shared["targets"][0]["tls"])
        effective['services']['kafka']['configuration']['listeners']['value']['CONTROLLER'] = {
            'purpose': 'controller', 'securityProtocol': 'SSL', 'port': 9093}
        for selector in (None, "CONTROLLER", "UNKNOWN"):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                APP.resolve_connection("kafka", {}, selector, desired, effective, {}, {"node1": {"ansibleHost": "192.0.2.1"}})

    def test_non_kafka_uses_effective_member_override(self):
        desired = {"serviceDeployments": {"pg": {"serviceType": "postgresql", "members": {"pg1": {"host": "node1", "roles": ["database"]}}}}}
        effective = {"services": {"pg": {"configuration": {"port": {"state": "RESOLVED", "value": 5432}}, "members": {"pg1": {"configuration": {"port": {"state": "RESOLVED", "value": 6543}}}}}}}
        result = APP.resolve_connection("pg", {}, None, desired, effective, {}, {"node1": {"ansibleHost": "192.0.2.1"}})
        self.assertEqual(6543, result["targets"][0]["port"])
        with self.assertRaises(ValueError):
            APP.resolve_connection("pg", {}, "missing", desired, effective, {}, {})

    def test_snapshot_v3_schema_accepts_fixture_and_keeps_v2_strict(self):
        validator = SchemaValidator(CONTRACTS)
        self.assertFalse(validator.validate(self.desired, os.path.join(CONTRACTS, "project/v3alpha1/desired-state.schema.json")))
        self.assertTrue(validator.validate(self.desired, os.path.join(CONTRACTS, "project/v2alpha1/desired-state.schema.json")))

    def test_secret_binding_source_is_exclusive_and_complete(self):
        validator = SchemaValidator(CONTRACTS)
        schema = os.path.join(CONTRACTS, "project/v3alpha1/desired-state.schema.json")
        overrides = self.desired["applicationLibraryDeployments"]["sdku"]["applications"]["gateway"]["overrides"]
        for source, valid in [({"account": "redis", "field": "password"}, True),
                              ({"library_secret": "java_keystore_password"}, True),
                              ({}, False), ({"account": "redis"}, False),
                              ({"field": "password"}, False),
                              ({"account": "redis", "field": "password", "library_secret": "java_keystore_password"}, False),
                              ({"library_secret": "java_keystore_password", "field": "password"}, False)]:
            with self.subTest(source=source):
                overrides["provisioner"] = {"type": "vault-agent", "mode": "process-supervisor",
                                            "secret_bindings": {"REDIS_PASSWORD": {"source": source}}}
                self.assertEqual(valid, not validator.validate(self.desired, schema))

    def test_postgresql_database_members_only(self):
        members = {"monitor": {"host": "node1", "roles": ["monitor"]},
                   "db1": {"host": "node2", "roles": ["database"]},
                   "db2": {"host": "node3", "roles": ["database"]}}
        desired = {"serviceDeployments": {"pg": {"serviceType": "postgresql", "mode": "pg_auto_failover", "members": members}}}
        effective = {"services": {"pg": {"configuration": {"port": {"state": "RESOLVED", "value": 5432}}}}}
        hosts = {name: {"ansibleHost": "192.0.2.%d" % index} for index, name in enumerate(("node1", "node2", "node3"), 1)}
        result = APP.resolve_connection("pg", {}, None, desired, effective, {}, hosts)
        self.assertEqual(["db1", "db2"], [target["memberId"] for target in result["targets"]])
        desired["serviceDeployments"]["pg"]["members"] = {"monitor": members["monitor"]}
        with self.assertRaises(ValueError):
            APP.resolve_connection("pg", {}, None, desired, effective, {}, hosts)

    def test_compose_name_rejects_dots_in_each_identity_component(self):
        for component in ("project", "libraryId", "instanceId", "hostId"):
            with self.subTest(component=component):
                row = {"libraryId": "sdku", "instanceId": "apigateway-sdku", "hostId": "node1"}
                project_id = "project"
                if component == "project":
                    project_id = "project.test"
                else:
                    row[component] += ".test"
                result = APP.project([row], {}, {}, {}, {}, project_id)
                self.assertEqual("BLOCKED", result["status"])
                self.assertEqual({}, result["libraries"])
                self.assertEqual("APPLICATION_COMPOSE_PROJECT_INVALID", result["findings"][0]["code"])

    def test_execution_not_silently_limited_to_infrastructure(self):
        from test_deployment_plan import _build_deployment_plan, catalog, runtime, sources
        from test_application_plan import application_snapshot, image_lock
        result = _build_deployment_plan(application_snapshot(), catalog(), runtime(),
            deployment_order=['provider', 'consumer'], bundle_artifact_sources=sources(), application_image_lock=image_lock())
        self.assertEqual('EXECUTABLE', result['deploymentPlan']['status'])
        operations = [item['operation'] for item in result['executionManifest']['operations']]
        self.assertEqual('APPLICATION_LIBRARIES_APPLY', operations[-1])
        self.assertNotIn('APPLICATION_LIBRARIES_VERIFY', operations)

    def test_final_projection_boundary_preserves_refs_and_user_parameters(self):
        projection = {"libraries": {"sdku": {"resources": {}, "instances": {"apigateway-sdku": {
            "credentialRequirements": {"redis": {"credentials": {"password": {"source": {"kind": "runtime_secret_ref", "ref": "redis-password"}}}, "grants": []}},
            "placements": {"node1": {"parameters": {"redis": {"password_ref": "redis-password"}}}}
        }}}}}
        self.assertEqual([], APP.validate_public_projection(projection))
        projection["libraries"]["sdku"]["instances"]["apigateway-sdku"]["credentialRequirements"]["redis"]["grants"] = [{"token": "DO-NOT-PRINT"}]
        findings = APP.validate_public_projection(projection)
        self.assertEqual([], findings)
        APP.nonsecret_values({"PASSWORD": "password=synthetic", "token": "user-data"}, "parameters", findings)
        self.assertEqual([], findings)
        APP.nonsecret_values("-----BEGIN PRIVATE KEY-----synthetic", "parameters", findings)
        self.assertTrue(findings)


if __name__ == "__main__":
    unittest.main()
