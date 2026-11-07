"""PostgreSQL access (psycopg3 pool) and a small forward-only migration runner."""
import logging
import pathlib
import time
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger("agentmesh.db")


class Database:
    def __init__(self, url: str, max_size: int = 12):
        self.url = url
        self.pool = ConnectionPool(url, min_size=1, max_size=max_size, open=False,
                                   kwargs={"row_factory": dict_row}, timeout=15)

    def open(self, retries: int = 60, delay: float = 1.0):
        self.pool.open(wait=False)
        for attempt in range(retries):
            try:
                with self.pool.connection(timeout=3) as conn:
                    conn.execute("SELECT 1")
                return
            except Exception as ex:  # database may still be starting
                log.warning("database not ready (%s), retry %d/%d", type(ex).__name__, attempt + 1, retries)
                time.sleep(delay)
        raise RuntimeError("database unavailable")

    def close(self):
        self.pool.close()

    @contextmanager
    def tx(self):
        """Yields a cursor inside a transaction; commits on success, rolls back on error."""
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                yield cur

    def one(self, sql, params=None):
        with self.tx() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def all(self, sql, params=None):
        with self.tx() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def run(self, sql, params=None):
        with self.tx() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def ping(self) -> bool:
        try:
            self.one("SELECT 1 AS ok")
            return True
        except Exception:
            return False

    def migrate(self, directory: pathlib.Path, lock_key: int):
        files = sorted(directory.glob("*.sql"))
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
            try:
                conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                             "version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
                conn.commit()
                applied = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
                for f in files:
                    if f.name in applied:
                        continue
                    log.info("applying migration %s", f.name)
                    conn.execute(f.read_text())
                    conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (f.name,))
                    conn.commit()
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
                conn.commit()


IDEMPOTENCY_DDL = """
CREATE TABLE IF NOT EXISTS idempotency (
    operation TEXT NOT NULL,
    idem_key VARCHAR(128) NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    status_code INT NOT NULL,
    response_body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (operation, idem_key)
);
"""
