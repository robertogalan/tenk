"""Hybrid search: vector and keyword results merged by rank, plus a direct lookup of the main statements."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

import psycopg
from fastembed import TextEmbedding

from tenk.config import EMBED_MODEL

Mode = Literal["hybrid", "vector", "keyword"]
Statement = Literal["income", "balance", "cash_flow"]
POOL = 40  # results taken from each method before merging
RRF_K = 60

COLUMNS = "p.id, c.ticker, c.name, f.fiscal_year, f.period_end, p.item, p.heading, p.kind, p.body, p.url, p.position"
TABLES = "passages p JOIN filings f USING (accession) JOIN companies c USING (cik)"


@dataclass(frozen=True)
class Hit:
    id: str
    ticker: str
    company: str
    fiscal_year: int
    period_end: str
    item: str
    heading: str
    kind: str
    body: str
    url: str
    position: int


def _hit(row: Sequence) -> Hit:
    values: list[Any] = [*row[:4], str(row[4]), *row[5:11]]
    return Hit(*values)


@lru_cache(maxsize=1)
def embedder() -> TextEmbedding:
    return TextEmbedding(EMBED_MODEL)


def _keywords(query: str) -> str:
    """Any of the words may match. Ranking rewards passages with more of them."""
    return " or ".join(dict.fromkeys(re.findall(r"[A-Za-z][A-Za-z0-9&]+|\d{4}", query)))


def merge(lists: list[list[str]]) -> list[str]:
    """Reciprocal rank fusion: a passage scores by its place in each list, so scales never matter."""
    scores: dict[str, float] = {}
    for ids in lists:
        for rank, key in enumerate(ids):
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + rank + 1)
    return sorted(scores, key=lambda k: -scores[k])


def search(
    conn: psycopg.Connection,
    queries: list[str],
    accessions: list[str] | None = None,
    limit: int = 8,
    mode: Mode = "hybrid",
) -> list[Hit]:
    """Best passages for one or more phrasings of a question, inside the given filings (or all of them)."""
    where = "(%(only)s::text[] IS NULL OR p.accession = ANY(%(only)s))"
    lists: list[list[str]] = []
    for query in queries:
        if mode != "keyword":
            vector = next(iter(embedder().query_embed(query)))
            # Inside a few filings an exact scan is fast. The index filters after searching and can miss matches.
            distance = "(p.embedding <=> %(v)s) + 0" if accessions else "p.embedding <=> %(v)s"
            rows = conn.execute(
                f"SELECT p.id FROM passages p WHERE {where} ORDER BY {distance} LIMIT %(n)s",
                {"only": accessions, "v": vector, "n": POOL},
            ).fetchall()
            lists.append([r[0] for r in rows])
        if mode != "vector" and (words := _keywords(query)):
            rows = conn.execute(
                f"SELECT p.id FROM passages p, websearch_to_tsquery('english', %(q)s) q "
                f"WHERE {where} AND p.words @@ q ORDER BY ts_rank_cd(p.words, q, 1) DESC, p.id LIMIT %(n)s",
                {"only": accessions, "q": words, "n": POOL},
            ).fetchall()
            lists.append([r[0] for r in rows])
    return passages(conn, merge(lists)[:limit])


def passages(conn: psycopg.Connection, ids: list[str]) -> list[Hit]:
    """Passages by id, in the order given."""
    rows = conn.execute(f"SELECT {COLUMNS} FROM {TABLES} WHERE p.id = ANY(%s)", (ids,)).fetchall()
    found = {r[0]: _hit(r) for r in rows}
    return [found[i] for i in ids if i in found]


MARKERS: dict[Statement, list[str]] = {
    "income": [
        r"income tax", r"diluted", r"\ynet (income|loss|earnings)|\(loss\)", r"revenue|net sales",
        r"cost of|expenses", r"statements? of (consolidated )?(operations|income|earnings)",
    ],
    "balance": [
        r"total assets", r"total current assets|loans", r"total liabilities|accounts payable",
        r"retained earnings|accumulated deficit|reinvested", r"goodwill",
        r"balance sheets?|statements? of financial position",
    ],
    "cash_flow": [
        r"operating activities", r"investing activities", r"financing activities", r"depreciation",
        r"capital expenditures|property", r"statements? of (consolidated )?cash flows?",
    ],
}  # fmt: skip


def statement(conn: psycopg.Connection, accession: str, which: Statement) -> list[Hit]:
    """The primary statement of a filing: the table with the most expected lines, and its other parts."""
    markers = MARKERS[which]
    score = " + ".join(["((p.heading || ' ' || p.body) ~* %s)::int"] * len(markers))
    rows = conn.execute(
        f"SELECT p.position, {score} AS score FROM passages p "
        "WHERE p.accession = %s AND p.kind = 'table' AND (p.heading || p.body) !~* 'parent company|schedule i\\y' "
        "AND p.item IN ('Item 8', 'Item 15', 'Item 16', 'Exhibit 13') ORDER BY score DESC, p.position LIMIT 1",
        (*markers, accession),
    ).fetchall()
    if not rows:
        return []
    position = rows[0][0]
    near = conn.execute(
        f"SELECT {COLUMNS} FROM {TABLES} WHERE p.accession = %s AND p.kind = 'table' "
        "AND p.position BETWEEN %s AND %s ORDER BY p.position",
        (accession, position - 2, position + 2),
    ).fetchall()
    hits = [_hit(r) for r in near]
    best = next(h for h in hits if h.position == position)
    return [h for h in hits if h is best or _same_table(h.body, best.body)]


def _same_table(a: str, b: str) -> bool:
    """A long table is split by rows and every part repeats the lines above the figures."""
    first, second = a.split("\n"), b.split("\n")
    shared = 0
    while shared < min(len(first), len(second)) and first[shared] == second[shared]:
        shared += 1
    title = re.compile(r"statements? of|balance sheet|schedule", re.I)
    differs = [lines[shared] for lines in (first, second) if shared < len(lines)]
    return shared >= 2 and not any(title.search(line) for line in differs)
