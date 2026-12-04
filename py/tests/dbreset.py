"""Wipe the test database's public schema, safely against TimescaleDB's background jobs."""

import time

import psycopg


def reset(url: str, tries: int = 5) -> None:
    """Drop and re-create the public schema and the TimescaleDB extension.

    TimescaleDB's background workers (for example the odds_snapshot compression policy) can touch the
    tables while the schema is being dropped, and the two deadlock. So: end every other session on this
    test database first, and retry if a deadlock still happens. Uses its own session, because TimescaleDB
    can't be re-created in a session that already loaded it.
    """
    for attempt in range(tries):
        try:
            with psycopg.connect(url, autocommit=True) as c:
                c.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid()"
                )
                c.execute("DROP SCHEMA IF EXISTS public CASCADE")
                c.execute("DROP EXTENSION IF EXISTS timescaledb CASCADE")
                c.execute("CREATE SCHEMA IF NOT EXISTS public")
            return
        except psycopg.errors.DeadlockDetected:
            if attempt == tries - 1:
                raise
            time.sleep(0.5 * (attempt + 1))
