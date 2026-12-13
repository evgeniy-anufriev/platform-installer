#!/usr/bin/env python3
"""Compare alarm-view-service endpoint keys with the active Installer schema."""

import argparse
import json
from pathlib import Path
import tarfile

import yaml


DEFAULT_SCHEMA = Path(
    "/var/lib/platform-installer/runtime/current/contracts/"
    "application-libraries/v1alpha1/settings.schema.json"
)
DEFAULTS_MEMBER = (
    "application-packages/alarm-view-service/1.0.0/"
    "roles/application_alarm-view-service/defaults/main.yml"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="path to the cached project.tar")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA,
                        help="path to settings.schema.json (defaults to the active runtime)")
    args = parser.parse_args()

    source = "schema"
    try:
        schema = json.loads(args.schema.read_text(encoding="utf-8"))
        allowed = schema["$defs"]["settings"]["properties"]["endpoint"]["properties"]
        source = "archive member " + DEFAULTS_MEMBER
        with tarfile.open(args.archive) as archive:
            member = archive.getmember(DEFAULTS_MEMBER) if DEFAULTS_MEMBER in archive.getnames() else (
                archive.getmember("./" + DEFAULTS_MEMBER)
            )
            if not member.isfile():
                parser.exit(2, "Archive entry for application defaults is not a regular file.\n")
            with archive.extractfile(member) as stream:
                endpoint = yaml.safe_load(stream)["platform_application_definition"]["defaults"]["endpoint"]
        if not isinstance(endpoint, dict):
            parser.exit(2, "defaults.endpoint must be a mapping.\n")
    except KeyError as error:
        parser.exit(2, f"Missing required entry {error.args[0]!r} in {source}.\n")
    except (OSError, tarfile.TarError, ValueError, yaml.YAMLError, TypeError) as error:
        parser.exit(2, f"Could not read {source} ({type(error).__name__}).\n")

    extra = set(endpoint) - set(allowed)
    print("Archive keys:", sorted(map(ascii, endpoint)))
    print("Unknown keys:", sorted(map(ascii, extra)))
    return int(bool(extra))


if __name__ == "__main__":
    raise SystemExit(main())
