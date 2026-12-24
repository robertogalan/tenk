"""How often does search return the evidence? No model calls.

A question counts as found when at least 70% of one evidence piece is inside the returned passages.
Searches run inside the right report, so this measures finding the passage and not choosing the report.
"""

import argparse
import json
from collections.abc import Callable
from pathlib import Path

from check_evidence import best
from financebench import Question, questions

from tenk.db import connect
from tenk.search.search import Hit, search, statement

ENOUGH = 0.70
RESULTS = Path(__file__).parent / "results"


def found(q: Question, hits: list[Hit]) -> bool:
    body = ["\n".join(h.body for h in hits)]
    return bool(hits) and any(best(e, body, 1) >= ENOUGH for e in q.evidence)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="dev", choices=["dev", "held-out", "all"])
    args = parser.parse_args()
    rows = questions(args.split)
    with connect() as conn:
        filing = {
            (name, year): accession
            for name, year, accession in conn.execute(
                "SELECT c.name, f.fiscal_year, f.accession FROM filings f JOIN companies c USING (cik)"
            )
        }

        def scoped(limit: int, **options) -> Callable[[Question], list[Hit]]:
            return lambda q: search(conn, [q.text], [filing[q.company, q.year]], limit, **options)

        def with_statements(q: Question) -> list[Hit]:
            accession = filing[q.company, q.year]
            hits = search(conn, [q.text], [accession], 8)
            for which in ("income", "balance", "cash_flow"):
                hits += statement(conn, accession, which)
            return hits

        methods = {
            "vector, top 8": scoped(8, mode="vector"),
            "keyword, top 8": scoped(8, mode="keyword"),
            "hybrid, top 8": scoped(8),
            "hybrid, top 15": scoped(15),
            "hybrid, top 8, plus the three main statements": with_statements,
        }
        scores = {}
        for name, method in methods.items():
            hits = sum(found(q, method(q)) for q in rows)
            scores[name] = hits
            print(f"{hits:3} of {len(rows)}  {hits / len(rows):4.0%}  {name}")
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"search-{args.split}.json").write_text(
        json.dumps({"questions": len(rows), "found": scores}, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
