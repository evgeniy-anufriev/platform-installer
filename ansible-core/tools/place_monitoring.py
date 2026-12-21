"""Generate an explicit inventory from a three-tier monitoring placement selection."""
import argparse
from pathlib import Path

import yaml


def place(inventory, desired, selected):
    all_hosts = inventory["all"]["hosts"]
    targets = set(inventory["all"]["children"]["platform_targets"]["hosts"])
    if not selected or not set(selected).issubset(targets):
        raise ValueError("select at least one existing platform target for Prometheus")
    deployments = desired["serviceDeployments"]
    ids = {}
    for service in ("prometheus", "node-exporter", "cadvisor"):
        matches = [key for key, value in deployments.items() if value.get("serviceType") == service]
        if len(matches) != 1:
            raise ValueError(f"expected exactly one {service} deployment")
        ids[service] = matches[0]
    for host in sorted(targets):
        placements = all_hosts[host].setdefault("platform_deployments", {})
        runtime = any(deployments[key]["serviceType"] in {"docker", "podman"} for key in placements)
        for service, include in (("prometheus", host in selected), ("node-exporter", True), ("cadvisor", runtime)):
            if include:
                placements.setdefault(ids[service], {"hostEndpoint": True})
            else:
                placements.pop(ids[service], None)
    return inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--platform-vars", type=Path, required=True)
    parser.add_argument("--prometheus-host", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    inventory = yaml.safe_load(args.inventory.read_text(encoding="utf-8"))
    desired = yaml.safe_load(args.platform_vars.read_text(encoding="utf-8"))["platform_desired_state"]
    data = yaml.safe_dump(place(inventory, desired, args.prometheus_host), sort_keys=False)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(data)


if __name__ == "__main__":
    main()
