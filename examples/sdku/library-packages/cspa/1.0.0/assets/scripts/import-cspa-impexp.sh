#!/bin/sh
set -eu

url=${1:?expected resolved impexp URL}
case "$url" in
  http://127.0.0.1:*|https://127.0.0.1:*) port=${url#*://127.0.0.1:} ;;
  *) echo 'Expected impexp URL on 127.0.0.1' >&2; exit 1 ;;
esac
case "$port" in
  ''|*[!0-9]*|??????*) echo 'Invalid impexp port' >&2; exit 1 ;;
esac
if [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
  echo 'Invalid impexp port' >&2
  exit 1
fi

cd -- "${PLATFORM_SCRIPT_ASSETS:?expected staged library assets}"
workbook=demo_cspa_meta.xlsx
if [ ! -f "$workbook" ] || [ ! -r "$workbook" ] || [ ! -s "$workbook" ]; then
  echo "Missing, unreadable or empty asset: $workbook" >&2
  exit 1
fi

upload() {
  method=$1
  route=$2
  status=$(curl --disable --silent --show-error --noproxy '*' \
    --connect-timeout 5 --max-time 180 --output /dev/null --write-out '%{http_code}' \
    --request "$method" --form "file=@$workbook" "$url$route") || {
      echo "impexp: $method $route failed during transfer" >&2
      return 1
    }
  case "$status" in
    2[0-9][0-9]) ;;
    *) echo "impexp: $method $route returned HTTP $status" >&2; return 1 ;;
  esac
}

upload POST /cspa-config
upload PUT /tag-value/file
printf '%s\n' '{"status":"ok","changed":true}'
