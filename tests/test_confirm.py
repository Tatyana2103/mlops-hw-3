"""Подтверждение и идемпотентность."""
import httpx
from nimbus.storage.db import connect


def _make_proposal(user="alice", text="Тестовое обращение"):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO proposals (user_id, text, status) VALUES (%s, %s, 'pending') RETURNING proposal_id",
            (user, text),
        )
        pid = str(cur.fetchone()[0])
        conn.commit()
    return pid


def test_confirm_idempotent():
    pid = _make_proposal()
    headers = {"Authorization": "Bearer alice-token-dev"}
    r1 = httpx.post(f"http://127.0.0.1:8000/proposals/{pid}/confirm",
                    headers=headers,
                    json={"proposal_id": pid, "idempotency_key": "t-key-1"})
    assert r1.status_code == 200
    t1 = r1.json()["ticket_id"]
    r2 = httpx.post(f"http://127.0.0.1:8000/proposals/{pid}/confirm",
                    headers=headers,
                    json={"proposal_id": pid, "idempotency_key": "t-key-1"})
    assert r2.status_code == 200
    assert r2.json()["ticket_id"] == t1
    assert r2.json()["idempotent"] is True


def test_confirm_forbidden():
    pid = _make_proposal(user="alice")
    r = httpx.post(f"http://127.0.0.1:8000/proposals/{pid}/confirm",
                   headers={"Authorization": "Bearer boris-token-dev"},
                   json={"proposal_id": pid, "idempotency_key": "t-key-2"})
    assert r.status_code == 403