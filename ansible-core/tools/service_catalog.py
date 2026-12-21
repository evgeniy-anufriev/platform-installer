"""Keep command-line import paths compatible with the collection's catalog builder."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collections"))
from ansible_collections.platform.core.plugins.module_utils.service_catalog import (
    build_catalog, canonical_bytes, digest, expand_artifact_references, load_yaml, relocate_manifest_references,
)
