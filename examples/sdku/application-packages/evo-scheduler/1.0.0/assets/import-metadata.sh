#!/bin/sh
set -eu

upload_url="${1%/}/task/with-upload/IMPORT_METADATA"
metadata_file=$2
cspa_context=${3:-}
work=
if [ -n "$cspa_context" ] && [ "$cspa_context" != '{}' ]; then
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  trap 'exit 1' HUP INT TERM
  python3 ./config/cspa-demo/build_zip.py "$metadata_file" "$work/cspa-demo.zip" "$cspa_context"
  metadata_file=$work/cspa-demo.zip
fi

if [ -z "$metadata_file" ]; then
  printf '%s\n' '{"status":"ok","changed":false}'
  exit 0
fi
if [ ! -f "$metadata_file" ] || [ ! -r "$metadata_file" ] || [ ! -s "$metadata_file" ]; then
  printf '%s\n' 'EVO_SCHEDULER_METADATA_FILE_UNAVAILABLE' >&2
  exit 1
fi

scheduler_request() {
  curl --fail --silent --show-error --connect-timeout 2 \
    --header 'referer: referer' --header 'x-user-fullname: x' \
    --header 'x-user-groups: y' --header 'x-user-id: z' \
    --header 'x-user-ip: 1' --header 'x-user-login: 2' \
    "$@"
}

if ! headers=$(scheduler_request --max-time 3 --retry 23 --retry-delay 2 \
  --retry-max-time 120 --retry-all-errors --request OPTIONS --dump-header - --output /dev/null "$upload_url")
then
  printf '%s\n' 'EVO_SCHEDULER_METADATA_ENDPOINT_NOT_READY' >&2
  exit 1
fi

allows_post() {
  cr=$(printf '\r')
  tab=$(printf '\t')
  allowed=false
  while IFS= read -r line; do
    line=${line%"$cr"}
    case "$line" in
      HTTP/*) allowed=false ;;
      [Aa][Ll][Ll][Oo][Ww]:*)
        methods=${line#*:}
        IFS=", $tab"
        set -f
        for method in $methods; do
          if [ "$method" = POST ]; then
            allowed=true
          fi
        done
        ;;
    esac
  done
  [ "$allowed" = true ]
}
if ! (allows_post <<EOF
$headers
EOF
); then
  printf '%s\n' 'EVO_SCHEDULER_METADATA_POST_UNAVAILABLE' >&2
  exit 1
fi

response=/dev/null
upload_timeout=120
if [ -n "$work" ]; then
  response=$work/job
  upload_timeout=60
fi
http_status=$(scheduler_request --max-time "$upload_timeout" --output "$response" --write-out '%{http_code}' \
  --form "file=@$metadata_file" --form 'request={"project":"default_project"};type=application/json' "$upload_url")
case "$http_status" in
  2[0-9][0-9]) ;;
  *) printf 'EVO_SCHEDULER_METADATA_IMPORT_HTTP_%s\n' "$http_status" >&2; exit 1 ;;
esac

if [ -n "$work" ]; then
  job=$(cat "$response")
  case "$job" in
    ''|*[!0-9]*) printf '%s\n' 'EVO_SCHEDULER_IMPORT_JOB_ID_INVALID' >&2; exit 1 ;;
  esac
  deadline=$(( $(date +%s) + 95 ))
  while :; do
    scheduler_request --max-time 5 --output "$work/status" "${1%/}/info/$job"
    status=$(python3 -c '
import json, sys
info = json.load(sys.stdin)
if str(info["id"]) != sys.argv[1]:
    sys.exit("EVO_SCHEDULER_IMPORT_JOB_ID_MISMATCH")
steps = (info.get("progress") or {}).get("steps") or []
failed = any((step.get("value") or "").startswith("ERROR") for step in steps)
print("FAILED" if failed else info["status"])
' "$job" < "$work/status")
    case "$status" in
      COMPLETED) break ;;
      STARTING|STARTED) ;;
      *) printf '%s\n' 'EVO_SCHEDULER_IMPORT_JOB_UNSUCCESSFUL' >&2; exit 1 ;;
    esac
    if [ "$(date +%s)" -ge "$deadline" ]; then
      printf '%s\n' 'EVO_SCHEDULER_IMPORT_JOB_TIMEOUT' >&2
      exit 1
    fi
    sleep 2
  done
fi
printf '%s\n' '{"status":"ok","changed":true}'
