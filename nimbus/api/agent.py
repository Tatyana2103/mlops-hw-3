"""FastAPI-агент: SSE-чат, запросы, предложения, память."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
import re
import time
from typing import Annotated, AsyncIterator

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from nimbus.agent.engine import run_agent
from nimbus.config import load_config
from nimbus.storage.db import connect

app = FastAPI(title="NimbusDesk Agent")

# ----- Аутентификация -----

def _token_map() -> dict[str, str]:
    m: dict[str, str] = {}
    for user in ("alice", "anton", "olga", "boris"):
        tok = os.environ.get(f"TOKEN_{user.upper()}")
        if tok:
            m[tok] = user
    return m


def current_user(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    user = _token_map().get(token)
    if not user:
        raise HTTPException(status_code=401, detail="unknown token")
    return user


# ----- Схемы -----

class ChatIn(BaseModel):
    message: str
    dialog_id: str | None = None


class RememberIn(BaseModel):
    memory_key: str
    value: str


class ConfirmIn(BaseModel):
    proposal_id: str
    idempotency_key: str


# ----- Health -----

@app.get("/health")
def health():
    cfg = load_config()
    return {"ok": True, "config": cfg.config_version}


# ----- SSE-чат -----

@app.post("/chat")
async def chat_endpoint(payload: ChatIn, user_id: str = Depends(current_user)):
    request_id = str(uuid.uuid4())

    async def event_stream() -> AsyncIterator[str]:
        cancelled = False
        try:
            yield _sse("start", {"request_id": request_id})
            started = time.monotonic()
            first_text_ms: int | None = None

            loop = asyncio.get_running_loop()
            try:
                result = await loop.run_in_executor(
                    None, run_agent, user_id, payload.dialog_id, payload.message, None, request_id
                )
            except Exception as e:  # noqa: BLE001
                yield _sse("error", {"error": f"{type(e).__name__}: {e}"})
                yield _sse("finish", {"state": "error"})
                return

            # фрагментируем текст по предложениям
            if result.text:
                parts = re.split(r"(?<=[.!?])\s+", result.text)
                for part in parts:
                    if not part.strip():
                        continue
                    if first_text_ms is None:
                        first_text_ms = int((time.monotonic() - started) * 1000)
                    yield _sse("text", {"text": part + " "})
                    await asyncio.sleep(0)

            if result.sources:
                yield _sse("sources", {"sources": result.sources})
            if result.proposal_id:
                yield _sse("proposal", {"proposal_id": result.proposal_id})

            # записываем ttft_ms
            if first_text_ms is not None:
                try:
                    with connect() as conn, conn.cursor() as cur:
                        cur.execute(
                            "UPDATE agent_requests SET ttft_ms = %s WHERE request_id = %s",
                            (first_text_ms, request_id),
                        )
                    conn.commit()
                except Exception:  # noqa: BLE001
                    pass

            yield _sse("finish", {
                "request_id": result.request_id,
                "state": result.state,
                "ttft_ms": first_text_ms,
                "duration_ms": result.duration_ms,
            })
        except asyncio.CancelledError:
            cancelled = True
            try:
                with connect() as conn, conn.cursor() as cur:
                    cur.execute(
                        "UPDATE agent_requests SET state = 'cancelled', finished_at = now() WHERE request_id = %s",
                        (request_id,),
                    )
                conn.commit()
            except Exception:  # noqa: BLE001
                pass
            raise


    return StreamingResponse(event_stream(), media_type="text/event-stream")

def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# ----- Запросы -----

@app.get("/requests/{request_id}")
def get_request(request_id: str, user_id: str = Depends(current_user)):
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT request_id, user_id, dialog_id, config_version, state,
                      started_at, finished_at, ttft_ms, duration_ms, error
               FROM agent_requests WHERE request_id = %s""",
            (request_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="request not found")
        if row[1] != user_id:
            raise HTTPException(status_code=403, detail="forbidden")
        return {
            "request_id": row[0], "user_id": row[1], "dialog_id": row[2],
            "config_version": row[3], "state": row[4],
            "started_at": row[5].isoformat() if row[5] else None,
            "finished_at": row[6].isoformat() if row[6] else None,
            "ttft_ms": row[7], "duration_ms": row[8], "error": row[9],
        }


# ----- Память -----

@app.post("/memory")
def remember(payload: RememberIn, user_id: str = Depends(current_user)):
    from nimbus.agent.llm import embed_one
    emb = embed_one(payload.value)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO memory_facts (user_id, memory_key, value, version)
               VALUES (%s, %s, %s, 1)
               ON CONFLICT (user_id, memory_key) DO UPDATE
               SET value = EXCLUDED.value,
                   version = memory_facts.version + 1,
                   deleted_at = NULL,
                   updated_at = now()
               RETURNING fact_id, version""",
            (user_id, payload.memory_key, payload.value),
        )
        fact_id, version = cur.fetchone()
        cur.execute(
            """INSERT INTO memory_index (fact_id, version, embedding)
               VALUES (%s, %s, %s)
               ON CONFLICT (fact_id, version) DO UPDATE SET embedding = EXCLUDED.embedding""",
            (fact_id, version, emb),
        )
        conn.commit()
    return {"fact_id": str(fact_id), "memory_key": payload.memory_key,
            "value": payload.value, "version": version}


@app.get("/memory")
def list_memory(user_id: str = Depends(current_user)):
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT memory_key, value, version, updated_at
               FROM memory_facts WHERE user_id = %s AND deleted_at IS NULL
               ORDER BY memory_key""",
            (user_id,),
        )
        return {"facts": [
            {"memory_key": r[0], "value": r[1], "version": r[2],
             "updated_at": r[3].isoformat()}
            for r in cur.fetchall()
        ]}


@app.delete("/memory/{memory_key}")
def forget(memory_key: str, user_id: str = Depends(current_user)):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE memory_facts SET deleted_at = now(), updated_at = now()
               WHERE user_id = %s AND memory_key = %s AND deleted_at IS NULL
               RETURNING fact_id""",
            (user_id, memory_key),
        )
        row = cur.fetchone()
        conn.commit()
    if not row:
        raise HTTPException(status_code=404, detail="memory not found")
    return {"deleted": True, "memory_key": memory_key}


# ----- Подтверждение предложения -----

@app.post("/proposals/{proposal_id}/confirm")
def confirm_proposal(proposal_id: str, payload: ConfirmIn,
                     user_id: str = Depends(current_user)):
    """Подтверждает предложение и создаёт обращение (идемпотентно)."""
    if payload.proposal_id != proposal_id:
        raise HTTPException(status_code=400, detail="proposal_id mismatch")

    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT proposal_id, user_id, text, status, ticket_id
               FROM proposals WHERE proposal_id = %s""",
            (proposal_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="proposal not found")
        if row[1] != user_id:
            raise HTTPException(status_code=403, detail="forbidden")
        if row[3] == "created":
            return {"ticket_id": row[4], "proposal_id": proposal_id, "idempotent": True}

        # помечаем подтверждение
        cur.execute(
            "UPDATE proposals SET status = 'confirmed' WHERE proposal_id = %s",
            (proposal_id,),
        )
        conn.commit()

        # вызываем домен-сервис с идемпотентным ключом
        import httpx
        domain_url = os.environ.get("DOMAIN_URL", "http://domain:8100")
        token = os.environ.get(f"TOKEN_{user_id.upper()}")
        subject = "Обращение из чата"
        description = row[2]
        service_id = "upload"
        try:
            r = httpx.post(
                f"{domain_url}/tickets",
                headers={"Authorization": f"Bearer {token}",
                         "Idempotency-Key": payload.idempotency_key},
                json={"service_id": service_id, "subject": subject,
                      "description": description, "priority": "P3"},
                timeout=10.0,
            )
        except httpx.HTTPError as e:
            # сбой сети: оставляем confirmed, повтор вернёт тот же ключ
            raise HTTPException(status_code=503, detail=f"domain unavailable: {e}")

        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=f"domain error: {r.text[:200]}")

        ticket_id = r.json()["ticket_id"]
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE proposals SET status = 'created', ticket_id = %s
                   WHERE proposal_id = %s""",
                (ticket_id, proposal_id),
            )
        conn.commit()
    return {"ticket_id": ticket_id, "proposal_id": proposal_id, "idempotent": False}