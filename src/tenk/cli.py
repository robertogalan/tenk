import argparse
import time
from datetime import date
from pathlib import Path

import yaml

from tenk.config import EMBED_MODEL, ROOT
from tenk.db import connect
from tenk.facts.load import load_facts
from tenk.facts.lookup import METRICS, get_fact
from tenk.ingest import edgar
from tenk.ingest.load import Company, load_company, load_filing


def companies(path: Path) -> list[Company]:
    return [Company(**{**row, "periods": tuple(row["periods"])}) for row in yaml.safe_load(path.read_text())]


def ingest(path: Path, refresh: bool) -> None:
    from fastembed import TextEmbedding

    model = TextEmbedding(EMBED_MODEL)
    with connect() as conn:
        for company in companies(path):
            load_company(conn, company)
            facts = load_facts(conn, company.cik, edgar.company_facts(company.cik, refresh))
            print(f"{company.ticker}: {facts} annual figures")
            for period in company.periods:
                start = time.monotonic()
                filing = edgar.find_filing(company.cik, period, refresh)
                count, written = load_filing(conn, company, filing, model)
                state = f"loaded in {time.monotonic() - start:.0f}s" if written else "unchanged"
                print(f"{company.ticker} {period}: {count} passages, {state}")
            conn.commit()


def fact(ticker: str, metric: str, period: str) -> None:
    with connect() as conn:
        found = get_fact(conn, ticker.upper(), metric, date.fromisoformat(period))
    if found is None:
        print(f"{ticker.upper()} does not report {metric} for {period}")
        return
    print(f"{found.value:,} {found.unit}  ({found.concept}, {found.accession})")
    if found.earlier_values:
        print("Earlier filings said:", ", ".join(f"{v:,}" for v in found.earlier_values))


def main() -> None:
    parser = argparse.ArgumentParser(prog="tenk")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("ingest", help="load the filings listed in companies.yaml")
    p.add_argument("--file", type=Path, default=ROOT / "companies.yaml")
    p.add_argument("--refresh", action="store_true", help="download the SEC indexes again")
    p = commands.add_parser("fact", help="show one reported figure")
    p.add_argument("ticker")
    p.add_argument("metric", choices=sorted(METRICS))
    p.add_argument("period", help="last day of the fiscal year, YYYY-MM-DD")
    args = parser.parse_args()
    if args.command == "ingest":
        ingest(args.file, args.refresh)
    else:
        fact(args.ticker, args.metric, args.period)
