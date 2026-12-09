# (C) Datadog, Inc. 2026-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
"""HADR primary and standby, with reads on standby left disabled, for the Agent E2E environment."""

import os
import re
import subprocess

import ibm_db

from datadog_checks.ibm_db2.connection import get_connection_data

from .common import DB, HERE, HOST, PASSWORD, USERNAME

COMPOSE_FILE = os.path.join(HERE, 'docker', 'docker-compose-hadr-reads-off.yaml')
CONTAINERS = {'primary': 'ibm_db2_hadr_ro_primary', 'standby': 'ibm_db2_hadr_ro_standby'}
WORKLOAD_TABLE = 'WORKLOAD_ORDERS'


def _exec(service: str, *command: str, detach: bool = False) -> str:
    args = ['docker', 'exec', *(['-d'] if detach else []), CONTAINERS[service], *command]
    return subprocess.run(args, capture_output=True, text=True, check=True, timeout=900).stdout


def db2(service: str, command: str) -> str:
    # Source the instance profile explicitly: amd64 emulators that drop argv[0] (Rosetta) make
    # `su -` start a non-login shell, which skips it.
    return _exec(service, 'su', '-', USERNAME, '-c', f'. ~/sqllib/db2profile && {command}')


def start_instance() -> None:
    """Start the instance unless the image entrypoint already did; its own `su -` calls fail under Rosetta."""
    for service in CONTAINERS:
        db2(service, 'db2gcf -s -p 0 > /dev/null 2>&1 || db2start')


def initialize() -> None:
    """Pair the servers like `test_hadr._initialize_hadr`, without enabling `DB2_HADR_ROS` anywhere."""
    # Both containers share only the backup, not their database storage.
    _exec('primary', 'chown', f'{USERNAME}:db2iadm1', '/hadr')
    db2('primary', f'db2 create db {DB} using codeset utf-8 territory us')
    for switch in ('HEALTH_MON', 'DFT_MON_STMT', 'DFT_MON_LOCK', 'DFT_MON_TABLE', 'DFT_MON_BUFPOOL'):
        db2('primary', f'db2 update dbm cfg using {switch} on')
    for service in CONTAINERS:
        db2(service, 'mkdir -p /tmp/hadr-archive')
    db2(
        'primary',
        f'db2 update db cfg for {DB} using LOGARCHMETH1 DISK:/tmp/hadr-archive '
        'MON_ACT_METRICS BASE MON_REQ_METRICS BASE LOGINDEXBUILD ON '
        'HADR_LOCAL_HOST primary HADR_LOCAL_SVC 55000 HADR_REMOTE_HOST standby '
        f'HADR_REMOTE_SVC 55000 HADR_REMOTE_INST {USERNAME} HADR_SYNCMODE SYNC HADR_TIMEOUT 30',
    )
    db2('primary', f'db2 backup db {DB} to /hadr')
    db2('standby', f'db2 restore db {DB} from /hadr without prompting')
    db2('standby', f'db2 update db cfg for {DB} using HADR_LOCAL_HOST standby HADR_REMOTE_HOST primary')
    db2('standby', f'db2 start hadr on db {DB} as standby')
    db2('primary', f'db2 start hadr on db {DB} as primary')


def peer() -> bool:
    """Both servers report PEER, and each holds the role this environment assigns it."""
    for service in CONTAINERS:
        state = db2(service, f'db2pd -db {DB} -hadr')
        if not re.search(r'HADR_STATE\s*=\s*PEER', state):
            return False
        if not re.search(rf'HADR_ROLE\s*=\s*{service.upper()}\b', state):
            return False
    return True


def reads_off() -> bool:
    """The standby neither enables reads on standby in its registry nor reports them enabled."""
    state = db2('standby', f'db2pd -db {DB} -hadr')
    return 'DB2_HADR_ROS' not in db2('standby', 'db2set -all') and bool(
        re.search(r'READS_ON_STANDBY_ENABLED\s*=\s*N\b', state)
    )


def target(port: int) -> str:
    return get_connection_data(DB, USERNAME, PASSWORD, HOST, port, 'none', None, None)[0]


def connect_primary(port: int) -> None:
    ibm_db.close(ibm_db.connect(target(port), '', ''))


def standby_rejects_connections(port: int) -> bool:
    """A client connection to the standby fails with SQL1776N reason code 1 (reads on standby disabled)."""
    try:
        ibm_db.close(ibm_db.connect(target(port), '', ''))
    except Exception as e:
        message = str(e)
        if 'SQL1776N' in message and re.search(r'[Rr]eason code\s*=\s*"1"', message):
            return True
        raise
    raise AssertionError('The HADR standby accepted a client connection although reads on standby are disabled')


def start_workload() -> None:
    _exec(
        'primary',
        'su',
        '-',
        USERNAME,
        '-c',
        '. ~/sqllib/db2profile && bash /workload/hadr-reads-off-workload.sh > /tmp/hadr-reads-off-workload.log 2>&1',
        detach=True,
    )


def workload_running(port: int) -> bool:
    """The workload has committed rows on the primary."""
    connection = ibm_db.connect(target(port), '', '')
    try:
        statement = ibm_db.exec_immediate(connection, f'SELECT COUNT(*) FROM {WORKLOAD_TABLE} WITH UR')
        return ibm_db.fetch_tuple(statement)[0] > 0
    finally:
        ibm_db.close(connection)
