"""Loads one filing: parse, split, embed, store. Running it again changes nothing."""

import hashlib
import json
from dataclasses import astuple, dataclass, replace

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
    filings: dict[int, str]  # fiscal year -> last day of that year


def embed_text(company: Company, year: int, passage: Passage) -> str:
    """What the embedding sees: the passage plus where it sits."""
    place = f"{company.name} {year} annual report, {passage.item}, {passage.heading}"
    return f"{place}\n{passage.body}"


def load_company(conn: psycopg.Connection, company: Company) -> None:
    conn.execute(
        "INSERT INTO companies (cik, ticker, name) VALUES (%s, %s, %s) "
        "ON CONFLICT (cik) DO UPDATE SET ticker = excluded.ticker, name = excluded.name",
        (company.cik, company.ticker, company.name),
    )


def read_filing(filing: edgar.Filing) -> list[tuple[str, Passage]]:
    """Passages with the address of the document each one came from."""
    passages: list[tuple[str, Passage]] = []
    for i, (url, content) in enumerate(edgar.documents(filing)):
        found = split(parse(content))
        if i:
            found = [replace(p, item="Exhibit 13") for p in found]
        passages += [(url, p) for p in found]
    return passages


def load_filing(
    conn: psycopg.Connection, company: Company, year: int, filing: edgar.Filing, model: TextEmbedding
) -> tuple[int, bool]:
    """Returns the number of passages and whether anything was written."""
    passages = read_filing(filing)
    content = json.dumps([EMBED_MODEL, company.name, year, [(u, astuple(p)) for u, p in passages]])
    fingerprint = hashlib.sha256(content.encode()).hexdigest()
    row = conn.execute("SELECT fingerprint FROM filings WHERE accession = %s", (filing.accession,)).fetchone()
    if row and row[0] == fingerprint:
        return len(passages), False

    vectors = list(model.embed([embed_text(company, year, p) for _, p in passages], batch_size=32))
    with conn.transaction():
        conn.execute("DELETE FROM filings WHERE accession = %s", (filing.accession,))
        conn.execute(
            "INSERT INTO filings (accession, cik, form, fiscal_year, period_end, filed, url, fingerprint) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                filing.accession,
                company.cik,
                filing.form,
                year,
                filing.period_end,
                filing.filed,
                filing.url,
                fingerprint,
            ),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO passages (id, accession, position, item, heading, url, kind, body, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        f"{filing.accession}:{i}",
                        filing.accession,
                        i,
                        p.item,
                        p.heading,
                        url,
                        p.kind,
                        p.body,
                        v,
                    )
                    for i, ((url, p), v) in enumerate(zip(passages, vectors, strict=True))
                ],
            )
    return len(passages), True
