#!/bin/sh
# Run on the Execution Node to diagnose a missing application preflight filter.
set -eu

collections=/var/lib/platform-installer/runtime/current/ansible-core/collections
if [ ! -d "$collections" ]; then
    printf 'Runtime collections directory missing: %s\n' "$collections" >&2
    exit 1
fi

export PYTHONPATH="$collections"
exec python3 -B - <<'PY'
from ansible_collections.platform.core.plugins.filter.application_runtime import FilterModule

name = "application_preflight_host_inputs"
if not callable(FilterModule().filters().get(name)):
    raise SystemExit(f"Filter is missing or not callable: platform.core.{name}")
print(f"Filter import OK: platform.core.{name}")
PY
