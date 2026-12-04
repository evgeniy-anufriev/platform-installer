#!/bin/sh
set -eu

upload_url="${1%/}/task/with-upload/IMPORT_METADATA"
metadata_file=$2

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
    "$@" "$upload_url"
}

if ! headers=$(scheduler_request --max-time 3 --retry 23 --retry-delay 2 \
  --retry-max-time 120 --retry-all-errors --request OPTIONS --dump-header - --output /dev/null)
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

http_status=$(scheduler_request --max-time 120 --output /dev/null --write-out '%{http_code}' \
  --form "file=@$metadata_file" --form 'request={"project":"default_project"};type=application/json')
case "$http_status" in
  2[0-9][0-9]) printf '%s\n' '{"status":"ok","changed":true}' ;;
  *) printf 'EVO_SCHEDULER_METADATA_IMPORT_HTTP_%s\n' "$http_status" >&2; exit 1 ;;
esac
