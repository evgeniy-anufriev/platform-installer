"""Provider projection boundaries; target contacts and secret values excluded."""
import copy
import json
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '../..'))
for service in ('redis', 'clickhouse'):
    sys.path.insert(0, os.path.join(ROOT, 'services', service))
sys.path.insert(0, os.path.join(ROOT, 'ansible-core/collections/ansible_collections/platform/core/plugins/module_utils'))
from application_providers import project_providers, normalize_grants, identifier, normalize_redis_grants, normalize_clickhouse_grants, normalize_kafka_grants
from application_libraries import resolve_topics, resolve_tables, resolve_connection


class ApplicationProvidersTest(unittest.TestCase):
    def test_owner_creator_is_projected_separately_from_declared_roles(self):
        reader = self.accounts['postgres']
        reader.pop('databaseRef')
        reader.pop('grants')
        reader['databaseAccess'] = [{'databaseRef': 'db', 'privileges': ['SELECT']}]
        owner = copy.deepcopy(reader)
        owner['credentials']['username']['source']['value'] = 'database_owner'
        owner['databaseAccess'][0]['privileges'] = ['OWNER']
        library = self.snapshot['applicationLibraries']['libraries']['lib']
        instance = copy.deepcopy(library['instances']['gateway-lib'])
        instance['credentialRequirements'] = {'postgres': owner}
        library['instances']['owner-lib'] = instance
        self.rows.append(dict(self.rows[0], instanceId='owner-lib', settings={'accounts': {'postgres': owner}}))
        self.catalog['definitions']['postgresql']['capabilities'].append('service.postgresql.database-access')

        result = self.resolve()
        self.assertEqual('PASS', result['status'], result['findings'])
        provider = result['jobs'][0]
        access = provider['accounts'][0]['databaseAccess'][0]
        self.assertEqual([provider['databases'][0]['owner']], access['creatorRoles'])
        self.assertEqual('database_owner', access['ownerCreatorRole'])
        self.assertNotIn('ownerCreatorRole', provider['accounts'][1]['databaseAccess'][0])

    def test_restore_descriptor_is_bound_to_only_the_managed_database(self):
        restore = {'source': 'assets/keycloak-clean.dump', 'format': 'pg_custom', 'sha256': 'a' * 64}
        self.resources['db']['parameters']['restore_on_create'] = restore
        result = self.resolve()
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertTrue(result['libraryJobs'][0]['databases'])
        for job in result['libraryJobs'] + result['instanceJobs']:
            for database in job['databases']:
                if database['name'] == 'app':
                    self.assertEqual(restore, database['restoreOnCreate'])
                else:
                    self.assertNotIn('restoreOnCreate', database)

    def test_kafka_grants_resolve_only_same_provider_topics_and_explicit_groups(self):
        topics = {'events': {'deploymentRef': 'kafka', 'name': 'library-events'}}
        grants = normalize_kafka_grants([
            {'topicRef': 'events', 'operations': ['Write', 'Read']},
            {'resourceType': 'group', 'name': 'app-', 'patternType': 'prefixed', 'operations': ['Read']},
        ], topics, 'kafka')
        self.assertEqual('library-events', grants[0]['name'])
        self.assertEqual('prefixed', grants[1]['patternType'])
        internal = normalize_kafka_grants([{'resourceType': 'topic', 'name': 'replicator-', 'patternType': 'prefixed',
                                           'operations': ['Create', 'Read', 'Write']}], topics, 'kafka')
        self.assertEqual('replicator-', internal[0]['name'])
        for resource, operations in [('group', ['AlterConfigs']), ('cluster', ['All']), ('transactional-id', ['Create'])]:
            with self.assertRaisesRegex(ValueError, 'GRANTS_INVALID'):
                normalize_kafka_grants([{'resourceType': resource, 'name': 'kafka-cluster', 'operations': operations}], topics, 'kafka')
        with self.assertRaisesRegex(ValueError, 'GRANTS_INVALID'):
            normalize_kafka_grants([{'topicRef': 'events', 'operations': ['Read']}], topics, 'other')
        with self.assertRaisesRegex(ValueError, 'GRANTS_INVALID'):
            normalize_kafka_grants([{'resourceType': 'group', 'name': '*', 'operations': ['Invented']}], topics, 'kafka')
    def test_redis_key_references_produce_no_provider_data_jobs(self):
        self.accounts.clear()
        self.resources.clear()
        self.resources['dm-meta'] = dict(kind='redis.key', binding='pg', parameters={'name': 'qa-meta'})
        self.desired['serviceDeployments']['pg']['serviceType'] = 'redis'
        result = self.resolve()
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual([], result['jobs'])
        self.assertEqual([], result['libraryJobs'])
        self.assertEqual([], result['instanceJobs'])
        self.desired['serviceDeployments']['pg']['serviceType'] = 'postgresql'
        self.assertEqual('BLOCKED', self.resolve()['status'])

    def test_kafka_topics_share_the_library_barrier_and_conflict_check(self):
        self.resources.clear()
        self.accounts.clear()
        self.resources['events'] = dict(kind='kafka.topic', binding='pg', mode='existing', parameters={'name': 'qa.events'})
        self.desired['serviceDeployments']['pg'] = dict(serviceType='kafka', mode='kraft-standalone')
        members = {'broker': {'host': 'h1', 'roles': ['broker', 'controller']}}
        self.snapshot['topology']['resolved']['serviceDeployments']['pg']['members'] = members
        self.config['services']['pg']['configuration'] = {
            'listeners': {'state': 'RESOLVED', 'value': {'CLIENT': {'purpose': 'client', 'securityProtocol': 'PLAINTEXT', 'port': 9092}}}}
        self.catalog['definitions']['kafka'] = {'capabilities': ['service.kafka.topic']}
        library = self.snapshot['applicationLibraries']['libraries']['lib']
        library['topics'] = resolve_topics(self.resources, {'pg': {'deploymentRef': 'pg'}},
                                          {'serviceDeployments': {'pg': dict(self.desired['serviceDeployments']['pg'], members=members)}})
        result = self.resolve()
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual(1, len(result['libraryJobs']))
        self.assertEqual([], result['instanceJobs'])
        self.assertEqual(1, len(result['libraryJobs'][0]['topics']))
        # A resource-only library must not silently choose a security context.
        listeners = self.config['services']['pg']['configuration']['listeners']['value']
        listeners['SSL'] = {'purpose': 'client', 'securityProtocol': 'SSL', 'port': 9095}
        self.assertEqual('BLOCKED', self.resolve()['status'])
        for row in self.rows:
            row['connectionDefaults'] = {'kafka': {'connectionRef': 'SSL'}}
        explicit = self.resolve()
        self.assertEqual('PASS', explicit['status'], explicit['findings'])
        self.assertTrue(explicit['libraryJobs'][0]['candidates'][0]['tls'])
        for row in self.rows:
            row.pop('connectionDefaults')
        del listeners['SSL']
        self.resources['alias'] = copy.deepcopy(self.resources['events'])
        library['topics']['alias'] = dict(library['topics']['events'], resourceId='alias')
        self.assertEqual('PASS', self.resolve()['status'])
        library['topics']['alias']['partitions'] = 2
        self.assertEqual('APPLICATION_PROVIDER_NAME_CONFLICT', self.resolve()['findings'][0]['code'])

    def test_database_access_multi_database_and_removed_scope(self):
        self.resources['other'] = dict(kind='postgresql.database', binding='pg', parameters={'name':'reports'})
        self.catalog['definitions']['postgresql']['capabilities'].append('service.postgresql.database-access')
        account = self.accounts['postgres']
        del account['databaseRef']
        del account['grants']
        account['databaseAccess'] = [{'databaseRef':'db','privileges':['INSERT','SELECT','UPDATE','DELETE','CREATE']},
                                     {'databaseRef':'other','privileges':['SELECT']}]
        result = self.resolve()
        self.assertEqual('PASS', result['status'],result['findings'])
        job = result['instanceJobs'][0]
        self.assertEqual(['CREATE','DELETE','INSERT','SELECT','UPDATE'], job['accounts'][0]['databaseAccess'][0]['privileges'])
        self.assertEqual(1,len(job['accounts']))
        self.assertEqual({'app','reports'},{row['database'] for row in job['loginAccounts']})
        account['databaseAccess'] = []
        result = self.resolve()
        self.assertEqual('PASS',result['status'],result['findings'])
        self.assertEqual({'app','reports'},{db['name'] for db in result['instanceJobs'][0]['databases']})
        self.assertTrue(all(len(db['accounts'])==1 for db in result['instanceJobs'][0]['databases']))

    def test_database_access_conflicts_fail_closed(self):
        self.catalog['definitions']['postgresql']['capabilities'].append('service.postgresql.database-access')
        account = self.accounts['postgres']
        account['databaseAccess'] = [{'databaseRef':'db','privileges':['SELECT']}]
        self.assertEqual('BLOCKED',self.resolve()['status'])  # legacy policy is not broadened silently
        del account['databaseRef']; del account['grants']
        for entries in ([{'databaseRef':'missing','privileges':['SELECT']}],
                        [{'databaseRef':'db','privileges':['TRUNCATE']}],
                        [{'databaseRef':'db','privileges':['SELECT'],'additionalCreatorRoles':['postgres']}],
                        [{'databaseRef':'db','privileges':['SELECT']}]*2):
            account['databaseAccess']=entries
            self.assertEqual('BLOCKED',self.resolve()['status'])

    def setUp(self):
        self.resources = {'db': {'kind': 'postgresql.database', 'binding': 'pg', 'parameters': {'name': 'app'}},
                          'schema': {'kind': 'postgresql.schema', 'binding': 'pg', 'databaseRef': 'db', 'parameters': {'name': 'api'}}}
        self.accounts = {'postgres': {'mode': 'managed', 'databaseRef': 'db', 'credentials': {
            'username': {'source': {'kind': 'literal', 'value': 'gateway-lib'}},
            'password': {'source': {'kind': 'runtime_secret_ref', 'ref': 'app-password'}}},
            'grants': [{'schema': 'api', 'privileges': ['USAGE']}]}}
        self.rows = [dict(libraryId='lib', instanceId='gateway-lib', hostId=h, resources=self.resources,
                          bindings={'pg': {'deploymentRef': 'pg'}}, connectionDefaults={}, settings={'accounts': self.accounts}) for h in ('h1', 'h2')]
        self.snapshot = {'project': {'id': 'qa'}, 'hosts': {'h1': {'ansibleHost': '192.0.2.1'}},
                         'topology': {'resolved': {'serviceDeployments': {'pg': {'members': {'data': {'host': 'h1', 'roles': ['database']}}}}}},
                         'applicationLibraries': {'status': 'PASS', 'libraries': {'lib': {'resources': self.resources,
                         'instances': {'gateway-lib': {'connections': {'postgres': {'serviceType': 'postgresql', 'deploymentRef': 'pg'}},
                                                      'credentialRequirements': self.accounts}}}}}}
        self.desired = {'serviceDeployments': {'pg': {'serviceType': 'postgresql', 'mode': 'standalone'}}}
        self.config = {'services': {'pg': {'configuration': {'port': {'state': 'RESOLVED', 'value': 5432}}}}}
        self.catalog = {'definitions': {'postgresql': {'capabilities': ['service.postgresql.' + s for s in ('client', 'database', 'schema', 'account')]}}}

    def resolve(self):
        return project_providers(self.rows, self.snapshot, self.config, self.desired, self.catalog)

    def test_deduplicates_hosts_and_has_no_secret_values(self):
        result = self.resolve()
        self.assertEqual('PASS', result['status'])
        self.assertEqual(1, len(result['jobs']))
        job = result['jobs'][0]
        self.assertEqual(1, len(job['databases']))
        self.assertEqual(1, len(job['accounts']))
        self.assertEqual('app-password', job['accounts'][0]['passwordRef'])
        self.assertEqual(['USAGE'], job['accounts'][0]['grants'][0]['privileges'])
        self.assertTrue(job['databases'][0]['owner'].startswith('pla_'))
        self.assertEqual(1, len(result['libraryJobs']))
        self.assertEqual([], result['libraryJobs'][0]['accounts'])
        self.assertEqual([], result['libraryJobs'][0]['databases'][0]['accounts'])
        self.assertEqual(1, len(result['instanceJobs']))
        self.assertEqual('gateway-lib', result['instanceJobs'][0]['instanceId'])

    def test_two_libraries_two_placements_keep_one_hook_per_provider_scope(self):
        """Two Docker placements must not duplicate the two library account hooks."""
        applications = self.snapshot['applicationLibraries']['libraries']
        applications.clear()
        rows = []
        desired = {'serviceDeployments': {}}
        placements = {'h1': '192.0.2.1', 'h2': '192.0.2.2'}
        for library_id, provider_id, host in [('sdku', 'redis-sdku', 'h1'), ('cspa', 'redis-cspa', 'h2')]:
            account_id = 'redis'
            instance_id = 'gateway-' + library_id
            account = {'mode': 'managed', 'credentials': {
                'username': {'source': {'kind': 'literal', 'value': 'gateway_' + library_id}},
                'password': {'source': {'kind': 'runtime_secret_ref', 'ref': library_id + '-redis-password'}}},
                'grants': {'commands': ['ping', 'get'], 'keys': [library_id + ':*']}}
            connection = {'serviceType': 'redis', 'deploymentRef': provider_id}
            applications[library_id] = {'resources': {}, 'instances': {instance_id: {
                'connections': {account_id: connection}, 'credentialRequirements': {account_id: account}}}}
            for placement_host in ('h1', 'h2'):
                rows.append(dict(libraryId=library_id, instanceId=instance_id, hostId=placement_host,
                                 resources={}, bindings={'redis': {'deploymentRef': provider_id}}, connectionDefaults={},
                                 settings={'accounts': {account_id: account}}))
            desired['serviceDeployments'][provider_id] = {'serviceType': 'redis', 'mode': 'standalone'}
        self.snapshot['applicationLibraries']['status'] = 'PASS'
        self.snapshot['hosts'].update({host: {'ansibleHost': address} for host, address in placements.items()})
        self.snapshot['topology']['resolved']['serviceDeployments'] = {
            provider: {'members': {'member': {'host': host, 'roles': ['redis']}}}
            for provider, host in [('redis-sdku', 'h1'), ('redis-cspa', 'h2')]}
        self.config['services'] = {provider: {'configuration': {
            'redisPort': {'state': 'RESOLVED', 'value': 6379}, 'sentinelPort': {'state': 'RESOLVED', 'value': 26379}}}
                                   for provider in ('redis-sdku', 'redis-cspa')}
        self.catalog['definitions']['redis'] = {'capabilities': ['service.redis.account']}

        result = project_providers(rows, self.snapshot, self.config, desired, self.catalog)
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual({'redis-sdku', 'redis-cspa'}, {job['providerId'] for job in result['jobs']})
        self.assertEqual(2, len(result['instanceJobs']))
        self.assertEqual({'sdku', 'cspa'}, {job['libraryId'] for job in result['instanceJobs']})
        self.assertEqual({'gateway-sdku', 'gateway-cspa'}, {job['instanceId'] for job in result['instanceJobs']})
        self.assertEqual(1, sum(account['libraryId'] == 'sdku' for job in result['instanceJobs'] for account in job['accounts']))
        self.assertEqual(1, sum(account['libraryId'] == 'cspa' for job in result['instanceJobs'] for account in job['accounts']))
        self.assertEqual({'h1', 'h2'}, {candidate['hostId'] for job in result['jobs'] for candidate in job['candidates']})
        self.assertEqual({'redis-sdku': {'sdku'}, 'redis-cspa': {'cspa'}}, {
            job['providerId']: {account['libraryId'] for account in job['accounts']} for job in result['jobs']})

    def test_conflicting_host_resources_bindings_and_accounts_block(self):
        for field in ('resources', 'bindings', 'settings'):
            with self.subTest(field=field):
                rows = copy.deepcopy(self.rows)
                rows[1][field] = {}
                result = project_providers(rows, self.snapshot, self.config, self.desired, self.catalog)
                self.assertEqual('BLOCKED', result['status'])
                self.assertEqual([], result['jobs'])

    def test_capability_and_deferred_modes_fail_closed(self):
        self.catalog['definitions']['postgresql']['capabilities'] = ['service.postgresql.client']
        self.assertEqual('BLOCKED', self.resolve()['status'])
        self.catalog['definitions']['postgresql']['capabilities'] += ['service.postgresql.' + s for s in ('database', 'schema', 'account')]
        self.desired['serviceDeployments']['pg']['mode'] = 'patroni'
        self.assertEqual('BLOCKED', self.resolve()['status'])

    def test_ha_candidates_exclude_monitor(self):
        self.desired['serviceDeployments']['pg']['mode'] = 'pg_auto_failover'
        self.snapshot['topology']['resolved']['serviceDeployments']['pg']['members'] = {
            'monitor': {'host': 'h1', 'roles': ['monitor']},
            'data1': {'host': 'h1', 'roles': ['database']}, 'data2': {'host': 'h2', 'roles': ['database']}}
        self.snapshot['hosts']['h2'] = {'ansibleHost': '192.0.2.2'}
        self.assertEqual(['data1', 'data2'], [c['memberId'] for c in self.resolve()['jobs'][0]['candidates']])

    def test_password_sources_and_missing_database_ref_block(self):
        self.accounts['postgres']['credentials']['password']['source'] = {'kind': 'generated'}
        self.assertEqual('APPLICATION_PROVIDER_GENERATED_PASSWORD_SCOPE_INVALID', self.resolve()['findings'][0]['code'])
        instance = self.snapshot['applicationLibraries']['libraries']['lib']['instances']['gateway-lib']
        instance['agentRequired'] = True
        generated = self.resolve()
        self.assertEqual('PASS', generated['status'], generated['findings'])
        self.assertTrue(generated['jobs'][0]['accounts'][0]['passwordRef'].startswith('pla-generated-'))
        self.accounts['postgres']['credentials']['password']['source'] = {'kind': 'runtime_secret_ref', 'ref': 'app-password'}
        self.accounts['postgres']['databaseRef'] = 'missing'
        self.assertEqual('BLOCKED', self.resolve()['status'])

    def test_resources_without_accounts_and_no_actions(self):
        self.accounts.clear()
        self.assertEqual([], self.resolve()['jobs'][0]['accounts'])
        self.resources.clear()
        self.assertEqual([], self.resolve()['jobs'])

    def test_managed_account_in_existing_database_blocks(self):
        self.resources['db']['mode'] = 'existing'
        self.resources['schema']['mode'] = 'existing'
        self.assertEqual('BLOCKED', self.resolve()['status'])

    def test_name_conflict_between_libraries_blocks(self):
        library = copy.deepcopy(self.snapshot['applicationLibraries']['libraries']['lib'])
        self.snapshot['applicationLibraries']['libraries']['other'] = library
        self.rows.append(dict(self.rows[0], libraryId='other'))
        self.assertEqual('APPLICATION_PROVIDER_NAME_CONFLICT', self.resolve()['findings'][0]['code'])

    def test_explicit_privilege_types_and_merge(self):
        values = [{'schema': 'api', 'tables': ['events'], 'privileges': ['SELECT']},
                  {'schema': 'api', 'tables': ['events'], 'privileges': ['INSERT', 'SELECT']}]
        self.assertEqual(['INSERT', 'SELECT'], normalize_grants(values)[0]['privileges'])
        for grant in ({'schema': 'api', 'privileges': ['CREATE']}, {'schema': 'api', 'tables': ['*'], 'privileges': ['SELECT']},
                      {'schema': 'api', 'tables': ['t'], 'sequences': ['s'], 'privileges': ['SELECT']},
                      {'schema': 'api', 'sql': 'anything', 'privileges': ['USAGE']}):
            with self.subTest(grant=grant), self.assertRaises(ValueError):
                normalize_grants([grant])

    def test_identifiers_fail_without_truncation(self):
        self.assertEqual('gateway-lib', identifier('gateway-lib', True))
        self.assertEqual('tn-scada-alarms', identifier('tn-scada-alarms', database=True))
        with self.assertRaises(ValueError):
            identifier('tn-scada-alarms')
        for name in ('postgres', 'pg_authid', 'template0', 'x' * 64, 'x;drop role y', 'api"'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                identifier(name)
            with self.subTest(database=name), self.assertRaises(ValueError):
                identifier(name, database=True)

    def test_redis_acl_typed_grants_and_operator_selected_commands(self):
        result = normalize_redis_grants({'commands': ['set', 'ping', 'ping'], 'keys': ['sdku:*']})
        self.assertEqual({'commands': ['set', 'ping', 'ping'], 'keys': ['sdku:*'], 'channels': []}, result)
        commands = ['acl', 'config|set', 'flushall', 'flushdb', 'shutdown', 'module', 'debug',
                    'replicaof', 'slaveof', 'sentinel', 'sentinel|get-master-addr-by-name', 'sentinel|master',
                    'sentinel|monitor', 'sentinel|set', 'sentinel|reset', 'sentinel|failover', 'futurecommand']
        self.assertEqual(commands, normalize_redis_grants({'commands': commands})['commands'])
        self.assertEqual(['@all'], normalize_redis_grants({'commands': ['@all']})['commands'])
        rules = ['+@all', '-@admin', '+config|get', '-@all', '+@read', '+@read']
        self.assertEqual(rules, normalize_redis_grants({'commands': rules})['commands'])
        self.assertEqual(['+switch-master'], normalize_redis_grants(
            {'commands': ['subscribe'], 'keys': ['~literal:*'], 'channels': ['+switch-master']})['channels'])
        for value in [{'commands': ['+@all -@admin']}, {'commands': ['config set']},
                      {'commands': ['ping'], 'keys': ['safe:* +@all']}, {'commands': []}, []]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_redis_grants(value)

    def test_clickhouse_explicit_scopes_and_no_global_privileges(self):
        databases = {'analytics': {'providerId': 'ch', 'name': 'sdku'}}
        grants = [{'databaseRef': 'analytics', 'tables': ['events'], 'privileges': ['SELECT']},
                  {'databaseRef': 'analytics', 'tables': ['events'], 'privileges': ['INSERT']}]
        self.assertEqual([{'database': 'sdku', 'table': 'events', 'privileges': ['INSERT', 'SELECT']}],
                         normalize_clickhouse_grants(grants, databases, 'ch'))
        self.assertEqual([{'database': 'sdku', 'table': '*', 'privileges': ['CREATE TABLE', 'INSERT', 'SELECT']}],
                         normalize_clickhouse_grants([dict(grants[0], tables=['*'],
                             privileges=['SELECT', 'INSERT', 'CREATE TABLE'])], databases, 'ch'))
        for value in [dict(grants[0], privileges=['ALL']), dict(grants[0], databaseRef='foreign'),
                      dict(grants[0], tables=['events;DROP']), dict(grants[0], sql='GRANT ALL')]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_clickhouse_grants([value], databases, 'ch')

    def test_redis_and_sentinel_one_instance_job_distinct_listener_accounts(self):
        self.resources.clear()
        self.accounts.clear()
        for alias in ('redis', 'sentinel'):
            self.accounts[alias] = {'mode': 'managed', 'credentials': {
                'username': {'source': {'kind': 'literal', 'value': 'gateway-lib'}},
                'password': {'source': {'kind': 'runtime_secret_ref', 'ref': alias + '-password'}}},
                'grants': {'commands': ['ping']}}
        self.desired['serviceDeployments']['pg'] = {'serviceType': 'redis', 'mode': 'sentinel-ha'}
        self.snapshot['topology']['resolved']['serviceDeployments']['pg']['members'] = {
            'r-1': {'host': 'h1', 'roles': ['redis']}, 'r-2': {'host': 'h1', 'roles': ['redis', 'sentinel']}}
        instance = self.snapshot['applicationLibraries']['libraries']['lib']['instances']['gateway-lib']
        instance['connections'] = {alias: {'serviceType': 'redis', 'deploymentRef': 'pg', 'connectionRef':
                                  'client' if alias == 'redis' else 'sentinel', 'targets': [{'memberId': alias}]} for alias in self.accounts}
        self.config['services']['pg']['configuration'] = {key: {'state': 'RESOLVED', 'value': value}
                                                        for key, value in [('redisPort', 6379), ('sentinelPort', 26379)]}
        self.catalog['definitions']['redis'] = {'capabilities': ['service.redis.account', 'service.redis.sentinel.account']}
        result = self.resolve()
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual([], result['libraryJobs'])
        self.assertEqual(1, len(result['instanceJobs']))
        self.assertEqual(2, len(result['instanceJobs'][0]['accounts']))
        self.catalog['definitions']['redis']['capabilities'].remove('service.redis.sentinel.account')
        self.assertEqual('BLOCKED', self.resolve()['status'])

    def test_clickhouse_database_library_barrier_and_instance_scope(self):
        self.resources.clear()
        self.resources['db'] = {'kind': 'clickhouse.database', 'binding': 'pg', 'parameters': {'name': 'analytics'}}
        self.accounts['postgres']['grants'] = [{'databaseRef': 'db', 'tables': ['events'], 'privileges': ['SELECT']}]
        self.desired['serviceDeployments']['pg'] = {'serviceType': 'clickhouse', 'mode': 'standalone'}
        self.snapshot['topology']['resolved']['serviceDeployments']['pg']['members']['data']['roles'] = ['server']
        self.snapshot['applicationLibraries']['libraries']['lib']['instances']['gateway-lib']['connections']['postgres']['serviceType'] = 'clickhouse'
        self.config['services']['pg']['configuration']['port']['value'] = 8443
        self.config['services']['pg']['configuration']['nativePort'] = {'state': 'RESOLVED', 'value': 9440}
        self.catalog['definitions']['clickhouse'] = {'capabilities': ['service.clickhouse.database', 'service.clickhouse.account']}
        result = self.resolve()
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual(1, len(result['libraryJobs']))
        self.assertEqual(1, len(result['instanceJobs']))
        self.assertEqual([], result['libraryJobs'][0]['accounts'])
        self.assertEqual([], result['libraryJobs'][0]['libraries'])
        self.assertEqual('analytics', result['instanceJobs'][0]['accounts'][0]['grants'][0]['database'])
        # Every selected database gets tables, including existing databases with
        # no account/application connection referring to them.
        original_accounts = copy.deepcopy(self.accounts)
        self.accounts.clear()
        self.resources['external'] = dict(kind='clickhouse.database', binding='pg', mode='existing', parameters={'name': 'external'})
        library = self.snapshot['applicationLibraries']['libraries']['lib']
        library['resourceDefaults'] = {'clickhouse': {'tables': {
            'records': dict(engine='MergeTree', columns=[dict(name='systemId', type='UInt32')], order_by='systemId'),
            'alarm_message': dict(engine='ReplacingMergeTree', columns=[dict(name='id', type='UUID')], order_by='id')}}}
        self.catalog['definitions']['clickhouse']['capabilities'].append('service.clickhouse.table')
        for mode in ('standalone', 'raft-ha'):
            self.desired['serviceDeployments']['pg']['mode'] = mode
            library['tables'] = resolve_tables(self.resources, self.rows[0]['bindings'], self.desired, library['resourceDefaults'], self.catalog, self.snapshot['project']['id'])
            result = self.resolve()
            self.assertEqual('PASS', result['status'], result['findings'])
            self.assertEqual([], result['instanceJobs'])
            dbs = result['libraryJobs'][0]['databases']
            self.assertTrue(all(len(db['tables']) == 2 for db in dbs))
            self.assertEqual('ReplicatedMergeTree' if mode == 'raft-ha' else 'MergeTree', dbs[0]['tables'][1]['engine'])
            self.assertNotEqual(dbs[0]['tables'][0]['replicationPath'], dbs[1]['tables'][0]['replicationPath'])
        self.resources['db']['mode'] = 'existing'
        other = copy.deepcopy(library)
        other['resourceDefaults']['clickhouse']['tables']['records']['settings'] = {'index_granularity': 4096}
        other['tables'] = resolve_tables(self.resources, self.rows[0]['bindings'], self.desired, other['resourceDefaults'], self.catalog, self.snapshot['project']['id'])
        self.snapshot['applicationLibraries']['libraries']['other'] = other
        count = len(self.rows)
        self.rows.extend(dict(copy.deepcopy(row), libraryId='other') for row in self.rows[:count])
        self.assertEqual('APPLICATION_PROVIDER_NAME_CONFLICT', self.resolve()['findings'][0]['code'])
        del self.rows[count:]
        del self.snapshot['applicationLibraries']['libraries']['other']
        self.resources['db'].pop('mode')
        self.catalog['definitions']['clickhouse']['capabilities'].remove('service.clickhouse.table')
        with self.assertRaisesRegex(ValueError, 'APPLICATION_TABLE_CAPABILITY_UNSUPPORTED'):
            resolve_tables(self.resources, self.rows[0]['bindings'], self.desired, library['resourceDefaults'], self.catalog, self.snapshot['project']['id'])
        self.accounts.update(original_accounts)
        library.pop('resourceDefaults')
        library.pop('tables')
        self.desired['serviceDeployments']['pg']['mode'] = 'standalone'
        self.resources['retired'] = {'kind': 'clickhouse.database', 'binding': 'pg', 'parameters': {'name': 'archive'}}
        self.resources['external'] = {'kind': 'clickhouse.database', 'binding': 'pg', 'mode':'existing', 'parameters': {'name': 'external'}}
        self.accounts['postgres']['grants'] = []
        result = self.resolve()
        self.assertEqual('PASS',result['status'],result['findings'])
        self.assertEqual({'analytics','archive'}, {db['name'] for db in result['instanceJobs'][0]['databases']})
        self.assertEqual([],result['instanceJobs'][0]['accounts'][0]['grants'])


class KafkaAdminSelectionTest(unittest.TestCase):
    def test_aggregated_jobs_keep_only_install_libraries(self):
        inputs = self.fixture(accounts=False)
        inputs[1]['applicationExecutionScope'] = {'installLibraries': ['a']}
        result = project_providers(*inputs)
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual({'a-events'}, {topic['name'] for job in result['jobs'] for topic in job['topics']})
        self.assertEqual([topic for job in result['jobs'] for topic in job['topics']],
                         [topic for job in result['libraryJobs'] for topic in job['topics']])

    def fixture(self, sasl_first=False, mode='managed', accounts=True):
        ref = 'kafka-main'
        listeners = {
            'INTERNAL': dict(purpose='interBroker', securityProtocol='SSL', port=9094),
            'CONTROLLER': dict(purpose='controller', securityProtocol='SSL', port=9093),
            'CLIENT_SSL': dict(purpose='client', securityProtocol='SSL', port=9095),
            'SASL_SSL': dict(purpose='client', securityProtocol='SASL_SSL', port=9096)}
        resolved = lambda value: dict(state='RESOLVED', value=value)
        configuration = {'services': {ref: {'configuration': {
            'listeners': resolved(listeners), 'tlsProfile': resolved('infra'),
            'adminCredential': resolved(dict(passwordSecretRef='runtime:kafka-admin-password'))}}}}
        desired = {'serviceDeployments': {ref: dict(serviceType='kafka', mode='kraft-standalone')}}
        catalog = {'definitions': {'kafka': {'capabilities': ['service.kafka.topic', 'service.kafka.account'],
            'configuration': {'settings': {'adminCredential': {'x-runtimeSecretDeploymentBound': True,
                'ui': {'x-runtimeSecretRequirement': {'requirementRef': 'kafka-admin-password', 'purpose': 'SERVICE_PASSWORD'}}}}}}}}
        members = {'member': dict(host='h1', roles=['broker', 'controller'])}
        snapshot = dict(project={'id': 'qa'}, hosts={'h1': {'ansibleHost': '192.0.2.1'}},
            topology={'resolved': {'serviceDeployments': {ref: {'members': members}}}},
            applicationLibraries={'status': 'PASS', 'libraries': {}})
        materialized = {'serviceDeployments': {ref: dict(desired['serviceDeployments'][ref], members=members)}}
        rows = []
        for index, library_id in enumerate(('a', 'b')):
            selector = 'SASL_SSL' if (index == 0) == sasl_first else 'CLIENT_SSL'
            resources = {'events': dict(kind='kafka.topic', binding='messaging', parameters={'name': library_id + '-events'})}
            topics = {'events': dict(resourceId='events', deploymentRef=ref, name=library_id + '-events',
                                    mode='managed', partitions=1, replicationFactor=1, config={})}
            credentials = {}
            if selector == 'SASL_SSL' and accounts:
                credentials['kafka'] = dict(mode=mode, credentials={
                    'username': {'source': dict(kind='literal', value='app_' + library_id)},
                    'password': {'source': dict(kind='runtime_secret_ref', ref='app-' + library_id + '-password')}},
                    grants=[dict(topicRef='events', operations=['Read', 'Write'])])
            connection = resolve_connection(ref, {'purpose': 'client'}, selector, materialized, configuration, catalog, snapshot['hosts'])
            snapshot['applicationLibraries']['libraries'][library_id] = dict(resources=resources, topics=topics,
                instances={'app-' + library_id: dict(connections={'kafka': connection}, credentialRequirements=credentials)})
            rows.append(dict(libraryId=library_id, instanceId='app-' + library_id, hostId='h1', resources=resources,
                             bindings={'messaging': {'deploymentRef': ref}},
                             connectionDefaults={'kafka': {'connectionRef': selector}}, settings={'accounts': credentials}))
        return rows, snapshot, configuration, desired, catalog

    def test_mixed_library_orders_and_account_modes_use_the_same_admin_transport(self):
        admin_connections = []
        for sasl_first in (False, True):
            for mode in ('managed', 'existing'):
                with self.subTest(sasl_first=sasl_first, mode=mode):
                    inputs = self.fixture(sasl_first, mode)
                    result = project_providers(*inputs)
                    self.assertEqual('PASS', result['status'], result['findings'])
                    self.assertEqual(2, len(result['libraryJobs']))
                    self.assertEqual(1, len(result['instanceJobs']))
                    job = result['instanceJobs'][0]
                    admin_connections.append((job['adminCandidates'], job['adminPasswordRef']))
                    self.assertEqual('SASL_SSL', job['adminCandidates'][0]['securityProtocol'])
                    self.assertEqual(9096, job['adminCandidates'][0]['port'])
                    self.assertEqual(mode, job['accounts'][0]['mode'])
                    self.assertEqual(9096, job['accounts'][0]['candidates'][0]['port'])
                    clients = [library['instances']['app-' + name]['connections']['kafka']['targets'][0]['port']
                               for name, library in inputs[1]['applicationLibraries']['libraries'].items()]
                    self.assertEqual([9096, 9095] if sasl_first else [9095, 9096], clients)
        self.assertTrue(all(value == admin_connections[0] for value in admin_connections))

    def test_topic_only_legacy_scope_does_not_require_an_admin_connection(self):
        inputs = self.fixture(accounts=False)
        for row in inputs[0]:
            row['connectionDefaults']['kafka']['connectionRef'] = 'CLIENT_SSL'
        result = project_providers(*inputs)
        self.assertEqual('PASS', result['status'], result['findings'])
        self.assertEqual([], result['instanceJobs'])
        self.assertEqual(2, len(result['libraryJobs']))
        self.assertNotIn('adminCandidates', result['jobs'][0])
        self.assertNotIn('adminPasswordRef', result['jobs'][0])

    def test_kafka_account_findings_name_the_slot_and_field(self):
        cases = (
            ('{{ application_instance_id }}', 'USERNAME_TEMPLATE_UNRESOLVED'),
            ('app A', 'USERNAME_FORMAT_INVALID'),
            ('pg_test', 'USERNAME_RESERVED'),
            ('admin', 'USERNAME_RESERVED'),
            ('provider_admin', 'USERNAME_ADMIN_CONFLICT'),
            (None, 'GRANTS_INVALID'),
        )
        for username, reason in cases:
            with self.subTest(reason=reason, username=username):
                inputs = self.fixture(sasl_first=True)
                settings = inputs[2]['services']['kafka-main']['configuration']
                settings['adminSuperuser'] = {'value': {'username': 'provider_admin'}}
                instance = inputs[1]['applicationLibraries']['libraries']['a']['instances']['app-a']
                instance['slotId'] = 'app'
                account = instance['credentialRequirements']['kafka']
                if username is not None:
                    account['credentials']['username']['source']['value'] = username
                    suffix = 'credentials.username'
                else:
                    account['grants'][0]['topicRef'] = 'missing'
                    suffix = 'grants'
                finding = project_providers(*inputs)['findings'][0]
                self.assertEqual('APPLICATION_PROVIDER_' + reason, finding['code'])
                self.assertEqual('applicationLibraryDeployments.a.applications.app.accounts.kafka.' + suffix,
                                 finding['field'])

    def test_accounts_require_one_unambiguous_service_admin_listener(self):
        inputs = self.fixture()
        listeners = inputs[2]['services']['kafka-main']['configuration']['listeners']['value']
        listeners['ANOTHER_SASL'] = dict(purpose='client', securityProtocol='SASL_SSL', port=9097)
        result = project_providers(*inputs)
        self.assertEqual('BLOCKED', result['status'])
        self.assertEqual('APPLICATION_PROVIDER_ADMIN_LISTENER_AMBIGUOUS', result['findings'][0]['code'])


if __name__ == '__main__':
    unittest.main()
