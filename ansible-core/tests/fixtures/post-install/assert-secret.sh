#!/bin/sh
# QA fixture: compare restored published input to a separate session input.
set -eu
jq -e '.password == .expected and (.password | type == "string" and length > 0)' >/dev/null
printf '%s\n' '{"status":"ok","changed":false}'
