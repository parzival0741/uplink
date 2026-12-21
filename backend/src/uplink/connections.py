"""Limit live PostgreSQL sessions without pooling transaction or worker state."""

from threading import BoundedSemaphore

import psycopg


class Busy(Exception):
    """The process exhausted its PostgreSQL budget."""


class PostgreSQL(psycopg.Connection):
    _budget = None

    def execute(self, query, params=None):
        return super().execute(query.replace("?", "%s"), params)

    def close(self):
        try:
            super().close()
        finally:
            # Both context-manager exit and closing() may call close().
            budget, self._budget = self._budget, None
            if budget is not None:
                budget.release()


class Budget:
    def __init__(self, limit):
        if limit < 1:
            raise ValueError("Invalid database connection limit")
        self.slots = BoundedSemaphore(limit)

    def open(self, dsn, timeout=1):
        if not self.slots.acquire(timeout=timeout):
            raise Busy
        try:
            db = PostgreSQL.connect(dsn, connect_timeout=5)
            db._budget = self.slots
            return db
        except BaseException:
            self.slots.release()
            raise
