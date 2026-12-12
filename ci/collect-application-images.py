#!/usr/bin/env python3
"""Generate images.txt for build-offline-bundle from application package defaults."""

import argparse
from pathlib import Path
import re
import sys

import yaml


REGISTRIES = ("evoscada-docker.artifacts.tn.tngrp.ru", "evoscada-docker.artifact.stn.tngrp.ru")


def collect_images(root):
    manifests = sorted(root.glob("*/*/application.yml"))
    if not manifests:
        raise ValueError(f"{root}: no application packages found")
    for manifest in manifests:
        package = manifest.parent
        role = "application_" + package.parent.name
        source = package / "roles" / role / "defaults/main.yml"
        try:
            data = yaml.safe_load(source.read_text(encoding="utf-8-sig"))
            image = data["platform_application_definition"]["defaults"]["image"]
        except (KeyError, TypeError, yaml.YAMLError) as error:
            raise ValueError(f"{source}: cannot read platform_application_definition.defaults.image") from error
        if not isinstance(image, str) or not image or any(char.isspace() for char in image):
            raise ValueError(f"{source}: expected a literal image reference")
        yield source, image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="*", type=Path, help="application-packages directories")
    parser.add_argument("-o", "--output", type=Path, default=Path("images.txt"))
    parser.add_argument("--full", action="store_true", help="list original references including placeholders for inventory")
    args = parser.parse_args()
    examples = Path(__file__).resolve().parents[1] / "examples"
    roots = args.packages or sorted(examples.glob("*/application-packages"))
    images = set()
    comments = set()
    try:
        for root in roots:
            for source, image in collect_images(root):
                if args.full:
                    images.add(image)
                    continue
                if image.startswith("example.invalid/"):
                    comments.add(f"# Placeholder: {image}")
                    print(f"{source}: skipping placeholder {image}", file=sys.stderr)
                    continue
                host, slash, path = image.partition("/")
                if slash and host in REGISTRIES:
                    image = path
                elif slash and ("." in host or ":" in host or host == "localhost"):
                    raise ValueError(f"{source}: unexpected registry, use --full for inventory")
                if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", image):
                    raise ValueError(f"{source}: expected repository:tag")
                images.add(image)
        if not images:
            raise ValueError("no application images found")
        args.output.write_bytes(("\n".join(sorted(images) + sorted(comments)) + "\n").encode("utf-8"))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"{args.output}: {len(images)} unique images")


if __name__ == "__main__":
    main()
