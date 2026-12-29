"""Docker-save identity and immutable bundle image index."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ansible-core/collections/ansible_collections/platform/core/plugins/module_utils'))
from application_images import docker_save_image, docker_save_images, normalize_image, registry_request
SPEC = importlib.util.spec_from_file_location('image_bundle_builder', ROOT / 'ansible-core/tools/build_execution_runtime_bundle.py')
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class ApplicationImagesTests(unittest.TestCase):
    def archive(self, path, corrupt=False, duplicate=False, compressed=False, reference='example.test/app:1', tags=None):
        layer = b'a layer of a synthetic image'
        config = json.dumps(dict(os='linux', architecture='amd64',
                                 rootfs=dict(type='layers', diff_ids=['sha256:' + hashlib.sha256(layer).hexdigest()]))).encode()
        entry = dict(Config='config.json', RepoTags=[reference] if tags is None else tags, Layers=['layer.tar'])
        files = [('manifest.json', json.dumps([entry]).encode()),
                 ('config.json', config), ('layer.tar', b'corrupt' if corrupt else layer)]
        if duplicate:
            files.append(files[0])
        with tarfile.open(path, 'w:gz' if compressed else 'w') as stream:
            for name, content in files:
                member = tarfile.TarInfo(name)
                member.size = len(content)
                stream.addfile(member, io.BytesIO(content))
        return 'sha256:' + hashlib.sha256(config).hexdigest()

    def test_reference_normalization_preserves_registry_port_and_tag_case(self):
        self.assertEqual(normalize_image('nginx'), 'docker.io/library/nginx:latest')
        self.assertEqual(normalize_image('team/app:SNAPSHOT'), 'docker.io/team/app:SNAPSHOT')
        self.assertEqual(normalize_image('localhost:5000/app:1'), 'localhost:5000/app:1')
        pinned = dict(registry=dict(reference='mirror.example:5000/team/app:old', manifestDigest='sha256:' + 'a' * 64))
        request = registry_request('app:latest', pinned)
        self.assertEqual((request['registry'], request['repository'], request['version']),
                         ('mirror.example:5000', 'team/app', pinned['registry']['manifestDigest']))
        for reference in ('example.test/app:tag@sha256:' + 'b' * 64, 'sha256:' + 'b' * 64, 'b' * 64):
            with self.subTest(reference=reference), self.assertRaisesRegex(ValueError, 'APPLICATION_IMAGE_REFERENCE_INVALID'):
                registry_request(reference)

    def test_auto_index_requires_tags_and_preserves_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'app.tar'
            self.archive(path, tags=[])
            with self.assertRaisesRegex(ValueError, 'TAG_REQUIRED'):
                docker_save_images(path)
            tags = ['example.test/app:1', 'example.test/app:release']
            self.archive(path, tags=tags)
            images = docker_save_images(path)
            self.assertEqual(tags, [image['reference'] for image in images])
            self.assertEqual(images[0]['imageId'], images[1]['imageId'])

    @unittest.skipUnless((ROOT / 'ci/build-offline-bundle.py').is_file(), 'requires offline distribution script')
    def test_distribution_compresses_only_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / 'input'
            runtime.mkdir()
            base = root / 'execution-bundle'
            BUILDER.build(base, runtime, 'ci', '0.1.0', ['redos:8.0:x86_64'], built_at='2024-01-01T00:00:00Z')
            artifact = root / 'execution-runtime-bundle.tar.gz'
            with tarfile.open(artifact, 'w:gz') as stream:
                stream.add(base, arcname=base.name)
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            (root / (artifact.name + '.sha256')).write_text(f'{digest}  {artifact.name}\n')
            images = root / 'images'
            images.mkdir()
            self.archive(images / 'app.tar')
            self.archive(images / 'db.tar', reference='example.test/db:2')
            script = ROOT / 'ci/build-offline-bundle.py'
            subprocess.run([sys.executable, script, '--images-dir', images, '--min-free-gb', '0'],
                           cwd=root, check=True, stdout=subprocess.DEVNULL,
                           env=dict(os.environ, SOURCE_DATE_EPOCH='1704153600'))
            result = root / 'offline/execution-bundle'
            manifest = yaml.safe_load((result / 'manifest.yaml').read_bytes())
            self.assertEqual('2024-01-02T00:00:00Z', manifest['builtAt'])
            self.assertTrue((result / 'ansible-core').is_dir())
            self.assertFalse((result / 'runtime/artifacts/offline-images').exists())
            self.assertEqual('offline-images.tar.gz', manifest['imageArchive']['path'])
            with tarfile.open(result / 'offline-images.tar.gz') as packed:
                self.assertEqual(sorted(row['archiveRef'] for row in manifest['containerImages']), packed.getnames())
                for member, source in zip(packed.getmembers(), sorted(images.iterdir()), strict=True):
                    self.assertEqual(source.read_bytes(), packed.extractfile(member).read())
            for validator in ([[sys.executable, script]] +
                              ([[os.environ['BUNDLE_VALIDATOR']]] if os.environ.get('BUNDLE_VALIDATOR') else [])):
                subprocess.run([*validator, '-command', 'validate-bundle', '-bundle', result],
                               check=True, stdout=subprocess.DEVNULL)

    @unittest.skipUnless(os.environ.get('BUNDLE_VALIDATOR'), 'requires platform-installer CLI')
    def test_extend_standalone_bundle_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / 'input'
            runtime.mkdir()
            base = root / 'base'
            BUILDER.build(base, runtime, 'ci', '0.1.0', ['redos:8.0:x86_64', 'redos:8.0.3:x86_64'])
            original = (base / 'manifest.yaml').read_bytes()
            archives = root / 'archives'
            archives.mkdir()
            output = root / 'offline'
            command = [sys.executable, base / 'ansible-core/tools/build_execution_runtime_bundle.py',
                       '--base-bundle', base, '--images-dir', archives, '--output', output,
                       '--bundle-version', 'offline', '--validator', os.environ['BUNDLE_VALIDATOR']]

            def blocked(reason):
                result = subprocess.run(command, cwd=root, capture_output=True, text=True)
                self.assertEqual(2, result.returncode, result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse(list(root.glob('.bundle-*')))

            blocked('expected regular')
            self.archive(archives / 'bad.tar', corrupt=True)
            blocked('LAYER_INVALID')
            self.archive(archives / 'app.tar')
            self.archive(archives / 'bad.tar')
            blocked('AMBIGUOUS')
            (archives / 'bad.tar').unlink()
            self.archive(archives / 'APP.tar', reference='example.test/api:1')
            self.archive(archives / r'worker:2 \ test.tar.gz', compressed=True, reference='example.test/worker:2')
            extra = base / 'unlisted'
            extra.write_text('unexpected')
            blocked('unlisted')
            extra.unlink()
            subprocess.run(command, cwd=root, check=True, env=dict(os.environ, SOURCE_DATE_EPOCH='1704153600'))
            self.assertEqual(original, (base / 'manifest.yaml').read_bytes())
            before = yaml.safe_load(original)
            after = yaml.safe_load((output / 'manifest.yaml').read_bytes())
            self.assertEqual(before['components'], BUILDER.components(base))
            self.assertEqual(after['components'], BUILDER.components(output))
            self.assertEqual('offline', after['bundleVersion'])
            self.assertEqual('2024-01-02T00:00:00Z', after['builtAt'])
            self.assertEqual(['example.test/api:1', 'example.test/app:1', 'example.test/worker:2'],
                             [entry['reference'] for entry in after['containerImages']])
            self.assertEqual(['0001.tar', '0002.tar', '0003.tar.gz'],
                             [Path(entry['archiveRef']).name for entry in after['containerImages']])
            for key, value in before.items():
                if key not in ('components', 'bundleVersion'):
                    self.assertEqual(value, after[key])
            self.assertTrue(all(item in after['components'] for item in before['components']))
            (base / 'catalog/service-catalog.yml').write_text('tampered')
            output.rename(root / 'saved')
            blocked('validation failed')

    def test_bundle_index_uses_config_identity_and_component_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'runtime/artifacts/app.tar'
            path.parent.mkdir(parents=True)
            image_id = self.archive(path)
            index = BUILDER.container_images(root, [('example.test/app:1', 'artifacts/app.tar')])
            self.assertEqual(index, [dict(reference='example.test/app:1', imageId=image_id,
                                         platform=dict(os='linux', architecture='amd64'),
                                         archiveRef='runtime/artifacts/app.tar')])
            self.assertNotEqual(image_id, BUILDER.digest_file(path))

    def test_bundle_index_accepts_compressed_docker_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'runtime/artifacts/app.tar.gz'
            path.parent.mkdir(parents=True)
            image_id = self.archive(path, compressed=True)
            index = BUILDER.container_images(root, [('example.test/app:1', 'artifacts/app.tar.gz')])
            self.assertEqual(index[0]['imageId'], image_id)
            self.assertEqual(index[0]['archiveRef'], 'runtime/artifacts/app.tar.gz')

    def test_cli_combines_image_list_and_single_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts = root / 'input/artifacts'
            artifacts.mkdir(parents=True)
            expected = {}
            for name in ('api', 'worker', 'extra'):
                reference = f'example.test/{name}:1'
                filename = f'{name} image.tar'
                self.archive(artifacts / filename, reference=reference)
                expected[reference] = f'runtime/artifacts/{filename}'
            image_list = root / 'images.txt'
            image_list.write_bytes(('  # applications\r\n\r\nexample.test/api:1 artifacts/api image.tar\r\n'
                                    'example.test/worker:1\tartifacts/worker image.tar').encode('utf-8-sig'))
            output = root / 'bundle'
            command = [sys.executable, BUILDER.__file__, '--runtime-input', str(root / 'input'),
                       '--output', str(output), '--bundle-version', 'test', '--platform', 'redos:8:x86_64',
                       '--application-images-file', str(image_list),
                       '--application-image', 'example.test/extra:1', 'artifacts/extra image.tar']
            subprocess.run(command, check=True, capture_output=True)
            manifest = yaml.safe_load((output / 'manifest.yaml').read_text())
            self.assertEqual(expected, {item['reference']: item['archiveRef'] for item in manifest['containerImages']})

    def test_image_list_reports_invalid_line_or_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'images.txt'
            with self.assertRaisesRegex(ValueError, 'cannot read application image list'):
                BUILDER.read_application_images(path)
            path.write_text('# images\nexample.test/app:1\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'images.txt:2: expected IMAGE RUNTIME_ARCHIVE'):
                BUILDER.read_application_images(path)

    def test_rejects_corrupt_layers_duplicate_members_and_unproven_digest_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'app.tar'
            for kwargs in [dict(corrupt=True), dict(duplicate=True)]:
                self.archive(path, **kwargs)
                with self.assertRaises(ValueError):
                    docker_save_image(path, 'example.test/app:1')
            self.archive(path)
            with self.assertRaisesRegex(ValueError, 'DIGEST_UNPROVEN'):
                docker_save_image(path, 'example.test/app@sha256:' + 'a' * 64)

    def test_index_rejects_conflicting_release_archives_and_path_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'runtime/artifacts').mkdir(parents=True)
            for name in ['a.tar', 'b.tar']:
                self.archive(root / 'runtime/artifacts' / name)
            with self.assertRaisesRegex(ValueError, 'AMBIGUOUS'):
                BUILDER.container_images(root, [('example.test/app:1', 'artifacts/a.tar'),
                                                ('example.test/app:1', 'artifacts/b.tar')])
            with self.assertRaisesRegex(ValueError, 'PATH_INVALID'):
                BUILDER.container_images(root, [('example.test/app:1', '../a.tar')])
