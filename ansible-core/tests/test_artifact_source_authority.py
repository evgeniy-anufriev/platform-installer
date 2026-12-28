import importlib.util
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1] / "collections" / "ansible_collections" / "platform" / "core" / "plugins" / "filter"
spec = importlib.util.spec_from_file_location("artifact_source", ROOT / "artifact_source.py")
SOURCE = importlib.util.module_from_spec(spec); spec.loader.exec_module(SOURCE)
DIGEST = "sha256:" + "a" * 64


def authority(offline=True):
    return {"apiVersion": "platform.installer/artifact-source-authority/v1alpha1", "kind": "ArtifactSourceAuthority", "sourcePolicy": "REPOSITORY_THEN_OFFLINE", "repository": {"kind": "REPOSITORY"}, "requirement": {"id": "kafka:kafka-binary", "requirementId": "kafka-binary", "name": "kafka", "version": "4.3.1", "os": "redos", "architecture": "x86_64"}, "offlineBundle": {"kind": "OFFLINE_BUNDLE", "bundleDigest": DIGEST, "ref": "runtime/artifacts/kafka/kafka_2.13-4.3.1.tgz", "sha256": DIGEST, "size": 12, "type": "archive"} if offline else None}


class ArtifactSourceAuthorityTests(unittest.TestCase):
    def test_alt_confluent_is_not_an_apt_package(self):
        for key, name in (("kafka-binary", "kafka"), ("schema-registry-binary", "confluent-schema-registry")):
            auth = authority()
            auth["requirement"].update(serviceType="kafka", os="altlinux", version="8.3.2", name=name,
                                       requirementId=key, requiredOffline=True, digest=DIGEST)
            auth["offlineBundle"]["ref"] = "runtime/artifacts/kafka/confluent-community-8.3.2.tar.gz"
            apt = f"Package: {name}\nVersion: 8.3.2-alt1\nArchitecture: x86_64\nFilename: x.rpm"

            def source(branch="c10f2", os_id="altlinux"):
                return SOURCE.resolve_artifact_source(auth, dict(id=key, name=name), "node",
                                                      os_id, apt, 0, branch)["source"]
            self.assertEqual(source(), "OFFLINE_BUNDLE")
            self.assertEqual(source("p11"), "OFFLINE_BUNDLE")
            self.assertEqual(source("p10"), "BLOCKED")
            self.assertEqual(source("", "redos"), "BLOCKED")
            auth["offlineBundle"]["type"] = "package"
            self.assertEqual(source(), "BLOCKED")
            auth["offlineBundle"] = None
            self.assertEqual(source(), "BLOCKED")

    def test_clickhouse_requires_pinned_sp_bundle_even_with_apt_candidate(self):
        auth = authority()
        name = "clickhouse-server"
        auth["requirement"].update(serviceType="clickhouse", os="altlinux", version="26.8.14.3",
                                   requirementId=name, name=name, digest=DIGEST, requiredOffline=True)
        auth["offlineBundle"].update(type="package",
                                     ref="runtime/artifacts/clickhouse/clickhouse-server-26.8.14.3.x86_64.rpm")
        apt = "Package: clickhouse-server\nVersion: 26.8.14.3-alt1\nArchitecture: x86_64\nFilename: x.rpm"

        def resolve(branch="c10f2"):
            return SOURCE.resolve_artifact_source(auth, dict(id=name, name=name), "db", "altlinux",
                                                  apt, 0, branch)["source"]

        self.assertEqual("OFFLINE_BUNDLE", resolve())
        self.assertEqual("OFFLINE_BUNDLE", resolve("p11"))
        self.assertEqual("BLOCKED", resolve("p10"))
        self.assertEqual("BLOCKED", resolve(""))
        for key, value in (("sha256", "sha256:" + "b" * 64), ("type", "archive"), ("ref", "runtime/other.rpm")):
            original = auth["offlineBundle"][key]
            auth["offlineBundle"][key] = value
            self.assertEqual("BLOCKED", resolve())
            auth["offlineBundle"][key] = original
        auth["offlineBundle"] = None
        self.assertEqual("BLOCKED", resolve())

    def test_alt_repository_requires_matching_downloadable_candidate(self):
        service = Path(__file__).resolve().parents[2] / "services/chrony"
        manifest = yaml.safe_load((service / "service.yml").read_text(encoding="utf-8"))
        declared = manifest["x-targetRequirements"]["altlinux"][0]
        tasks = yaml.safe_load(next(service.glob("**/roles/chrony/tasks/preflight.yml")).read_text(encoding="utf-8"))
        manual = next(task["vars"]["_chrony_manual_requirement"] for block in tasks
                      for task in block.get("block", []) if "_chrony_manual_requirement" in task.get("vars", {}))
        self.assertEqual({key: declared[key] for key in ("architecture", "version", "name")}, manual)
        auth = authority()
        auth["offlineBundle"]["type"] = "package"
        auth["requirement"].update(os="altlinux", version="4.x", name="chrony", requirementId="chrony")
        requirement = {"id": "chrony", "name": "chrony"}
        version = "1:4.9-alt1:p11+431627.100.2.1@1789040762"
        record = f"Package: chrony\nVersion: {version}\nArchitecture: x86_64\nFilename: chrony.rpm\n"

        def resolve(output, rc=0, os="altlinux"):
            return SOURCE.resolve_artifact_source(auth, requirement, "node1", os, output, rc)

        self.assertEqual("REPOSITORY", resolve(record)["source"])
        self.assertEqual(version, resolve(record)["version"])
        index = SOURCE.alt_repository_index(record + "\n" + record.replace("chrony", "other"))
        self.assertEqual(version, resolve(index)["version"])
        self.assertEqual(version, SOURCE.alt_candidate(record, manual))
        for invalid in ("", record.replace("x86_64", "i586"), record.replace("chrony.rpm", ""),
                        record.replace("4.9", "5.0"), record.replace("chrony", "other"),
                        record + "\n" + record, record.replace("Version:", " Version:")):
            self.assertEqual("BLOCKED", resolve(invalid)["source"])
            self.assertIsNone(SOURCE.alt_candidate(invalid, manual))
        self.assertEqual("BLOCKED", resolve(record, 100)["source"])
        for os in ("", "redos"):
            self.assertEqual("BLOCKED", resolve(record, os=os)["source"])
        auth["requirement"]["os"] = "redos"
        self.assertEqual("BLOCKED", resolve(record)["source"])

    def test_repository_then_offline_exact_current_policy(self):
        repository = SOURCE.resolve_artifact_source(authority(), {"id": "kafka-binary", "name": "kafka"}, "node1", "redos", "kafka\t4.3.1\tx86_64\n", 0)
        self.assertEqual("REPOSITORY", repository["source"])
        offline = SOURCE.resolve_artifact_source(authority(), {"id": "kafka-binary", "name": "kafka"}, "node1", "redos", "kafka\t4.2.0\tx86_64\n", 0)
        self.assertEqual("OFFLINE_BUNDLE", offline["source"])
        self.assertEqual("runtime/artifacts/kafka/kafka_2.13-4.3.1.tgz", offline["artifacts"][0]["ref"])

    def test_no_authorized_offline_remains_blocked(self):
        result = SOURCE.resolve_artifact_source(authority(False), {"id": "kafka-binary", "name": "kafka"}, "node1", "redos", "", 1)
        self.assertEqual("BLOCKED", result["source"])

    def test_requirement_rebinding_is_rejected(self):
        with self.assertRaises(ValueError):
            SOURCE.resolve_artifact_source(authority(), {"id": "other", "name": "kafka"}, "node1", "redos", "", 1)

    def test_repository_requires_exact_target_os_proof(self):
        arguments = (authority(), {"id": "kafka-binary", "name": "kafka"}, "node1")
        self.assertEqual("OFFLINE_BUNDLE", SOURCE.resolve_artifact_source(*arguments, "alt", "kafka\t4.3.1\tx86_64\n", 0)["source"])
        self.assertEqual("OFFLINE_BUNDLE", SOURCE.resolve_artifact_source(*arguments, "", "kafka\t4.3.1\tx86_64\n", 0)["source"])
        self.assertEqual("REPOSITORY", SOURCE.resolve_artifact_source(*arguments, "redos", "kafka\t4.3.1\tx86_64\n", 0)["source"])


if __name__ == "__main__":
    unittest.main()
