"""Check the inventory against the approved scope before any source play."""
from ansible_collections.platform.core.plugins.module_utils.service_integration_resolution import (
    integration_hosts, service_integration_relations,
)


def service_placement(desired, deployment, hosts, hostvars, verify):
    placements = {host: hostvars[host].get("platform_deployments", {}) for host in hosts}
    source = sorted(host for host, values in placements.items() if deployment in values)
    relations = service_integration_relations(
        desired, source_deployment_id=deployment, inventory_deployments=placements)
    providers = integration_hosts(relations[0], placements, verify) if relations else []
    return dict(source=source, providers=providers)


class FilterModule:
    def filters(self):
        return {"service_placement": service_placement}
