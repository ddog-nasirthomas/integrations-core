# (C) Datadog, Inc. 2018-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
import os
import ssl
from copy import deepcopy

import ldap3
import pytest

from datadog_checks.dev import TempDir, docker_run
from datadog_checks.dev.conditions import WaitFor
from datadog_checks.dev.fs import create_file, path_exists
from datadog_checks.openldap import OpenLDAP

from .common import CERTS_DIR, DEFAULT_INSTANCE, E2E_CERTS_DIR, HERE, LDAPS_URL, SASL_EXTERNAL_DN


def sasl_external_ready():
    """
    Bind with SASL EXTERNAL using the test client certificate and read the monitor database, which proves the
    server trusts the client CA, maps the certificate subject to `SASL_EXTERNAL_DN`, and grants it read access.
    """
    tls = ldap3.Tls(
        local_private_key_file=os.path.join(CERTS_DIR, 'client.key'),
        local_certificate_file=os.path.join(CERTS_DIR, 'client.crt'),
        validate=ssl.CERT_NONE,
    )
    server = ldap3.Server(LDAPS_URL, tls=tls)
    # Without an empty initial response, slapd answers ldap3 with `saslBindInProgress` instead of binding
    conn = ldap3.Connection(server, authentication=ldap3.SASL, sasl_mechanism=ldap3.EXTERNAL, sasl_credentials='')
    try:
        if not conn.bind():
            raise Exception('SASL EXTERNAL bind failed: {}'.format(conn.result))
        identity = conn.extend.standard.who_am_i()
        if identity != 'dn:{}'.format(SASL_EXTERNAL_DN):
            raise Exception('Unexpected SASL EXTERNAL identity: {}'.format(identity))
        if not conn.search('cn=statistics,cn=monitor', '(!(cn=Statistics))') or not conn.entries:
            raise Exception('SASL EXTERNAL identity cannot read the monitor database: {}'.format(conn.result))
    finally:
        conn.unbind()


@pytest.fixture(scope='session')
def dd_environment():
    with TempDir() as d:
        host_socket_path = os.path.join(d, 'ldapi')

        if not path_exists(host_socket_path):
            os.chmod(d, 0o777)
            create_file(host_socket_path)
            os.chmod(host_socket_path, 0o640)

        with docker_run(
            compose_file=os.path.join(HERE, 'compose', 'docker-compose.yaml'),
            env_vars={'HOST_SOCKET_DIR': d, 'OPENLDAP_CERTS_DIR': CERTS_DIR},
            log_patterns='slapd starting',
            conditions=[WaitFor(sasl_external_ready)],
        ):
            yield DEFAULT_INSTANCE, {'docker_volumes': ['{}:{}:ro'.format(CERTS_DIR, E2E_CERTS_DIR)]}


@pytest.fixture
def check():
    return OpenLDAP('openldap', {}, {})


@pytest.fixture
def instance():
    instance = deepcopy(DEFAULT_INSTANCE)
    return instance


@pytest.fixture
def instance_sasl_external():
    instance = deepcopy(DEFAULT_INSTANCE)
    del instance['username']
    del instance['password']
    instance['url'] = LDAPS_URL
    instance['sasl_mechanism'] = 'EXTERNAL'
    instance['ssl_verify'] = False
    instance['ssl_cert'] = os.path.join(CERTS_DIR, 'client.crt')
    instance['ssl_key'] = os.path.join(CERTS_DIR, 'client.key')
    return instance


@pytest.fixture
def instance_ssl():
    instance = deepcopy(DEFAULT_INSTANCE)
    instance['url'] = LDAPS_URL
    return instance
