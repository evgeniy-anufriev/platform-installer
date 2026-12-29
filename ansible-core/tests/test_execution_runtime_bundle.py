import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml


TOOLS = Path(__file__).resolve().parents[1] / "tools"
SPEC = importlib.util.spec_from_file_location(
    "build_execution_runtime_bundle", TOOLS / "build_execution_runtime_bundle.py"
)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class ExecutionRuntimeBundleTests(unittest.TestCase):
    def test_release_time_is_reproducible_utc_and_replaces_base_metadata(self):
        with patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1704067200"}):
            built_at = BUILDER.build_timestamp()
        self.assertEqual("2024-01-01T00:00:00Z", built_at)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base = {"apiVersion": "v1", "kind": "ExecutionRuntimeBundle",
                    "bundleVersion": "demo-offline", "components": []}
            BUILDER.write_manifest(root, base, built_at=built_at)
            path = root / "manifest.yaml"
            original = path.read_bytes()
            manifest = yaml.safe_load(original)
            self.assertEqual(built_at, manifest["builtAt"])
            self.assertEqual(["apiVersion", "kind", "bundleVersion", "builtAt", "components"], list(manifest))
            BUILDER.write_manifest(root, dict(base, builtAt="2023-01-01T00:00:00Z"), built_at=built_at)
            self.assertEqual(original, path.read_bytes())

    def test_release_time_without_epoch_and_invalid_override(self):
        with patch.dict(os.environ):
            os.environ.pop("SOURCE_DATE_EPOCH", None)
            self.assertRegex(BUILDER.build_timestamp(), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            os.environ["SOURCE_DATE_EPOCH"] = "invalid"
            with self.assertRaisesRegex(ValueError, "SOURCE_DATE_EPOCH"):
                BUILDER.build_timestamp()

    def test_source_copy_omits_runtime_created_by_ansible(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "ansible-core"
            runtime = source / ".runtime" / "session"
            runtime.mkdir(parents=True)
            (runtime / "marker").write_text("runtime-only")
            (source / "ansible.cfg").write_text("[defaults]\n")
            target = root / "copy"
            BUILDER.copy_tree(source, target)
            self.assertTrue((target / "ansible.cfg").is_file())
            self.assertFalse((target / ".runtime").exists())

    def test_bind_alt_pair_is_exact_and_redos_unchanged(self):
        source = BUILDER.REPOSITORY / "services/bind/service.yml"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "services/bind/service.yml"
            path.parent.mkdir(parents=True)
            for target in (None, "altlinux", "altlinux-c10f2", "altlinux-p11"):
                path.write_bytes(source.read_bytes())
                BUILDER.project_service_artifacts(root, [], target)
                requirements = BUILDER.load_yaml(path).get("runtimeRequirements", [])
                self.assertEqual([("bind", "9.18.50"), ("bind-utils", "9.18.50")] if target else [],
                                 [(r["name"], r["version"]) for r in requirements])
            for case in ("name", "version", "id", "requiredOffline", "missing", "extra"):
                manifest = BUILDER.load_yaml(source)
                items = manifest["x-targetRequirements"]["altlinux"]
                if case == "missing":
                    items.pop()
                elif case == "extra":
                    items.append(dict(items[0]))
                else:
                    items[1][case] = True if case == "requiredOffline" else "unexpected"
                path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
                with self.subTest(case=case), self.assertRaisesRegex(ValueError, "incompatible target"):
                    BUILDER.project_service_artifacts(root, [], "altlinux")

    def test_vault_alt_requires_exact_runtime_and_rotation_pair(self):
        source = BUILDER.REPOSITORY / "services/vault/service.yml"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "services/vault/service.yml"
            path.parent.mkdir(parents=True)
            for target in (None, "altlinux", "altlinux-c10f2", "altlinux-p11"):
                path.write_bytes(source.read_bytes())
                BUILDER.project_service_artifacts(root, [], target)
                requirements = BUILDER.load_yaml(path)["runtimeRequirements"]
                self.assertEqual([("vault", "1.13.12"), ("logrotate", "3.20.x")] if target else
                                 [("vault", "1.21.2")], [(r["name"], r["version"]) for r in requirements])
            for case in ("name", "version", "id", "requiredOffline", "missing", "extra", "baseline"):
                manifest = BUILDER.load_yaml(source)
                items = manifest["x-targetRequirements"]["altlinux"]
                if case == "missing":
                    items.pop()
                elif case == "extra":
                    items.append(dict(items[0]))
                elif case == "baseline":
                    manifest["runtimeRequirements"][0]["id"] = "other"
                else:
                    items[1][case] = True if case == "requiredOffline" else "unexpected"
                path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
                with self.subTest(case=case), self.assertRaisesRegex(ValueError, "incompatible target"):
                    BUILDER.project_service_artifacts(root, [], "altlinux")

    def test_alt_branch_packages_and_pg_allowlist(self):
        source = BUILDER.REPOSITORY / "services/postgresql/service.yml"
        for target, major, ha, redis, proxy, vip in (
                ("altlinux", 15, "2.1", "7.2.14", "2.8.x", "2.3.x"),
                ("altlinux-c10f2", 15, "2.1", "7.2.14", "2.8.x", "2.3.x"),
                ("altlinux-p11", 16, "2.2", "8.6.6", "3.4.x", "2.4.x")):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for service in ("postgresql", "redis", "haproxy", "keepalived", "chrony"):
                    path = root / "services" / service / "service.yml"
                    path.parent.mkdir(parents=True)
                    path.write_bytes((BUILDER.REPOSITORY / "services" / service / "service.yml").read_bytes())
                BUILDER.project_service_artifacts(root, [], target)
                for service, version in (("redis", redis), ("haproxy", proxy), ("keepalived", vip), ("chrony", "4.x")):
                    requirement = BUILDER.load_yaml(root / "services" / service / "service.yml")["runtimeRequirements"][0]
                    self.assertEqual((version, "altlinux"), (requirement["version"], requirement["os"]))
                pg = BUILDER.load_yaml(root / "services/postgresql/service.yml")["runtimeRequirements"]
                self.assertEqual({f"postgresql{major}": f"{major}.x", f"postgresql{major}-server": f"{major}.x",
                                  f"postgresql{major}-contrib": f"{major}.x", f"postgresql{major}-pg-auto-failover": ha,
                                  "openssl": "1.1.x" if major == 15 else "3.x.x"},
                                 {r["name"]: r["version"] for r in pg})
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "services/postgresql/service.yml"
            path.parent.mkdir(parents=True)
            path.write_bytes(source.read_bytes())
            BUILDER.project_service_artifacts(root, [])
            self.assertEqual(source.read_bytes(), path.read_bytes())
            for case in ("name", "version", "architecture", "duplicate", "missing", "requiredOffline"):
                manifest = BUILDER.load_yaml(source)
                items = manifest["x-targetRequirements"]["altlinux"]
                if case == "duplicate":
                    items.append(dict(items[0]))
                elif case == "missing":
                    items.pop()
                else:
                    items[0][case] = True if case == "requiredOffline" else "unexpected"
                path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
                with self.subTest(case=case), self.assertRaisesRegex(ValueError, "incompatible target"):
                    BUILDER.project_service_artifacts(root, [], "altlinux")

    def test_alt_target_keeps_execution_platform_and_rejects_local_chrony_rpm(self):
        path = BUILDER.REPOSITORY / "services/chrony/service.yml"
        original = path.read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            directory = runtime / "artifacts/chrony"
            directory.mkdir(parents=True)
            output = root / "bundle"
            platforms = ["redos:8.0:x86_64"]
            BUILDER.build(output, runtime, "1.0.0", "0.1.0", platforms, target_os="altlinux")
            catalog = BUILDER.load_yaml(output / "catalog/service-catalog.yml")
            self.assertEqual("altlinux", catalog["definitions"]["chrony"]["runtimeRequirements"][0]["os"])
            for name in ("redis", "keepalived", "haproxy"):
                definition = catalog["definitions"][name]
                self.assertEqual("altlinux", definition["runtimeRequirements"][0]["os"])
                self.assertEqual(name, definition["runtimeRequirements"][0]["name"])
                self.assertNotIn("x-targetRequirements", definition)
            self.assertEqual(original, path.read_bytes())
            manifest = BUILDER.load_yaml(output / "manifest.yaml")
            self.assertEqual(BUILDER.runtime_platforms(runtime, platforms), manifest["platforms"])
            self.assertEqual(BUILDER.catalog_digest(output), manifest["catalogDigest"])
            (directory / "chrony.rpm").touch()
            with self.assertRaisesRegex(ValueError, "incompatible target"):
                BUILDER.build(root / "bad", runtime, "1.0.1", "0.1.0", platforms, target_os="altlinux")

    def test_alt_service_without_baseline_can_only_declare_its_own_package(self):
        source = BUILDER.REPOSITORY / "services/haproxy/service.yml"
        original = BUILDER.load_yaml(source)
        self.assertNotIn("runtimeRequirements", original)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "services/haproxy/service.yml"
            path.parent.mkdir(parents=True)
            path.write_bytes(source.read_bytes())
            BUILDER.project_service_artifacts(root, ["redos:8.0:x86_64"])
            self.assertEqual(original, BUILDER.load_yaml(path))
            for case in ("name", "id", "metadata", "extra", "empty", "rpm"):
                value = BUILDER.load_yaml(source)
                requirements = value["x-targetRequirements"]["altlinux"]
                if case in ("name", "id"):
                    requirements[0][case] = "other"
                elif case == "metadata":
                    value["metadata"]["id"] = "other"
                elif case == "extra":
                    requirements.append(dict(requirements[0]))
                elif case == "empty":
                    value["runtimeRequirements"] = []
                else:
                    directory = root / "runtime/artifacts/haproxy"
                    directory.mkdir(parents=True)
                    (directory / "local.rpm").touch()
                path.write_text(yaml.safe_dump(value), encoding="utf-8")
                with self.subTest(case=case), self.assertRaisesRegex(ValueError, "incompatible target"):
                    BUILDER.project_service_artifacts(root, ["redos:8.0:x86_64"], "altlinux")

    def test_current_application_closure_is_copied_and_fingerprinted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for destination, source in BUILDER.SOURCE_ROOTS:
                BUILDER.copy_tree(source, root / destination)
            BUILDER.write_service_catalog(root)
            BUILDER.validate_catalog_layout(root)
            indexed = {item['path']: item for item in BUILDER.components(root)}
            required = [
                'ansible-core/collections/ansible_collections/platform/core/plugins/module_utils/application_plan.py',
                'ansible-core/playbooks/applications/apply.yml',
                'ansible-core/playbooks/applications/verify.yml',
                'contracts/plan/v1alpha4/schema.json',
                'contracts/runtime-secret-descriptors/v1alpha3/schema.json',
                'contracts/execution-manifest/v1alpha2/application-operation.schema.json',
            ]
            application_playbooks = sorted((BUILDER.REPOSITORY / 'ansible-core/playbooks/applications').rglob('*.yml'))
            self.assertTrue(application_playbooks)
            required.extend(path.relative_to(BUILDER.REPOSITORY).as_posix() for path in application_playbooks)
            for relative in required:
                self.assertIn(relative, indexed)
                self.assertEqual(BUILDER.digest_file(root / relative), BUILDER.digest_file(BUILDER.REPOSITORY / relative))
            self.assertFalse(any('.runtime' in Path(relative).parts or 'tests' in Path(relative).parts for relative in indexed))

    def test_bundle_preserves_repository_relative_core_layout(self):
        destinations = [destination for destination, _source in BUILDER.SOURCE_ROOTS]
        self.assertIn("ansible-core", destinations)
        self.assertNotIn("core", destinations)

        for service in ("kafka", "keepalived"):
            playbook = BUILDER.REPOSITORY / "services" / service / "playbooks" / "apply.yml"
            core_imports = 0
            for line in playbook.read_text(encoding="utf-8").splitlines():
                marker = "import_playbook:"
                if marker not in line:
                    continue
                imported = line.split(marker, 1)[1].strip()
                if "ansible-core/" not in imported:
                    continue
                core_imports += 1
                resolved = (Path("services") / service / "playbooks" / imported).resolve()
                expected = (Path("ansible-core") / "playbooks").resolve()
                self.assertTrue(resolved.is_relative_to(expected), (service, imported))
            if service == "kafka":
                self.assertGreater(core_imports, 0)

    def test_runtime_platforms_supports_empty_payload_and_existing_closure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            explicit = {"os": "redos", "version": "8.0", "architecture": "x86_64"}
            self.assertEqual([explicit], BUILDER.runtime_platforms(root, ["redos:8.0:x86_64"]))
            (root / "packages" / "redos" / "8.0" / "x86_64").mkdir(parents=True)
            (root / "python").mkdir()
            with patch.object(BUILDER, "host_platform", return_value=explicit):
                self.assertEqual([explicit], BUILDER.runtime_platforms(root))
            (root / "packages" / "redos" / "8.0" / "x86_64" / "ansible-core.rpm").write_bytes(b"rpm")
            self.assertEqual([{"os": "redos", "version": "8.0", "architecture": "x86_64"}], BUILDER.runtime_platforms(root))

    def test_os_release_identity_is_data_not_shell(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "os-release"
            source.write_text('NAME="RED OS"\nID=redos\nVERSION_ID="8.0.3"\n', encoding="utf-8")
            self.assertEqual({"os": "redos", "version": "8.0.3", "architecture": "x86_64"},
                             BUILDER.host_platform(source, "x86_64"))
            for content in ('ID=redos\n', 'ID="$(touch /tmp/never)"\nVERSION_ID=8\n', 'ID=redos\nID=other\nVERSION_ID=8\n'):
                source.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "cannot infer"):
                    BUILDER.host_platform(source, "x86_64")

    def test_declared_platforms_are_validated_deduplicated_and_sorted(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = BUILDER.runtime_platforms(Path(temporary), ["redos:8.0:x86_64", "redos:7.3:x86_64", "redos:8.0:x86_64"])
            self.assertEqual(["7.3", "8.0"], [p["version"] for p in result])
            for value in ("", "redos:8", "redos:../8:x86_64", "redos:..:x86_64", "redos:8:*"):
                with self.assertRaisesRegex(ValueError, "platform must"):
                    BUILDER.parse_platform(value)

    def test_empty_runtime_build_has_fixed_layout_without_mutating_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "input"
            runtime.mkdir()
            output = root / "bundle"
            command = ["builder", "--runtime-input", str(runtime), "--bundle-version", "empty-test",
                       "--platform", "redos:8.0:x86_64", "--output", str(output)]
            with patch.object(sys, "argv", command), patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1704067200"}):
                self.assertEqual(0, BUILDER.main())
            manifest = BUILDER.load_yaml(output / "manifest.yaml")
            self.assertEqual("empty-test", manifest["bundleVersion"])
            self.assertEqual("2024-01-01T00:00:00Z", manifest["builtAt"])
            self.assertTrue((output / "runtime/packages").is_dir())
            self.assertTrue((output / "runtime/python").is_dir())
            self.assertEqual([], list(runtime.iterdir()))
            self.assertTrue((output / "ansible-core/tools/bootstrap_execution_runtime.sh").is_file())
            with self.assertRaisesRegex(ValueError, "output already exists"):
                BUILDER.build(output, runtime, "empty-test", "0.1.0", ["redos:8.0:x86_64"])

    def test_bundle_builds_without_examples_from_service_manifests_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            roots = []
            for name, original in BUILDER.SOURCE_ROOTS:
                destination = source / name
                BUILDER.copy_tree(original, destination)
                roots.append((name, destination))
            self.assertFalse((source / "examples").exists())
            runtime = root / "input"
            runtime.mkdir()
            with patch.object(BUILDER, "REPOSITORY", source), patch.object(BUILDER, "SOURCE_ROOTS", roots):
                BUILDER.build(root / "bundle", runtime, "services-only", "0.1.0", ["redos:8.0:x86_64"])
            output = root / "bundle"
            catalog = yaml.safe_load((output / "catalog/service-catalog.yml").read_text())
            expected = {manifest.parent.name for manifest in (source / "services").glob("*/service.yml")}
            self.assertEqual(expected, set(catalog["definitions"]))
            self.assertNotIn("etcd", catalog["definitions"])
            self.assertFalse((output / "catalog/fixtures").exists())
            self.assertEqual(catalog["digest"], yaml.safe_load((output / "manifest.yaml").read_text())["catalogDigest"])
            for definition in catalog["definitions"].values():
                self.assertTrue(definition["x-sourceManifest"].startswith("services/"))
                self.assertFalse(definition.get("x-conformanceOnly", False))
            # Production schema references remain authoritative and mandatory.
            (output / "services/postgresql/configuration.schema.json").unlink()
            with self.assertRaisesRegex(ValueError, "catalog reference is missing"):
                BUILDER.validate_catalog_layout(output)

    def test_components_are_sorted_and_do_not_include_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "b").mkdir()
            (root / "b" / "two").write_bytes(b"two")
            (root / "a").write_bytes(b"one")
            (root / "manifest.yaml").write_text("ignored", encoding="utf-8")
            self.assertEqual(["a", "b/two"], [item["path"] for item in BUILDER.components(root)])


if __name__ == "__main__":
    unittest.main()
