from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                      'collections/ansible_collections/platform/core/plugins/module_utils'))
from vault_apply_routing import attach_vault_apply, plan_vault_apply
from project_validation import canonical_digest


def action(kind, identifier, **fields):
    return dict(operation=kind, operationId=identifier, **fields)


class VaultRoutingTests(unittest.TestCase):
    def test_vault_only_plan_keeps_volatile_custody_without_a_barrier(self):
        manifest = dict(operations=[action('SERVICE_APPLY', 'apply:vault', serviceDeployment='vault',
                                          serviceType='vault')],
                        runtimeSecretRequirements=[], planFingerprint=canonical_digest('initial'))
        plan = dict(phases=[], fingerprints={'plan': manifest['planFingerprint']})
        attach_vault_apply(dict(deploymentPlan=plan, executionManifest=manifest),
                           dict(serviceDeployments={'vault': {'serviceType': 'vault'}}),
                           None, None, canonical_digest)
        self.assertEqual({'providers': {}, 'pemOnly': False}, manifest['vaultApply'])

    def test_existing_vault_routes_application_secrets(self):
        project = dict(serviceDeployments={'primary': {'serviceType': 'vault'}})
        manifest = dict(operations=[action('APPLICATION_LIBRARIES_APPLY', 'applications:apply')],
                        applicationSecretRequirements=[
                            dict(purpose='APPLICATION_REGISTRY_PASSWORD', requirementRef='registry',
                                 operations=['APPLICATION_LIBRARIES_APPLY'], source='RUNTIME_INPUT')])
        self.assertEqual({'mode': 'VAULT', 'providers': {'primary': {
            'gateAfter': None, 'references': {'registry': {
                'purpose': 'APPLICATION_REGISTRY_PASSWORD', 'consumers': ['applications:apply']}}}}},
            plan_vault_apply(project, manifest))
        self.assertEqual({'mode': 'FILES', 'providers': {}},
                         plan_vault_apply(dict(serviceDeployments={}), manifest))

    def test_fresh_vault_uses_verify_and_preserves_service_order(self):
        project = dict(serviceDeployments={'primary': {'serviceType': 'vault'},
                                           'db': {'serviceType': 'postgresql'}})
        ops = [action('SERVICE_APPLY', 'apply:primary', serviceDeployment='primary', serviceType='vault'),
               action('SERVICE_VERIFY', 'verify:primary', serviceDeployment='primary', serviceType='vault'),
               action('SERVICE_APPLY', 'apply:db', serviceDeployment='db', serviceType='postgresql')]
        req = dict(purpose='SERVICE_PASSWORD', requirementRef='db-password', serviceDeployment='db')
        result = plan_vault_apply(project, dict(operations=ops, runtimeSecretRequirements=[req]))
        self.assertEqual('verify:primary', result['providers']['primary']['gateAfter'])
        self.assertEqual(['apply:db'], result['providers']['primary']['references']['db-password']['consumers'])
        self.assertEqual(['apply:primary', 'verify:primary', 'apply:db'], [operation['operationId'] for operation in ops])
        with self.assertRaisesRegex(ValueError, 'VAULT_APPLY_CONSUMER_BEFORE_PROVIDER'):
            plan_vault_apply(project, dict(operations=list(reversed(ops)), runtimeSecretRequirements=[req]))

    def test_two_vaults_require_bound_requirement(self):
        snapshot = dict(serviceDeployments={name: {'serviceType': 'vault'} for name in ('one', 'two')})
        requirement = dict(purpose='APPLICATION_SECRET', requirementRef='account',
                           operations=['APPLICATION_LIBRARIES_APPLY'], source='RUNTIME_INPUT')
        manifest = dict(operations=[action('APPLICATION_LIBRARIES_APPLY', 'applications:apply')],
                        applicationSecretRequirements=[requirement])
        with self.assertRaisesRegex(ValueError, 'VAULT_APPLY_PROVIDER_AMBIGUOUS'):
            plan_vault_apply(snapshot, manifest)
        requirement['providerDeployment'] = 'two'
        self.assertEqual({'two'}, set(plan_vault_apply(snapshot, manifest)['providers']))

    def test_pki_pem_stage_does_not_consume_store_password(self):
        project = dict(serviceDeployments={'primary': {'serviceType': 'vault'}})
        operations = [action('PKI_APPLY', 'pki:apply'),
                      action('SERVICE_APPLY', 'apply:primary', serviceDeployment='primary', serviceType='vault'),
                      action('SERVICE_VERIFY', 'verify:primary', serviceDeployment='primary', serviceType='vault')]
        req = dict(purpose='PKI_STORE_PASSWORD', requirementRef='pki-store-password')
        with self.assertRaisesRegex(ValueError, 'VAULT_APPLY_CONSUMER_BEFORE_PROVIDER'):
            plan_vault_apply(project, dict(operations=operations, runtimeSecretRequirements=[req]))
        operations.append(action('PKI_STORES_APPLY', 'pki:stores'))
        route = plan_vault_apply(project, dict(operations=operations, runtimeSecretRequirements=[req]))
        self.assertEqual(['pki:stores'], route['providers']['primary']['references']['pki-store-password']['consumers'])

    def test_pki_store_reference_reaches_kafka_apply_and_verify_after_vault(self):
        project = dict(serviceDeployments={'primary': {'serviceType': 'vault'}})
        operations = [
            action('PKI_APPLY', 'pki:apply'),
            action('SERVICE_APPLY', 'apply:primary', serviceDeployment='primary', serviceType='vault'),
            action('SERVICE_VERIFY', 'verify:primary', serviceDeployment='primary', serviceType='vault'),
            action('PKI_STORES_APPLY', 'pki:stores'),
            action('SERVICE_APPLY', 'apply:broker', serviceDeployment='broker', serviceType='kafka'),
            action('SERVICE_VERIFY', 'verify:broker', serviceDeployment='broker', serviceType='kafka'),
            action('SERVICE_APPLY', 'apply:cache', serviceDeployment='cache', serviceType='redis'),
        ]
        req = dict(purpose='PKI_STORE_PASSWORD', requirementRef='pki-store-password')
        route = plan_vault_apply(project, dict(operations=operations, runtimeSecretRequirements=[req]))
        self.assertEqual(['pki:stores', 'apply:broker', 'verify:broker'],
                         route['providers']['primary']['references']['pki-store-password']['consumers'])

    def test_approved_plan_preserves_service_order_and_pins_provider_authority(self):
        ops = [action('PKI_APPLY', 'pki:apply', phaseId='pki'),
               action('SERVICE_APPLY', 'apply:vault', phaseId='services', serviceType='vault', serviceDeployment='vault'),
               action('SERVICE_VERIFY', 'verify:vault', phaseId='services', serviceType='vault', serviceDeployment='vault'),
               action('SERVICE_APPLY', 'apply:kafka', phaseId='services', serviceType='kafka', serviceDeployment='kafka')]
        plan = dict(phases=[dict(id='pki', actions=[dict(id='pki:apply', type='PKI_APPLY')]),
            dict(id='services', actions=[dict(id=op['operationId'], type=op['operation']) for op in ops[1:]])],
            fingerprints={'plan': canonical_digest('before')})
        manifest = dict(operations=ops, planFingerprint=plan['fingerprints']['plan'],
                        runtimeSecretRequirements=[dict(requirementRef='pki-store-password', purpose='PKI_STORE_PASSWORD')])
        snapshot = dict(serviceDeployments={'vault': {'serviceType': 'vault'}},
                        hosts={'qa': {'ansibleHost': 'vault.qa.local'}},
                        topology={'resolved': {'serviceDeployments': {'vault': {'members': {'vault-1': {'host': 'qa'}}}}}})
        config = {'services': {'vault': {'configuration': {'port': {'value': 18200}},
                                        'members': {'vault-1': {'configuration': {}}}}}}
        pki = dict(requests=[dict(id='req', authorityId='qa-ca',
                                  consumers=[dict(deploymentId='vault', memberId='vault-1')])],
                   materializationPlans=[dict(hostId='qa', requestId='req')])
        attach_vault_apply(dict(deploymentPlan=plan, executionManifest=manifest), snapshot, config, pki, canonical_digest)
        self.assertEqual(['pki:apply', 'apply:vault', 'verify:vault', 'pki:stores', 'apply:kafka'],
                         [op['operationId'] for op in manifest['operations']])
        route = manifest['vaultApply']['providers']['vault']
        self.assertEqual([dict(endpoint='https://vault.qa.local:18200', authorityId='qa-ca')], route['trust'])
        self.assertEqual(['pki:stores', 'apply:kafka'], route['references']['pki-store-password']['consumers'])
        self.assertTrue(manifest['vaultApply']['pemOnly'])
        self.assertEqual(plan['fingerprints']['plan'], manifest['planFingerprint'])
