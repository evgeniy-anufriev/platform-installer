#!/bin/sh
# Run from a Platform Installer checkout on the Execution Node.
set -eu

usage() {
    printf '%s\n' "Usage: sh $0 INVENTORY VAULT_VARS DEPLOYMENT_ID [--apply]" >&2
    printf '%s\n' "   or: sh $0 [--run RUN_ID] [--deployment DEPLOYMENT_ID] [--apply]" >&2
    printf '%s\n' 'SSH options in automatic mode: --ask-pass or --private-key PATH, and --ask-become-pass for remote sudo.' >&2
    printf '%s\n' 'Default: check only. --apply stops the selected Vault units and deletes their Raft data.' >&2
    exit 2
}

case "${1-}" in
    ''|--*)
        exec python3 -B - "$@" <<'PY'
import argparse
import json
import os
from pathlib import Path
import re
import sys

parser = argparse.ArgumentParser(description='Vault Raft Clear по сохранённому запуску Installer')
parser.add_argument('--run')
parser.add_argument('--deployment')
mode = parser.add_mutually_exclusive_group()
mode.add_argument('--check', action='store_true')
mode.add_argument('--apply', action='store_true')
ssh_auth = parser.add_mutually_exclusive_group()
ssh_auth.add_argument('--ask-pass', action='store_true', help='запросить пароль SSH')
ssh_auth.add_argument('--private-key', type=Path, help='использовать указанный приватный ключ SSH')
parser.add_argument('--ask-become-pass', action='store_true', help='запросить пароль sudo на целевых узлах')
args = parser.parse_args()
if args.run and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', args.run):
    parser.error('Некорректный ID запуска')
if args.apply and not (args.run and args.deployment):
    parser.error('Для --apply укажите --run и --deployment из вывода проверки')
if args.private_key and not (args.private_key.is_file() and os.access(args.private_key, os.R_OK)):
    parser.error('Файл приватного SSH-ключа не найден или недоступен для чтения')

root = Path('/var/lib/platform-installer/execution').resolve()
runtime = Path('/var/lib/platform-installer/runtime/current').resolve()
playbook = runtime / 'services/vault/playbooks/clear.yml'
if not playbook.is_file():
    raise SystemExit('В активном runtime отсутствует playbook Vault Clear')


def read_json(path):
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f'Файл запуска отсутствует: {path.name}')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (OSError, ValueError):
        raise SystemExit(f'Не удалось прочитать файл запуска: {path.name}') from None


try:
    if args.run:
        run = root / 'runs' / args.run
    else:
        statuses = (path for path in (root / 'runs').glob('*/status.json')
                    if not path.is_symlink() and not path.parent.is_symlink())
        latest = max(statuses, key=lambda path: path.stat().st_mtime_ns, default=None)
        if latest is None:
            raise SystemExit('На узле нет сохранённых запусков Installer')
        run = latest.parent
except OSError:
    raise SystemExit('Не удалось прочитать каталог запусков Installer') from None

inventory = run / 'project/inventory/hosts.yml'
if run.is_symlink() or inventory.resolve() != inventory or not inventory.is_file():
    raise SystemExit('В выбранном запуске отсутствует inventory/hosts.yml')
status = read_json(run / 'status.json')
if status.get('state') not in {'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'}:
    raise SystemExit('Vault Clear доступен только после завершения запуска')
manifest = read_json(run / 'manifest.json')
operations = {}
for operation in manifest.get('operations', []):
    if operation.get('serviceType') == 'vault' and operation.get('operation') in ('SERVICE_APPLY', 'SERVICE_VERIFY'):
        deployment = operation.get('serviceDeployment')
        if not isinstance(deployment, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,127}', deployment):
            raise SystemExit('Некорректный ID развёртывания Vault в манифесте')
        if deployment not in operations or operation['operation'] == 'SERVICE_APPLY':
            operations[deployment] = operation

deployment = args.deployment
if deployment is None and len(operations) == 1:
    deployment = next(iter(operations))
if not isinstance(deployment, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,127}', deployment):
    raise SystemExit(f"Запуск {run.name}: укажите --deployment. Найдено: {', '.join(sorted(operations)) or 'нет Vault'}")
if deployment not in operations:
    raise SystemExit(f'В запуске {run.name} нет операции Vault для {deployment}')

operation = operations[deployment]
targets = operation.get('targets') or []
by_host = operation.get('roleVariablesByHost') or {}
if (not targets or any(not isinstance(host, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', host) for host in targets)
        or set(targets) != set(by_host)):
    raise SystemExit('В манифесте нет рассчитанных параметров Vault для всех целевых узлов')

# Vault Clear needs only the public settings required for validation and member identity.
clear_keys = {
    'platform_vault_mode', 'platform_vault_instances', 'platform_vault_tls_profile',
    'platform_vault_data_root', 'platform_vault_api_port', 'platform_vault_cluster_port',
    'platform_vault_unseal_shares', 'platform_vault_unseal_threshold',
}
variables = {key: value for key, value in by_host[targets[0]].items() if key in clear_keys}
for host in targets[1:]:
    if variables != {key: value for key, value in by_host[host].items() if key in clear_keys}:
        raise SystemExit('Параметры Vault Clear различаются по узлам. Используйте явный файл переменных')
members = variables.get('platform_vault_instances') or []
if not members or {member.get('host') for member in members} != set(targets):
    raise SystemExit('Состав участников Vault не совпадает с целевыми узлами')

variables.update(platform_vault_deployment_id=deployment, platform_vault_confirm_destructive_reset=deployment)
projection_path = run / 'runtime-projection.json'
if projection_path.is_file():
    username = read_json(projection_path).get('ansible_user')
    if isinstance(username, str) and username:
        variables['ansible_user'] = username

environment = dict(os.environ, ANSIBLE_CONFIG=str(runtime / 'ansible-core/ansible.cfg'),
                   ANSIBLE_HOST_KEY_CHECKING='True')
environment['ANSIBLE_COLLECTIONS_PATH'] = os.pathsep.join(map(str, [
    runtime / 'services/vault/ansible_collections',
    runtime / 'ansible-core/collections',
]))
known_hosts = run / 'known_hosts'
if known_hosts.is_file() and not known_hosts.is_symlink():
    environment['ANSIBLE_SSH_COMMON_ARGS'] = (
        f'-o UserKnownHostsFile={known_hosts} -o StrictHostKeyChecking=yes'
    )
identity = root / 'identities/default/id_ed25519'
if not (args.ask_pass or args.private_key) and identity.is_file() and not environment.get('ANSIBLE_PRIVATE_KEY_FILE'):
    environment['ANSIBLE_PRIVATE_KEY_FILE'] = str(identity)

print(f'Запуск: {run.name}\nИнвентарь: {inventory}\nVault: {deployment}\nУзлы: {", ".join(targets)}', flush=True)
command = ['ansible-playbook', '-i', str(inventory), str(playbook),
           '--limit', ':'.join(targets), '-e', json.dumps(variables)]
auth_options = []
if args.ask_pass:
    auth_options.append('--ask-pass')
if args.ask_become_pass:
    auth_options.append('--ask-become-pass')
if args.private_key:
    auth_options.extend(['--private-key', str(args.private_key.resolve())])
command.extend(auth_options)
if not args.apply:
    command.append('--check')
    print(f'Для очистки: --run {run.name} --deployment {deployment} --apply с теми же параметрами SSH', flush=True)
if args.ask_pass or args.ask_become_pass:
    # Python read the script from stdin. Give Ansible a terminal for its prompts.
    try:
        with open('/dev/tty', 'rb') as terminal:
            os.dup2(terminal.fileno(), sys.stdin.fileno())
    except OSError:
        raise SystemExit('Для интерактивного ввода пароля запустите скрипт из терминала') from None
os.execvpe(command[0], command, environment)
PY
        ;;
esac

[ "$#" -eq 3 ] || [ "$#" -eq 4 ] || usage
[ -f "$1" ] && [ -r "$1" ] || usage
[ -f "$2" ] && [ -r "$2" ] || usage
case "$3" in ''|[!a-z0-9]*|*[!a-z0-9-]*) usage ;; esac

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
inventory=$1
vault_vars=$2
deployment_id=$3

case "${4---check}" in
    --apply) set -- ;;
    --check) set -- --check ;;
    *) usage ;;
esac

ANSIBLE_COLLECTIONS_PATH="$repo_root/services/vault:$repo_root/ansible-core/collections"
export ANSIBLE_COLLECTIONS_PATH
exec ansible-playbook -i "$inventory" "$repo_root/services/vault/playbooks/clear.yml" \
    -e "@$vault_vars" -e "platform_vault_confirm_destructive_reset=$deployment_id" "$@"
