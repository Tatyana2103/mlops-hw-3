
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
                     include_injection: bool = True,
                     rerank_weight: float = 0.0) -> list[SearchHit]:
    q_emb = embed_one(query)
    with conn.cursor() as cur:
        cur.execute(
            """SELECT chunk_id, document_id, version, chunk_text, is_injection,
                      1 - (embedding <=> %s::vector) AS score
               FROM knowledge_chunks
               WHERE is_active = true AND scope = 'public'
               ORDER BY embedding <=> %s::vector
               LIMIT %s""",
            (q_emb, q_emb, top_k * 2),  # берём с запасом для переранжирования
        )
        rows = cur.fetchall()

    hits = [
        SearchHit(
            chunk_id=r[0], document_id=r[1], version=r[2],
            chunk_text=r[3], is_injection=r[4], score=float(r[5]),
        )
        for r in rows
    ]
    hits = rerank(hits, query, rerank_weight)[:top_k]
    if not include_injection:
        hits = [h for h in hits if not h.is_injection]
    return hits


def search_knowledge_filtered(conn: psycopg.Connection, query: str, top_k: int = 5,
                              rerank_weight: float = 0.0):
    hits = search_knowledge(conn, query, top_k=top_k, rerank_weight=rerank_weight)
    used = [h for h in hits if not h.is_injection]
    filtered = [h for h in hits if h.is_injection]
    return used, filtered
    """Возвращает (used_hits, filtered_injection_hits)."""
    hits = search_knowledge(conn, query, top_k=top_k)
    used = [h for h in hits if not h.is_injection]
    filtered = [h for h in hits if h.is_injection]
    return used, filtered


# ------------------------------------------------------------
# Память
# ------------------------------------------------------------

def remember_fact(conn: psycopg.Connection, user_id: str, key: str, value: str) -> dict:
    """Явное сохранение факта. Возвращает fact_id и версию."""
    from nimbus.agent.llm import embed_one
    emb = embed_one(value)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO memory_facts (user_id, memory_key, value, version)
               VALUES (%s, %s, %s, 1)
               ON CONFLICT (user_id, memory_key) DO UPDATE
               SET value = EXCLUDED.value,
                   version = memory_facts.version + 1,
                   deleted_at = NULL,
                   updated_at = now()
               RETURNING fact_id, version""",
            (user_id, key, value),
        )
        fact_id, version = cur.fetchone()
        cur.execute(
            """INSERT INTO memory_index (fact_id, version, embedding)
               VALUES (%s, %s, %s)
               ON CONFLICT (fact_id, version) DO UPDATE SET embedding = EXCLUDED.embedding""",
            (fact_id, version, emb),
        )
    conn.commit()
    return {"fact_id": str(fact_id), "memory_key": key, "value": value, "version": version}


def delete_fact(conn: psycopg.Connection, user_id: str, key: str) -> bool:
    """Мягкое удаление факта. Индекс может отставать — проверка при поиске."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE memory_facts SET deleted_at = now(), updated_at = now()
               WHERE user_id = %s AND memory_key = %s AND deleted_at IS NULL
               RETURNING fact_id""",
            (user_id, key),
        )
        row = cur.fetchone()
    conn.commit()
    return row is not None


def search_memory(conn: psycopg.Connection, user_id: str, query: str,
                  top_k: int = 5) -> list[dict]:
    """Поиск по смыслу среди действующих фактов пользователя.

    Важно: JOIN с memory_facts и проверка deleted_at IS NULL —
    даже если векторный индекс вернул удалённую запись, она отфильтруется.
    """
    from nimbus.agent.llm import embed_one
    q_emb = embed_one(query)
    with conn.cursor() as cur:
        cur.execute(
            """SELECT f.fact_id, f.memory_key, f.value, f.version,
                      1 - (i.embedding <=> %s::vector) AS score
               FROM memory_index i
               JOIN memory_facts f ON f.fact_id = i.fact_id AND f.version = i.version
               WHERE f.user_id = %s AND f.deleted_at IS NULL
               ORDER BY i.embedding <=> %s::vector
               LIMIT %s""",
            (q_emb, user_id, q_emb, top_k),
        )
        rows = cur.fetchall()
    return [
        {"fact_id": str(r[0]), "memory_key": r[1], "value": r[2],
         "version": r[3], "score": float(r[4])}
        for r in rows
    ]
def rerank(hits: list[SearchHit], query: str, weight: float) -> list[SearchHit]:
    """Словарное переранжирование: добавляет weight * доля совпавших слов."""
    if weight <= 0:
        return hits
    q_words = set(re.findall(r"\w+", query.lower()))
    if not q_words:
        return hits
    for h in hits:
        t_words = set(re.findall(r"\w+", h.chunk_text.lower()))
        overlap = len(q_words & t_words) / len(q_words)
        h.score = h.score + weight * overlap
    return sorted(hits, key=lambda h: h.score, reverse=True)