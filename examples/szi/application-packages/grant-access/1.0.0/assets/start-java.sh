#!/bin/sh
set -eu

unset truststore_password
truststore_password=${JAVA_KEYSTORE_PASSWORD:?JAVA_KEYSTORE_PASSWORD is required}
unset JAVA_KEYSTORE_PASSWORD

# Escape the password for a quoted Java launcher argument supplied on a private descriptor.
java_password=$(printf '%s\n' "$truststore_password" | LC_ALL=C awk '
    NR > 1 { printf "\\n" }
    {
        for (i = 1; i <= length($0); i++) {
            character = substr($0, i, 1)
            if (character == "\r")
                printf "\\r"
            else if (character == "\t")
                printf "\\t"
            else {
                if (character == "\\" || character == "\"")
                    printf "\\"
                printf "%s", character
            }
        }
    }
')
unset truststore_password

exec java \
  -Djavax.net.ssl.trustStore=/opt/application/pki/truststore.p12 \
  -Djavax.net.ssl.trustStoreType=PKCS12 \
  @/proc/self/fd/3 \
  "$@" 3<<EOF
"-Djavax.net.ssl.trustStorePassword=$java_password"
EOF
