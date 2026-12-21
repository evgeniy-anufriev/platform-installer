#!/bin/sh
set -eu
umask 077

fail() {
  step=900
  if [ -f "${work:-/nonexistent}/failure-step" ]; then
    recorded_step=$(cat "$work/failure-step")
    case "$recorded_step" in
      ''|*[!0-9]*|??????*) ;;
      *) [ "$recorded_step" -le 65535 ] && step=$recorded_step;;
    esac
  fi
  printf '{"status":"error","step":%s}\n' "$step"
  printf '%s\n' "$1" >&2
  exit 1
}
compose() {
  docker compose --project-name "$compose_project" \
    --project-directory "$instance_path" \
    --env-file "$library_path/.env" \
    -f "$instance_path/compose.yml" "$@"
}

[ "$#" -eq 12 ] && [ "$1" = '--realm' ] && [ "$2" = master ] &&
  [ "$3" = '--keycloak-url' ] && [ "$5" = '--project' ] &&
  [ "$7" = '--library' ] && [ "$9" = '--instance' ] &&
  [ "${11}" = '--host' ] || fail APPLICATION_KEYCLOAK_ADMIN_ARGUMENT_INVALID
case "$4" in https://*) ;; *) fail APPLICATION_KEYCLOAK_ADMIN_ENDPOINT_INVALID;; esac
project_id=$6
library_id=$8
instance_id=${10}
host_id=${12}
for value in "$project_id" "$library_id" "$instance_id" "$host_id"; do
  case "$value" in *[!a-zA-Z0-9_-]*|'') fail APPLICATION_KEYCLOAK_ADMIN_ARGUMENT_INVALID;; esac
done
instance_path=$(pwd -P)
library_path=$(dirname "$instance_path")
compose_project="$project_id-$library_id-$instance_id-$host_id"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/docker.sock"
secret_input=$(jq -ce 'select(.bootstrap_client_secret | type == "string" and length > 0) |
  select(.admin_password | type == "string" and length > 0)') || fail APPLICATION_KEYCLOAK_ADMIN_SECRET_INPUT_INVALID
work=$(mktemp -d /dev/shm/keycloak-admin.XXXXXXXX)
wrapper="$instance_path/.scripts/keycloak-create-admin-wrapper.sh"
trace_wrapper="$instance_path/.scripts/keycloak-admin-trace.sh"
diagnostic_directory="$instance_path/.scripts/diagnostics"
mkdir -p "$diagnostic_directory"
diagnostic_log="$diagnostic_directory/create-admin-$(date -u +%Y%m%dT%H%M%SZ)-$$.log"
trap 'rm -f "$wrapper" "$trace_wrapper"; rm -rf "$work"' EXIT HUP INT TERM
cat > "$trace_wrapper" <<'TRACE'
#!/bin/sh
set -eu
umask 077
fifo=/run/platform-admin-work/trace-pipe
mkfifo "$fifo"
# Redact CLI output in memory before forwarding it to the diagnostic log.
secret_input=$(cat)
{ printf '%s\n' "$secret_input"; cat "$fifo"; } | jq -Rrs '
  def variants: ., @sh, (@json | .[1:-1]), @uri;
  (index("\n")) as $offset
  | (.[0:$offset] | fromjson) as $inputs
  | .[$offset + 1:]
  | ([$inputs.admin_password, $inputs.bootstrap_client_secret]
    | map(., split("\n")[]) | map(select(length > 0) | variants)
    | unique | sort_by(length) | reverse) as $secrets
  | reduce $secrets[] as $secret (. ; split($secret) | join("[REDACTED]"))
  | gsub("eyJ[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+"; "[REDACTED_JWT]")
' >&2 &
redactor=$!
set +e
printf '%s' "$secret_input" | /bin/sh /run/platform-admin-wrapper "$@" > "$fifo" 2>&1
result=$?
wait "$redactor"
redaction_result=$?
set -e
rm -f "$fifo"
[ "$redaction_result" -eq 0 ] || exit 1
exit "$result"
TRACE
cat > "$wrapper" <<'WRAPPER'
#!/bin/sh
set -eu
umask 077
fail() { printf '%s' "${1:-10}" > /run/platform-admin-work/failure-step; exit 1; }
kc=/usr/lib/keycloak/bin/kcadm.sh
config=/run/platform-admin-work/kcadm.config
url=$1
secret_input=$(cat)
password=$(printf '%s' "$secret_input" | jq -er .admin_password) || fail
bootstrap_secret=$(printf '%s' "$secret_input" | jq -er .bootstrap_client_secret) || fail

printf '%s\n' '{"username":"admin","enabled":true,"firstName":"admin","lastName":"admin","email":"admin@admin.ru","attributes":{"middleName":["admin"],"platform.installer.bootstrap":["szi"]}}' \
  > /run/platform-admin-work/admin.json

fill_admin_profile() {
  "$kc" get "users/$1" -r master --fields firstName,lastName,email,attributes --config "$config" \
    > /run/platform-admin-work/admin-current.json || fail 170
  jq --slurpfile defaults /run/platform-admin-work/admin.json '
    def fill($fallback): if . == null or . == "" then $fallback else . end;
    $defaults[0] as $default |
    {firstName, lastName, email, attributes} as $current |
    ($current |
      .firstName |= fill($default.firstName) |
      .lastName |= fill($default.lastName) |
      .email |= fill($default.email) |
      .attributes.middleName |=
        (if . == null or . == [] or . == [""] then $default.attributes.middleName else . end)) as $updated |
    if $updated == $current then empty else $updated end
  ' /run/platform-admin-work/admin-current.json > /run/platform-admin-work/admin-profile.json || fail 171
  if [ -s /run/platform-admin-work/admin-profile.json ]; then
    "$kc" update "users/$1" -r master -f /run/platform-admin-work/admin-profile.json \
      --config "$config" || fail 172
    profile_changed=true
  fi
}

# The CLI uses a private truststore; TLS name checking remains enabled.
keytool -importcert -noprompt -alias platform-ca -file /opt/application/pki/ca-chain.pem \
  -keystore /run/platform-admin-work/truststore.p12 -storetype PKCS12 \
  -storepass platform-trust || fail 20
"$kc" config truststore --trustpass platform-trust \
  /run/platform-admin-work/truststore.p12 --config "$config" || fail 30
# Give each login its own config; only the initial truststore settings are shared.
cp "$config" /run/platform-admin-work/permanent.config || fail 30

if ! KC_CLI_CLIENT_SECRET="$bootstrap_secret" \
  "$kc" config credentials --server "$url" --realm master --client temp-admin \
  --config "$config"; then
  KC_CLI_PASSWORD=$password "$kc" config credentials --server "$url" --realm master \
    --client admin-cli --user admin --config "$config" || fail 50
  raw_clients=$("$kc" get clients -r master -q clientId=temp-admin --fields id \
    --format csv --noquotes --config "$config") || fail 60
  clients=$(printf '%s\n' "$raw_clients" | grep -E '^[0-9a-fA-F-]{36}$' || true)
  [ -z "$clients" ] || fail 61
  raw_users=$("$kc" get users -r master -q username=admin -q exact=true --fields id \
    --format csv --noquotes --config "$config") || fail 70
  users=$(printf '%s\n' "$raw_users" | grep -E '^[0-9a-fA-F-]{36}$' || true)
  case "$users" in *'
'*|'') fail 71;; esac
  profile_changed=false
  fill_admin_profile "$users"
  if [ "$profile_changed" = true ]; then
    printf 'changed' > /run/platform-admin-work/result
  else
    printf 'unchanged' > /run/platform-admin-work/result
  fi
  exit 0
fi

raw_users=$("$kc" get users -r master -q username=admin -q exact=true --fields id \
  --format csv --noquotes --config "$config") || fail 70
users=$(printf '%s\n' "$raw_users" | grep -E '^[0-9a-fA-F-]{36}$' || true)
case "$users" in *'
'*) fail 71;; esac
new_admin=false
if [ -z "$users" ]; then
  new_admin=true
  users=$("$kc" create users -i -r master -f /run/platform-admin-work/admin.json \
    --config "$config") || fail 80
  case "$users" in *'
'*) fail 91;; esac
  printf '%s\n' "$users" | grep -Eq '^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$' || fail 91
else
  if ! KC_CLI_PASSWORD=$password "$kc" config credentials --server "$url" --realm master \
    --client admin-cli --user admin --config /run/platform-admin-work/permanent.config; then
    attributes=$("$kc" get "users/$users" -r master --fields attributes --config "$config") || fail 100
    printf '%s\n' "$attributes" | grep -F '"platform.installer.bootstrap"' >/dev/null || fail 101
    printf '%s\n' "$attributes" | grep -F '"szi"' >/dev/null || fail 101
  fi
  fill_admin_profile "$users"
fi

roles=$("$kc" get-roles -r master --uusername admin --fields name --format csv --noquotes \
  --config "$config") || fail 110
if ! printf '%s\n' "$roles" | grep -qx admin; then
  "$kc" add-roles -r master --uusername admin --rolename admin \
    --config "$config" || fail 120
fi

if [ "$new_admin" = true ] || ! KC_CLI_PASSWORD=$password "$kc" config credentials --server "$url" --realm master \
  --client admin-cli --user admin --config /run/platform-admin-work/permanent.config; then
  KC_CLI_PASSWORD=$password "$kc" set-password -r master --username admin \
    --config "$config" || fail 130
  KC_CLI_PASSWORD=$password "$kc" config credentials --server "$url" --realm master \
    --client admin-cli --user admin --config /run/platform-admin-work/permanent.config || fail 140
fi

raw_clients=$("$kc" get clients -r master -q clientId=temp-admin --fields id \
  --format csv --noquotes --config /run/platform-admin-work/permanent.config) || fail 150
clients=$(printf '%s\n' "$raw_clients" | grep -E '^[0-9a-fA-F-]{36}$' || true)
case "$clients" in *'
'*|'') fail 151;; esac
"$kc" delete "clients/$clients" -r master --config /run/platform-admin-work/permanent.config \
  || fail 160
printf 'changed' > /run/platform-admin-work/result
WRAPPER
chmod 0600 "$wrapper"
printf 'create-admin start=%s endpoint=%s host=%s\n' "$(date -u +%FT%TZ)" "$4" "$host_id" > "$diagnostic_log"
compose_result=0
printf '%s' "$secret_input" | compose run --interactive --rm --no-deps --pull never -T --user 0:0 \
  --entrypoint /bin/sh \
  -v "$wrapper:/run/platform-admin-wrapper:ro" \
  -v "$trace_wrapper:/run/platform-trace-wrapper:ro" \
  -v "$work:/run/platform-admin-work" \
  "$instance_id" /run/platform-trace-wrapper "$4" \
  >> "$diagnostic_log" 2>&1 || compose_result=$?
printf 'create-admin finish=%s compose_rc=%s\n' "$(date -u +%FT%TZ)" "$compose_result" >> "$diagnostic_log"
cat "$diagnostic_log" >&2
[ "$compose_result" -eq 0 ] || fail APPLICATION_KEYCLOAK_ADMIN_FAILED
case "$(cat "$work/result")" in
  changed) printf '{"status":"ok","changed":true}\n';;
  unchanged) printf '{"status":"ok","changed":false}\n';;
  *) fail APPLICATION_KEYCLOAK_ADMIN_RESULT_INVALID;;
esac
