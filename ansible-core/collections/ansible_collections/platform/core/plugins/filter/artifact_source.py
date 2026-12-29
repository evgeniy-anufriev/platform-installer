"""Closed target-local realization of Core-authorized artifact sources."""
from __future__ import absolute_import, division, print_function
import copy
import json
import re


def _version_matches(required, actual):
    if not required:
        return True
    left, right = required.split("."), actual.split(".")
    return len(left) == len(right) and all(item.lower() == "x" or item == candidate for item, candidate in zip(left, right))


def alt_repository_index(output):
    """APT-RPM show includes installed-only records without a repository file."""
    index = {}
    for record in output.split("\n\n"):
        fields = {}
        for line in record.splitlines():
            key, sep, value = line.partition(":")
            if sep and key in ("Package", "Architecture", "Version", "Filename"):
                if key in fields:
                    return {}
                fields[key] = value.strip()
        name = fields.get("Package")
        if name and fields.get("Filename"):
            index.setdefault(name, []).append(fields)
    return index


def alt_candidate(output, requirement):
    index = alt_repository_index(output) if isinstance(output, str) else output
    found = []
    for fields in index.get(requirement["name"], []):
        version = fields.get("Version", "")
        match = re.fullmatch(r"(?:\d+:)?([\w.+~]+)-([\w.+~]+)(?::[\w.+@~-]+)?", version, re.ASCII)
        if (match and fields.get("Architecture") == requirement["architecture"]
                and _version_matches(requirement["version"], match.group(1))):
            found.append(version)
    return found[0] if len(found) == 1 else None


def resolve_artifact_source(authority, requirement, target, target_os="", stdout="", returncode=1,
                            target_branch=""):
    """Apply the only approved policy: compatible repository, then offline."""
    if not isinstance(authority, dict) or not isinstance(requirement, dict) or not isinstance(target, str):
        raise ValueError("ARTIFACT_SOURCE_AUTHORITY_INVALID")
    if authority.get("apiVersion") == "platform.installer/artifact-source-authority/v1alpha2":
        return resolve_image_source(authority, requirement, target, target_os, stdout, returncode)
    source_requirement = authority.get("requirement")
    if (authority.get("apiVersion") != "platform.installer/artifact-source-authority/v1alpha1" or
            authority.get("kind") != "ArtifactSourceAuthority" or
            authority.get("sourcePolicy") != "REPOSITORY_THEN_OFFLINE" or
            not isinstance(source_requirement, dict) or
            source_requirement.get("requirementId") != requirement.get("id") or
            source_requirement.get("name") != requirement.get("name")):
        raise ValueError("ARTIFACT_SOURCE_AUTHORITY_INVALID")
    repository = False
    compatible = bool(target_os) and target_os == source_requirement.get("os")
    clickhouse = target_os == "altlinux" and source_requirement.get("serviceType") == "clickhouse"
    # APT name/version does not attest the pinned upstream binary.
    kafka_archive = (source_requirement.get("serviceType") == "kafka"
                     and requirement["id"] in ("kafka-binary", "schema-registry-binary")
                     and "altlinux" in (target_os, source_requirement.get("os")))
    probe_ok = compatible and not clickhouse and not kafka_archive and returncode == 0
    if probe_ok and target_os == "altlinux" and isinstance(stdout, (str, dict)):
        repository = alt_candidate(stdout, source_requirement)
    elif probe_ok and isinstance(stdout, str):
        for line in stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and parts[0] == source_requirement.get("name") and parts[2] == source_requirement.get("architecture") and _version_matches(source_requirement.get("version", ""), parts[1]):
                repository = True
                break
    result = {
        "apiVersion": "platform.installer/artifact-source/v1alpha1",
        "kind": "ResolvedArtifactSource",
        "requirement": {"id": requirement["id"], "name": requirement["name"], "version": source_requirement.get("version", ""), "os": source_requirement.get("os", ""), "architecture": source_requirement.get("architecture", "")},
        "targetNode": target,
        "source": "REPOSITORY" if repository else "BLOCKED",
        "version": source_requirement.get("version", ""),
        "reason": "REPOSITORY_COMPATIBLE" if repository else "BUNDLE_MISSING_OR_INCOMPATIBLE",
    }
    if repository:
        if target_os == "altlinux":
            result["version"] = repository
        return result
    offline = authority.get("offlineBundle")
    if isinstance(offline, dict) and set(offline) == {"kind", "bundleDigest", "ref", "sha256", "size", "type"} and offline.get("kind") == "OFFLINE_BUNDLE":
        version = source_requirement.get("version")
        if clickhouse:
            name = source_requirement.get("name")
            if not (compatible and target_branch in ("c10f2", "p11")
                    and name in ("clickhouse-common-static", "clickhouse-server", "clickhouse-client")
                    and source_requirement["requirementId"] == name
                    and source_requirement.get("architecture") == "x86_64"
                    and isinstance(version, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version)
                    and source_requirement.get("requiredOffline") is True
                    and source_requirement.get("digest") == offline["sha256"]
                    and re.fullmatch(r"sha256:[0-9a-f]{64}", str(offline["sha256"]))
                    and offline["type"] == "package"
                    and re.fullmatch("runtime/artifacts/clickhouse/" + name + "-" + re.escape(version)
                                     + r"(?:-[A-Za-z0-9._+~-]+)?\.x86_64\.rpm", str(offline["ref"]))):
                return result
        elif kafka_archive:
            if not (compatible and target_branch in ("c10f2", "p11")
                    and source_requirement.get("architecture") == "x86_64"
                    and source_requirement.get("requiredOffline") is True
                    and isinstance(version, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+(?:[-+][A-Za-z0-9.]+)?", version)
                    and source_requirement.get("digest") == offline["sha256"]
                    and re.fullmatch(r"sha256:[0-9a-f]{64}", str(offline["sha256"]))
                    and offline["type"] == "archive"
                    and offline["ref"] == "runtime/artifacts/kafka/confluent-community-" + version + ".tar.gz"):
                return result
        elif offline["type"] == "package" and (not compatible or target_os == "altlinux"):
            return result
        result.update({"source": "OFFLINE_BUNDLE", "reason": "BUNDLE_COMPATIBLE", "artifactRef": source_requirement.get("requirementId"), "artifacts": [{"ref": offline["ref"], "sha256": offline["sha256"], "size": offline["size"], "type": offline["type"]}]})
    return result


def resolve_image_source(authority, requirement, target, platform, stdout, returncode):
    expected = authority.get("requirement", {})
    if (authority.get("kind") != "ArtifactSourceAuthority" or authority.get("sourcePolicy") != "REPOSITORY_THEN_OFFLINE" or
            expected != requirement or expected.get("artifactType") != "container-image"):
        raise ValueError("ARTIFACT_SOURCE_AUTHORITY_INVALID")
    result = {"apiVersion": "platform.installer/artifact-source/v1alpha2", "kind": "ResolvedArtifactSource",
              "requirement": copy.deepcopy(expected), "targetNode": target, "source": "BLOCKED", "reason": "IMAGE_SOURCE_UNAVAILABLE"}
    if platform != expected["platform"]:
        result["reason"] = "IMAGE_PLATFORM_INCOMPATIBLE"
        return result
    registry = authority["repository"]
    if registry.get("reference"):
        if returncode not in (0, 2):
            result["reason"] = "IMAGE_REGISTRY_PROBE_FAILED"
            return result
        if returncode == 0:
            try:
                manifest = json.loads(stdout)
            except (ValueError, TypeError):
                result["reason"] = "IMAGE_REGISTRY_PROBE_INVALID"
                return result
            if manifest.get("config", {}).get("digest") == expected["imageId"]:
                result.update(source="REPOSITORY", reason="REPOSITORY_COMPATIBLE")
                return result
    if authority.get("offlineBundle"):
        result.update(source="OFFLINE_BUNDLE", reason="BUNDLE_COMPATIBLE", artifacts=[copy.deepcopy(authority["offlineBundle"])])
    return result


class FilterModule(object):
    def filters(self):
        return {"platform_resolve_artifact_source": resolve_artifact_source,
                "alt_candidate": alt_candidate, "alt_repository_index": alt_repository_index}
