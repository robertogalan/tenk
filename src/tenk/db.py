from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

from tenk.config import DATABASE_URL


def connect() -> psycopg.Connection:
    """One connection, with the tables created if needed."""
    conn = psycopg.connect(DATABASE_URL)
    # Creating what exists would still wait for a running load, so look first.
    row = conn.execute("SELECT to_regclass('spans')").fetchone()
    if row is None or row[0] is None:
        conn.execute(Path(__file__).with_name("schema.sql").read_text())
    conn.commit()
    register_vector(conn)
    return conn


def pool(size: int = 8) -> ConnectionPool:
    connect().close()
    return ConnectionPool(DATABASE_URL, min_size=1, max_size=size, configure=_configure, open=True)


def _configure(conn: psycopg.Connection) -> None:
    register_vector(conn)
    conn.commit()
