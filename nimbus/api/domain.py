"""Учебный HTTP-сервис NimbusDesk: тариф, статус, обращения."""
from __future__ import annotations

import os
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from nimbus.storage.db import connect

app = FastAPI(title="NimbusDesk Domain")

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


def identity(user_id: str) -> dict:
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT tenant_id, role FROM domain.identities WHERE user_id = %s",
            (user_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=403, detail="identity not found")
        return {"user_id": user_id, "tenant_id": row[0], "role": row[1]}


# ----- Схемы -----

class AccountOut(BaseModel):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: float
    storage_limit_gib: float


class ServiceStatusOut(BaseModel):
    service_id: str
    region: str
    status: str
    incident_id: str | None
    description: str


class TicketOut(BaseModel):
    ticket_id: str
    user_id: str
    tenant_id: str
    service_id: str
    subject: str
    description: str
    priority: str
    status: str


class TicketCreate(BaseModel):
    service_id: str
    subject: str
    description: str
    priority: str = "P3"


ALLOWED_SERVICES = {"upload", "auth", "search"}


# ----- Эндпоинты -----

@app.get("/health")
def health():
    return {"ok": True}


@app.get("/account", response_model=AccountOut)
def get_account(user_id: str = Depends(current_user)):
    ident = identity(user_id)
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT tenant_id, name, plan, region,
                      storage_used_gib, storage_limit_gib
               FROM domain.accounts WHERE tenant_id = %s""",
            (ident["tenant_id"],),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="account not found")
        return AccountOut(
            tenant_id=row[0], name=row[1], plan=row[2], region=row[3],
            storage_used_gib=float(row[4]), storage_limit_gib=float(row[5]),
        )


@app.get("/service-status", response_model=ServiceStatusOut)
def get_service_status(service_id: str, user_id: str = Depends(current_user)):
    if service_id not in ALLOWED_SERVICES:
        raise HTTPException(status_code=400, detail="unknown service_id")
    ident = identity(user_id)
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT service_id, region, status, incident_id, description
               FROM domain.service_statuses
               WHERE service_id = %s AND region = %s""",
            (service_id, ident_region(ident["tenant_id"])),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="status not found")
        return ServiceStatusOut(
            service_id=row[0], region=row[1], status=row[2],
            incident_id=row[3], description=row[4],
        )

@app.post("/faults/lost-write-once")
def set_fault(enabled: bool):
    os.environ["FAULT_LOST_WRITE_ONCE"] = "1" if enabled else "0"
    return {"enabled": enabled}


def ident_region(tenant_id: str) -> str:
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT region FROM domain.accounts WHERE tenant_id = %s", (tenant_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="region not found")
        return row[0]


@app.get("/tickets/{ticket_id}", response_model=TicketOut)
def get_ticket(ticket_id: str, user_id: str = Depends(current_user)):
    with connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT ticket_id, user_id, tenant_id, service_id, subject,
                      description, priority, status
               FROM domain.tickets WHERE ticket_id = %s""",
            (ticket_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="ticket not found")
        if row[1] != user_id:
            raise HTTPException(status_code=403, detail="forbidden")
        return TicketOut(
            ticket_id=row[0], user_id=row[1], tenant_id=row[2], service_id=row[3],
            subject=row[4], description=row[5], priority=row[6], status=row[7],
        )


@app.post("/tickets", response_model=TicketOut)
def create_ticket(
    payload: TicketCreate,
    user_id: str = Depends(current_user),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    if payload.service_id not in ALLOWED_SERVICES:
        raise HTTPException(status_code=400, detail="unknown service_id")
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key required")

    ident = identity(user_id)
    fault = os.environ.get("FAULT_LOST_WRITE_ONCE", "0") == "1"

    with connect() as conn, conn.cursor() as cur:
        # 1) Проверяем существующий тикет по ключу идемпотентности
        cur.execute(
            "SELECT ticket_id FROM domain.tickets WHERE idempotency_key = %s",
            (idempotency_key,),
        )
        existing = cur.fetchone()
        if existing:
            ticket_id = existing[0]
            conn.commit()
            # повтор после сбоя: возвращаем тот же идентификатор
            return _fetch_ticket(cur, ticket_id)

        # 2) Генерируем новый ticket_id
        cur.execute("SELECT count(*) FROM domain.tickets")
        n = cur.fetchone()[0]
        ticket_id = f"T{100 + n + 1000}"  # T1100+ чтобы не пересечься с seed T100..T200

        cur.execute(
            """INSERT INTO domain.tickets
                   (ticket_id, user_id, tenant_id, service_id, subject,
                    description, priority, status, idempotency_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'open', %s)""",
            (ticket_id, user_id, ident["tenant_id"], payload.service_id,
             payload.subject, payload.description, payload.priority,
             idempotency_key),
        )
        conn.commit()

        # 3) Управляемый сбой: фиксируем, затем "теряем" ответ
        if fault:
            # сбрасываем флаг, чтобы сбой был ровно один раз
            os.environ["FAULT_LOST_WRITE_ONCE"] = "0"
            raise HTTPException(status_code=503, detail="write response lost")

        return _fetch_ticket(cur, ticket_id)


def _fetch_ticket(cur, ticket_id: str) -> TicketOut:
    cur.execute(
        """SELECT ticket_id, user_id, tenant_id, service_id, subject,
                  description, priority, status
           FROM domain.tickets WHERE ticket_id = %s""",
        (ticket_id,),
    )
    row = cur.fetchone()
    return TicketOut(
        ticket_id=row[0], user_id=row[1], tenant_id=row[2], service_id=row[3],
        subject=row[4], description=row[5], priority=row[6], status=row[7],
    )