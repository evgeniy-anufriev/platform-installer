"""Service-owned Redis allocation, shared by infrastructure and app hooks."""
import re


def project_members(instances, deployment, settings):
    # Redis идёт первым: его нулевой слот задаёт имя мастера для Sentinel.
    ordered = sorted(instances, key=lambda item: ('redis' not in item['roles'], item['id']))
    result = []
    for slot, source in enumerate(ordered):
        member = dict(source, slot=slot)
        member.update(instance_name=deployment + '-' + source['id'].rsplit('-', 1)[-1],
                      legacy_instance_name=re.sub(r'[^A-Za-z0-9_.-]', '_', source['id']))
        for kind in ('data', 'config', 'log'):
            if kind + '_root' in settings:
                member[kind + '_directory'] = settings[kind + '_root'] + '/' + source['id']
        if 'data_root' in settings:
            shared = sum(other['host'] == source['host'] for other in ordered) > 1
            default = member['data_directory'] if shared else settings['data_root']
            member['data_directory'] = source.get('data_directory', default)
        result.append(member)

    # Номера портов одной роли не зависят от размещения другой.
    for role, base in [('redis', 'port'), ('sentinel', 'sentinel_port')]:
        listeners = sorted((m for m in result if role in m['roles']), key=lambda m: m['id'])
        for index, member in enumerate(listeners):
            port = int(settings[base]) + index
            if not 1 <= port <= 65535:
                raise ValueError('REDIS_LISTENER_PORT_INVALID')
            member[role + '_port'] = port
    return result
