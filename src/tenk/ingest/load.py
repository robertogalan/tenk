"""Loads one filing: parse, split, embed, store. Running it again changes nothing."""

import hashlib
import json
from dataclasses import astuple, dataclass

import psycopg
from fastembed import TextEmbedding

from tenk.config import EMBED_MODEL
from tenk.ingest import edgar
from tenk.ingest.parse import parse
from tenk.ingest.split import Passage, split


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    cik: int
    periods: tuple[str, ...]


def embed_text(company: Company, filing: edgar.Filing, passage: Passage) -> str:
    """What the embedding sees: the passage plus where it sits."""
    place = f"{company.name} 10-K {filing.period_end}, {passage.item}, {passage.heading}"
    return f"{place}\n{passage.body}"


def load_company(conn: psycopg.Connection, company: Company) -> None:
    conn.execute(
        "INSERT INTO companies (cik, ticker, name) VALUES (%s, %s, %s) "
        "ON CONFLICT (cik) DO UPDATE SET ticker = excluded.ticker, name = excluded.name",
        (company.cik, company.ticker, company.name),
    )


def load_filing(
    conn: psycopg.Connection, company: Company, filing: edgar.Filing, model: TextEmbedding
) -> tuple[int, bool]:
    """Returns the number of passages and whether anything was written."""
    passages = split(parse(edgar.document(filing)))
    content = json.dumps([EMBED_MODEL, company.name, [astuple(p) for p in passages]])
    fingerprint = hashlib.sha256(content.encode()).hexdigest()
    row = conn.execute("SELECT fingerprint FROM filings WHERE accession = %s", (filing.accession,)).fetchone()
    if row and row[0] == fingerprint:
        return len(passages), False

    vectors = list(model.embed([embed_text(company, filing, p) for p in passages], batch_size=32))
    with conn.transaction():
        conn.execute("DELETE FROM filings WHERE accession = %s", (filing.accession,))
        conn.execute(
            "INSERT INTO filings (accession, cik, form, period_end, filed, url, fingerprint) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                filing.accession,
                company.cik,
                filing.form,
                filing.period_end,
                filing.filed,
                filing.url,
                fingerprint,
            ),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO passages (id, accession, position, item, heading, kind, body, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (f"{filing.accession}:{i}", filing.accession, i, p.item, p.heading, p.kind, p.body, v)
                    for i, (p, v) in enumerate(zip(passages, vectors, strict=True))
                ],
            )
    return len(passages), True
