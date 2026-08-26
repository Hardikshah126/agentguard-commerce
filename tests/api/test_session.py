"""POST /session endpoint tests."""


def test_create_session_returns_id_and_token(client):
    response = client.post("/session", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"]
    assert body["token"]


def test_create_session_accepts_no_body(client):
    response = client.post("/session")
    assert response.status_code == 200
    assert response.json()["token"]


def test_create_session_accepts_optional_name_and_email(client):
    response = client.post("/session", json={"name": "Test Customer", "email": "test@example.com"})
    assert response.status_code == 200


def test_each_session_call_returns_a_distinct_session(client):
    r1 = client.post("/session", json={})
    r2 = client.post("/session", json={})
    assert r1.json()["session_id"] != r2.json()["session_id"]
    assert r1.json()["token"] != r2.json()["token"]
