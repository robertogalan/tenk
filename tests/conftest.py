"""A small made-up company in a separate database, and a model that follows a script. No network, no key."""

import hashlib
import os
from datetime import date

import numpy as np
import psycopg
import pytest

ADMIN = os.environ.get("TENK_DATABASE_URL", "postgresql://tenk:tenk@127.0.0.1:5544/tenk")
TEST = ADMIN.rsplit("/", 1)[0] + "/tenk_test"
os.environ["TENK_DATABASE_URL"] = TEST
for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "TENK_GITHUB_CLIENT_ID"):
    os.environ[name] = ""

from tenk import db  # noqa: E402
from tenk.engine import models  # noqa: E402
from tenk.search import search as search_module  # noqa: E402

PASSAGES = [
    ("Item 1", "Item 1. Business", "text", "Acme makes anvils. Our largest customer is Coyote Inc., at 41% of revenue."),
    ("Item 8", "Consolidated Statements of Income", "table",
     "Consolidated Statements of Income\n(In millions) | 2022 | 2021\nRevenue | $1,200 | $1,000\n"
     "Cost of revenue | 900 | 800\nIncome tax expense | 40 | 30\nNet income | $150 | $100\nDiluted | $1.50 | $1.00"),
    ("Item 8", "Consolidated Balance Sheets", "table",
     "Consolidated Balance Sheets\n(In millions) | 2022 | 2021\nTotal current assets | 700 | 600\n"
     "Goodwill | 90 | 90\nTotal assets | $2,000 | $1,800\nTotal liabilities | 800 | 700"),
]  # fmt: skip


class Words:
    """Embeds by hashing words, so equal words are close. Good enough to test the plumbing."""

    def query_embed(self, text):
        vector = np.zeros(384, dtype=np.float32)
        for word in text.lower().split():
            vector[int(hashlib.md5(word.strip(".,?").encode()).hexdigest(), 16) % 384] += 1
        yield vector / (np.linalg.norm(vector) or 1)


@pytest.fixture(scope="session")
def pool():
    try:
        with psycopg.connect(ADMIN, autocommit=True) as admin:
            admin.execute("DROP DATABASE IF EXISTS tenk_test WITH (FORCE)")
            admin.execute("CREATE DATABASE tenk_test")
    except psycopg.OperationalError:
        pytest.skip("needs the database: docker compose up -d --wait db")
    pool = db.pool()
    accession, url = "0000000001-23-000001", "https://www.sec.gov/acme.htm"
    with pool.connection() as conn:
        conn.execute("INSERT INTO companies VALUES (1, 'ACME', 'Acme')")
        conn.execute(
            "INSERT INTO filings VALUES (%s, 1, '10-K', 2022, %s, %s, %s, 'x')",
            (accession, date(2022, 12, 31), date(2023, 2, 1), url),
        )
        for i, (item, heading, kind, body) in enumerate(PASSAGES):
            conn.execute(
                "INSERT INTO passages (id, accession, position, item, heading, url, kind, body, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    f"{accession}:{i}",
                    accession,
                    i,
                    item,
                    heading,
                    url,
                    kind,
                    body,
                    next(Words().query_embed(body)),
                ),
            )
        for n in range(12):  # enough yearly rows for the fiscal calendar
            for year in (2021, 2022):
                conn.execute(
                    "INSERT INTO facts VALUES (1, %s, 'USD', %s, %s, %s, %s, '10-K', '2023-02-01')",
                    ("Revenues" if n == 0 else f"Other{n}", date(year, 1, 1), date(year, 12, 31),
                     (1_200_000_000 if year == 2022 else 1_000_000_000), accession),
                )  # fmt: skip
    yield pool
    pool.close()


@pytest.fixture(autouse=True)
def words(monkeypatch):
    monkeypatch.setattr(search_module, "embedder", lambda: Words())


class Script:
    """Stands in for a LangChain chat model. Each schema has a list of replies, used in order."""

    def __init__(self, **replies):
        self.replies = {name: list(values) for name, values in replies.items()}
        self.seen: list[tuple[str, str, str]] = []

    def with_structured_output(self, schema, include_raw):
        return Reply(self, schema)


class Reply:
    def __init__(self, script, schema):
        self.script, self.schema = script, schema

    def invoke(self, messages):
        self.script.seen.append((self.schema.__name__, messages[0].content, messages[1].content))
        queue = self.script.replies[self.schema.__name__]
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        raw = type("Raw", (), {"usage_metadata": {"input_tokens": 100, "output_tokens": 10}})()
        return {"raw": raw, "parsed": self.schema.model_validate(reply)}


@pytest.fixture
def script(monkeypatch):
    def use(**replies) -> Script:
        made = Script(**replies)
        monkeypatch.setattr(models, "_chat", lambda name, key: made)
        return made

    return use


PLAN = {
    "status": "ok", "targets": [{"ticker": "ACME", "years": [2022]}],
    "figures": [{"ticker": "ACME", "metric": "revenue", "year": y} for y in (2021, 2022)],
    "statements": ["income"], "searches": ["revenue"],
}  # fmt: skip
GROWTH = {
    "enough": True,
    "calculations": [{
        "label": "Revenue growth", "unit": "%", "decimals": 1, "expression": "(new - old) / old * 100",
        "inputs": [{"name": "new", "value": 1200, "source": "F2"}, {"name": "old", "value": 1000, "source": "F1"}],
    }],
}  # fmt: skip
GOOD = {
    "found": True, "answer": "Revenue grew 20.0% in fiscal 2022.", "value": "20.0%",
    "claims": [{"text": "Revenue was $1,200 million, up from $1,000 million.", "sources": ["F1", "F2"]},
               {"text": "That is growth of 20.0%.", "sources": ["C1"]}],
}  # fmt: skip
