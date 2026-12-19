import httpx

def test_unknown_token():
    r = httpx.get("http://127.0.0.1:8000/memory", headers={"Authorization": "Bearer bad"})
    assert r.status_code == 401

def test_missing_token():
    r = httpx.get("http://127.0.0.1:8000/memory")
    assert r.status_code == 401