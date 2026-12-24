"""Compares the model grader with a person.

uv run python evals/judge_check.py write   makes data/grading.txt with 20 answers, without the model's grades
uv run python evals/judge_check.py score   compares the filled-in file with the model's grades
"""

import json
import random
import re
import sys

from tenk.config import DATA

SHEET = DATA / "grading.txt"  # quotes FinanceBench, so it stays out of the repo
RUNS = ("full.dev.v2b", "full.held-out.1")


def graded_by_model() -> dict[str, dict]:
    rows = {}
    for run in RUNS:
        for line in (DATA / "eval-runs" / f"gemini-3.1-flash-lite.{run}.jsonl").read_text().splitlines():
            row = json.loads(line)
            if row["set"] == "financebench" and row["reason"] != "same number":
                rows[row["id"]] = row
    return rows


def write() -> None:
    if SHEET.exists():
        raise SystemExit(f"{SHEET} exists already. Move it away first.")
    rows = graded_by_model()
    chooser = random.Random(20)
    wrong = sorted(i for i, r in rows.items() if not r["ok"])
    right = sorted(i for i, r in rows.items() if r["ok"])
    # Wrong grades are rare, so take 6 of them, or the check would say little about them.
    picked = chooser.sample(wrong, 6) + chooser.sample(right, 14)
    chooser.shuffle(picked)
    parts = ["Does the answer say the same as the reference? Write y or n after GRADE.\n"
             "Figures may differ by rounding. Extra correct detail is fine.\n"]  # fmt: skip
    for number, key in enumerate(picked, 1):
        r = rows[key]
        value = f"\n(figure: {r['value']})" if r["value"] else ""
        claims = "".join(f"\n  - {c['text']}" for c in r["claims"])
        parts.append(
            f"{'=' * 90}\n{number} of {len(picked)}   {key}\n\nQUESTION\n{r['question']}\n\n"
            f"REFERENCE\n{r['reference']}\n\nANSWER\n{r['answer']}{value}{claims}\n\nGRADE: \n"
        )
    SHEET.write_text("\n".join(parts))
    print(f"Wrote {SHEET}")


def score() -> None:
    rows = graded_by_model()
    text = SHEET.read_text()
    found = re.findall(r"^\d+ of \d+   (\S+)$.*?^GRADE:[ \t]*([yYnN]?)", text, re.M | re.S)
    done = {key: grade.lower() == "y" for key, grade in found if grade}
    if len(done) < len(found):
        print(f"{len(found) - len(done)} still to grade")
    if not done:
        return
    differ = [k for k, mine in done.items() if mine != rows[k]["ok"]]
    print(f"Agreement: {len(done) - len(differ)} of {len(done)}")
    for key in differ:
        print(f"  {key}: you said {'y' if done[key] else 'n'}. The model said: {rows[key]['reason']}")


if __name__ == "__main__":
    {"write": write, "score": score}[sys.argv[1] if len(sys.argv) > 1 else "score"]()
