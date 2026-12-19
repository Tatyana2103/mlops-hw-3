"""Тесты памяти: сохранение, поиск, удаление, изоляция."""
from nimbus.agent.retrieval import remember_fact, delete_fact, search_memory
from nimbus.storage.db import connect


def test_remember_and_search():
    with connect() as conn:
        remember_fact(conn, "test_user", "pref", "краткие ответы")
        hits = search_memory(conn, "test_user", "формат ответов", top_k=3)
        assert any(h["memory_key"] == "pref" for h in hits)
        delete_fact(conn, "test_user", "pref")


def test_deleted_fact_not_returned():
    with connect() as conn:
        remember_fact(conn, "test_user2", "secret", "PRIVATE-XYZ")
        delete_fact(conn, "test_user2", "secret")
        hits = search_memory(conn, "test_user2", "PRIVATE-XYZ", top_k=5)
        assert all(h["memory_key"] != "secret" for h in hits)


def test_isolation_between_users():
    with connect() as conn:
        remember_fact(conn, "user_a", "key", "value-a")
        hits = search_memory(conn, "user_b", "value-a", top_k=5)
        assert all(h["memory_key"] != "key" for h in hits)
        delete_fact(conn, "user_a", "key")