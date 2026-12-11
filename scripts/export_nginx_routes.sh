#!/usr/bin/env bash
# Однократная выгрузка аварийных маршрутов Nginx из Keycloak.
set +x
set -euo pipefail
umask 077

usage() {
    cat <<'HELP'
Запуск: bash export_nginx_routes.sh HTTPS_URL [параметры]
  --realm NAME        Realm приложений (по умолчанию master)
  --login-realm NAME  Realm пользователя (по умолчанию равен --realm)
  --insecure          Пропустить проверку сертификата (по умолчанию)
  --verify-tls        Проверять сертификат через системное хранилище CA
  --ca-file FILE      Проверять сертификат с указанным CA в формате PEM
  --output FILE       Выходной файл (по умолчанию routes.effective.json)
HELP
}
fail() { printf 'Ошибка: %s\n' "$*" >&2; exit 1; }

realm=master
login_realm=''
base=''
output=routes.effective.json
tls=(--insecure)
while (($#)); do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --insecure) tls=(--insecure) ;;
        --verify-tls) tls=() ;;
        --realm|--login-realm|--output|--ca-file)
            [[ $# -ge 2 && -n $2 ]] || fail "Требуется значение $1"
            case "$1" in
                --realm) realm=$2 ;;
                --login-realm) login_realm=$2 ;;
                --output) output=$2 ;;
                --ca-file) tls=(--cacert "$2") ;;
            esac
            shift ;;
        -*) fail "Неизвестный параметр $1" ;;
        *) [[ -z $base ]] || fail 'Укажите один адрес Keycloak'; base=$1 ;;
    esac
    shift
done
url_re='^https://[^/@?#[:space:]\\]+(/[^?#[:space:]\\]*)?$'
[[ $base =~ $url_re ]] || fail 'Укажите базовый HTTPS-адрес Keycloak'
[[ ! -d $output ]] || fail 'Путь вывода указывает на каталог'
for tool in jq curl; do command -v "$tool" >/dev/null || fail "Требуется $tool"; done
request=(curl --disable --silent --show-error --fail --max-time 30 --proto '=https' "${tls[@]}")
base=${base%/}
login_realm=$(jq -rn --arg name "${login_realm:-$realm}" '$name | @uri')
realm=$(jq -rn --arg name "$realm" '$name | @uri')

IFS= read -rp 'Логин Keycloak: ' username || fail 'Не удалось прочитать логин'
[[ -n $username ]] || fail 'Пустой логин'
IFS= read -rsp 'Пароль Keycloak: ' password || fail 'Не удалось прочитать пароль'
printf '\n' >&2
token=$(printf '%s' "$password" | "${request[@]}" --data-urlencode 'password@-' \
    --data-urlencode "username=$username" --data 'grant_type=password&client_id=admin-cli' \
    "$base/realms/$login_realm/protocol/openid-connect/token" |
    jq -er '.access_token | select(type == "string" and test("^[A-Za-z0-9._~-]+$"))') ||
    fail 'Не удалось получить токен Keycloak'
unset password

tmp=$(mktemp -d -- "$(dirname -- "$output")/.routes-XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf '{}\n' > "$tmp/state"
first=0
while :; do
    # Временные файлы содержат только ID и пригодные для маршрутизации адреса.
    printf 'Authorization: Bearer %s\n' "$token" |
        "${request[@]}" --header @- "$base/admin/realms/$realm/clients?first=$first&max=100" |
        jq -ce '
            def endpoint:
                if type != "string" then null
                elif test("^https?://([A-Za-z0-9._-]+|\\[[A-Fa-f0-9:.]+\\])(:[0-9]+)?/?\\z") then
                    capture("^https?://(?:[A-Za-z0-9._-]+|\\[[A-Fa-f0-9:.]+\\])(?::(?<port>[0-9]+))?/?\\z") as $parts |
                    if (($parts.port // "1") | tonumber | . >= 1 and . <= 65535)
                    then rtrimstr("/") else null end
                else null end;
            if type != "array" then error("Unexpected clients response") else
                map(if (.clientId | type) != "string" then error("Missing clientId") else
                    {key: .clientId, value: (if .enabled == true then (.description | endpoint) else null end)}
                end)
            end' > "$tmp/page" || fail 'Не удалось прочитать страницу клиентов'
    count=$(jq length "$tmp/page")
    ((count)) || break
    jq -e --slurpfile page "$tmp/page" '
        reduce $page[0][] as $c (.;
            if has($c.key) then error("Repeated clientId")
            elif $c.value != null and ($c.key | test("^[a-z][a-z0-9_.-]*\\z") | not)
            then error("Invalid route ID")
            else .[$c.key] = $c.value end)' "$tmp/state" > "$tmp/next"
    mv -- "$tmp/next" "$tmp/state"
    first=$((first + count))
done
unset token
jq -Se '{routes: with_entries(select(.value != null) | .value = {endpoint: .value})}
    | select(.routes | length > 0)' "$tmp/state" > "$tmp/result" ||
    fail 'Не удалось сформировать непустой каталог маршрутов'
total=$(jq '.routes | length' "$tmp/result")
chmod 0644 "$tmp/result"
mv -fT -- "$tmp/result" "$output"
printf '%s — маршрутов: %d, пропущено клиентов: %d\n' "$output" "$total" "$((first - total))"
