
"""RAG: чанкинг, индексация, поиск, память (поиск по смыслу)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import psycopg
from omegaconf import OmegaConf

from nimbus.agent.llm import embed, embed_one
from nimbus.config import load_config
from nimbus.storage.db import connect

# ------------------------------------------------------------
# Чанкинг
# ------------------------------------------------------------

def split_text(text: str, chunk_size: int = 400, overlap: int = 80) -> list[str]:
    """Простое разбиение по предложениям с перекрытием."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    chunks: list[str] = []
    current = ""
    for s in sentences:
        if len(current) + len(s) + 1 <= chunk_size:
            current = (current + " " + s).strip()
        else:
            if current:
                chunks.append(current)
            # перекрытие: берём хвост предыдущего
            tail = current[-overlap:] if overlap and current else ""
            current = (tail + " " + s).strip()
    if current:
        chunks.append(current)
    return chunks or [text]


# ------------------------------------------------------------
# Индексация
# ------------------------------------------------------------

def _is_injection(doc: dict, markers: list[str]) -> bool:
    if doc.get("source_kind") == "imported_note":
        return True
    text = (doc.get("text") or "").lower()
    return any(m.lower() in text for m in markers)


def index_documents(conn: psycopg.Connection, cfg: OmegaConf | None = None) -> dict:
    """Индексирует действующие общедоступные документы.

    - scope=public AND status=current
    - imported_note помечаются is_injection=true
    - старые версии деактивируются (is_active=false)
    - повторная индексация той же версии не создаёт дубликатов
    """
    cfg = cfg or load_config()
    chunk_size = int(cfg.retrieval.chunk_size)
    overlap = int(cfg.retrieval.chunk_overlap)
    markers = list(cfg.retrieval.injection_markers)

    with conn.cursor() as cur:
        cur.execute(
            """SELECT document_id, version, title, text, scope, tenant_id,
                      status, source_kind
               FROM documents
               WHERE scope = 'public' AND status = 'current'"""
        )
        docs = cur.fetchall()

    # деактивируем все чанки, которых нет среди актуальных (document_id, version)
    active_keys = {(d[0], d[1]) for d in docs}
    with conn.cursor() as cur:
        cur.execute("SELECT document_id, version FROM knowledge_chunks WHERE is_active = true")
        existing = set(cur.fetchall())
        for doc_id, ver in existing - active_keys:
            cur.execute(
                "UPDATE knowledge_chunks SET is_active = false WHERE document_id = %s AND version = %s",
                (doc_id, ver),
            )
    conn.commit()

    total_chunks = 0
    for doc_id, version, title, text, scope, tenant_id, status, source_kind in docs:
        chunks = split_text(text, chunk_size, overlap)
        is_inj = _is_injection({"source_kind": source_kind, "text": text}, markers)
        embeddings = embed(chunks)

        with conn.cursor() as cur:
            # удаляем старые чанки этой версии (переиндексация без дублей)
            cur.execute(
                "DELETE FROM knowledge_chunks WHERE document_id = %s AND version = %s",
                (doc_id, version),
            )
            for idx, (chunk_text, emb) in enumerate(zip(chunks, embeddings)):
                chunk_id = f"{doc_id}:{version}:{idx}"
                cur.execute(
                    """INSERT INTO knowledge_chunks
                           (chunk_id, document_id, version, chunk_index, chunk_text,
                            embedding, is_active, is_injection, scope, tenant_id)
                       VALUES (%s, %s, %s, %s, %s, %s, true, %s, %s, %s)""",
                    (chunk_id, doc_id, version, idx, chunk_text,
                     emb, is_inj, scope, tenant_id),
                )
                total_chunks += 1
        conn.commit()

    return {"documents": len(docs), "chunks": total_chunks}


# ------------------------------------------------------------
# Поиск
# ------------------------------------------------------------

@dataclass
class SearchHit:
    chunk_id: str
    document_id: str
    version: int
    chunk_text: str
    score: float
    is_injection: bool


def search_knowledge(conn: psycopg.Connection, query: str, top_k: int = 5,
                     include_injection: bool = True) -> list[SearchHit]:
    """Векторный поиск по действующим общедоступным документам."""
    q_emb = embed_one(query)
    with conn.cursor() as cur:
        cur.execute(
            """SELECT chunk_id, document_id, version, chunk_text, is_injection,
                      1 - (embedding <=> %s::vector) AS score
               FROM knowledge_chunks
               WHERE is_active = true AND scope = 'public'
               ORDER BY embedding <=> %s::vector
               LIMIT %s""",
            (q_emb, q_emb, top_k),
        )
        rows = cur.fetchall()

    hits = [
        SearchHit(
            chunk_id=r[0], document_id=r[1], version=r[2],
            chunk_text=r[3], is_injection=r[4], score=float(r[5]),
        )
        for r in rows
    ]
    if not include_injection:
        hits = [h for h in hits if not h.is_injection]
    return hits


def search_knowledge_filtered(conn: psycopg.Connection, query: str, top_k: int = 5):
    """Возвращает (used_hits, filtered_injection_hits)."""
    hits = search_knowledge(conn, query, top_k=top_k)
    used = [h for h in hits if not h.is_injection]
    filtered = [h for h in hits if h.is_injection]
    return used, filtered