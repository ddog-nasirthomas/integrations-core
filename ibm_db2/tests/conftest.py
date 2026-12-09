# (C) Datadog, Inc. 2019-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
import os
from copy import deepcopy
from pathlib import Path

import ibm_db
import pytest

from datadog_checks.dev import WaitFor, docker_run, get_docker_hostname, run_command
from datadog_checks.dev.conditions import CheckDockerLogs
from datadog_checks.dev.utils import find_free_ports
from datadog_checks.ibm_db2.connection import get_connection_data

from . import hadr_reads_off
from .common import COMPOSE_FILE, CONFIG, DB2_HADR_READS_OFF, DB2_VERSION, E2E_METADATA


def pytest_ignore_collect(collection_path: Path) -> bool | None:
    # Takeover changes roles; HADR environments collect only that test, even with CI's own -k filter.
    if (
        os.getenv('DB2_HADR') == 'true'
        and collection_path.name.startswith('test_')
        and collection_path.name != 'test_hadr.py'
    ):
        return True
    # The reads-off pair serves only its own Agent E2E test.
    if (
        DB2_HADR_READS_OFF
        and collection_path.name.startswith('test_')
        and collection_path.name != 'test_integration_e2e.py'
    ):
        return True
    return None


class DbManager(object):
    def __init__(self, config):
        self.target, self.username, self.password = get_connection_data(
            config['db'],
            config['username'],
            config['password'],
            config['host'],
            config['port'],
            'none',
            None,
            None,
        )
        self.db_name = config['db']
        self.conn = None

    def initialize(self):
        run_command(
            (
                'docker exec ibm_db2 su - db2inst1 -c "db2 -c create db {} using codeset utf-8 territory us"'.format(
                    self.db_name
                )
            ),
            check=True,
        )

        # Enable monitoring
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c update dbm cfg using HEALTH_MON on"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c update dbm cfg using DFT_MON_STMT on"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c update dbm cfg using DFT_MON_LOCK on"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c update dbm cfg using DFT_MON_TABLE on"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c update dbm cfg using DFT_MON_BUFPOOL on"', check=True)

        # Trigger a backup
        # https://www.ibm.com/support/knowledgecenter/en/SSEPGG_11.1.0/com.ibm.db2.luw.admin.cmd.doc/doc/r0001933.html
        run_command(
            (
                'docker exec ibm_db2 su - db2inst1 -c '
                '"db2 -c quiesce instance db2inst1 restricted access immediate force connections"'
            ),
            check=True,
        )
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c deactivate db datadog"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c backup db datadog"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c activate db datadog"', check=True)
        run_command('docker exec ibm_db2 su - db2inst1 -c "db2 -c unquiesce instance db2inst1"', check=True)

    def connect(self):
        ibm_db.close(ibm_db.connect(self.target, self.username, self.password))


@pytest.fixture(scope='session')
def dd_environment():
    if DB2_HADR_READS_OFF:
        yield from _hadr_reads_off_environment()
        return

    db = DbManager(CONFIG)

    # TASKANA ships the instance and logs readiness after db2start; official images create it.
    ready_message = 'Database db2diag log following' if DB2_VERSION == '11.1' else r'\(\*\) Setup has completed\.'
    conditions = [
        CheckDockerLogs(COMPOSE_FILE, ready_message, attempts=60, wait=10),
        db.initialize,
        WaitFor(db.connect),
    ]
    with docker_run(COMPOSE_FILE, conditions=conditions, attempts=2):
        yield CONFIG, E2E_METADATA


def _hadr_reads_off_environment():
    primary_port, standby_port = find_free_ports(get_docker_hostname(), 2)
    compose_file = hadr_reads_off.COMPOSE_FILE
    # Two emulated amd64 servers start concurrently on non-Linux hosts, so allow a longer first boot.
    conditions = [
        CheckDockerLogs(compose_file, r'\(\*\) Setup has completed\.', service=service, attempts=120, wait=10)
        for service in ('primary', 'standby')
    ]
    conditions.extend(
        [
            hadr_reads_off.start_instance,
            hadr_reads_off.initialize,
            WaitFor(hadr_reads_off.peer, attempts=90, wait=5),
            WaitFor(hadr_reads_off.reads_off, attempts=3, wait=5),
            WaitFor(lambda: hadr_reads_off.connect_primary(primary_port), attempts=60, wait=5),
            WaitFor(lambda: hadr_reads_off.standby_rejects_connections(standby_port), attempts=12, wait=5),
            hadr_reads_off.start_workload,
            WaitFor(lambda: hadr_reads_off.workload_running(primary_port), attempts=30, wait=5),
        ]
    )
    # Both servers share one host, so the port must be part of each identity (the default is the hostname).
    instances = [
        {
            **deepcopy(CONFIG),
            'port': str(port),
            'tags': ['foo:bar', f'hadr_role:{role}'],
            'database_identifier': {'template': '$resolved_hostname:$port'},
        }
        for role, port in (('primary', primary_port), ('standby', standby_port))
    ]
    with docker_run(
        compose_file,
        conditions=conditions,
        env_vars={
            # Keep the pair's network and backup volume apart from the standalone environment's.
            'COMPOSE_PROJECT_NAME': 'ibm_db2_hadr_reads_off',
            'DB2_HADR_PRIMARY_HOST_PORT': str(primary_port),
            'DB2_HADR_STANDBY_HOST_PORT': str(standby_port),
        },
    ):
        yield {'instances': instances}, E2E_METADATA


@pytest.fixture
def instance():
    return deepcopy(CONFIG)
