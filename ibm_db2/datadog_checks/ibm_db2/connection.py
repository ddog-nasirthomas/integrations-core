# (C) Datadog, Inc. 2026-present
# All rights reserved
# Licensed under a 3-clause BSD style license (see LICENSE)
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterator

import ibm_db

from datadog_checks.base.utils.db.sql_commenter import add_sql_comment

from .utils import is_hadr_standby_rejection, scrub_connection_string

if TYPE_CHECKING:
    from .config_models import InstanceConfig
    from .ibm_db2 import IbmDb2Check


class Db2ConnectionError(Exception):
    """Exception raised when a Db2 connection cannot be established."""


class Db2HadrStandbyError(Db2ConnectionError):
    """Raised instead of `Db2ConnectionError` when HADR is enabled and the server is a standby rejecting clients."""


def get_connection_data(
    db: str,
    username: str,
    password: str,
    host: str | None,
    port: int | None,
    security: str | None,
    tls_cert: str | None,
    connection_timeout: int | None,
) -> tuple[str, str, str]:
    if host:
        target = 'database={};hostname={};port={};protocol=tcpip;uid={};pwd={}'.format(
            db, host, port, username, password
        )
        username = ''
        password = ''
        if security == 'ssl':
            target = '{};security=ssl;'.format(target)
        if tls_cert:
            target = '{};security=ssl;sslservercertificate={}'.format(target, tls_cert)
        if connection_timeout:
            target = '{};connecttimeout={}'.format(target, connection_timeout)
    else:  # no cov
        target = db

    return target, username, password


class Db2Connection:
    def __init__(self, check: IbmDb2Check, config: InstanceConfig, on_reconnect: Callable[[], None] | None = None):
        self._check = check
        self._config = config
        self._on_reconnect = on_reconnect
        self.conn = None
        # Whether the last connection attempt reached an HADR standby that rejects clients. Only set with HADR enabled.
        self.hadr_standby = False

    def connect(self) -> None:
        """
        Open a new connection, leaving `conn` as `None` if it fails.

        With HADR enabled, a rejection with SQL1776N reason code 1 sets `hadr_standby`.
        """
        target, username, password = get_connection_data(
            self._config.db,
            self._config.username,
            self._config.password,
            self._config.host,
            self._config.port,
            self._config.security,
            self._config.tls_cert,
            self._config.connection_timeout,
        )

        # Get column names in lower case
        connection_options = {ibm_db.ATTR_CASE: ibm_db.CASE_LOWER}

        self.hadr_standby = False
        try:
            self._check.log.debug("Attempting to connect to Db2 with `%s`...", scrub_connection_string(target))
            self.conn = ibm_db.connect(target, username, password, connection_options)
        except Exception as e:
            self.conn = None
            if self._config.hadr.enabled and is_hadr_standby_rejection(str(e)):
                self.hadr_standby = True
                self._check.log.debug(
                    'Database `%s` is an HADR standby that rejects client connections: %s', self._config.db, e
                )
                return
            if self._config.host:
                self._check.log.error('Unable to connect with `%s`: %s', scrub_connection_string(target), e)
            else:  # no cov
                self._check.log.error('Unable to connect to database `%s` as user `%s`: %s', target, username, e)

    def ensure_connected(self) -> Any:
        """Return an active driver connection, or raise `Db2ConnectionError` if connecting fails."""
        if self.conn is not None and ibm_db.active(self.conn):
            return self.conn

        self.close()
        self.connect()
        if self.conn is None:
            raise self._connection_error()
        if self._on_reconnect is not None:
            self._on_reconnect()
        return self.conn

    def iter_rows(self, query: str, method: Callable[[Any], Any]) -> Iterator[Any]:
        """
        Execute `query` and yield rows fetched with `method` (an `ibm_db` fetch function).

        If execution fails, reconnects once, calls `on_reconnect`, and retries. Raises
        `Db2ConnectionError` if the reconnect fails, or `Db2HadrStandbyError` if it reaches
        an HADR standby that rejects clients.
        """
        query = add_sql_comment(query, service='datadog-agent')
        # https://github.com/ibmdb/python-ibmdb/wiki/APIs
        try:
            cursor = ibm_db.exec_immediate(self.conn, query)
        except Exception as e:
            error = str(e)
            self._check.log.error("Error executing query: %s.\nAttempting to reconnect", error)
            # ToDo: Probably the best strategy here would be to just set self.conn = None, abort the current check run
            # and retry on the next check run.
            self.connect()
            if self._on_reconnect is not None:
                self._on_reconnect()
            if self.conn is None:
                raise self._connection_error()

            cursor = ibm_db.exec_immediate(self.conn, query)

        row = method(cursor)
        while row is not False:
            yield row

            # Get next row, if any
            row = method(cursor)

    def _connection_error(self) -> Db2ConnectionError:
        if self.hadr_standby:
            return Db2HadrStandbyError("The server is an HADR standby that rejects client connections")
        return Db2ConnectionError("Unable to create new connection")

    def close(self) -> None:
        if self.conn is None:
            return
        try:
            ibm_db.close(self.conn)
        except Exception as e:
            self._check.log.debug("Error closing Db2 connection: %s", e)
        self.conn = None
