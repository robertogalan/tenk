"""Stores the annual figures a company reported as structured data (XBRL)."""

from datetime import date
from decimal import Decimal
from typing import Any

import psycopg

ANNUAL_DAYS = range(350, 381)


def annual_facts(data: dict[str, Any]) -> list[tuple]:
    """Figures from 10-K filings that cover a full year or a single date.

    The period comes from the start and end dates. The "fy" field is ignored on purpose: it names the
    filing's year, so it is wrong for the prior-year figures printed next to the current ones.
    """
    rows = {}
    for concept, detail in data["facts"].get("us-gaap", {}).items():
        for unit, entries in detail["units"].items():
            for e in entries:
                if e["form"] not in ("10-K", "10-K/A"):
                    continue
                start = date.fromisoformat(e["start"]) if "start" in e else None
                end = date.fromisoformat(e["end"])
                if start and (end - start).days + 1 not in ANNUAL_DAYS:
                    continue
                rows[(concept, unit, start, end, e["accn"])] = (
                    data["cik"],
                    concept,
                    unit,
                    start,
                    end,
                    e["val"],
                    e["accn"],
                    e["form"],
                    e["filed"],
                )
    return list(rows.values())


def load_facts(conn: psycopg.Connection, cik: int, data: dict[str, Any]) -> int:
    rows = annual_facts(data)
    stored = conn.execute(
        "SELECT concept, unit, start_date, end_date, value, accession, form, filed FROM facts WHERE cik = %s",
        (cik,),
    ).fetchall()
    if {tuple(map(str, r[:4])) + (Decimal(str(r[4])), *map(str, r[5:])) for r in stored} == {
        tuple(map(str, r[1:5])) + (Decimal(str(r[5])), *map(str, r[6:])) for r in rows
    }:
        return len(rows)
    with conn.transaction():
        conn.execute("DELETE FROM facts WHERE cik = %s", (cik,))
        with (
            conn.cursor() as cur,
            cur.copy(
                "COPY facts (cik, concept, unit, start_date, end_date, value, accession, form, filed) FROM STDIN"
            ) as copy,
        ):
            for row in rows:
                copy.write_row((cik, *row[1:]))
    return len(rows)
