# (C) Datadog, Inc. 2019
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
from copy import copy
from datetime import datetime

import requests
from requests.auth import AuthBase

from datadog_checks.base import AgentCheck, ConfigurationError
from datadog_checks.base.utils.time import get_timestamp

AIRFLOW_STATUS_OK = "OK"
AIRFLOW_STABLE_STATUS_OK = "healthy"

# REST APIs served by each Airflow major version
API_EXPERIMENTAL = 'experimental'  # Airflow 1
API_V1 = 'v1'  # Airflow 2
API_V2 = 'v2'  # Airflow 3

HEALTH_PATHS = {
    API_EXPERIMENTAL: '/api/experimental/test',
    API_V1: '/api/v1/health',
    API_V2: '/api/v2/monitor/health',
}


class BearerTokenAuth(AuthBase):
    """Send an Airflow 3 JWT in the `Authorization` header."""

    def __init__(self, token: str):
        self._token = token

    def __call__(self, request: requests.PreparedRequest) -> requests.PreparedRequest:
        request.headers['Authorization'] = 'Bearer {}'.format(self._token)
        return request


class AirflowCheck(AgentCheck):
    def __init__(self, name, init_config, instances):
        super(AirflowCheck, self).__init__(name, init_config, instances)

        self._url = self.instance.get('url', '')
        self._tags = self.instance.get('tags', [])
        self._collect_ongoing_duration = self.instance.get('collect_ongoing_duration', True)
        self._username = self.instance.get('username')
        self._password = self.instance.get('password')
        # The stable REST API detected on a previous run, reused until the health request fails
        self._api = None
        # Airflow 3 JWT, reused until the API server rejects it
        self._jwt_token = None
        # The Agent only makes one attempt to instantiate each AgentCheck so any errors occurring
        # in `__init__` are logged just once, making it difficult to spot. Therefore, we emit
        # potential configuration errors as part of the check run phase.
        # The configuration is only parsed once if it succeed, otherwise it's retried.
        self.check_initializations.append(self._parse_config)

    def check(self, _):
        tags = ['url:{}'.format(self._url)] + self._tags
        can_connect_status = AgentCheck.OK

        api = self._api or self._detect_api()
        if api == API_EXPERIMENTAL:
            submit_metrics = self._submit_healthy_metrics_experimental
        else:
            submit_metrics = self._submit_healthy_metrics_stable

        resp = self._get_json(self._url + HEALTH_PATHS[api])
        if resp is None:
            can_connect_status = AgentCheck.CRITICAL
            # Detect the API again on the next run, in case Airflow was upgraded or downgraded in the meantime
            self._api = None
        else:
            submit_metrics(resp, tags)
            # Only calculate task duration for stable API
            if api != API_EXPERIMENTAL and self._collect_ongoing_duration:
                task_instances = self._get_all_task_instances(
                    '{}/api/{}/dags/~/dagRuns/~/taskInstances?state=running'.format(self._url, api),
                    tags,
                    use_jwt=api == API_V2 and bool(self._username and self._password),
                )
                if task_instances:
                    self._calculate_task_ongoing_duration(task_instances, tags)
                else:
                    self.log.info("No running tasks found")

        self.service_check('airflow.can_connect', can_connect_status, tags=tags)
        self.gauge('airflow.can_connect', int(can_connect_status == AgentCheck.OK), tags=tags)

    def _detect_api(self):
        """Return the REST API served by the Airflow instance, trying the newest one first."""
        # Only Airflow 3 serves `/api/v2`, and its version endpoint needs no authentication
        if self._get_version(self._url + '/api/v2/version'):
            self._api = API_V2
        elif self._get_version(self._url + '/api/v1/version'):
            self._api = API_V1
        else:
            # Not cached: Airflow 1 has no version endpoint that confirms it
            return API_EXPERIMENTAL
        return self._api

    def _get_version(self, url):
        """Get version from the stable API `/api/v1/version` or `/api/v2/version`"""
        try:
            resp_payload = self.http.get(url)
            resp_payload.raise_for_status()
            resp_payload = resp_payload.json()
        except Exception as e:
            self.log.debug("Couldn't collect version from URL: %s with exception: %s", url, e)
        else:
            version = resp_payload.get('version')
            if version:
                self.log.debug("Airflow version: %s", version)
            return version

    def _submit_healthy_metrics_experimental(self, resp, tags):
        if resp.get('status') == AIRFLOW_STATUS_OK:
            health_status = AgentCheck.OK
        else:
            health_status = AgentCheck.CRITICAL

        self.service_check('airflow.healthy', health_status, tags=tags)
        self.gauge('airflow.healthy', int(health_status == AgentCheck.OK), tags=tags)

    def _submit_healthy_metrics_stable(self, resp, tags):
        metadb_status = resp.get('metadatabase', {}).get('status')
        scheduler_status = resp.get('scheduler', {}).get('status')

        if metadb_status == AIRFLOW_STABLE_STATUS_OK and scheduler_status == AIRFLOW_STABLE_STATUS_OK:
            health_status = AgentCheck.OK
            self.service_check('airflow.healthy', health_status, tags=tags)
        else:
            health_status = AgentCheck.CRITICAL
            message = "Metadatabase is {} and scheduler is {}".format(metadb_status, scheduler_status)
            self.service_check('airflow.healthy', health_status, tags=tags, message=message)

        self.gauge('airflow.healthy', int(health_status == AgentCheck.OK), tags=tags)

    def _get_all_task_instances(self, url, tags, use_jwt=False):
        resp = self._get_json(url, use_jwt=use_jwt)
        if not resp:
            return None

        total_tasks = resp.get('total_entries')
        self.log.info("Total running tasks: %s", total_tasks)
        self.gauge('airflow.dag.task.total_running', total_tasks, tags=tags)

        return resp.get('task_instances')

    def _calculate_task_ongoing_duration(self, tasks, tags):
        """
        Calculate the ongoing duration of each task in the given list of tasks.
        """

        for task in tasks:
            dag_task_tags = copy(tags)
            task_id = task.get('task_id')
            dag_id = task.get('dag_id')
            start_date = task.get('start_date')

            # Add tags for each task
            dag_task_tags.append('dag_id:{}'.format(dag_id))
            dag_task_tags.append('task_id:{}'.format(task_id))

            # Calculate ongoing duration
            ongoing_duration = get_timestamp() - datetime.fromisoformat((start_date)).timestamp()
            self.gauge('airflow.dag.task.ongoing_duration', ongoing_duration, tags=dag_task_tags)

    def _parse_config(self):
        if not self._url:
            raise ConfigurationError('Missing configuration: url')

    def _get_json(self, url, use_jwt=False):
        try:
            resp = self._get_with_jwt(url) if use_jwt else self.http.get(url)
            resp.raise_for_status()
            return resp.json()
        except (requests.exceptions.HTTPError, requests.exceptions.ConnectionError) as e:
            self.warning(
                "Couldn't connect to URL: %s with exception: %s. Please verify the address is reachable", url, e
            )
        except requests.exceptions.Timeout as e:
            self.warning("Connection timeout when connecting to %s: %s", url, e)
        return None

    def _get_with_jwt(self, url):
        """
        Send a GET request with an Airflow 3 JWT, requesting a new token when the cached one has expired.

        Errors from the token request propagate to the caller.
        """
        if self._jwt_token is None:
            self._jwt_token = self._fetch_jwt_token()

        resp = self._get_with_bearer_token(url)
        # The API server answers 401 to an expired token
        if resp.status_code == 401:
            self.log.debug("Airflow rejected the cached JWT for URL: %s, requesting a new one", url)
            self._jwt_token = self._fetch_jwt_token()
            resp = self._get_with_bearer_token(url)
        return resp

    def _get_with_bearer_token(self, url):
        # The configured basic auth would overwrite an `Authorization` header, so the token replaces it as the
        # request's auth
        return self.http.get(url, auth=BearerTokenAuth(self._jwt_token))

    def _fetch_jwt_token(self):
        """Exchange the configured username and password for a JWT through the Airflow 3 auth manager."""
        # A token request failing midway must not leave a stale token behind
        self._jwt_token = None
        resp = self.http.post(self._url + '/auth/token', json={'username': self._username, 'password': self._password})
        resp.raise_for_status()
        return resp.json()['access_token']
