"""Database access: one small pool, read-only time-bounded transactions, safe errors.

All SQL of the app lives in this module and ``queries.py``. Every psycopg error is
mapped to a fixed message (raw server messages can contain values) and the
privilege contract is verified before any data is served (``contract.py``).
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from .config import Settings


class DataError(Exception):
    """An error that is safe to show: fixed code, fixed message, HTTP status."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


UNAVAILABLE = (503, "db_unavailable", "データベースに接続できません")


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pool: ConnectionPool | None = None
        self._lock = threading.Lock()

    def _get_pool(self) -> ConnectionPool:
        if not self.settings.database_url:
            raise DataError(503, "not_configured", "WEB_DATABASE_URL が設定されていません")
        with self._lock:
            if self._pool is None:
                self._pool = ConnectionPool(
                    self.settings.database_url, min_size=0, max_size=self.settings.pool_max,
                    timeout=5, open=True, kwargs={
                        "row_factory": dict_row, "connect_timeout": 5,
                        "application_name": "romlogger-web"})
            return self._pool

    def close(self) -> None:
        with self._lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None

    @contextmanager
    def read(self):
        """Yield a connection inside one READ ONLY, REPEATABLE READ transaction."""
        try:
            pool = self._get_pool()
            with pool.connection() as conn:
                with conn.transaction():
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    # effective_io_concurrency: the default (1) waits for one page at a time, which
                    # is what makes the first read of a drive slow when it is not in memory.
                    # jit: compiling took 1-2 s of queries that otherwise need well under a second.
                    conn.execute("SELECT set_config('statement_timeout', %s, true),"
                                 " set_config('effective_io_concurrency', '100', true),"
                                 " set_config('jit', 'off', true)",
                                 (str(self.settings.statement_timeout_ms),))
                    yield conn
        except DataError:
            raise
        except PoolTimeout:
            raise DataError(503, "db_busy", "データベースが混雑しています。少し待ってから、もう一度お試しください") from None
        except psycopg.errors.QueryCanceled:
            raise DataError(504, "db_timeout", "時間内に終わりませんでした。範囲を狭めてください") from None
        except psycopg.errors.InvalidParameterValue:
            # e.g. a time zone name PostgreSQL does not know
            raise DataError(422, "invalid_parameter", "指定値をデータベースが受け付けませんでした") from None
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn,
                psycopg.errors.InsufficientPrivilege):
            raise DataError(503, "schema_mismatch", "データベースの構成がこのバージョンに合いません") from None
        except psycopg.Error:
            raise DataError(*UNAVAILABLE) from None
