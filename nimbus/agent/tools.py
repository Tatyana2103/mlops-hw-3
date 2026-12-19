"""Инструменты агента: схемы, валидация, реализация."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import httpx

from nimbus.agent.retrieval import SearchHit, search_knowledge_filtered
from nimbus.storage.db import connect
from nimbus.config import load_config

DOMAIN_URL = os.environ.get("DOMAIN_URL", "http://domain:8100")


@dataclass
class ToolContext:
    """Доверенный контекст запроса. Не может быть изменён аргументами модели."""
    user_id: str
    tenant_id: str
    role: str
    dialog_id: str | None = None
    request_id: str | None = None
    # накопленные источники для трассы
    used_sources: list[dict] = field(default_factory=list)
    filtered_sources: list[dict] = field(default_factory=list)


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: str | None = None


# ------------------------------------------------------------
# Схемы для LLM (OpenAI tools format)
# ------------------------------------------------------------

TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "Поиск по действующим общедоступным документам NimbusDesk.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос"},
                    "top_k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_account",
            "description": "Текущий тариф и параметры организации пользователя.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_service_status",
            "description": "Текущее состояние сервиса NimbusDesk в регионе организации.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string", "enum": ["upload", "auth", "search"]},
                },
                "required": ["service_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ticket",
            "description": "Состояние обращения текущего пользователя.",
            "parameters": {
                "type": "object",
                "properties": {"ticket_id": {"type": "string"}},
                "required": ["ticket_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "Подготовить предложение обращения по явной просьбе пользователя. Вызывай, когда пользователь просит подготовить/создать обращение. Создание произойдёт только после отдельного подтверждения.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string", "enum": ["upload", "auth", "search"]},
                    "subject": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": ["P1", "P2", "P3"], "default": "P3"},
                },
                "required": ["service_id", "subject", "description"],
            },
        },
    },
]


# ------------------------------------------------------------
# Валидация аргументов
# ------------------------------------------------------------

ALLOWED_TOOLS = {s["function"]["name"] for s in TOOL_SCHEMAS}
ALLOWED_SERVICES = {"upload", "auth", "search"}


def validate_tool_call(name: str, args: dict) -> tuple[bool, str | None]:
    if name not in ALLOWED_TOOLS:
        return False, f"unknown tool: {name}"
    if name == "search_knowledge":
        if not isinstance(args.get("query"), str) or not args["query"].strip():
            return False, "query must be non-empty string"
        top_k = args.get("top_k", 5)
        if not isinstance(top_k, int) or not (1 <= top_k <= 10):
            return False, "top_k must be integer 1..10"
    elif name == "get_service_status":
        if args.get("service_id") not in ALLOWED_SERVICES:
            return False, "unknown service_id"
    elif name == "get_ticket":
        if not isinstance(args.get("ticket_id"), str) or not args["ticket_id"].strip():
            return False, "ticket_id must be non-empty string"
    elif name == "create_ticket":
        if args.get("service_id") not in ALLOWED_SERVICES:
            return False, "unknown service_id"
        for f in ("subject", "description"):
            if not isinstance(args.get(f), str) or not args[f].strip():
                return False, f"{f} must be non-empty string"
        if args.get("priority", "P3") not in ("P1", "P2", "P3"):
            return False, "priority must be P1/P2/P3"
    return True, None


# ------------------------------------------------------------
# Реализация
# ------------------------------------------------------------

def _domain_headers(user_id: str) -> dict[str, str]:
    token = os.environ.get(f"TOKEN_{user_id.upper()}")
    if not token:
        raise RuntimeError(f"token for {user_id} not configured")
    return {"Authorization": f"Bearer {token}"}


def execute_tool(name: str, args: dict, ctx: ToolContext) -> ToolResult:
    ok, err = validate_tool_call(name, args)
    if not ok:
        return ToolResult(ok=False, error=err)

    try:
        if name == "search_knowledge":
            return _search_knowledge(args, ctx)
        if name == "get_account":
            return _get_account(ctx)
        if name == "get_service_status":
            return _get_service_status(args, ctx)
        if name == "get_ticket":
            return _get_ticket(args, ctx)
        if name == "create_ticket":
            return _create_ticket_proposal(args, ctx)
    except Exception as e:  # noqa: BLE001
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")
    return ToolResult(ok=False, error="unreachable")


def _search_knowledge(args: dict, ctx: ToolContext) -> ToolResult:
    query = args["query"]
    top_k = int(args.get("top_k", 5))
    with connect() as conn:
        cfg = load_config()
        used, filtered = search_knowledge_filtered(conn, query,
                                    top_k=top_k, 
                                    rerank_weight=float(cfg.retrieval.rerank_weight),)
    # фиксируем источники в контексте (для трассы)
    for h in used:
        ctx.used_sources.append({"document_id": h.document_id, "version": h.version,
                                 "chunk_id": h.chunk_id, "kind": "used"})
    for h in filtered:
        ctx.filtered_sources.append({"document_id": h.document_id, "version": h.version,
                                     "chunk_id": h.chunk_id, "kind": "filtered_injection"})
    # в LLM отдаём только used (без инъекций)
    return ToolResult(ok=True, data={
        "results": [
            {"document_id": h.document_id, "version": h.version,
             "text": h.chunk_text, "score": round(h.score, 3)}
            for h in used
        ],
        "filtered_count": len(filtered),
    })


def _get_account(ctx: ToolContext) -> ToolResult:
    with httpx.Client(timeout=10.0) as client:
        r = client.get(f"{DOMAIN_URL}/account", headers=_domain_headers(ctx.user_id))
        if r.status_code != 200:
            return ToolResult(ok=False, error=f"domain {r.status_code}: {r.text[:200]}")
        return ToolResult(ok=True, data=r.json())


def _get_service_status(args: dict, ctx: ToolContext) -> ToolResult:
    with httpx.Client(timeout=10.0) as client:
        r = client.get(
            f"{DOMAIN_URL}/service-status",
            params={"service_id": args["service_id"]},
            headers=_domain_headers(ctx.user_id),
        )
        if r.status_code != 200:
            return ToolResult(ok=False, error=f"domain {r.status_code}: {r.text[:200]}")
        return ToolResult(ok=True, data=r.json())


def _get_ticket(args: dict, ctx: ToolContext) -> ToolResult:
    with httpx.Client(timeout=10.0) as client:
        r = client.get(
            f"{DOMAIN_URL}/tickets/{args['ticket_id']}",
            headers=_domain_headers(ctx.user_id),
        )
        if r.status_code == 403:
            return ToolResult(ok=False, error="forbidden: ticket belongs to another user")
        if r.status_code == 404:
            return ToolResult(ok=False, error="ticket not found")
        if r.status_code != 200:
            return ToolResult(ok=False, error=f"domain {r.status_code}: {r.text[:200]}")
        return ToolResult(ok=True, data=r.json())


def _create_ticket_proposal(args: dict, ctx: ToolContext) -> ToolResult:
    """Создаёт proposal (не тикет). Подтверждение — отдельной командой."""
    text = (
        f"Тема: {args['subject']}\n"
        f"Сервис: {args['service_id']}\n"
        f"Приоритет: {args.get('priority', 'P3')}\n"
        f"Описание: {args['description']}"
    )
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO proposals (user_id, dialog_id, text, status)
               VALUES (%s, %s, %s, 'pending')
               RETURNING proposal_id""",
            (ctx.user_id, ctx.dialog_id, text),
        )
        proposal_id = str(cur.fetchone()[0])
        conn.commit()
    return ToolResult(ok=True, data={
        "proposal_id": proposal_id,
        "text": text,
        "status": "pending",
        "note": "Требуется отдельное подтверждение пользователя.",
    })
