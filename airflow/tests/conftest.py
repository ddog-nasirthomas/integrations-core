# (C) Datadog, Inc. 2010-2018
# All rights reserved
# Licensed under Simplified BSD License (see LICENSE)
import json
import os
from os import path

import pytest
import requests

from datadog_checks.dev import TempDir, docker_run, run_command
from datadog_checks.dev.conditions import CheckEndpoints, WaitFor

from .common import IS_AIRFLOW_2, PASSWORD, URL, USERNAME, WORKLOAD_DAG_ID

HERE = os.path.dirname(os.path.abspath(__file__))

API_URL = URL + ('/api/v1' if IS_AIRFLOW_2 else '/api/v2')
HEALTH_URL = API_URL + ('/health' if IS_AIRFLOW_2 else '/monitor/health')


def get_readme_mappings():
    with open(path.join(HERE, '..', 'README.md'), 'r') as f:
        readme = f.read()

    start = readme.find('dogstatsd_mapper_profiles:')
    end = readme[start:].find('```')
    return readme[start : start + end]


def read_fixture_file(fname):
    with open(os.path.join(HERE, 'fixtures', fname)) as f:
        return json.loads(f.read())


def api_auth() -> dict:
    """Request arguments that authenticate against the REST API of the running Airflow version."""
    if IS_AIRFLOW_2:
        return {'auth': (USERNAME, PASSWORD)}

    response = requests.post(URL + '/auth/token', json={'username': USERNAME, 'password': PASSWORD}, timeout=10)
    response.raise_for_status()
    return {'headers': {'Authorization': 'Bearer {}'.format(response.json()['access_token'])}}


def components_healthy() -> bool:
    """The check reports `airflow.healthy` only when both the metadatabase and the scheduler are healthy."""
    response = requests.get(HEALTH_URL, timeout=10)
    response.raise_for_status()
    health = response.json()
    return all(health.get(component, {}).get('status') == 'healthy' for component in ('metadatabase', 'scheduler'))


def dag_registered() -> bool:
    response = requests.get('{}/dags/{}'.format(API_URL, WORKLOAD_DAG_ID), timeout=10, **api_auth())
    return response.status_code == 200


def airflow_cli(*args: str):
    run_command(['docker', 'exec', 'airflow-server', 'airflow', *args], capture=True, check=True)


def start_workload():
    airflow_cli('dags', 'unpause', WORKLOAD_DAG_ID)
    airflow_cli('dags', 'trigger', WORKLOAD_DAG_ID)


def task_running() -> bool:
    response = requests.get(
        '{}/dags/{}/dagRuns/~/taskInstances'.format(API_URL, WORKLOAD_DAG_ID),
        params={'state': 'running'},
        timeout=10,
        **api_auth(),
    )
    response.raise_for_status()
    return response.json().get('total_entries', 0) >= 1


@pytest.fixture(scope='session')
def dd_environment(instance):
    datadog_config = """
dogstatsd_metrics_stats_enable: true
"""
    with TempDir() as temp_dir:
        with open(path.join(temp_dir, 'datadog.yaml'), 'w') as f:
            f.write(datadog_config + get_readme_mappings())

        with docker_run(
            os.path.join(HERE, 'compose', 'docker-compose.yaml'),
            build=True,
            conditions=[
                CheckEndpoints(HEALTH_URL, attempts=120),
                WaitFor(components_healthy, attempts=120),
                WaitFor(dag_registered, attempts=120),
                start_workload,
                WaitFor(task_running, attempts=120, wait=2),
            ],
        ):
            yield (
                instance,
                {
                    'docker_volumes': ['{}/datadog.yaml:/etc/datadog-agent/datadog.yaml'.format(temp_dir)],
                },
            )


@pytest.fixture(scope='session')
def instance():
    return {'url': URL, 'username': USERNAME, 'password': PASSWORD}


@pytest.fixture
def task_instance():
    return read_fixture_file('task.json')
