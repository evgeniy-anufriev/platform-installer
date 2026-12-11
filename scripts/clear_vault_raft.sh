#!/bin/sh
# Run from a Platform Installer checkout on the Execution Node.
set -eu

usage() {
    printf '%s\n' "Usage: sh $0 INVENTORY VAULT_VARS DEPLOYMENT_ID [--apply]" >&2
    printf '%s\n' 'Default: check only. --apply stops the selected Vault units and deletes their Raft data.' >&2
    exit 2
}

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
