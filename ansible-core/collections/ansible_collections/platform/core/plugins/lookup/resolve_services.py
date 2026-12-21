"""Resolve public service settings once in a standalone Ansible placement play."""
import os
from pathlib import Path
import re

from ansible.errors import AnsibleError
from ansible.plugins.lookup import LookupBase

from ansible_collections.platform.core.plugins.action.project_snapshot import (
    ServiceInputs, infrastructure_state, resolve_service_endpoints, resolve_topology, service_configuration,
)
from ansible_collections.platform.core.plugins.module_utils.service_catalog import build_catalog
from ansible_collections.platform.core.plugins.module_utils.resolved_services import resolved_services


class LookupModule(ServiceInputs, LookupBase):
    def _load(self, path, required=True):
        if Path(path).resolve() != Path(path):
            raise ValueError("invalid package path")
        return super()._load(path, required)

    def _catalog(self, values, types):
        root = Path(__file__).resolve().parents[7]
        path = root / "catalog/service-catalog.yml"
        if "platform_service_catalog_path" in values or path.exists():
            path = Path(os.path.abspath(values.get("platform_service_catalog_path", path)))
            document = self._load(str(path))
            catalog = document.get("platform_service_catalog", document)
            if not types.issubset(catalog["definitions"]):
                raise ValueError("incomplete catalog")
            return self._repo_root(str(path), catalog), str(path), catalog

        # A source checkout has service packages but no published runtime catalog.
        sources = []
        for sid in sorted(types):
            package = root / "services" / sid
            for name in ("service.yml", "artifacts.yml"):
                if (package / name).resolve() != package / name:
                    raise ValueError("invalid package")
            sources.append((sid, package / "service.yml"))
        return str(root), str(path), build_catalog(root, sources, path)

    def run(self, terms, variables=None, **kwargs):
        stage = "inventory"
        try:
            hostvars = variables["hostvars"]
            common = hostvars["localhost"]
            desired = infrastructure_state(common["platform_desired_state"])
            deployments = desired["serviceDeployments"]
            types = {row["serviceType"] for row in deployments.values()}
            if not all(len(sid) <= 128 and re.fullmatch(r"[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)*", sid) for sid in types):
                raise ValueError("invalid service type")
            stage = "catalog and packages"
            root, path, catalog = self._catalog(common, types)
            for sid in types:
                fqcn = catalog["definitions"][sid]["roleEntrypoints"]["apply"]["fqcn"]
                if not re.fullmatch(r"\w+\.\w+\.\w+", fqcn):
                    raise ValueError("invalid role")
                ref = catalog["definitions"][sid].get("configurationSchema", {}).get("$ref")
                if ref:
                    schema = self._catalog_reference(root, path, ref)
                    if Path(root, "services", sid) not in Path(schema).parents:
                        raise ValueError("invalid schema")
            defaults, schemas, _ = self._service_inputs(root, path, catalog, types)
            targets = sorted(variables["groups"]["platform_targets"])
            placements = {h: hostvars[h].get("platform_deployments", {}) for h in targets}
            addresses = {h: {"ansible_host": hostvars[h].get("ansible_host", h)} for h in targets}
            stage = "topology"
            topology = resolve_topology({}, {}, targets, catalog, inventory_deployments_by_host=placements,
                                        ansible_desired_state=desired, inventory_host_addresses=addresses)
            if topology["status"] != "PASS":
                raise ValueError("invalid project topology")
            stage = "configuration"
            state, configuration = service_configuration(desired, topology, placements, targets, catalog, defaults, schemas)
            if configuration["status"] != "PASS":
                raise ValueError("invalid configuration")
            stage = "endpoints and public settings"
            endpoints = resolve_service_endpoints(state, catalog, configuration, placements)
            snapshot = {"serviceDeployments": deployments, "topology": {"placementsByHost": placements},
                        "hosts": {h: {"ansibleHost": row["ansible_host"]} for h, row in addresses.items()},
                        "endpoints": {"deployments": endpoints.get("endpoints", {})}}
            return [resolved_services(snapshot, catalog["definitions"], configuration, hostvars)]
        except Exception:
            raise AnsibleError("SERVICE_PROJECTION_INVALID: check " + stage) from None
