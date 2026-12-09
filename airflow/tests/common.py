# (C) Datadog, Inc. 2010-2018
# All rights reserved
# Licensed under Simplified BSD License (see LICENSE)

import os

import pytest

from datadog_checks.dev import get_docker_hostname

HOST = get_docker_hostname()

URL = 'http://{}:8080'.format(HOST)

AIRFLOW_VERSION = os.getenv('AIRFLOW_VERSION')
# Every other value, including `latest`, runs Airflow 3
IS_AIRFLOW_2 = (AIRFLOW_VERSION or '').startswith('2.')

USERNAME = 'airflow'
PASSWORD = 'airflow'

# DAG mounted from compose/dags and triggered by the environment. Its `sleep` task keeps running
# for the whole session.
WORKLOAD_DAG_ID = 'tutorial'
WORKLOAD_TASK_ID = 'sleep'

INSTANCE = {'url': URL, 'tags': ['key:my-tag'], 'username': 'airflow', 'password': 'airflow'}

FULL_CONFIG = {
    'instances': [INSTANCE],
    'init_config': {},
}


INSTANCE_WRONG_URL = {'url': 'http://localhost:5555', 'tags': ['key:my-tag']}

requires_airflow_2_api = pytest.mark.xfail(
    not IS_AIRFLOW_2, reason='Airflow 3 /api/v2 support is pending in the check (FRAGENT-3706)', strict=True
)
