"""Determine the secret delivery barrier from Core's approved operation order."""
import re


_FILE = 'FILES'
_VAULT = 'VAULT'
_APPLICATIONS = {'APPLICATION_LIBRARIES_APPLY', 'APPLICATION_LIBRARIES_VERIFY', 'APPLICATION_LIBRARIES_POST_INSTALL'}
_APP_INPUTS = {'APPLICATION_SECRET', 'APPLICATION_REGISTRY_USERNAME', 'APPLICATION_REGISTRY_PASSWORD'}


def _candidate(allowed, candidates):
    if len(candidates) != 1 or not candidates <= allowed:
        raise ValueError('VAULT_APPLY_PROVIDER_AMBIGUOUS')
    return next(iter(candidates))


def plan_vault_apply(snapshot, manifest):
    """Return placements of consumers and Vault readiness gates without reordering.

    An existing Vault is checked before its first consumer. An installed Vault
    uses its approved verification action. PKCS#12 consumers need an explicit
    post-Vault PKI operation if the initial PKI operation precedes that gate.
    """
    vaults = {ref for ref, deployment in snapshot['serviceDeployments'].items()
              if deployment.get('serviceType') == 'vault'}
    if not vaults:
        return {'mode': _FILE, 'providers': {}}
    operations = manifest['operations']
    if not any(item['operation'] in ('SERVICE_APPLY', 'APPLICATION_LIBRARIES_APPLY', 'PKI_APPLY', 'PKI_STORES_APPLY') for item in operations):
        return {'mode': _VAULT, 'providers': {}}
    installed = {item['serviceDeployment'] for item in operations
                 if item['operation'] == 'SERVICE_APPLY' and item.get('serviceType') == 'vault'}
    verify_positions = {item['serviceDeployment']: index for index, item in enumerate(operations)
                        if item['operation'] == 'SERVICE_VERIFY' and item.get('serviceType') == 'vault'}
    routes = {}

    def add(requirement, provider, consumers):
        if not consumers:
            return
        route = routes.setdefault(provider, {'references': {}, 'gateAfter': None})
        if provider in installed:
            verified = verify_positions.get(provider)
            if verified is None or any(index <= verified for index in consumers):
                raise ValueError('VAULT_APPLY_CONSUMER_BEFORE_PROVIDER')
            route['gateAfter'] = operations[verified]['operationId']
        ref = requirement['requirementRef']
        if ref in route['references']:
            raise ValueError('VAULT_APPLY_REFERENCE_CONFLICT')
        route['references'][ref] = {
            'purpose': requirement['purpose'],
            'consumers': [operations[index]['operationId'] for index in consumers],
        }

    for requirement in manifest.get('runtimeSecretRequirements', []):
        purpose = requirement['purpose']
        if purpose == 'SERVICE_PASSWORD':
            consumers = [i for i, item in enumerate(operations) if
                         (item['operation'] in ('SERVICE_APPLY', 'SERVICE_VERIFY')
                          and item.get('serviceDeployment') == requirement['serviceDeployment'])
                         or item['operation'] in _APPLICATIONS]
        elif purpose == 'PKI_STORE_PASSWORD':
            stores = any(item['operationId'] == 'pki:stores' or item['operation'] == 'PKI_STORES_APPLY'
                         for item in operations)
            consumers = [i for i, item in enumerate(operations) if
                         item['operationId'] == 'pki:stores'
                         or item['operation'] == 'PKI_STORES_APPLY'
                         or (not stores and item['operation'] == 'PKI_APPLY')
                         or item['operation'] in {'PKI_REISSUE'} | _APPLICATIONS
                         or (item['operation'] in ('SERVICE_APPLY', 'SERVICE_VERIFY')
                             and item.get('serviceType') == 'kafka')]
        else:
            continue
        if consumers:
            add(requirement, _candidate(vaults, vaults), consumers)

    for requirement in manifest.get('applicationSecretRequirements', []):
        if requirement['purpose'] not in _APP_INPUTS or requirement.get('source') != 'RUNTIME_INPUT':
            continue
        consumers = [i for i, item in enumerate(operations) if item['operation'] in requirement['operations']]
        if not consumers:
            continue
        # Use the binding of this exact requirement. Looking at sibling slots
        # would give a shared or delegated input the wrong provider.
        provider = requirement.get('providerDeployment')
        add(requirement, _candidate(vaults, {provider} if provider else vaults), consumers)
    return {'mode': _VAULT, 'providers': routes}

def _trusted_candidates(provider, snapshot, configuration, pki):
    """Use only the resolved provider placement and locally owned PKI authorities."""
    topology = snapshot['topology']['resolved']['serviceDeployments'][provider]['members']
    resolved = configuration['services'][provider]
    base = resolved['configuration']['port']['value']
    plans = {item['id']: item for item in pki['requests']}
    counts = {}
    candidates = []
    for member_id, member in sorted(topology.items()):
        host = member['host']
        address = snapshot['hosts'][host]['ansibleHost']
        if not isinstance(address, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}', address):
            raise ValueError('VAULT_APPLY_ENDPOINT_INVALID')
        port = resolved['members'][member_id]['configuration'].get('port', {})
        index = counts.get(host, 0)
        counts[host] = index + 1
        effective_port = port['value'] if port.get('source') == 'MEMBER_OVERRIDE' else base + 2 * index
        if type(effective_port) is not int or not 1 <= effective_port <= 65535:
            raise ValueError('VAULT_APPLY_ENDPOINT_INVALID')
        authorities = {plans[item['requestId']]['authorityId'] for item in pki['materializationPlans']
                       if item['hostId'] == host and any(
                           consumer.get('deploymentId') == provider and consumer.get('memberId') == member_id
                           for consumer in plans[item['requestId']].get('consumers', []))}
        if len(authorities) != 1 or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', next(iter(authorities), '')):
            raise ValueError('VAULT_APPLY_TRUST_UNAVAILABLE')
        candidates.append(dict(endpoint='https://%s:%d' % (address, effective_port),
                               authorityId=next(iter(authorities))))
    if not 1 <= len(candidates) <= 16:
        raise ValueError('VAULT_APPLY_TRUST_UNAVAILABLE')
    return candidates


def attach_vault_apply(result, snapshot, configuration, pki, fingerprint):
    """Bind all barriers and any post-Vault PKI operation to the approved plan."""
    manifest = result.get('executionManifest')
    if not manifest:
        return
    vaults = {key for key, deployment in snapshot['serviceDeployments'].items()
              if deployment.get('serviceType') == 'vault'}
    if not vaults:
        return
    operations = manifest['operations']
    plan = result['deploymentPlan']
    pem_only = False
    if any(item['purpose'] == 'PKI_STORE_PASSWORD' for item in manifest['runtimeSecretRequirements']):
        fresh = [item for item in operations if item['operation'] == 'SERVICE_APPLY'
                 and item.get('serviceDeployment') in vaults]
        initial = next((item for item in operations if item['operationId'] == 'pki:apply'), None)
        if fresh and initial:
            provider = _candidate(vaults, vaults)
            gate = 'verify:' + provider
            if any(item['operation'] == 'PKI_REISSUE' for item in operations):
                raise ValueError('VAULT_APPLY_PKI_REISSUE_BEFORE_PROVIDER')
            gate_index = next((i for i, item in enumerate(operations) if item['operationId'] == gate), None)
            if gate_index is None:
                raise ValueError('VAULT_APPLY_CONSUMER_BEFORE_PROVIDER')
            phase = next(phase for phase in plan['phases'] if any(action['id'] == gate for action in phase['actions']))
            pki_action = next(action for row in plan['phases'] for action in row['actions'] if action['id'] == 'pki:apply')
            actions = phase['actions']
            position = next(i for i, action in enumerate(actions) if action['id'] == gate)
            operations.insert(gate_index + 1, dict(initial, operationId='pki:stores', phaseId=phase['id']))
            actions.insert(position + 1, dict(pki_action, id='pki:stores', dependsOn=[gate],
                                              summary='Материализовать PKCS#12 после готовности Vault'))
            pem_only = True
    routing = plan_vault_apply(snapshot, manifest)
    for provider, route in routing['providers'].items():
        route['trust'] = _trusted_candidates(provider, snapshot, configuration, pki)
        admin = next((item for item in manifest.get('applicationSecretRequirements', [])
                      if item['purpose'] == 'APPLICATION_VAULT_ADMIN_TOKEN' and item['providerDeployment'] == provider), None)
        route['adminReference'] = (admin['requirementRef'] if admin is not None
                                    and admin.get('source') == 'RUNTIME_INPUT' else '')
    manifest['vaultApply'] = dict(providers=routing['providers'], pemOnly=pem_only)
    value = fingerprint(dict(previous=manifest['planFingerprint'], vault=manifest['vaultApply'], phases=plan['phases']))
    manifest['planFingerprint'] = value
    plan['fingerprints']['plan'] = value
    plan['id'] = 'plan-' + value.split(':')[1][:24]
