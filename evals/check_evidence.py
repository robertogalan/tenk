"""Is the evidence behind each FinanceBench question present in the stored passages?

Evidence text comes from PDFs and passages from HTML, so both are reduced to words and numbers and
compared as runs of 4 tokens in order. Evidence can span passages, so a window of up to 4 neighbours counts.
"""

import re
import sys

from financebench import questions

from tenk.db import connect

DOCUMENTS = {"AMD_2022_10K": "AMD", "BOEING_2022_10K": "BA", "AMERICANEXPRESS_2022_10K": "AXP"}
NEEDED = 0.85
WINDOW = 4


def tokens(text: str) -> list[str]:
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    return re.findall(r"\d+(?:\.\d+)?|[a-z]+", re.sub(r"['\u2019]", "", text))


def runs(items: list[str], n: int = 4) -> set[tuple[str, ...]]:
    return {tuple(items[i : i + n]) for i in range(max(1, len(items) - n + 1))}


def best(evidence: str, passages: list[str], window: int) -> float:
    wanted = runs(tokens(evidence))
    found = [runs(tokens(p)) & wanted for p in passages]
    joined = (set().union(*found[i : i + window]) for i in range(len(found)))
    return max(len(j) for j in joined) / len(wanted)


def main() -> None:
    with connect() as conn:
        stored = {
            name: [
                r[0]
                for r in conn.execute(
                    "SELECT p.body FROM passages p JOIN filings f USING (accession) JOIN companies c USING (cik) "
                    "WHERE c.ticker = %s AND f.period_end = '2022-12-31' ORDER BY p.position",
                    (ticker,),
                )
            ]
            for name, ticker in DOCUMENTS.items()
        }
    missing = 0
    rows = questions(set(DOCUMENTS))
    names = list(DOCUMENTS)
    for q in rows:
        other = names[(names.index(q["doc_name"]) + 1) % len(names)]
        for e in q["evidence"]:
            one = best(e["evidence_text"], stored[q["doc_name"]], 1)
            near = best(e["evidence_text"], stored[q["doc_name"]], WINDOW)
            wrong = best(e["evidence_text"], stored[other], WINDOW)
            ok = near >= NEEDED
            missing += not ok
            print(
                f"{'ok  ' if ok else 'MISS'} {q['financebench_id'][-5:]} {q['doc_name'][:14]:14} "
                f"single {one:4.0%}  nearby {near:4.0%}  wrong filing {wrong:4.0%}  {q['question'][:60]}"
            )
    print(f"\n{len(rows)} questions, {missing} pieces of evidence missing")
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
