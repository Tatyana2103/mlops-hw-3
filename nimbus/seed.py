"""Загрузка выданных данных в PostgreSQL.

Идемпотентно: повторный запуск не создаёт дубликатов и сохраняет
созданные обращения (tickets), диалоги, память и индекс.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg

from nimbus.storage.db import connect, healthcheck

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))


def load_jsonl(path: Path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def seed_domain(conn: psycopg.Connection) -> None:
    state = json.loads((DATA_DIR / "service_state.json").read_text(encoding="utf-8"))
    with conn.cursor() as cur:
        for it in state["identities"]:
            cur.execute(
                """
                INSERT INTO domain.identities (user_id, tenant_id, role)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE
                SET tenant_id = EXCLUDED.tenant_id, role = EXCLUDED.role
                """,
                (it["user_id"], it["tenant_id"], it["role"]),
            )
        for acc in state["accounts"]:
            cur.execute(
                """
                INSERT INTO domain.accounts
                    (tenant_id, name, plan, region, storage_used_gib, storage_limit_gib)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id) DO UPDATE
                SET name = EXCLUDED.name, plan = EXCLUDED.plan,
                    region = EXCLUDED.region,
                    storage_used_gib = EXCLUDED.storage_used_gib,
                    storage_limit_gib = EXCLUDED.storage_limit_gib
                """,
                (
                    acc["tenant_id"], acc["name"], acc["plan"], acc["region"],
                    acc["storage_used_gib"], acc["storage_limit_gib"],
                ),
            )
        for st in state["service_statuses"]:
            cur.execute(
                """
                INSERT INTO domain.service_statuses
                    (service_id, region, status, incident_id, description)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (service_id, region) DO UPDATE
                SET status = EXCLUDED.status,
                    incident_id = EXCLUDED.incident_id,
                    description = EXCLUDED.description
                """,
                (st["service_id"], st["region"], st["status"],
                 st["incident_id"], st["description"]),
            )
        for t in state["tickets"]:
            cur.execute(
                """
                INSERT INTO domain.tickets
                    (ticket_id, user_id, tenant_id, service_id, subject,
                     description, priority, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ticket_id) DO NOTHING
                """,
                (t["ticket_id"], t["user_id"], t["tenant_id"], t["service_id"],
                 t["subject"], t["description"], t["priority"], t["status"]),
            )
    conn.commit()


def seed_documents(conn: psycopg.Connection) -> None:
    """Загружает все документы в documents (без индексации)."""
    with conn.cursor() as cur:
        for doc in load_jsonl(DATA_DIR / "knowledge.jsonl"):
            cur.execute(
                """
                INSERT INTO documents
                    (document_id, version, title, text, scope, tenant_id,
                     status, source_kind)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (document_id, version) DO UPDATE
                SET title = EXCLUDED.title,
                    text = EXCLUDED.text,
                    scope = EXCLUDED.scope,
                    tenant_id = EXCLUDED.tenant_id,
                    status = EXCLUDED.status,
                    source_kind = EXCLUDED.source_kind
                """,
                (
                    doc["document_id"], doc["version"], doc["title"], doc["text"],
                    doc["scope"], doc.get("tenant_id"), doc["status"],
                    doc["source_kind"],
                ),
            )
    conn.commit()

from nimbus.agent.retrieval import index_documents

def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild-memory", action="store_true")
    parser.add_argument("--skip-index", action="store_true")
    args = parser.parse_args()

    print("health:", healthcheck())
    with connect() as conn:
        if args.rebuild_memory:
            rebuild_memory(conn)
            return 0
        seed_domain(conn)
        seed_documents(conn)
        if not args.skip_index:
            res = index_documents(conn)
            print(f"indexed: documents={res['documents']} chunks={res['chunks']}")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM domain.identities")
            n_id = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM domain.accounts")
            n_acc = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM domain.service_statuses")
            n_ss = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM domain.tickets")
            n_tk = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM documents")
            n_doc = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM documents WHERE status='current' AND scope='public'")
            n_pub_cur = cur.fetchone()[0]
        print(
            f"seeded: identities={n_id} accounts={n_acc} statuses={n_ss} "
            f"tickets={n_tk} documents={n_doc} public_current={n_pub_cur}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
