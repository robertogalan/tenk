import json
import logging

import psycopg
import pytest
from conftest import GOOD, GROWTH, PLAN, TEST
from fastapi.testclient import TestClient

from tenk.api.app import create_app

SECRET = "marker-key-7f3a9c51"


@pytest.fixture(scope="module")
def client(pool):
    with TestClient(create_app()) as client:
        yield client


def events(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def ask(client, question="How much did Acme grow?", key=SECRET, path="/api/ask", **body):
    headers = {"X-Model-Key": key} if key else {}
    return client.post(path, json=body or {"question": question}, headers=headers)


def test_a_question_streams_steps_and_a_result(client, script):
    script(Plan=[PLAN], Analysis=[GROWTH], Draft=[GOOD])
    got = events(ask(client))
    assert got[0]["type"] == "started" and got[-1]["type"] == "result"
    assert [e["node"] for e in got if e["type"] == "step"][:2] == ["guard", "plan"]
    run = client.get(f"/api/runs/{got[-1]['id']}").json()
    assert run["answer"] == GOOD["answer"]
    root = next(s for s in run["spans"] if s["name"] == "question")
    assert next(s for s in run["spans"] if s["name"] == "plan")["parent"] == root["id"]


def test_a_reply_continues_the_same_question(client, script):
    script(Plan=[{"status": "clarify", "message": "Which company?"}, PLAN], Analysis=[GROWTH], Draft=[GOOD])
    first = events(ask(client, "How much did revenue grow?"))[-1]
    assert first["type"] == "ask"
    path = f"/api/ask/{first['id']}/reply"
    last = events(ask(client, path=path, text="Acme"))[-1]
    assert last["type"] == "result" and last["id"] == first["id"]
    assert client.get(f"/api/runs/{first['id']}").json()["usage"]["calls"] == 4
    assert events(ask(client, path=path, text="Acme"))[-1]["type"] == "error"


def test_the_model_key_is_never_stored_or_logged(client, script, caplog, capfd):
    """A normal run, a paused run and a failed run, then a search through everything that is kept."""
    caplog.set_level(logging.DEBUG)
    script(Plan=[PLAN], Analysis=[GROWTH], Draft=[GOOD])
    texts = [ask(client).text]
    script(Plan=[{"status": "clarify", "message": "Which company?"}])
    texts.append(ask(client).text)
    script(Plan=[RuntimeError(f"bad request with {SECRET}")])
    texts.append(ask(client).text)
    script(Plan=[PLAN], Analysis=[KeyError(SECRET)], Draft=[GOOD])
    texts.append(ask(client).text)
    with psycopg.connect(TEST) as conn:
        tables = [r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
        assert "checkpoints" in tables and "spans" in tables
        for table in tables:
            for (row,) in conn.execute(f'SELECT t::text FROM "{table}" t'):  # noqa: S608
                assert SECRET not in row, table
                assert SECRET.encode().hex() not in row, table
        assert conn.execute("SELECT count(*) FROM checkpoints").fetchone()[0] > 0
    out = capfd.readouterr()
    assert SECRET not in "".join([*texts, caplog.text, out.out, out.err])


def test_no_key(client):
    response = ask(client, key=None)
    assert response.status_code == 401 and "key" in response.json()["message"]


def test_other_hosts_are_refused(client):
    assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400


def test_pages_that_need_no_key(client):
    assert client.get("/health").json()["reports"] == 1
    fact = client.get("/api/facts", params={"ticker": "acme", "metric": "revenue", "year": 2022}).json()
    assert fact["value"] == 1_200_000_000
    assert (
        client.get("/api/facts", params={"ticker": "acme", "metric": "net_income", "year": 2022}).status_code
        == 404
    )
    hits = client.get("/api/search", params={"q": "largest customer", "ticker": "ACME"}).json()
    assert "Coyote" in hits[0]["body"]
    assert client.get(f"/api/sources/{hits[0]['id']}").json()["body"] == hits[0]["body"]
    assert "script-src 'self'" in client.get("/").headers["Content-Security-Policy"]
    assert isinstance(client.get("/api/examples").json(), list)
