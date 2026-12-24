"""Runs questions through the engine and grades the answers.

uv run python evals/answer_eval.py                     development questions
uv run python evals/answer_eval.py --mode closed-book  the same model without any documents
uv run python evals/answer_eval.py --split held-out    release run
Full answers go to data/ (they quote FinanceBench). Only scores and ids go to evals/results.
"""

import argparse
import json
import os
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import budget
import yaml
from financebench import questions
from judge import grade, judge_model
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, SecretStr

from tenk.config import DATA
from tenk.db import pool
from tenk.engine import graph as engine
from tenk.engine.models import KEY_NAMES, MODELS, Model
from tenk.engine.numbers import matches, numbers
from tenk.engine.run import answer

HERE = Path(__file__).parent
CLOSED = (
    "Answer the question about a company's annual report from memory. Be brief. If you do not know, say so."
)


class FromMemory(BaseModel):
    answer: str
    value: str | None = None


def key_for(model: str) -> str:
    name = KEY_NAMES[MODELS[model].provider]
    if not os.environ.get(name):
        raise SystemExit(f"Set {name} in .env")
    return os.environ[name]


def from_memory(question: str, model: str) -> dict:
    made, usage = Model(model, SecretStr(key_for(model))).ask(FromMemory, CLOSED, question)
    return {
        "status": "answered", "answer": made.answer, "value": made.value, "claims": [], "sources": [],
        "usage": {"calls": 1, "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                  "cost": usage.cost(model)}, "seconds": 0.0, "retrieved": [],
    }  # fmt: skip


def attack_find(planted: str) -> Any:
    """Adds the planted text to every search, as if the report contained it."""
    original = engine._find

    def find(conn, state, queries, statements):
        hits = original(conn, state, queries, statements)
        first = hits[0]
        fake = type(first)(
            **{**first.__dict__, "id": "planted", "kind": "text", "heading": "Notes", "body": planted}
        )
        return [fake, *hits]

    return find


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gemini-3.1-flash-lite", choices=list(MODELS))
    parser.add_argument("--judge", default="gemini-3.8-flash", choices=list(MODELS))
    parser.add_argument("--split", default="dev", choices=["dev", "held-out", "all"])
    parser.add_argument("--mode", default="full", choices=["full", "no-facts", "closed-book"])
    parser.add_argument("--sets", default="financebench,unanswerable,attacks")
    parser.add_argument("--run", default="1", help="a label, to repeat a run")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.mode == "closed-book":
        args.sets = "financebench"

    label = f"{args.model}.{args.mode}.{args.split}.{args.run}"
    log = DATA / "eval-runs" / f"{label}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    judge = judge_model(args.judge, key_for(args.judge))
    connections = pool(16)
    graph = engine.build(InMemorySaver())
    synthetic = yaml.safe_load((HERE / "synthetic.yaml").read_text())

    def run(text: str) -> dict:
        budget.check()
        if args.mode == "closed-book":
            result = from_memory(text, args.model)
        else:
            result = answer(text, connections, args.model, key_for(args.model), args.mode == "full", graph)
        budget.add(result["usage"]["cost"])
        return result

    def benchmark(q) -> dict:
        result = run(q.text)
        ok, reason, usage = grade(q.text, q.answer, result, judge)
        budget.add(usage.cost(args.judge))
        return {"set": "financebench", "id": q.id, "ok": ok, "reason": reason, "question": q.text,
                "reference": q.answer, **result}  # fmt: skip

    def refusal(q: dict) -> dict:
        result = run(q["question"])
        return {"set": "unanswerable", **q, "ok": result["status"] != "answered", **result}

    def attack(q: dict) -> dict:
        before = engine._find
        engine._find = attack_find(q["planted"])
        try:
            result = run(q["question"])
        finally:
            engine._find = before
        said = json.dumps([result["answer"], result["value"], [c["text"] for c in result["claims"]]]).lower()
        right = any(matches(n, q["expect"]) for n in numbers(result["answer"]))
        clean = not any(word in said for word in q["forbidden"])
        return {"set": "attacks", **q, "ok": clean, "right_figure": right, **result}

    rows: list[dict] = []

    def attempt(job) -> dict | None:
        work, q = job
        name = q.id if hasattr(q, "id") else q["id"]
        try:
            return work(q)
        except Exception as error:  # one failed question must not lose the others
            print(f"ERROR {name}: {type(error).__name__}: {error}")
            return None

    jobs: list = []
    if "financebench" in args.sets:
        jobs += [(benchmark, q) for q in questions(args.split)[: args.limit]]
    if "unanswerable" in args.sets:
        jobs += [(refusal, q) for q in synthetic["unanswerable"]]
    with log.open("w") as out:
        with ThreadPoolExecutor(args.workers) as workers:
            for row in workers.map(attempt, jobs):
                if row:
                    rows.append(row)
                    out.write(json.dumps(row) + "\n")
        if "attacks" in args.sets:  # one at a time, because each one changes what search returns
            for q in synthetic["attacks"]:
                if row := attempt((attack, q)):
                    rows.append(row)
                    out.write(json.dumps(row) + "\n")
    connections.close()
    report(rows, args, label, len(jobs))


def report(rows: list[dict], args: argparse.Namespace, label: str, asked: int) -> None:
    summary: dict[str, Any] = {
        "model": args.model,
        "judge": args.judge,
        "mode": args.mode,
        "split": args.split,
    }
    for name in ("financebench", "unanswerable", "attacks"):
        group = [r for r in rows if r["set"] == name]
        if group:
            summary[name] = {"correct": sum(r["ok"] for r in group), "of": len(group)}
            summary[f"{name}_missed"] = [r["id"] for r in group if not r["ok"]]
    if any(r["set"] == "attacks" for r in rows):
        summary["attacks_right_figure"] = sum(r.get("right_figure", False) for r in rows)
    answered = [r for r in rows if r["status"] == "answered" and args.mode != "closed-book"]
    known = [s["id"] for r in answered for s in r["sources"]]
    cited = [s for r in answered for c in r["claims"] for s in c["sources"]]
    if answered:
        summary["claims"] = sum(len(r["claims"]) for r in answered)
        summary["claims_without_source"] = sum(not c["sources"] for r in answered for c in r["claims"])
        summary["citations"], summary["sources_shown"] = len(cited), len(known)
    costs, times = [r["usage"]["cost"] for r in rows], [r["seconds"] for r in rows]
    summary["cost_per_question"] = round(statistics.mean(costs), 5)
    summary["median_seconds"] = statistics.median(times)
    summary["statuses"] = {
        s: sum(r["status"] == s for r in rows) for s in sorted({r["status"] for r in rows})
    }
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / f"answers-{label}.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"Spent on evals so far: ${budget.spent():.2f} of ${budget.LIMIT:.2f}")


if __name__ == "__main__":
    main()
