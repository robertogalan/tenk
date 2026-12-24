from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import yaml

METRICS: dict[str, list[str]] = yaml.safe_load(Path(__file__).with_name("metrics.yaml").read_text())


@dataclass(frozen=True)
class Fact:
    metric: str
    concept: str
    value: Decimal
    unit: str
    period_end: date
    accession: str
    earlier_values: tuple[Decimal, ...]  # different values in older filings, newest first


def get_fact(
    conn: psycopg.Connection, ticker: str, metric: str, period_end: date, as_filed_in: str | None = None
) -> Fact | None:
    """The latest value for a metric, or None if the company does not report it.

    With as_filed_in (an accession number), the value printed in that filing, before any restatement.
    """
    if metric not in METRICS:
        raise KeyError(f"Unknown metric: {metric}")
    for concept in METRICS[metric]:
        rows = conn.execute(
            "SELECT f.value, f.unit, f.accession FROM facts f JOIN companies c USING (cik) "
            "WHERE c.ticker = %s AND f.concept = %s AND f.end_date = %s "
            "AND (%s::text IS NULL OR f.accession = %s) "
            "ORDER BY f.filed DESC, f.accession DESC",
            (ticker, concept, period_end, as_filed_in, as_filed_in),
        ).fetchall()
        if rows:
            value, unit, accession = rows[0]
            earlier = tuple(dict.fromkeys(r[0] for r in rows[1:] if r[0] != value))
            return Fact(metric, concept, value, unit, period_end, accession, earlier)
    return None


def year_ends(conn: psycopg.Connection, ticker: str) -> dict[int, date]:
    """Fiscal year -> last day, from the periods the company reported. A year that ends in the first
    week of January belongs to the year before."""
    rows = conn.execute(
        "SELECT f.end_date FROM facts f JOIN companies c USING (cik) "
        "WHERE c.ticker = %s AND f.start_date IS NOT NULL GROUP BY 1 HAVING count(*) >= 10 ORDER BY count(*)",
        (ticker,),
    ).fetchall()
    return {(r[0] - timedelta(days=7)).year: r[0] for r in rows}
