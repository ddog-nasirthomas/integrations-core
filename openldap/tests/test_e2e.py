# (C) Datadog, Inc. 2018-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)

import pytest

from datadog_checks.dev.utils import get_metadata_metrics

from .common import CERTS_DIR, E2E_CERTS_DIR, _check


@pytest.mark.e2e
def test_check(dd_agent_check, check, instance):
    tags = ["url:{}".format(instance["url"]), "test:integration"]
    aggregator = dd_agent_check(instance, rate=True)
    _check(aggregator, check, tags)
    aggregator.assert_metrics_using_metadata(get_metadata_metrics())


@pytest.mark.e2e
def test_check_sasl_external(dd_agent_check, check, instance_sasl_external):
    # The certificates are mounted at another path in the Agent container
    for option in ('ssl_cert', 'ssl_key'):
        instance_sasl_external[option] = instance_sasl_external[option].replace(CERTS_DIR, E2E_CERTS_DIR)
    tags = ["url:{}".format(instance_sasl_external["url"]), "test:integration"]
    aggregator = dd_agent_check(instance_sasl_external, rate=True)
    _check(aggregator, check, tags)
    aggregator.assert_metrics_using_metadata(get_metadata_metrics())
