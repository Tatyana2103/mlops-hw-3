"""Клиент LLM и эмбеддингов (OpenAI-совместимый, Ollama/vLLM)."""
from __future__ import annotations

import os
from typing import Any

import httpx


def _base(url_env: str, default: str) -> str:
    return os.environ.get(url_env, default).rstrip("/")


def _headers(key_env: str) -> dict[str, str]:
    key = os.environ.get(key_env, "local-no-key")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def embed(texts: list[str]) -> list[list[float]]:
    """Возвращает эмбеддинги для списка текстов."""
    url = f"{_base('EMBEDDING_BASE_URL', 'http://host.docker.internal:11434/v1')}/embeddings"
    model = os.environ.get("EMBEDDING_MODEL", "bge-m3")
    headers = _headers("EMBEDDING_API_KEY")

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(url, headers=headers, json={"model": model, "input": texts})
        resp.raise_for_status()
        data = resp.json()

    # OpenAI-совместимый ответ: {"data": [{"embedding": [...], "index": 0}, ...]}
    items = sorted(data["data"], key=lambda x: x["index"])
    return [item["embedding"] for item in items]


def embed_one(text: str) -> list[float]:
    return embed([text])[0]


def chat(messages: list[dict[str, Any]], tools: list[dict] | None = None,
         temperature: float = 0.0) -> dict[str, Any]:
    """Вызов chat completions. Возвращает сырой ответ (dict)."""
    url = f"{_base('LLM_BASE_URL', 'http://host.docker.internal:11434/v1')}/chat/completions"
    model = os.environ.get("LLM_MODEL", "qwen3:8b")
    headers = _headers("LLM_API_KEY")

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools

    with httpx.Client(timeout=120.0) as client:
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()
