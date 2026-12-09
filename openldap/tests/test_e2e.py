# (C) Datadog, Inc. 2018-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)

import pytest

from datadog_checks.dev.utils import get_metadata_metrics

from .common import _check


@pytest.mark.e2e
def test_check(dd_agent_check, check, instance):
    tags = ["url:{}".format(instance["url"]), "test:integration"]
    aggregator = dd_agent_check(instance, rate=True)
    _check(aggregator, check, tags)
    aggregator.assert_metrics_using_metadata(get_metadata_metrics())
