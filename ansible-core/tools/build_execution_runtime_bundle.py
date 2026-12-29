#!/usr/bin/env python3
"""Build a deterministic, versioned offline Execution Node runtime directory.

The builder never downloads.  Missing runtime packages can be acquired by the
explicit Go acquisition operation from a selected node's configured repository,
then supplied here as a local input.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import posixpath
import re
import shlex
import subprocess
import tarfile
from pathlib import Path
import shutil
import sys
import tempfile

if __name__ == "__main__":
    # This script may be running directly from the immutable base bundle.
    sys.dont_write_bytecode = True
import yaml


REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from service_catalog import build_catalog, expand_artifact_references, load_yaml
sys.path.insert(0, str(REPOSITORY / "ansible-core" / "collections"))
from ansible_collections.platform.core.plugins.module_utils.service_configuration_preview import ordinary_presentation_value
from ansible_collections.platform.core.plugins.module_utils.application_images import docker_save_image, docker_save_images
SOURCE_ROOTS = (
    ("ansible-core", REPOSITORY / "ansible-core"),
    ("services", REPOSITORY / "services"),
    ("contracts", REPOSITORY / "contracts"),
)
EXCLUDED_PARTS = {"tests", "__pycache__", ".pytest_cache", ".git", "docs", ".runtime"}


def digest_bytes(value):
    return "sha256:" + hashlib.sha256(value).hexdigest()


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def copy_tree(source, destination):
    if not source.is_dir():
        raise ValueError("required source is missing: %s" % source)
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        target = destination / relative
        if any(part in EXCLUDED_PARTS for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError("symlink source is not allowed: %s" % path)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            if path.name in {"README.md", "README.rst"}:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        else:
            raise ValueError("unsupported source entry: %s" % path)


def validate_catalog_layout(root):
    catalog_path = root / "catalog" / "service-catalog.yml"
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    definitions = catalog.get("definitions", {}) if isinstance(catalog, dict) else {}
    for service_type, definition in definitions.items():
        references = []
        schema = definition.get("configurationSchema", {}) if isinstance(definition, dict) else {}
        if isinstance(schema, dict) and isinstance(schema.get("$ref"), str):
            references.append(schema["$ref"])
        if isinstance(definition, dict) and isinstance(definition.get("compatibilityRef"), str):
            references.append(definition["compatibilityRef"])
        for reference in references:
            if reference.startswith("../../services/"):
                candidate = root / reference[6:]
            elif reference.startswith("../fixtures/"):
                candidate = root / "catalog" / reference[3:]
            else:
                candidate = (catalog_path.parent / reference).resolve()
            if root not in candidate.resolve().parents and candidate.resolve() != root:
                raise ValueError("catalog reference escapes bundle: %s.%s" % (service_type, reference))
            if not candidate.is_file():
                raise ValueError("catalog reference is missing from bundle: %s" % reference)


def write_ui_static_defaults(root):
    """Derive bounded presentation-only literals from trusted role defaults."""
    catalog = yaml.safe_load((root / "catalog" / "service-catalog.yml").read_text(encoding="utf-8"))
    definitions = catalog.get("definitions", {}) if isinstance(catalog, dict) else {}
    result = {}
    for service_type, definition in sorted(definitions.items()):
        entrypoints = definition.get("roleEntrypoints", {}) if isinstance(definition, dict) else {}
        apply = entrypoints.get("apply", {}) if isinstance(entrypoints, dict) else {}
        parts = apply.get("fqcn", "").split(".") if isinstance(apply, dict) else []
        if len(parts) != 3 or any(not part or not part.replace("_", "").isalnum() for part in parts):
            result[service_type] = {}
            continue
        defaults_path = root / "services" / service_type / "ansible_collections" / parts[0] / parts[1] / "roles" / parts[2] / "defaults" / "main.yml"
        if not defaults_path.is_file() or defaults_path.is_symlink():
            result[service_type] = {}
            continue
        defaults = yaml.safe_load(defaults_path.read_text(encoding="utf-8"))
        if not isinstance(defaults, dict):
            raise ValueError("invalid role defaults for UI projection")
        settings = definition.get("configuration", {}).get("settings", {})
        if not isinstance(settings, dict):
            raise ValueError("invalid configuration settings for UI projection")
        projected = {}
        for setting_id, setting in sorted(settings.items()):
            if not isinstance(setting, dict) or setting.get("kind") != "MANAGED":
                continue
            ui = setting.get("ui", {})
            if not isinstance(ui, dict) or "x-runtimeSecretRequirement" in ui:
                continue
            variable = setting.get("roleVariable")
            if not isinstance(variable, str) or variable not in defaults:
                continue
            value = defaults[variable]
            if isinstance(value, str) and any(marker in value for marker in ("{{", "}}", "{%", "%}", "{#", "#}")):
                projected[setting_id] = {"state": "DEFERRED"}
            elif ordinary_presentation_value(setting, value):
                projected[setting_id] = {"state": "LITERAL", "value": value}
            else:
                projected[setting_id] = {"state": "UNAVAILABLE"}
        result[service_type] = projected
    (root / "catalog" / "ui-static-defaults.json").write_text(
        json.dumps({"apiVersion": "platform.installer/ui-static-defaults/v1alpha1", "services": result}, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8", newline="\n",
    )


def components(root):
    result = []
    files = [path for path in root.rglob("*") if path.is_file()]
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        if not path.is_file() or path.name == "manifest.yaml":
            continue
        if path.is_symlink():
            raise ValueError("bundle symlink is not allowed: %s" % path)
        result.append({
            "path": path.relative_to(root).as_posix(),
            "sha256": digest_file(path),
            "size": path.stat().st_size,
        })
    return result


def write_service_catalog(root):
    output = root / "catalog" / "service-catalog.yml"
    sources = [(source.parent.name, source) for source in sorted((root / "services").glob("*/service.yml"))]
    if not sources:
        raise ValueError("no service manifests found in services")
    value = build_catalog(root, sources, output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")


def catalog_digest(root):
    catalog = root / "catalog" / "service-catalog.yml"
    value = yaml.safe_load(catalog.read_text(encoding="utf-8"))
    digest = value.get("digest") if isinstance(value, dict) else None
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise ValueError("published catalog digest is missing")
    return digest


def schema_digest():
    entries = []
    for path in sorted((REPOSITORY / "contracts").rglob("*.json")):
        entries.append((path.relative_to(REPOSITORY).as_posix(), digest_file(path)))
    return digest_bytes(json.dumps(entries, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def parse_platform(value):
    parts = value.split(":")
    if len(parts) != 3 or any(part in {"", ".", ".."} or len(part) > 64 or
                              re.fullmatch(r"[A-Za-z0-9._-]+", part) is None for part in parts):
        raise ValueError("platform must be OS:VERSION:ARCH with safe nonempty tokens")
    return dict(zip(("os", "version", "architecture"), parts))


def host_platform(os_release=Path("/etc/os-release"), architecture=None):
    if os.name != "posix":
        raise ValueError("empty runtime packages require --platform OS:VERSION:ARCH or Linux os-release")
    values = {}
    try:
        for line in os_release.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key in {"ID", "VERSION_ID"}:
                parsed = shlex.split(value, comments=True)
                if len(parsed) != 1 or key in values:
                    raise ValueError("invalid os-release identity")
                values[key] = parsed[0]
        return parse_platform("{}:{}:{}".format(values["ID"], values["VERSION_ID"],
                              architecture if architecture is not None else os.uname().machine))
    except (OSError, KeyError, ValueError) as error:
        raise ValueError("cannot infer Linux platform from os-release; specify --platform OS:VERSION:ARCH") from error


def runtime_platforms(runtime_root, declared=None):
    platforms = []
    package_root = runtime_root / "packages"
    for os_root in sorted(package_root.iterdir()) if package_root.is_dir() else []:
        if not os_root.is_dir():
            continue
        for version_root in sorted(os_root.iterdir()):
            if not version_root.is_dir():
                continue
            for architecture_root in sorted(version_root.iterdir()):
                if not architecture_root.is_dir() or not any(architecture_root.iterdir()):
                    continue
                platforms.append(parse_platform(":".join((os_root.name, version_root.name, architecture_root.name))))
    platforms.extend(parse_platform(value) for value in (declared or []))
    if not platforms:
        platforms.append(host_platform())
    unique = {(p["os"], p["version"], p["architecture"]) for p in platforms}
    return [dict(zip(("os", "version", "architecture"), item)) for item in sorted(unique)]


def artifact_type(media_type):
    return {
        "application/gzip": "archive",
        "application/x-gzip": "archive",
        "application/x-rpm": "package",
        "application/octet-stream": "file",
    }.get(media_type)


class BoundedTarInfo(tarfile.TarInfo):
    def _proc_pax(self, archive):
        archive.projection_metadata_bytes = getattr(archive, 'projection_metadata_bytes', 0) + self.size
        if self.size > 1024 * 1024 or archive.projection_metadata_bytes > 16 * 1024 * 1024:
            raise ValueError('service archive metadata exceeds limit')
        return super()._proc_pax(archive)

    def _proc_gnulong(self, archive):
        if self.size > 1024:
            raise ValueError('service archive long name exceeds limit')
        return super()._proc_gnulong(archive)


def kafka_archive(path, *, shared_required=False):
    """Inspect names/markers only; never extract or run supplied programs."""
    members, roots, metadata_bytes, expanded_size = {}, set(), 0, 0
    try:
        with tarfile.open(path, 'r:gz', tarinfo=BoundedTarInfo) as archive:
            for member in archive:
                name = member.name.removeprefix('./').rstrip('/')
                parts = name.split('/')
                metadata_bytes += len(name.encode('utf-8')) + len(member.linkname.encode('utf-8')) + 512
                expanded_size += max(member.size, 0)
                if (not name or len(name) > 1024 or len(members) >= 100000 or metadata_bytes > 64 * 1024 * 1024 or
                        expanded_size > 16 * 1024 ** 3 or name.startswith('/') or '\\' in name or
                        any(part in ('', '.', '..') for part in parts) or name in members or
                        not (member.isfile() or member.isdir() or member.issym() or member.islnk()) or member.sparse):
                    raise ValueError('unsafe or oversized service archive')
                roots.add(parts[0])
                if member.issym() or member.islnk():
                    target = member.linkname
                    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), target) if member.issym() else target)
                    if (len(target) > 1024 or target.startswith('/') or '\\' in target or
                            not resolved.startswith(parts[0] + '/')):
                        raise ValueError('service archive link escapes root')
                members[name] = member
    except (tarfile.TarError, OSError, EOFError) as error:
        raise ValueError('invalid service archive: %s' % path.name) from error
    if len(roots) != 1:
        raise ValueError('service archive requires one distribution root')
    root = next(iter(roots))
    match = re.fullmatch(r'(kafka_[0-9.]+|confluent)-([0-9]+(?:\.[0-9]+)+(?:[-+][A-Za-z0-9.]+)?)', root)
    if not match:
        raise ValueError('unsupported Kafka distribution root: %s' % root)

    def regular(name):
        seen = set()
        while name in members and name not in seen:
            seen.add(name)
            member = members[name]
            if member.isfile():
                return True
            if not (member.issym() or member.islnk()):
                return False
            name = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname) if member.issym() else member.linkname)
        return False

    version = match[2]
    extension = '.sh' if regular(root + '/bin/kafka-server-start.sh') else ''
    kafka = regular(root + '/bin/kafka-server-start' + extension)
    registry = (regular(root + '/bin/schema-registry-start') and
                regular(root + '/share/java/schema-registry/kafka-schema-registry-' + version + '.jar'))
    if match[1].startswith('kafka_'):
        if not kafka or not regular(root + '/libs/' + match[1] + '-' + version + '.jar'):
            raise ValueError('Kafka distribution markers do not match version')
    elif not registry:
        raise ValueError('Confluent distribution markers do not match version')
    if shared_required:
        for program in ('kafka-storage', 'kafka-server-start', 'schema-registry-start'):
            member = members.get(root + '/bin/' + program)
            if not member or not member.isfile() or not member.mode & 0o111:
                raise ValueError('missing or non-executable Confluent program: ' + program)
    return dict(path=path, version=version, root=root, extension=extension, kafka=kafka, registry=registry)


def rpm_identity(path):
    try:
        result = subprocess.run(['rpm', '-qp', '--qf', '%{NAME}\t%{VERSION}\t%{RELEASE}\t%{ARCH}', str(path)],
                                capture_output=True, text=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError('cannot read RPM metadata: %s' % path.name) from error
    parts = result.stdout.split('\t')
    if len(result.stdout) > 1024 or len(parts) != 4 or any(re.fullmatch(r'[A-Za-z0-9._+~-]+', part) is None for part in parts):
        raise ValueError('invalid RPM identity: %s' % path.name)
    return dict(name=parts[0], version=parts[1], release=parts[2], arch=parts[3], path=path)


def project_universal_artifacts(root, declared_platforms):
    """Keep the original RED OS declarations and compile ALT alternatives alongside them."""
    platforms = [parse_platform(item) for item in declared_platforms or []]
    if not platforms or any((p['os'], p['architecture']) != ('redos', 'x86_64') for p in platforms):
        raise ValueError('universal requires a RED OS x86_64 Execution Node')
    shared = ('clickhouse', 'kafka')
    for service in shared:
        directory = root / 'runtime/artifacts' / service
        files = list(directory.iterdir()) if directory.is_dir() else []
        if not files or any(p.is_symlink() or not p.is_file() for p in files):
            raise ValueError('universal requires shared files for ' + service)
        if service == 'kafka':
            # Legacy RED OS inputs may also contain one Apache distribution.
            apache = [p for p in files if p.name.startswith('kafka_')]
            if len(apache) == 1 and apache[0].name.endswith(('.tgz', '.tar.gz')):
                legacy = kafka_archive(apache[0])
                if legacy['root'].startswith('kafka_') and len(files) == 2:
                    apache[0].unlink()  # private staging only

    variants = {}
    # Only profile-specific metadata is writable. Large shared payloads have
    # one physical copy and RED OS package directories stay outside ALT.
    for branch in ('c10f2', 'p11'):
        with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
            stage = Path(scratch)
            for name in ('services', 'contracts'):
                copy_tree(root / name, stage / name)
            for service in shared:
                directory = stage / 'runtime/artifacts' / service
                directory.mkdir(parents=True)
                for path in (root / 'runtime/artifacts' / service).iterdir():
                    os.link(path, directory / path.name)
            project_service_artifacts(stage, declared_platforms, 'altlinux-' + branch)
            for path in sorted((stage / 'services').glob('*/service.yml')):
                name = path.parent.name
                definition = expand_artifact_references(load_yaml(path), path, stage)
                variant = {k: definition.get(k, []) for k in ('artifacts', 'runtimeRequirements')}
                entries = variant['artifacts'] + variant['runtimeRequirements']
                if (entries and all(entry['os'] == 'altlinux' for entry in entries)) or name == 'dns-client':
                    variants.setdefault(name, {})[branch] = variant

    project_service_artifacts(root, declared_platforms, shared_defaults=True)
    for source in sorted((root / 'services').glob('*/service.yml')):
        authored = load_yaml(source)
        name = source.parent.name
        authored.pop('x-targetRequirements', None)
        if name == 'haproxy' and not authored.get('runtimeRequirements') and not authored.get('artifacts'):
            authored['runtimeRequirements'] = [dict(id='haproxy', name='haproxy', version='',
                                                     os='redos', architecture='x86_64', requiredOffline=False)]
        authored['x-targetProfiles'] = variants.get(name, {})
        if name in ('postgresql', 'redis', 'vault', 'clickhouse', 'kafka', 'keepalived', 'bind'):
            authored['x-requireUniformTargetProfile'] = True
        source.write_text(yaml.safe_dump(authored, allow_unicode=True, sort_keys=False), encoding='utf-8')


def project_service_artifacts(root, declared_platforms, target_os=None, *, shared_defaults=False):
    """Only rewrite staged metadata/defaults, before derived catalog hashing."""
    if target_os == 'universal':
        return project_universal_artifacts(root, declared_platforms)
    for source in sorted((root / 'services').glob('*/service.yml')):
        service = source.parent.name
        directory = root / 'runtime/artifacts' / service
        if target_os:
            authored = load_yaml(source)
            os_id = 'altlinux' if target_os in ('altlinux-c10f2', 'altlinux-p11') else target_os
            variants = authored.get('x-targetRequirements', {})
            variant = variants.get(target_os, variants.get(os_id))
            if service == 'postgresql' and os_id == 'altlinux':
                major, ha = ('16', '2.2') if target_os == 'altlinux-p11' else ('15', '2.1')
                expected = [
                    dict(id=key, name='postgresql' + major + suffix, version=version,
                         os=os_id, architecture='x86_64', requiredOffline=False)
                    for key, suffix, version in (
                        ('postgresql-runtime', '-server', major + '.x'),
                        ('postgresql-client', '', major + '.x'),
                        ('postgresql-contrib', '-contrib', major + '.x'),
                        ('pg-auto-failover', '-pg-auto-failover', ha))]
                expected.append(dict(id='postgresql-openssl', name='openssl',
                                     version='1.1.x' if major == '15' else '3.x.x',
                                     os=os_id, architecture='x86_64', requiredOffline=False))
                if (authored['metadata']['id'] != service or 'runtimeRequirements' in authored
                        or variant != expected or any(r['requiredOffline'] is not False for r in variant)):
                    raise ValueError('incompatible target requirements: postgresql')
            if service == 'bind' and os_id == 'altlinux':
                expected = [dict(id=name, name=name, version='9.18.50', os=os_id,
                                 architecture='x86_64', requiredOffline=False)
                            for name in ('bind', 'bind-utils')]
                if (authored['metadata']['id'] != service or 'runtimeRequirements' in authored
                        or variant != expected or any(r['requiredOffline'] is not False for r in variant)):
                    raise ValueError('incompatible target requirements: bind')
            if service == 'vault' and os_id == 'altlinux':
                expected = [
                    dict(id='vault-runtime', name='vault', version='1.13.12', os=os_id,
                         architecture='x86_64', requiredOffline=False),
                    dict(id='vault-logrotate', name='logrotate', version='3.20.x', os=os_id,
                         architecture='x86_64', requiredOffline=False)]
                baseline = authored.get('runtimeRequirements', [])
                if (authored['metadata']['id'] != service or len(baseline) != 1
                        or baseline[0]['id'] != 'vault-runtime' or baseline[0]['name'] != 'vault'
                        or variant != expected or any(r['requiredOffline'] is not False for r in variant)):
                    raise ValueError('incompatible target requirements: vault')
            if service == 'docker' and os_id == 'altlinux':
                # The same package pins drive standalone Ansible and the staged catalog.
                profile = 'p11' if target_os == 'altlinux-p11' else 'c10f2'
                pins = load_yaml(source.parent / 'ansible_collections/platform/docker/roles/docker_rootless/vars/alt.yml')
                packages = pins['_docker_alt_profiles'][profile]
                names = 'docker-engine docker-cli docker-engine-rootless docker-compose rootlesskit shadow-submap fuse-overlayfs lxc-net lxc-runtime dnsmasq'.split()
                ids = 'docker-engine docker-cli docker-rootless docker-compose docker-rootlesskit docker-submap docker-fuse-overlayfs docker-lxc docker-lxc-runtime docker-dnsmasq'.split()
                expected = [dict(id=key, name=name, os=os_id, requiredOffline=False,
                                 architecture='noarch' if name == 'lxc-net' else 'x86_64',
                                 version=item['version']) for key, name, item in zip(ids, names, packages)]
                if (authored['metadata']['id'] != service or variant is not None or len(packages) != len(ids)
                        or any(item['id'] != req['id'] or item['name'] != req['name']
                               or item['architecture'] != req['architecture']
                               or item['build'].removeprefix('1:').split('-')[0] != req['version']
                               for item, req in zip(packages, expected))):
                    raise ValueError('incompatible target requirements: docker')
                variant = expected
            if variant:
                # Only the exact multi-package variants above may extend baseline IDs.
                if service in ('postgresql', 'vault', 'bind', 'docker') and os_id == 'altlinux':
                    expected_ids = sorted(item['id'] for item in expected)
                elif 'runtimeRequirements' in authored:
                    expected_ids = sorted(item['id'] for item in authored['runtimeRequirements'])
                else:
                    expected_ids = [service]
                    if authored['metadata']['id'] != service or any(item['name'] != service for item in variant):
                        raise ValueError('incompatible target package: %s' % service)
                if (any(directory.glob('*.rpm')) or authored.get('artifacts')
                        or any(item['os'] != os_id for item in variant)
                        or sorted(item['id'] for item in variant) != expected_ids):
                    raise ValueError('incompatible target requirements or RPMs: %s' % service)
                authored['runtimeRequirements'] = variant
                authored.pop('x-targetRequirements', None)
                source.write_text(yaml.safe_dump(authored, allow_unicode=True, sort_keys=False),
                                  encoding='utf-8', newline='\n')
                continue
        if not directory.is_dir():
            continue
        authored = load_yaml(source)
        compiled = expand_artifact_references(authored, source, root)
        requirements = compiled.get('artifacts', []) + compiled.get('runtimeRequirements', [])
        by_name = {item.get('name', item['id']): item for item in requirements}
        selected = {}
        alt_kafka = service == 'kafka' and target_os in ('altlinux', 'altlinux-c10f2', 'altlinux-p11')
        if alt_kafka:
            files = list(directory.iterdir())
            if not files:
                continue
            if len(files) != 1 or files[0].is_symlink() or not files[0].is_file():
                raise ValueError('ALT Kafka requires only one Confluent archive')
        alt_clickhouse = service == 'clickhouse' and target_os in ('altlinux', 'altlinux-c10f2', 'altlinux-p11')
        if alt_clickhouse and any(p.is_symlink() or not p.is_file() or p.suffix != '.rpm' for p in directory.iterdir()):
            raise ValueError('unexpected ClickHouse input for ALT')
        for path in sorted(directory.glob('*.rpm')):
            identity = rpm_identity(path)
            if alt_clickhouse:
                stem = identity['name'] + '-' + identity['version']
                if (identity['arch'] != 'x86_64' or identity['name'] not in by_name
                        or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)+', identity['version'])
                        or path.name not in (stem + '.x86_64.rpm', stem + '-' + identity['release'] + '.x86_64.rpm')):
                    raise ValueError('incompatible ClickHouse RPM for ALT')
                try:
                    subprocess.run(['rpm', '-K', '--nosignature', str(path)], capture_output=True, timeout=60, check=True)
                except (OSError, subprocess.SubprocessError) as error:
                    raise ValueError('invalid ClickHouse RPM digest: ' + path.name) from error
            requirement = by_name.get(identity['name'])
            if requirement is None:
                continue  # dependency closure stays in components
            key = requirement['id']
            if key in selected:
                raise ValueError('ambiguous service RPM: %s/%s' % (service, key))
            selected[key] = identity
        archives = [path for path in sorted(directory.iterdir()) if path.name.endswith(('.tar.gz', '.tgz'))]
        if archives and service != 'kafka':
            raise ValueError('unsupported service archive layout: %s' % service)
        distributions = [kafka_archive(path, shared_required=alt_kafka) for path in archives]
        kafka = [entry for entry in distributions if entry['kafka'] and not entry['registry']]
        registry = [entry for entry in distributions if entry['registry']]
        if len(kafka) > 1 or len(registry) > 1:
            raise ValueError('ambiguous Kafka/Confluent distributions')
        shared = not kafka and registry and registry[0]['kafka']
        if alt_kafka and (not shared or registry[0]['extension'] or
                          files[0].name != 'confluent-community-' + registry[0]['version'] + '.tar.gz'):
            raise ValueError('ALT requires Kafka and Schema Registry in one Confluent distribution')
        if kafka or shared:
            selected['kafka-binary'] = (kafka or registry)[0]
        if registry:
            selected['schema-registry-binary'] = registry[0]
        if not selected:
            continue
        platforms = {(entry['os'], entry['architecture']) for entry in map(parse_platform, declared_platforms or [])}
        if len(platforms) != 1:
            raise ValueError('service artifacts require one explicit --platform OS/architecture pair')
        platform_os, architecture = next(iter(platforms))
        if alt_kafka:
            if architecture != 'x86_64':
                raise ValueError('ALT Kafka requires x86_64')
            platform_os = 'altlinux'
        if alt_clickhouse:
            if len({entry['release'] for entry in selected.values()}) != 1:
                raise ValueError('ClickHouse requires one RPM release')
            if architecture != 'x86_64':
                raise ValueError('ALT ClickHouse requires x86_64')
            platform_os = 'altlinux'
        if service == 'clickhouse' and (set(selected) != {'clickhouse-common-static', 'clickhouse-client', 'clickhouse-server'} or
                                       len({entry['version'] for entry in selected.values()}) != 1):
            raise ValueError('ClickHouse requires a complete RPM trio with one VERSION')
        metadata_path = source.parent / 'artifacts.yml'
        metadata = load_yaml(metadata_path) if metadata_path.is_file() else dict(apiVersion='platform.installer/artifacts/v1alpha1', service=service, artifacts=[])
        entries = {entry['id']: entry for entry in metadata.get('artifacts', [])}
        if len(entries) != len(metadata.get('artifacts', [])):
            raise ValueError('duplicate service artifact metadata ID')
        policies = {item['id']: item for item in requirements}
        for key, identity in selected.items():
            if key not in policies:
                raise ValueError('undeclared service artifact: %s/%s' % (service, key))
            path = identity['path']
            sha256 = digest_file(path).removeprefix('sha256:')
            entries[key] = dict(id=key, name=policies[key].get('name', key), version=identity['version'],
                                os=platform_os, architecture=architecture, filename=path.name,
                                mediaType='application/x-rpm' if path.suffix == '.rpm' else 'application/gzip',
                                sha256=sha256)
        # Preserve policies in their authored order and retain one authority per ID.
        authored['apiVersion'] = 'platform.installer/service-manifest/v1alpha2'
        authored['artifacts'] = [dict(artifactRef=item['id'], **{key: value for key, value in item.items()
                                if key == 'requiredOffline' or key.startswith('x-')}) for item in requirements
                                if item in compiled.get('artifacts', []) or item['id'] in selected]
        authored['runtimeRequirements'] = [item for item in compiled.get('runtimeRequirements', []) if item['id'] not in selected]
        metadata['artifacts'] = [entries[key] for key in sorted(entries)]
        parts = compiled['roleEntrypoints']['apply']['fqcn'].split('.')
        defaults_path = source.parent / 'ansible_collections' / parts[0] / parts[1] / 'roles' / parts[2] / 'defaults/main.yml'
        if not defaults_path.resolve().is_relative_to(root.resolve()):
            raise ValueError('role defaults path escapes bundle staging')
        defaults = load_yaml(defaults_path)
        if service == 'clickhouse':
            if alt_clickhouse:
                defaults['_clickhouse_bundle_branch'] = 'p11' if target_os == 'altlinux-p11' else 'c10f2'
            defaults['platform_clickhouse_package_version'] = next(iter(selected.values()))['version']
            defaults['platform_clickhouse_package_releases'] = {key: entry['release'] for key, entry in selected.items()}
            defaults['platform_clickhouse_package_architecture'] = architecture
            defaults['platform_clickhouse_expected_rpm_digests'] = {key: entries[key]['sha256'] for key in selected}
        if service == 'redis' and 'redis-runtime' in selected:
            identity = selected['redis-runtime']
            version = identity['version'] + '-' + identity['release']
            if shared_defaults:
                defaults['_platform_redis_redos_build'] = version
            else:
                defaults['platform_redis_version'] = version
        if 'kafka-binary' in selected and service == 'kafka':
            if alt_kafka:
                java = authored['runtimeRequirements'][0]
                if java['id'] != 'kafka-java' or java['name'] != 'java-21-openjdk-headless':
                    raise ValueError('incompatible ALT Kafka Java requirement')
                branch = 'p11' if target_os == 'altlinux-p11' else 'c10f2'
                builds = load_yaml(defaults_path.parent.parent / 'vars/alt.yml')['_kafka_alt_profiles'][branch]
                defaults['_platform_kafka_bundle_branch'] = branch
                authored['runtimeRequirements'] = [
                    dict(id='kafka-' + key, name=name, os='altlinux', architecture='x86_64',
                         version=builds[key].split('-')[0].removeprefix('1:'), requiredOffline=False)
                    for key, name in [('java', java['name']), ('openssl', 'openssl')]]
            identity = selected['kafka-binary']
            defaults.update(platform_kafka_version=identity['version'], platform_kafka_archive_directory=identity['root'],
                            platform_kafka_script_extension=identity['extension'],
                            platform_kafka_schema_registry_use_kafka_distribution=bool(shared))
            if shared:
                defaults['platform_kafka_install_directory'] = '/opt/' + identity['root']
        if 'schema-registry-binary' in selected and service == 'kafka':
            identity = selected['schema-registry-binary']
            defaults.update(platform_kafka_schema_registry_version=identity['version'],
                            platform_kafka_schema_registry_archive_directory=identity['root'],
                            platform_kafka_schema_registry_install_directory='/opt/' + identity['root'])
        for path, value in ((source, authored), (metadata_path, metadata), (defaults_path, defaults)):
            path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding='utf-8', newline='\n')


def artifact_sources(root):
    """Build the verified offline-source index from service metadata.

    The builder does not invent a candidate from a filename: every entry must
    join one catalog artifact declaration, its service artifact metadata and
    the exact copied runtime file.
    """
    catalog = yaml.safe_load((root / "catalog" / "service-catalog.yml").read_text(encoding="utf-8"))
    definitions = catalog.get("definitions", {}) if isinstance(catalog, dict) else {}
    result = []
    for service_type, definition in sorted(definitions.items()):
        if not isinstance(service_type, str) or not isinstance(definition, dict):
            continue
        source_path = root / "services" / service_type / "artifacts.yml"
        if not source_path.is_file():
            continue
        source = yaml.safe_load(source_path.read_text(encoding="utf-8"))
        entries = source.get("artifacts", []) if isinstance(source, dict) else []
        by_identity = {}
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("sha256")
            if isinstance(digest, str) and not digest.startswith("sha256:"):
                digest = "sha256:" + digest
            key = (entry.get("id"), entry.get("version"), digest)
            if all(isinstance(value, str) and value for value in key):
                if key in by_identity:
                    raise ValueError("duplicate service artifact metadata: %s" % service_type)
                by_identity[key] = entry
        artifacts = list(definition.get("artifacts", []))
        for variant in definition.get('x-targetProfiles', {}).values():
            for item in variant['artifacts']:
                if item not in artifacts:
                    artifacts.append(item)
        for requirement in artifacts:
            if not isinstance(requirement, dict):
                continue
            key = (requirement.get("id"), str(requirement.get("version", "")), requirement.get("digest"))
            entry = by_identity.get(key)
            if entry is None:
                continue
            filename, media_type = entry.get("filename"), entry.get("mediaType")
            if not isinstance(filename, str) or filename != Path(filename).name or not filename or not isinstance(media_type, str) or artifact_type(media_type) is None:
                raise ValueError("invalid service artifact metadata: %s" % service_type)
            path = root / "runtime" / "artifacts" / service_type / filename
            if not path.is_file() or path.is_symlink():
                continue
            actual = digest_file(path)
            if actual != requirement.get("digest"):
                raise ValueError("runtime artifact digest mismatch: %s" % path)
            result.append({
                "serviceType": service_type,
                "requirementId": requirement["id"],
                "name": requirement.get("name", requirement["id"]),
                "version": str(requirement["version"]),
                "os": requirement.get("os", ""),
                "architecture": requirement.get("architecture", ""),
                "digest": requirement["digest"],
                "ref": path.relative_to(root).as_posix(),
                "sha256": actual,
                "size": path.stat().st_size,
                "type": artifact_type(media_type),
            })
    order = ('serviceType', 'requirementId', 'name', 'version', 'os', 'architecture',
             'digest', 'ref', 'sha256', 'size', 'type')
    return sorted(result, key=lambda item: tuple(str(item[k]) for k in order))


def image_index(entries):
    images = {}
    for image in entries:
        key = (image['reference'], json.dumps(image['platform'], sort_keys=True))
        if key in images and images[key] != image:
            raise ValueError('APPLICATION_IMAGE_ARCHIVE_AMBIGUOUS')
        images[key] = image
    return [images[key] for key in sorted(images)]


def container_images(root, declarations):
    images = []
    for reference, relative in declarations or []:
        path = Path(relative)
        if path.is_absolute() or any(part in ('', '.', '..') for part in relative.split('/')) or '\\' in relative:
            raise ValueError('APPLICATION_IMAGE_ARCHIVE_PATH_INVALID')
        archive = root / 'runtime' / path
        if not relative.startswith('artifacts/') or not archive.is_file() or any(p.is_symlink() for p in (archive, *archive.parents)):
            raise ValueError('APPLICATION_IMAGE_ARCHIVE_PATH_INVALID')
        before = archive.stat()
        image = dict(docker_save_image(archive, reference), archiveRef='runtime/' + relative)
        if (before.st_size, before.st_mtime_ns) != (archive.stat().st_size, archive.stat().st_mtime_ns):
            raise ValueError('APPLICATION_IMAGE_ARCHIVE_CHANGED')
        images.append(image)
    return image_index(images)


def build_timestamp():
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    try:
        instant = (datetime.now(timezone.utc) if epoch is None
                   else datetime.fromtimestamp(int(epoch), timezone.utc))
    except (ValueError, OverflowError, OSError) as error:
        raise ValueError("invalid SOURCE_DATE_EPOCH") from error
    return instant.isoformat(timespec="seconds").replace("+00:00", "Z")


def write_manifest(root, manifest, *, built_at=None):
    if built_at is not None:
        # Keep the optional release metadata in the header, even for an older base.
        manifest = dict(manifest, builtAt=built_at)
        header = {key: manifest.pop(key) for key in ("apiVersion", "kind", "bundleVersion", "builtAt")}
        manifest = {**header, **manifest}
    (root / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8", newline="\n",
    )


def validate_bundle(validator, root):
    result = subprocess.run([validator, "-command", "validate-bundle", "-bundle", root],
                            stdout=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("bundle validation failed")


def extend_bundle(base, images_dir, output, version, validator):
    base = base.resolve(strict=True)
    images_dir = images_dir.resolve(strict=True)
    output = output.absolute()
    if output.exists() or output.is_symlink() or output.resolve().is_relative_to(base):
        raise ValueError("output must be a new directory outside the base bundle")
    archives = sorted(path for path in images_dir.iterdir() if path.name.endswith((".tar", ".tar.gz", ".tgz")))
    if not archives or any(path.is_symlink() or not path.is_file() for path in archives):
        raise ValueError("expected regular Docker-save archives in --images-dir")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".bundle-") as work:
        staged = Path(work) / "bundle"
        shutil.copytree(base, staged, symlinks=True)
        paths = set()
        for path in staged.rglob("*"):
            if path.is_symlink():
                raise ValueError("base bundle contains a symlink")
            if path.is_file():
                paths.add(path.relative_to(staged).as_posix())
        validate_bundle(validator, staged)
        manifest = load_yaml(staged / "manifest.yaml")
        if paths != {"manifest.yaml", *(item["path"] for item in manifest["components"])}:
            raise ValueError("base bundle contains unlisted files")
        if manifest.get("containerImages") or version == manifest["bundleVersion"]:
            raise ValueError("use an image-free base bundle and a new bundle version")
        target = staged / "runtime/artifacts/offline-images"
        target.mkdir(parents=True)
        entries = []
        for number, source in enumerate(archives, 1):
            # Original Linux filenames may collide or be invalid on Windows.
            suffix = ".tar.gz" if source.name.endswith((".tar.gz", ".tgz")) else ".tar"
            archive = target / f"{number:04d}{suffix}"
            shutil.copyfile(source, archive)
            relative = archive.relative_to(staged).as_posix()
            try:
                images = docker_save_images(archive)
            except (ValueError, KeyError, TypeError, AttributeError, tarfile.TarError, EOFError) as error:
                raise ValueError(f"invalid Docker-save archive: {source.name} ({error})") from error
            entries.extend(dict(image, archiveRef=relative) for image in images)
            manifest["components"].append(dict(path=relative, sha256=digest_file(archive), size=archive.stat().st_size))
        manifest["components"].sort(key=lambda component: component["path"])
        manifest["containerImages"] = image_index(entries)
        manifest["bundleVersion"] = version
        write_manifest(staged, manifest, built_at=build_timestamp())
        validate_bundle(validator, staged)
        staged.rename(output)


def build(output, runtime, bundle_version, core_version, platforms=None, application_images=None, target_os=None,
          *, built_at=None):
    output = output.resolve()
    if output.exists():
        raise ValueError("output already exists: %s" % output)
    temporary = output.with_name(output.name + ".tmp")
    if temporary.exists():
        raise ValueError("temporary output already exists: %s" % temporary)
    try:
        temporary.mkdir(parents=True)
        for destination, source in SOURCE_ROOTS:
            copy_tree(source, temporary / destination)
        copy_tree(runtime, temporary / "runtime")
        for directory in ("packages", "python"):
            (temporary / "runtime" / directory).mkdir(parents=True, exist_ok=True)
        project_service_artifacts(temporary, platforms, target_os)
        write_service_catalog(temporary)
        validate_catalog_layout(temporary)
        write_ui_static_defaults(temporary)
        manifest = {
            "apiVersion": "platform.installer/execution-bundle/v1alpha1",
            "kind": "ExecutionRuntimeBundle",
            "bundleVersion": bundle_version,
            "bootstrapProtocol": "v1alpha1",
            "coreVersion": core_version,
            "catalogDigest": catalog_digest(temporary),
            "schemaDigest": schema_digest(),
            "platforms": runtime_platforms(runtime, platforms),
            "artifactSources": artifact_sources(temporary),
            "components": components(temporary),
        }
        images = container_images(temporary, application_images)
        if images:
            manifest['containerImages'] = images
        write_manifest(temporary, manifest, built_at=built_at)
        temporary.replace(output)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def read_application_images(path):
    declarations = []
    try:
        with path.open(encoding="utf-8-sig") as source:
            for number, line in enumerate(source, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                fields = line.split(maxsplit=1)
                if len(fields) != 2:
                    raise ValueError(f"{path}:{number}: expected IMAGE RUNTIME_ARCHIVE")
                declarations.append(fields)
    except (OSError, UnicodeError) as error:
        raise ValueError(f"cannot read application image list {path}: {error}") from error
    return declarations


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--runtime-input", type=Path)
    mode.add_argument("--base-bundle", type=Path, help="extend an unpacked image-free bundle offline")
    parser.add_argument("--images-dir", type=Path, help="directory of tagged Docker-save .tar, .tar.gz or .tgz files")
    parser.add_argument("--validator", type=Path, help="path to the platform-installer CLI")
    parser.add_argument("--bundle-version", required=True)
    parser.add_argument("--core-version")
    parser.add_argument('--application-image', action='append', nargs=2, default=[], metavar=('IMAGE', 'RUNTIME_ARCHIVE'),
                        help='index an existing Docker-save archive, relative to runtime-input; repeat per image')
    parser.add_argument('--application-images-file', type=Path, metavar='FILE',
                        help='UTF-8 list of IMAGE RUNTIME_ARCHIVE pairs, one per line')
    parser.add_argument("--target-os", choices=["universal", "altlinux", "altlinux-c10f2", "altlinux-p11"],
                        help="universal supports RED OS and ALT c10f2/p11. Single ALT builds default to c10f2.")
    parser.add_argument("--platform", action="append", default=[], metavar="OS:VERSION:ARCH",
                        help="explicit platform; repeat for multiple targets, otherwise infer populated packages or Linux os-release")
    args = parser.parse_args()
    try:
        if args.base_bundle:
            if not args.images_dir or not args.validator:
                parser.error("--base-bundle requires --images-dir and --validator")
            if args.target_os or args.platform or args.core_version is not None or args.application_image or args.application_images_file:
                parser.error("--base-bundle inherits platform and Core settings and reads tags from --images-dir")
            extend_bundle(args.base_bundle, args.images_dir, args.output, args.bundle_version, args.validator.resolve())
        else:
            if args.images_dir or args.validator:
                parser.error("--images-dir and --validator require --base-bundle")
            if args.application_images_file:
                args.application_image.extend(read_application_images(args.application_images_file))
            build(args.output, args.runtime_input.resolve(), args.bundle_version,
                  args.core_version if args.core_version is not None else "0.1.0", args.platform, args.application_image,
                  args.target_os, built_at=build_timestamp())
    except (ValueError, OSError, yaml.YAMLError) as error:
        print("execution runtime bundle blocked: %s" % error, file=sys.stderr)
        return 2
    print("execution runtime bundle created: %s" % args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
