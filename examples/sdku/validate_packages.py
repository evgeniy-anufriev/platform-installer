import sys, json, pathlib, yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from ansible.plugins.loader import init_plugin_loader
init_plugin_loader()

root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root/'ansible-core/collections/ansible_collections/platform/core/plugins/module_utils'))
from application_libraries import load_package, prepare, CONTRACT
from schema_validation import SchemaValidator

package_root = root/'examples/sdku'
load = lambda p: yaml.safe_load(pathlib.Path(p).read_text())
validator = SchemaValidator(str(root/'contracts'))
entries = json.loads((package_root/'import-catalog.json').read_text())
packages = {}
for entry in entries:
    try:
        p = load_package(str(package_root), entry['name']+'@'+entry['version'], entry['kind'], load, validator)
    except ValueError:
        print(json.dumps({'status':'BLOCKED','package':entry['name'],
            'reason':'Core rejected the package. No validation was skipped.'}))
        sys.exit(2)
    assert p['digest'] == entry['digest'], ('digest', entry['name'])
    packages[(entry['kind'],entry['name'])] = p
example = load(package_root/'configuration/group_vars.yml.example')
membership = load(package_root/'configuration/host_vars.yml.example')['platform_application_libraries']
prepared = prepare(str(package_root), example['platform_desired_state'], {'example-host': membership}, CONTRACT, load, str(root/'contracts'))
assert not prepared['findings'], prepared['findings']
secret_example = load(package_root/'configuration/alarm-view-secrets.yml.example')
secret_membership = {name: {} for name in secret_example['platform_desired_state']['applicationLibraryDeployments']}
secret_prepared = prepare(str(package_root), secret_example['platform_desired_state'],
                          {'example-host': secret_membership}, CONTRACT, load, str(root/'contracts'))
assert not secret_prepared['findings'], secret_prepared['findings']
assert len(secret_prepared['jobs']) == 2
library = packages[('library','sdku')]
common = library['definition'].get('defaults', {})
base = str(package_root/'library-packages/sdku/1.0.0'/library['render']['base_compose_template'])
# Compose-only fixture uses the resolved common ENV; provider group preparation
# is exercised by standalone integration tests rather than recursive raw defaults.
compose_common = dict(common, parameters={})
fixture_applications = {name: {} for name in library['definition']['slots']}
fixture_desired = {'applicationLibraryDeployments': {'sdku-main': {'applications': fixture_applications}},
                   'endpointGroups': {'apps': {'address': {'domain': 'example.invalid'}}}}
rendered = []
base_contents = set()
jobs = [dict(application={'definition': {'defaults': {'ports': p['definition']['defaults'].get('ports', {})}}},
             libraryId='sdku-main', slotId=n, hostId='example-host',
             slot={'overrides': {}}, instance={'overrides': {}}, hostOverride={},
             deployment={'bindings': {'sso': {'providedConnectionRef': {'libraryId': 'szi', 'name': 'sso'}}}})
        for (kind, n), p in packages.items() if kind == 'application' and n in fixture_applications]
for (kind,name), package in packages.items():
    if kind != 'application' or name not in fixture_applications: continue
    settings = dict(package['definition']['defaults'])
    settings['endpoint'] = dict(settings.get('endpoint', {}), endpoint_group='apps')
    params = settings.get('parameters', {})
    if not params.get('database_name'):
        params['database_name'] = 'fixture_database'
    for key,value in params.items():
        if isinstance(value, str) and key != 'szi_proxy_url' and (not value or 'platform_desired_state' in value):
            params[key] = 'example.invalid'
    for key,value in params.get('mount_sources', {}).items():
        if not value: params['mount_sources'][key] = '/tmp/sdku-fixture'
    variables = dict(platform_desired_state=fixture_desired, application_connections={},
        _application_shared={'defaults': {'parameters': {'IDENTITY_GROUPS': [{'name': 'Fixture group', 'roles_file': {}}]}}, 'overrides': {}},
        platform_application_provided_connections={'szi': {'sso': {'parameters': {'proxy_url': 'https://nginx.szi.example.invalid'}}}},
        platform_project_root=str(package_root), application_name=name, application_instance_id=name+'-sdku-main', application_parameters=params,
        application_topics={'kafka': {ref: dict(resourceId=ref, name=value['name'])
                            for ref, value in library['definition']['resource_defaults']['kafka']['topics'].items()}},
        application_databases={'postgres': {ref: dict(resourceId=ref, name=value['name'])
                              for ref, value in library['definition']['resource_defaults']['postgresql']['databases'].items()},
                              'clickhouse': {'history': dict(resourceId='history', name='sdku_main')}},
        library_resources={ref: dict(kind='redis.key', parameters={'name':'sdku-main-'+suffix})
                           for ref, suffix in [('dm-meta','meta'), ('alert-hdl','alert-hdl'), ('alert-class','alert-class')]},
        library_instance_id='sdku-main', application_job=next(j for j in jobs if j['slotId'] == name),
        _application_library_endpoint={'endpoint_group': 'apps'},
        application_placements=[dict(hostId='example-host', address='example.invalid', ports=settings.get('ports', {}))],
        groups={'all': ['example-host']},
        hostvars={'example-host': {'ansible_host': 'example.invalid'}},
        sdku_start_commands={name:'/fixture/unavailable-command'}, application_project_id='fixture', application_config_digest='0'*64,
        application_runtime_job={'baseTemplate':base},
        library_runtime={'library_id':'sdku-main','host_id':'example-host','defaults':compose_common,'connections':{key:{'targets':[{'hostId':'example-host','address':'example.invalid','port':12345}]} for key in library['definition'].get('connections',{})}},
        application_runtime={'image':settings['image'],'container_name':name+'-sdku-main-example-host','base_compose_path':'/tmp/.base_compose.yml','base_service':'base','vault_path':'/tmp/vault','pki_path':'/tmp/pki', 'config_path':'/tmp/config', 'connections':{key:{'targets':[{'address':'example.invalid','port':12345}]} for key in package['definition'].get('connections',{})}})
    templar=Templar(loader=DataLoader(),variables=variables)
    variables['application_parameters'] = templar.template(params)
    templar.available_variables = variables
    settings=templar.template(settings)
    if name == 'hmi-frontend-para':
        assert settings['parameters']['IDENTITY_GROUPS'] == [{'name': 'Fixture group', 'roles_file': {}}]
    frontend_addresses = {
        'hmi-frontend-viewer': ('CSPA_HMI_BACK_WS', 'wss://nginx.szi.example.invalid/hmi-backend'),
        'hmi-frontend-alarms': ('PUBLIC_HOST', 'nginx.szi.example.invalid'),
        'sdku-vtor-ui': ('REACT_APP_VTOR_HOST_URL', 'https://nginx.szi.example.invalid/sdku-vtor'),
        'hmi-backend': ('DATAMANAGER_ROOT_URL', 'https://data-manager-sdku-main.example.invalid'),
    }
    if name in frontend_addresses:
        key, value = frontend_addresses[name]
        assert settings['environment'][key] == value, (name, key)
    env=dict(common.get('environment', {}) if library['definition']['slots'][name].get('inherit_defaults', True) else {})
    env.update(settings.get('environment',{}))
    variables.update(application_effective=settings,application_environment=env)
    templar.available_variables=variables
    path=package_root/'application-packages'/name/'1.0.0'/package['render']['compose_template']
    try:
        result=yaml.safe_load(templar.template(path.read_text()))
        shared=yaml.safe_load(templar.template(pathlib.Path(base).read_text()))
        base_contents.add(json.dumps(shared, sort_keys=True))
        service=result['services'][name+'-sdku-main']
        assert service['image']==settings['image']
        assert 'environment' in service
        for name in ('KAFKA_BOOTSTRAP_SERVERS', 'SPRING_KAFKA_BOOTSTRAP_SERVERS',
                     'REDIS_ADDRESS', 'TN_SCADA_REDIS_ADDRESS', 'SPRING_KAFKA_SCHEMA_REGISTRY_URL'):
            assert name not in service['environment'], (package['name'], name)
            assert name in shared['services']['backend']['environment'], name
        rendered.append(name)
    except Exception:
        print('RENDER_FAILED', name)
        raise
assert len(base_contents) == 1, 'Library base depends on consumer'
print(json.dumps({'packageSchemasAndDigests':len(packages),'prepareJobs':len(prepared['jobs']),'secretExampleJobs':len(secret_prepared['jobs']),'syntheticComposeRenders':len(rendered),'sharedBaseVariants':len(base_contents),'realTargetExecution':False}))
