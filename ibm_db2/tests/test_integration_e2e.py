# (C) Datadog, Inc. 2019-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
from collections.abc import Callable

import pytest

from datadog_checks.base import AgentCheck
from datadog_checks.base.stubs.aggregator import AggregatorStub
from datadog_checks.dev.utils import get_metadata_metrics
from datadog_checks.ibm_db2 import IbmDb2Check

from . import metrics
from .common import DB2_HADR_READS_OFF

# These tests target the standalone server; the reads-off HADR pair has its own test.
standalone = pytest.mark.skipif(DB2_HADR_READS_OFF, reason='Runs against the standalone server')


@standalone
@pytest.mark.integration
@pytest.mark.usefixtures('dd_environment')
def test_standard(aggregator, instance):
    check = IbmDb2Check('ibm_db2', {}, [instance])
    check.check(instance)

    _assert_standard(aggregator)


@standalone
@pytest.mark.e2e
def test_e2e(dd_agent_check, instance):
    aggregator = dd_agent_check(instance, rate=True)

    _assert_standard(aggregator)


@standalone
@pytest.mark.e2e
def test_dbm_e2e(dd_agent_check: Callable[..., AggregatorStub], instance: dict):
    """The packaged Agent emits query deltas and FQT with real obfuscation, metadata, and identity."""
    instance.update(
        dbm=True,
        min_collection_interval=0.01,
        query_metrics={'collection_interval': 0.01},
        database_identifier={'template': '$host:$port'},
        custom_queries=[
            {
                'metric_prefix': 'dbm_e2e',
                'query': "SELECT COUNT(*) FROM SYSCAT.TABLES WHERE TABNAME = 'dbm_e2e_literal' AND CARD > 424242",
                'columns': [{'name': 'count', 'type': 'gauge'}],
            }
        ],
    )
    # Execute the workload on every collection, with enough runs for the query-counter baseline and deltas.
    aggregator = dd_agent_check(instance, check_times=3, pause=100, env_vars={'DBM_THREADED_JOB_RUN_SYNC': 'true'})
    rows = [
        (payload, row)
        for payload in aggregator.get_event_platform_events('dbm-metrics')
        for row in payload['ibm_db2_rows']
        if 'SYSCAT.TABLES' in row['query'].upper() and 'CARD >' in row['query'].upper()
    ]
    assert rows
    payload, row = rows[-1]
    assert row['count'] > 0
    assert '?' in row['query']
    assert 'dbm_e2e_literal' not in row['query'].lower()
    assert '424242' not in row['query']
    assert 'SYSCAT.TABLES' in {table.upper() for table in row['dd_tables']}
    assert row['dd_commands'] == ['SELECT']

    samples = [
        event
        for event in aggregator.get_event_platform_events('dbm-samples')
        if event['dbm_type'] == 'fqt' and event['db']['query_signature'] == row['query_signature']
    ]
    assert len(samples) == 1
    sample = samples[0]
    assert sample['db']['statement'] == row['query']
    assert sample['db']['metadata']['tables'] == row['dd_tables']
    assert sample['db']['metadata']['commands'] == row['dd_commands']
    assert sample['db']['instance'] == instance['db']

    for event in (payload, sample):
        assert event['database_instance'] == f"{instance['host']}:{instance['port']}"
    assert sample['host'] == payload['host']


@pytest.mark.e2e
@pytest.mark.skipif(not DB2_HADR_READS_OFF, reason='Runs in the hadr-reads-off environment')
def test_e2e_hadr_reads_off(dd_agent_check: Callable[..., AggregatorStub]):
    """With `hadr` enabled, the primary reports HADR health and a standby without reads reports only that it is one."""
    aggregator = dd_agent_check(rate=True)

    def service_checks(name: str, role: str) -> list:
        return [sc for sc in aggregator.service_checks(name) if f'hadr_role:{role}' in sc.tags]

    primary = service_checks('ibm_db2.can_connect', 'primary')
    assert primary and all(sc.status == AgentCheck.OK for sc in primary)
    statuses = service_checks('ibm_db2.status', 'primary')
    assert statuses and all(sc.status == AgentCheck.OK for sc in statuses)
    # The pair has one standby, in peer state and connected.
    hadr_statuses = service_checks('ibm_db2.hadr.status', 'primary')
    assert hadr_statuses
    for sc in hadr_statuses:
        assert sc.status == AgentCheck.OK
        assert {'standby_id:1', 'db:datadog', 'foo:bar'} <= set(sc.tags)

    standby = service_checks('ibm_db2.can_connect', 'standby')
    assert standby
    for sc in standby:
        assert sc.status == AgentCheck.OK
        assert {'db:datadog', 'foo:bar'} <= set(sc.tags)
    assert len(aggregator.service_checks('ibm_db2.can_connect')) == len(primary) + len(standby)
    assert not service_checks('ibm_db2.status', 'standby')
    assert not service_checks('ibm_db2.hadr.status', 'standby')

    def identities(role: str) -> set[str]:
        return {
            tag
            for sc in service_checks('ibm_db2.can_connect', role)
            for tag in sc.tags
            if tag.startswith('database_instance:')
        }

    assert len(identities('primary')) == len(identities('standby')) == 1
    assert identities('primary') != identities('standby')

    for metric in [*metrics.STANDARD, *metrics.HADR]:
        aggregator.assert_metric_has_tag(metric, 'hadr_role:primary')
        aggregator.assert_metric_has_tag(metric, 'db:datadog')
        aggregator.assert_metric_has_tag(metric, 'foo:bar')
        aggregator.assert_metric_has_tag_prefix(metric, 'database_instance:')
    aggregator.assert_metric_has_tag('ibm_db2.hadr.log_gap', 'standby_id:1')
    standby_metrics = sorted(
        name
        for name in aggregator.metric_names
        if any('hadr_role:standby' in metric.tags for metric in aggregator.metrics(name))
    )
    assert standby_metrics == []
    aggregator.assert_all_metrics_covered()
    aggregator.assert_metrics_using_metadata(get_metadata_metrics())


def _assert_standard(aggregator):
    aggregator.assert_service_check('ibm_db2.can_connect', AgentCheck.OK)

    for metric in metrics.STANDARD:
        aggregator.assert_metric_has_tag(metric, 'db:datadog')
        aggregator.assert_metric_has_tag(metric, 'foo:bar')
        aggregator.assert_metric_has_tag_prefix(metric, 'database_hostname:')
        aggregator.assert_metric_has_tag_prefix(metric, 'database_instance:')
    aggregator.assert_all_metrics_covered()
