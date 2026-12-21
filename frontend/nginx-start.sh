#!/bin/sh
set -eu
# Docker assigns a new address on replacement. Other environments use the
# stable Kubernetes Service and libc's namespace search path.
if grep -Eq '^nameserver[[:space:]]+127[.]0[.]0[.]11([[:space:]]|$)' /etc/resolv.conf; then
    printf '%s\n' 'resolver 127.0.0.11 valid=5s ipv6=off;' 'server api:8080 resolve;' > /tmp/loan-api-address.conf
else
    printf '%s\n' 'server api:8080;' > /tmp/loan-api-address.conf
fi
exec nginx "$@"
