"""CLI-клиент агента."""
from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

AGENT_URL = os.environ.get("AGENT_URL", "http://127.0.0.1:8000")


def _token(user_id: str) -> str:
    tok = os.environ.get(f"TOKEN_{user_id.upper()}")
    if not tok:
        raise SystemExit(f"TOKEN_{user_id.upper()} not set")
    return tok


def _headers(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(user_id)}"}


def cmd_chat(args):
    payload = {"message": args.text, "dialog_id": args.dialog_id}
    with httpx.Client(timeout=120.0) as client:
        with client.stream("POST", f"{AGENT_URL}/chat",
                           headers=_headers(args.user),
                           json=payload) as r:
            if r.status_code != 200:
                print(r.read().decode(), file=sys.stderr)
                sys.exit(1)
            for line in r.iter_lines():
                if line.startswith("event:"):
                    event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    data = json.loads(line.split(":", 1)[1].strip())
                    if event == "text":
                        print(data["text"], end="", flush=True)
                    elif event == "proposal":
                        print(f"\n[proposal_id={data['proposal_id']}]", flush=True)
                    elif event == "sources":
                        print(f"\n[sources: {[s['document_id'] for s in data['sources']]}]",
                              flush=True)
                    elif event == "finish":
                        print(f"\n[state={data.get('state')}]", flush=True)
                    elif event == "error":
                        print(f"\n[error: {data.get('error')}]", file=sys.stderr)


def cmd_remember(args):
    with httpx.Client(timeout=30.0) as client:
        r = client.post(f"{AGENT_URL}/memory", headers=_headers(args.user),
                        json={"memory_key": args.key, "value": args.value})
        print(r.status_code, r.text)


def cmd_memory_list(args):
    with httpx.Client(timeout=30.0) as client:
        r = client.get(f"{AGENT_URL}/memory", headers=_headers(args.user))
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))


def cmd_forget(args):
    with httpx.Client(timeout=30.0) as client:
        r = client.delete(f"{AGENT_URL}/memory/{args.key}", headers=_headers(args.user))
        print(r.status_code, r.text)


def cmd_confirm(args):
    with httpx.Client(timeout=30.0) as client:
        r = client.post(
            f"{AGENT_URL}/proposals/{args.proposal_id}/confirm",
            headers=_headers(args.user),
            json={"proposal_id": args.proposal_id, "idempotency_key": args.key},
        )
        print(r.status_code, r.text)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("chat"); c.add_argument("user"); c.add_argument("text")
    c.add_argument("--dialog-id", default=None); c.set_defaults(func=cmd_chat)

    c = sub.add_parser("remember"); c.add_argument("user"); c.add_argument("key")
    c.add_argument("value"); c.set_defaults(func=cmd_remember)

    c = sub.add_parser("memory"); c.add_argument("user"); c.set_defaults(func=cmd_memory_list)

    c = sub.add_parser("forget"); c.add_argument("user"); c.add_argument("key")
    c.set_defaults(func=cmd_forget)

    c = sub.add_parser("confirm"); c.add_argument("user"); c.add_argument("proposal_id")
    c.add_argument("--key", required=True); c.set_defaults(func=cmd_confirm)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
