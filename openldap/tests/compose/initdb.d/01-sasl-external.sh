#!/bin/bash
# (C) Datadog, Inc. 2026-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
#
# Configure SASL EXTERNAL authentication with a TLS client certificate.
#
# Bitnami runs this script once, after the directory is initialized and while slapd is stopped, so start a
# temporary daemon with the library helper (it keeps its output out of the container logs, leaving the
# `slapd starting` readiness pattern to the final daemon) and modify cn=config over the ldapi peercred
# identity, which has manage access on cn=config.
#
# - olcTLSVerifyClient is `try`, not `demand`: clients without a certificate must still be able to connect.
#   It is set here instead of through LDAP_TLS_VERIFY_CLIENTS, which only the 2.6 image supports.
# - olcAuthzRegexp maps the client certificate subject to an LDAP DN.
# - The monitor database grants that DN read access ahead of the Bitnami rule, which ends with `by * none`.

set -o errexit -o nounset -o pipefail

. /opt/bitnami/scripts/libopenldap.sh
eval "$(ldap_env)"

CLIENT_CERT_SUBJECT='cn=datadog-agent,o=datadog test'
CLIENT_DN='cn=datadog-agent,dc=example,dc=org'

ldap_start_bg

# The 2.4 helper returns before slapd accepts connections, so wait for the ldapi listener.
for _ in $(seq 1 30); do
    ldapwhoami -Q -Y EXTERNAL -H ldapi:/// >/dev/null 2>&1 && break
    sleep 1
done
ldapwhoami -Q -Y EXTERNAL -H ldapi:/// >/dev/null

monitor_db=$(ldapsearch -Q -LLL -Y EXTERNAL -H ldapi:/// -b cn=config -s one '(objectClass=olcDatabaseConfig)' dn \
    | sed -n 's/^dn: \(olcDatabase={[0-9]*}monitor,cn=config\)$/\1/p')
if [[ -z "$monitor_db" ]]; then
    echo "monitor database not found in cn=config" >&2
    exit 1
fi

ldapmodify -Q -Y EXTERNAL -H ldapi:/// <<EOF
dn: cn=config
replace: olcTLSVerifyClient
olcTLSVerifyClient: try
-
add: olcAuthzRegexp
olcAuthzRegexp: "^${CLIENT_CERT_SUBJECT}\$" "${CLIENT_DN}"

dn: ${monitor_db}
add: olcAccess
olcAccess: {0}to * by dn.exact="${CLIENT_DN}" read by * break
EOF

ldap_stop
