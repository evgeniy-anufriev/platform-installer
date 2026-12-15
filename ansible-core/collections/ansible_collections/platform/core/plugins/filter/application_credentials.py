from os.path import basename

from ansible.plugins.filter.core import to_json

from ansible_collections.platform.core.plugins.module_utils.application_credentials import protected_secret_files, script_failure, script_secret_inputs


def script_context(job, available):
    """Project one resolved invocation. Never read or cache secret contents."""
    directory = job['workingDirectory'] + '/.scripts'
    private = directory + '/.secrets/' + job['id']
    executable = directory + '/' + job['id']
    assets = job.get('assetFiles', [])
    calls = job.get('invocations', [])
    refs = list(job['secretInputs'].values())
    files = {ref: available[ref] for ref in refs if ref in available}
    delivery = [dict(src=job['path'], dest=executable, mode='0700', temporary=False)]
    env = {}
    if assets:
        env['PLATFORM_SCRIPT_ASSETS'] = private + '/assets'
    for path in assets:
        delivery.append(dict(src=path, dest=private + '/assets/' + basename(path),
                             mode='0600', temporary=True, decrypt=False))
    arguments = list(job['argv'])
    for index in job.get('fileArgumentIndexes', []):
        destination = private + '/.argument-' + str(index) + '.json'
        delivery.append(dict(content=job['argv'][index], dest=destination, mode='0600', temporary=True))
        arguments[index] = destination
    if calls:
        env['PLATFORM_SCRIPT_BATCH_FILE'] = private + '/.batch.json'
        delivery.append(dict(content=to_json(calls), dest=private + '/.batch.json', mode='0600', temporary=True))
    command = ['timeout', '--kill-after=2s', str(300 * max(1, len(calls))) + 's', executable]
    return dict(id=job['id'], directory=directory, private=private, workingDirectory=job['workingDirectory'],
                account=job['account'], argv=command + arguments, environment=env, delivery=delivery,
                inputs=(private + ('/assets' if assets else '')) if len(delivery) > 1 else '',
                files=files, secretInputs=job['secretInputs'])


def protected_secret_sources(files, refs, values, runtime_root=None):
    if any(not isinstance(values[ref], str) or not values[ref] for ref in refs if ref in values):
        return False
    return protected_secret_files(files, [ref for ref in refs if ref not in values], runtime_root)


def application_secret_values(files, refs, values):
    return script_secret_inputs({ref: ref for ref in refs}, files, values)


class FilterModule:
    def filters(self):
        return {'application_protected_secret_files': protected_secret_files,
                'application_protected_secret_sources': protected_secret_sources,
                'application_secret_values': application_secret_values,
                'application_script_context': script_context,
                'application_script_failure': script_failure}
