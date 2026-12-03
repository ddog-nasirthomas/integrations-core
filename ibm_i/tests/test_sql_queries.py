# (C) Datadog, Inc. 2021-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)

import mock
import pytest

from datadog_checks.dev.utils import get_metadata_metrics
from datadog_checks.ibm_i import IbmICheck
from datadog_checks.ibm_i.check import SystemInfo
from datadog_checks.ibm_i.config_models import InstanceConfig
from datadog_checks.ibm_i.queries import query_map


@pytest.mark.parametrize(
    "selected_message_queues,expected",
    [
        (
            [],
            'SELECT MESSAGE_QUEUE_NAME, MESSAGE_QUEUE_LIBRARY, COUNT(*), SUM(CASE WHEN SEVERITY >= 50 THEN 1 ELSE 0 END) '  # noqa:E501
            'FROM QSYS2.MESSAGE_QUEUE_INFO GROUP BY MESSAGE_QUEUE_NAME, MESSAGE_QUEUE_LIBRARY',
        ),
        (
            ['QSYSOPR'],
            'SELECT MESSAGE_QUEUE_NAME, MESSAGE_QUEUE_LIBRARY, COUNT(*), SUM(CASE WHEN SEVERITY >= 50 THEN 1 ELSE 0 END) '  # noqa:E501
            'FROM QSYS2.MESSAGE_QUEUE_INFO WHERE MESSAGE_QUEUE_NAME IN (\'QSYSOPR\') GROUP BY MESSAGE_QUEUE_NAME, MESSAGE_QUEUE_LIBRARY',  # noqa:E501
        ),
        (
            ['QSYSOPR', 'QPGMR', 'CECUSER'],
            'SELECT MESSAGE_QUEUE_NAME, MESSAGE_QUEUE_LIBRARY, COUNT(*), SUM(CASE WHEN SEVERITY >= 50 THEN 1 ELSE 0 END) '  # noqa:E501
            'FROM QSYS2.MESSAGE_QUEUE_INFO WHERE MESSAGE_QUEUE_NAME IN (\'QSYSOPR\', \'QPGMR\', \'CECUSER\') GROUP BY MESSAGE_QUEUE_NAME, MESSAGE_QUEUE_LIBRARY',  # noqa:E501
        ),
    ],
)
def test_get_message_queue_info(selected_message_queues, expected):
    instance_conf_attr = {
        "query_timeout": 1,
        "job_query_timeout": 2,
        "system_mq_query_timeout": 3,
        "severity_threshold": 50,
        "message_queue_info": {"selected_message_queues": selected_message_queues},
    }
    instance_conf = InstanceConfig.model_validate(
        instance_conf_attr,
        context={'configured_fields': frozenset(instance_conf_attr)},
    )
    qmap_output = query_map(instance_conf)
    assert qmap_output['message_queue_info']['name'] == 'message_queue_info'
    assert qmap_output['message_queue_info']['columns'] == [
        {'name': 'message_queue_name', 'type': 'tag'},
        {'name': 'message_queue_library', 'type': 'tag'},
        {'name': 'ibm_i.message_queue.size', 'type': 'gauge'},
        {'name': 'ibm_i.message_queue.critical_size', 'type': 'gauge'},
    ]
    assert qmap_output['message_queue_info']['query']['text'] == expected
    assert qmap_output['message_queue_info']['query']['timeout'] == 3


def test_subsystem_tagged_by_library(aggregator, dd_run_check):
    """Same-named subsystem descriptions in different libraries must produce distinct series."""
    instance = {'queries': [{'name': 'subsystem'}]}
    check = IbmICheck('ibm_i', {}, [instance])
    rows = [
        ['QBATCH', 'QSYS', 1, 3],
        ['QBATCH', 'MYLIB', 0, 0],
    ]
    with (
        mock.patch('datadog_checks.ibm_i.IbmICheck.fetch_system_info', return_value=SystemInfo('host', 7, 4)),
        mock.patch('datadog_checks.ibm_i.IbmICheck.execute_query', return_value=rows),
    ):
        dd_run_check(check)

    for library, active, active_jobs in (('QSYS', 1, 3), ('MYLIB', 0, 0)):
        tags = ['subsystem_name:QBATCH', f'subsystem_library:{library}']
        aggregator.assert_metric('ibm_i.subsystem.active', value=active, tags=tags, hostname='host')
        aggregator.assert_metric('ibm_i.subsystem.active_jobs', value=active_jobs, tags=tags, hostname='host')
    aggregator.assert_all_metrics_covered()
    aggregator.assert_metrics_using_metadata(get_metadata_metrics(), check_submission_type=True)
