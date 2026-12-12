#!/bin/sh
# Inspect the exact SZI packages archived for an Installer run.
set -eu

if [ "$#" -ne 1 ]; then
    printf 'Usage: sudo sh %s installer-<run-id>\n' "$0" >&2
    exit 2
fi
case "$1" in
    *[!a-zA-Z0-9._-]*|installer-) exit 2 ;;
    installer-*) ;;
    *) exit 2 ;;
esac

project="/var/lib/platform-installer/execution/runs/$1/project"
cd "$project" || exit 1
wrapper='library-packages/szi/1.0.0/assets/scripts/prepare-groups.sh'
integration='application-packages/keycloak/1.0.0/assets/scripts/integration.sh'
manifest='library-packages/szi/1.0.0/library.yml'

printf 'Project: %s\n\nWrapper: %s\n' "$project" "$wrapper"
grep -nE 'exec |integration\.sh' "$wrapper"
printf '\nDispatch: %s\n' "$integration"
dispatch=$(grep -nE 'case .*operation|groups\|group-roles' "$integration")
printf '%s\n' "$dispatch" | cat -vet

printf '\nargv[0] bytes (JSON string):\n'
operation=$(jq -er '.scripts[] | select(.id == "assign-identity-group-members") | .argv[0] | strings | @json' "$manifest")
printf '%s\n' "$operation" | od -An -tx1c
