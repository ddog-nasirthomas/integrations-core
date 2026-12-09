# (C) Datadog, Inc. 2024-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
import pytest

from datadog_checks.airflow import AirflowCheck

from . import common
from .test_e2e import assert_service_checks


@pytest.mark.usefixtures('dd_environment')
@common.requires_airflow_2_api
def test_service_checks_integration(aggregator, dd_run_check):
    check = AirflowCheck('airflow', common.FULL_CONFIG, [common.INSTANCE])
    dd_run_check(check)

    assert_service_checks(aggregator)
