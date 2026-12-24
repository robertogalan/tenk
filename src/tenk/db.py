from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector

from tenk.config import DATABASE_URL


def connect() -> psycopg.Connection:
    conn = psycopg.connect(DATABASE_URL)
    conn.execute(Path(__file__).with_name("schema.sql").read_text())
    conn.commit()
    register_vector(conn)
    return conn
