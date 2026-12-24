"""Does the facts lookup return what the printed statements say, as filed and before any restatement?"""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

from tenk.db import connect
from tenk.facts.lookup import get_fact

PERIOD = date(2022, 12, 31)


def main() -> None:
    expected = yaml.safe_load(Path(__file__).with_name("figures_2022.yaml").read_text())
    wrong = checked = 0
    with connect() as conn:
        for ticker, figures in expected.items():
            row = conn.execute(
                "SELECT accession FROM filings JOIN companies USING (cik) WHERE ticker = %s AND period_end = %s",
                (ticker, PERIOD),
            ).fetchone()
            assert row, f"{ticker} is not loaded"
            for metric, want in figures.items():
                fact = get_fact(conn, ticker, metric, PERIOD, as_filed_in=row[0])
                got = None if fact is None else fact.value / (1 if "/" in fact.unit else 1_000_000)
                ok = got == (None if want is None else Decimal(str(want)))
                checked += 1
                if not ok:
                    wrong += 1
                    print(f"WRONG {ticker} {metric}: expected {want}, got {got} {fact and fact.concept}")
                latest = get_fact(conn, ticker, metric, PERIOD)
                if fact and latest and latest.value != fact.value:
                    print(f"note  {ticker} {metric}: restated later to {latest.value / 1_000_000:,.0f}")
    print(f"{checked} figures checked, {wrong} wrong")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
