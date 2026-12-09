# (C) Datadog, Inc. 2010-2018
# All rights reserved
# Licensed under Simplified BSD License (see LICENSE)
import json
from urllib.parse import urlparse

import mock
import pytest
import requests

from datadog_checks.airflow import AirflowCheck
from datadog_checks.base import AgentCheck

from . import common
from .conftest import read_fixture_file

TAGS = ['url:http://localhost:8080', 'key:my-tag']
TASK_INSTANCES_PATH = '/dags/~/dagRuns/~/taskInstances?state=running'
STABLE_HEALTH = {'metadatabase': {'status': 'healthy'}, 'scheduler': {'status': 'healthy'}}


def airflow_2_version(url):
    """Answer only the Airflow 2 version probe, like an Airflow 2 instance."""
    return '2.6.2' if '/api/v1/' in url else None


def airflow_3_routes(overrides=None):
    """Responses of an Airflow 3 API server, as captured from the E2E environment."""
    routes = {
        ('get', '/api/v2/version'): (200, read_fixture_file('airflow3_version.json')),
        ('get', '/api/v2/monitor/health'): (200, read_fixture_file('airflow3_health.json')),
        ('post', '/auth/token'): (201, {'access_token': 'token-1'}),
        ('get', '/api/v2' + TASK_INSTANCES_PATH): (200, read_fixture_file('airflow3_task_instances.json')),
    }
    routes.update(overrides or {})
    return routes


def mock_airflow(routes):
    """
    Patch the HTTP session with one that answers `(method, path)` from `routes`, and 404 otherwise.

    A route maps to a `(status_code, payload)` tuple, or to a list of them answered in turn.
    Returns the patcher and the list of prepared requests the check sent, in order.
    """
    session = mock.MagicMock()
    remaining = {route: list(answer) if isinstance(answer, list) else [answer] for route, answer in routes.items()}
    sent = []

    def respond(method):
        def handler(url, **options):
            # Like `requests.Session`, a request without its own auth uses the session's, the configured basic auth
            auth = options.get('auth') if options.get('auth') is not None else session.auth
            request = requests.Request(
                method.upper(), url, headers=options.get('headers'), json=options.get('json'), auth=auth
            ).prepare()
            sent.append(request)

            parsed = urlparse(url)
            path = parsed.path + ('?' + parsed.query if parsed.query else '')
            answers = remaining.get((method, path), [(404, {'detail': 'Not Found'})])
            status_code, payload = answers.pop(0) if len(answers) > 1 else answers[0]

            response = requests.Response()
            response.status_code = status_code
            response.url = url
            response.request = request
            response._content = json.dumps(payload).encode()
            return response

        return handler

    session.get.side_effect = respond('get')
    session.post.side_effect = respond('post')
    return mock.patch('datadog_checks.base.utils.http.requests.Session', return_value=session), sent


def requests_to(sent, method, path):
    return [r for r in sent if r.method == method.upper() and urlparse(r.url).path == path]


def test_service_checks_cannot_connect(aggregator):
    check = AirflowCheck('airflow', {}, [common.INSTANCE_WRONG_URL])
    check.check(None)

    tags = ['key:my-tag', 'url:http://localhost:5555']

    aggregator.assert_service_check('airflow.can_connect', AgentCheck.CRITICAL, tags=tags, count=1)
    aggregator.assert_metric('airflow.can_connect', 0, tags=tags, count=1)

    aggregator.assert_all_metrics_covered()


@pytest.mark.parametrize(
    'json_resp, expected_healthy_status, expected_healthy_value',
    [({'status': 'OK'}, AgentCheck.OK, 1), ({'status': 'KO'}, AgentCheck.CRITICAL, 0), ({}, AgentCheck.CRITICAL, 0)],
)
def test_service_checks_healthy_exp(aggregator, json_resp, expected_healthy_status, expected_healthy_value):
    instance = common.FULL_CONFIG['instances'][0]
    check = AirflowCheck('airflow', common.FULL_CONFIG, [instance])

    with mock.patch('datadog_checks.airflow.airflow.AirflowCheck._get_version', return_value=None):
        mock_session = mock.MagicMock()
        with mock.patch('datadog_checks.base.utils.http.requests.Session', return_value=mock_session):
            mock_resp = mock.MagicMock(status_code=200)
            mock_resp.json.side_effect = [json_resp]
            mock_session.get.return_value = mock_resp

            check.check(None)

    tags = ['key:my-tag', 'url:http://localhost:8080']

    aggregator.assert_service_check('airflow.healthy', expected_healthy_status, tags=tags, count=1)
    aggregator.assert_metric('airflow.healthy', expected_healthy_value, tags=tags, count=1)


@pytest.mark.parametrize(
    'metadb_status, scheduler_status, expected_healthy_status, expected_healthy_value',
    [
        ('healthy', 'healthy', AgentCheck.OK, 1),
        ('unhealthy', 'healthy', AgentCheck.CRITICAL, 0),
        ('healthy', 'unhealthy', AgentCheck.CRITICAL, 0),
    ],
)
def test_service_checks_healthy_stable(
    aggregator, metadb_status, scheduler_status, expected_healthy_status, expected_healthy_value
):  # Stable is only defined in the context of Airflow 2
    instance = common.FULL_CONFIG['instances'][0]
    check = AirflowCheck('airflow', common.FULL_CONFIG, [instance])

    with mock.patch('datadog_checks.airflow.airflow.AirflowCheck._get_version', side_effect=airflow_2_version):
        mock_session = mock.MagicMock()
        with mock.patch('datadog_checks.base.utils.http.requests.Session', return_value=mock_session):
            mock_resp = mock.MagicMock(status_code=200)
            mock_resp.json.side_effect = [
                {'metadatabase': {'status': metadb_status}, 'scheduler': {'status': scheduler_status}},
                {'status': 'OK'},
            ]
            mock_session.get.return_value = mock_resp

            check.check(None)

    tags = ['key:my-tag', 'url:http://localhost:8080']

    aggregator.assert_service_check('airflow.healthy', expected_healthy_status, tags=tags, count=1)
    aggregator.assert_metric('airflow.healthy', expected_healthy_value, tags=tags, count=1)


def test_dag_total_tasks(aggregator, task_instance):
    instance = common.FULL_CONFIG['instances'][0]
    check = AirflowCheck('airflow', common.FULL_CONFIG, [instance])

    with mock.patch('datadog_checks.airflow.airflow.AirflowCheck._get_version', side_effect=airflow_2_version):
        req = mock.MagicMock()
        with mock.patch('datadog_checks.base.utils.http.requests.Session', return_value=req):
            mock_resp = mock.MagicMock(status_code=200)
            mock_resp.json.side_effect = [
                {'metadatabase': {'status': 'healthy'}, 'scheduler': {'status': 'healthy'}},
                task_instance,
            ]
            req.get.return_value = mock_resp

            check.check(None)

    aggregator.assert_metric('airflow.dag.task.total_running', value=1, count=1)


def test_dag_task_ongoing_duration(aggregator, task_instance):
    instance = common.FULL_CONFIG['instances'][0]
    check = AirflowCheck('airflow', common.FULL_CONFIG, [instance])

    with mock.patch('datadog_checks.airflow.airflow.AirflowCheck._get_version', side_effect=airflow_2_version):
        req = mock.MagicMock()
        with mock.patch('datadog_checks.base.utils.http.requests.Session', return_value=req):
            mock_resp = mock.MagicMock(status_code=200)
            mock_resp.json.side_effect = [
                {'metadatabase': {'status': 'healthy'}, 'scheduler': {'status': 'healthy'}},
            ]
            req.get.return_value = mock_resp
            with mock.patch(
                'datadog_checks.airflow.airflow.AirflowCheck._get_all_task_instances',
                return_value=task_instance.get('task_instances'),
            ):
                check.check(None)

    aggregator.assert_metric(
        'airflow.dag.task.ongoing_duration',
        tags=['key:my-tag', 'url:http://localhost:8080', 'dag_id:tutorial', 'task_id:sleep'],
        count=1,
    )


@pytest.mark.parametrize(
    "collect_ongoing_duration, should_call_method",
    [
        pytest.param(
            True,
            [
                mock.call(
                    'http://localhost:8080/api/v1/dags/~/dagRuns/~/taskInstances?state=running',
                    ['url:http://localhost:8080', 'key:my-tag'],
                    use_jwt=False,
                )
            ],
            id="collect",
        ),
        pytest.param(
            False,
            [],
            id="don't collect",
        ),
    ],
)
def test_config_collect_ongoing_duration(collect_ongoing_duration, should_call_method):
    instance = {**common.FULL_CONFIG['instances'][0], 'collect_ongoing_duration': collect_ongoing_duration}
    check = AirflowCheck('airflow', common.FULL_CONFIG, [instance])

    with mock.patch('datadog_checks.airflow.airflow.AirflowCheck._get_version', side_effect=airflow_2_version):
        req = mock.MagicMock()
        with mock.patch('datadog_checks.base.utils.http.requests.Session', return_value=req):
            mock_resp = mock.MagicMock(status_code=200)
            mock_resp.json.side_effect = [
                {'metadatabase': {'status': 'healthy'}, 'scheduler': {'status': 'healthy'}},
            ]
            req.get.return_value = mock_resp

            with mock.patch(
                'datadog_checks.airflow.airflow.AirflowCheck._get_all_task_instances'
            ) as mock_get_all_task_instances:
                check.check(None)

                # Assert method calls
                mock_get_all_task_instances.assert_has_calls(should_call_method, any_order=False)


@pytest.mark.parametrize(
    'routes, health_path, task_instances_path',
    [
        pytest.param(airflow_3_routes(), '/api/v2/monitor/health', '/api/v2/dags/~/dagRuns/~/taskInstances', id='3'),
        pytest.param(
            {
                ('get', '/api/v1/version'): (200, {'version': '2.11.0'}),
                ('get', '/api/v1/health'): (200, STABLE_HEALTH),
            },
            '/api/v1/health',
            '/api/v1/dags/~/dagRuns/~/taskInstances',
            id='2',
        ),
        pytest.param(
            {('get', '/api/experimental/test'): (200, {'status': 'OK'})}, '/api/experimental/test', None, id='1'
        ),
    ],
)
def test_api_detection(aggregator, dd_run_check, routes, health_path, task_instances_path):
    check = AirflowCheck('airflow', {}, [common.INSTANCE])
    patcher, sent = mock_airflow(routes)
    with patcher:
        dd_run_check(check)

    assert len(requests_to(sent, 'get', health_path)) == 1
    if task_instances_path:
        assert len(requests_to(sent, 'get', task_instances_path)) == 1
    aggregator.assert_service_check('airflow.can_connect', AgentCheck.OK, tags=TAGS, count=1)
    aggregator.assert_service_check('airflow.healthy', AgentCheck.OK, tags=TAGS, count=1)
    aggregator.assert_metric('airflow.healthy', 1, tags=TAGS, count=1)


def test_detected_api_reused_until_health_fails(dd_run_check):
    check = AirflowCheck('airflow', {}, [common.INSTANCE])
    patcher, sent = mock_airflow(
        {
            ('get', '/api/v1/version'): (200, {'version': '2.11.0'}),
            ('get', '/api/v1/health'): [(200, STABLE_HEALTH), (200, STABLE_HEALTH), (503, {}), (200, STABLE_HEALTH)],
        }
    )
    with patcher:
        for _ in range(4):
            dd_run_check(check)

    # Detected on the first run, and again after the failed health request of the third run
    assert len(requests_to(sent, 'get', '/api/v2/version')) == 2
    assert len(requests_to(sent, 'get', '/api/v1/version')) == 2


def test_airflow_3_task_metrics_with_jwt(aggregator, dd_run_check):
    check = AirflowCheck('airflow', {}, [common.INSTANCE])
    patcher, sent = mock_airflow(airflow_3_routes())
    with patcher:
        dd_run_check(check)

    (token_request,) = requests_to(sent, 'post', '/auth/token')
    assert json.loads(token_request.body) == {'username': 'airflow', 'password': 'airflow'}
    (task_request,) = requests_to(sent, 'get', '/api/v2/dags/~/dagRuns/~/taskInstances')
    assert task_request.headers['Authorization'] == 'Bearer token-1'

    aggregator.assert_metric('airflow.dag.task.total_running', 1, tags=TAGS, count=1)
    aggregator.assert_metric(
        'airflow.dag.task.ongoing_duration', tags=TAGS + ['dag_id:tutorial', 'task_id:sleep'], count=1
    )


def test_airflow_3_jwt_reused_and_refreshed_on_401(aggregator, dd_run_check):
    check = AirflowCheck('airflow', {}, [common.INSTANCE])
    task_instances = read_fixture_file('airflow3_task_instances.json')
    patcher, sent = mock_airflow(
        airflow_3_routes(
            {
                ('post', '/auth/token'): [(201, {'access_token': 'token-1'}), (201, {'access_token': 'token-2'})],
                ('get', '/api/v2' + TASK_INSTANCES_PATH): [
                    (200, task_instances),
                    (401, {'detail': 'Token Expired'}),
                    (200, task_instances),
                ],
            }
        )
    )
    with patcher:
        dd_run_check(check)
        dd_run_check(check)

    task_requests = requests_to(sent, 'get', '/api/v2/dags/~/dagRuns/~/taskInstances')
    assert [r.headers['Authorization'] for r in task_requests] == [
        'Bearer token-1',
        'Bearer token-1',
        'Bearer token-2',
    ]
    assert len(requests_to(sent, 'post', '/auth/token')) == 2
    aggregator.assert_metric('airflow.dag.task.total_running', 1, tags=TAGS, count=2)


def test_airflow_3_without_credentials(aggregator, dd_run_check):
    instance = {'url': common.URL, 'tags': ['key:my-tag']}
    check = AirflowCheck('airflow', {}, [instance])
    patcher, sent = mock_airflow(
        airflow_3_routes({('get', '/api/v2' + TASK_INSTANCES_PATH): (401, {'detail': 'Not authenticated'})})
    )
    with patcher:
        dd_run_check(check)

    assert requests_to(sent, 'post', '/auth/token') == []
    aggregator.assert_service_check('airflow.can_connect', AgentCheck.OK, tags=TAGS, count=1)
    aggregator.assert_service_check('airflow.healthy', AgentCheck.OK, tags=TAGS, count=1)
    aggregator.assert_metric('airflow.dag.task.total_running', count=0)
