# (C) Datadog, Inc. 2024-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
import pytest

from datadog_checks.base import AgentCheck
from datadog_checks.dev.utils import get_metadata_metrics

from . import common
from .common import WORKLOAD_DAG_ID, WORKLOAD_TASK_ID


@pytest.mark.e2e
@common.requires_airflow_2_api
def test_service_checks_e2e(dd_agent_check):
    aggregator = dd_agent_check(common.FULL_CONFIG)

    assert_service_checks(aggregator)


def assert_service_checks(aggregator):
    tags = ['key:my-tag', 'url:http://localhost:8080']

    aggregator.assert_service_check('airflow.can_connect', AgentCheck.OK, tags=tags, count=1)
    aggregator.assert_metric('airflow.can_connect', 1, tags=tags, count=1)

    aggregator.assert_service_check('airflow.healthy', AgentCheck.OK, tags=tags, count=1)
    aggregator.assert_metric('airflow.healthy', 1, tags=tags, count=1)

    # The environment keeps the workload DAG's `sleep` task running
    aggregator.assert_metric('airflow.dag.task.total_running', tags=tags, count=1)
    assert aggregator.metrics('airflow.dag.task.total_running')[0].value >= 1
    aggregator.assert_metric(
        'airflow.dag.task.ongoing_duration',
        tags=tags + ['dag_id:{}'.format(WORKLOAD_DAG_ID), 'task_id:{}'.format(WORKLOAD_TASK_ID)],
        at_least=1,
    )

    aggregator.assert_all_metrics_covered()
    # metadata.csv lists `airflow.can_connect` and `airflow.healthy` as `count`, but the check submits
    # them as gauges, so only metric names are compared.
    aggregator.assert_metrics_using_metadata(get_metadata_metrics(), check_metric_type=False)
