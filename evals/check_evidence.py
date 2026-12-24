"""Is the evidence behind each FinanceBench question present in the stored passages?

Evidence text comes from PDFs and passages from HTML, so both are reduced to words and numbers and
compared as runs of 4 tokens in order. Evidence can span passages, so a window of up to 4 neighbours counts.
"""

import re

from financebench import questions

from tenk.db import connect

NEEDED = 0.85
WINDOW = 4


def tokens(text: str) -> list[str]:
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    return re.findall(r"\d+(?:\.\d+)?|[a-z]+", re.sub(r"['\u2019]", "", text))


def figures(text: str) -> list[str]:
    """Only the numbers. Some PDF text has lost its spaces, so words cannot be compared."""
    return [
        t for t in tokens(re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text.lower())) if t[0].isdigit()
    ]


def runs(items: list[str], n: int = 4) -> set[tuple[str, ...]]:
    return {tuple(items[i : i + n]) for i in range(max(1, len(items) - n + 1))}


def coverage(evidence: list[str], passages: list[list[str]], window: int) -> float:
    wanted = runs(evidence)
    found = [runs(p) & wanted for p in passages]
    joined = (set().union(*found[i : i + window]) for i in range(len(found)))
    return max(len(j) for j in joined) / len(wanted)


def best(evidence: str, passages: list[str], window: int) -> float:
    score = coverage(tokens(evidence), [tokens(p) for p in passages], window)
    numbers = figures(evidence)
    if score < NEEDED and len(numbers) >= 20:
        score = max(score, coverage(numbers, [figures(p) for p in passages], window))
    return score


def main() -> None:
    with connect() as conn:
        stored: dict[tuple[str, int], list[str]] = {}
        for name, year, body in conn.execute(
            "SELECT c.name, f.fiscal_year, p.body FROM passages p JOIN filings f USING (accession) "
            "JOIN companies c USING (cik) ORDER BY f.accession, p.position"
        ):
            stored.setdefault((name, year), []).append(body)
    rows = [q for q in questions() if (q.company, q.year) in stored]
    keys = list(stored)
    pieces = missing = control = 0
    for q in rows:
        key = (q.company, q.year)
        other = next(k for k in keys[keys.index(key) :] + keys if k[0] != q.company)
        for evidence in q.evidence:
            pieces += 1
            score = best(evidence, stored[key], WINDOW)
            control += best(evidence, stored[other], WINDOW) >= NEEDED
            if score < NEEDED:
                missing += 1
                print(f"LOW {score:4.0%} {q.id} {q.company} {q.year}: {q.text[:80]}")
    print(f"{len(rows)} questions, {pieces} pieces of evidence, {pieces - missing} found")
    print(f"Control: {control} pieces also found in a different company's report")


if __name__ == "__main__":
    main()
