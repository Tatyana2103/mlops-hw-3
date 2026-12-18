"""Подключение к PostgreSQL и вспомогательные функции."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

import psycopg
from pgvector.psycopg import register_vector


def dsn() -> str:
    user = os.environ.get("POSTGRES_USER", "nimbus")
    password = os.environ.get("POSTGRES_PASSWORD", "nimbus")
    host = os.environ.get("POSTGRES_HOST", "db")
    port = os.environ.get("POSTGRES_PORT", "5432")
    db = os.environ.get("POSTGRES_DB", "nimbusdesk")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


@contextmanager
def connect(autocommit: bool = False) -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(dsn(), autocommit=autocommit)
    try:
        register_vector(conn)
        yield conn
    finally:
        conn.close()


def healthcheck() -> dict:
    with connect(autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            row = cur.fetchone()
            return {"postgres": True, "pgvector": row[0] if row else None}