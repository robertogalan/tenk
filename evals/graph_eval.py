"""The graph experiment: the same 40 questions with the released search, with search across all companies, and
with the graph. Graded by code."""

import argparse
import json
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import budget
import yaml
from answer_eval import key_for
from langgraph.checkpoint.memory import InMemorySaver

from tenk.config import DATA
from tenk.db import pool
from tenk.engine import graph as engine
from tenk.engine.numbers import matches, numbers
from tenk.engine.run import answer

HERE = Path(__file__).parent
ARMS = {"released": "off", "search across": "search", "graph": "graph"}


def correct(q: dict, result: dict, names: dict[str, str]) -> bool:
    if result["status"] != "answered":
        return False
    text = f"{result['answer']} {result['value'] or ''}".replace("Advanced Micro Devices", "AMD")
    if "number" in q:
        return any(matches(n, q["number"]) for n in numbers(text))
    if "expect" in q:
        return all(any(word in text.lower() for word in group) for group in q["expect"])
    named = {t for t, name in names.items() if re.search(rf"\b{re.escape(name)}\b", text, re.I)}
    return named - set(q.get("allow", [])) == set(q["companies"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gemini-3.1-flash-lite")
    parser.add_argument("--run", default="1")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    sets = yaml.safe_load((HERE / "graph_questions.yaml").read_text())
    connections = pool(16)
    graph = engine.build(InMemorySaver())
    with connections.connection() as conn:
        names = {t: re.sub(r" (Corporation|Resorts|Health|Beauty)$", "", n) for t, n in
                 conn.execute("SELECT ticker, name FROM companies").fetchall()}  # fmt: skip

    def ask(job: tuple[str, str, dict]) -> dict:
        arm, kind, q = job
        budget.check()
        try:
            result = answer(
                q["question"], connections, args.model, key_for(args.model), graph=graph, across=ARMS[arm]
            )
        except Exception as error:  # counts as wrong, and is reported
            print(f"ERROR {arm} {q['id']}: {type(error).__name__}: {error}")
            return {
                "arm": arm,
                "kind": kind,
                "id": q["id"],
                "ok": False,
                "status": "error",
                "cost": 0,
                "seconds": 0,
            }
        budget.add(result["usage"]["cost"])
        return {"arm": arm, "kind": kind, "id": q["id"], "ok": correct(q, result, names), "status": result["status"],
                "question": q["question"], "answer": result["answer"], "cost": result["usage"]["cost"],
                "seconds": result["seconds"], "plan": result["trail"]["plan"]}  # fmt: skip

    jobs = [(arm, kind, q) for arm in ARMS for kind, group in sets.items() for q in group]
    with ThreadPoolExecutor(args.workers) as workers:
        rows = list(workers.map(ask, jobs))
    connections.close()
    (DATA / "eval-runs" / f"graph.{args.run}.jsonl").write_text("\n".join(map(json.dumps, rows)))
    ok = {(r["arm"], r["id"]): r["ok"] for r in rows}
    summary: dict = {"model": args.model}
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        summary[arm] = {k: sum(r["ok"] for r in mine if r["kind"] == k) for k in sets}
        summary[arm]["errors"] = sum(r["status"] == "error" for r in mine)
        summary[arm]["cost_per_question"] = round(statistics.mean(r["cost"] for r in mine), 5)
        summary[arm]["median_seconds"] = statistics.median(r["seconds"] for r in mine)
        summary[arm]["missed"] = [r["id"] for r in mine if not r["ok"]]
    for arm in ("released", "search across"):
        summary[f"graph against {arm}"] = {
            k: {"wins": sum(ok["graph", q["id"]] and not ok[arm, q["id"]] for q in group),
                "losses": sum(ok[arm, q["id"]] and not ok["graph", q["id"]] for q in group)}
            for k, group in sets.items()
        }  # fmt: skip
    (HERE / "results" / f"graph-{args.run}.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"Spent on evals so far: ${budget.spent():.2f} of ${budget.LIMIT:.2f}")


if __name__ == "__main__":
    main()
