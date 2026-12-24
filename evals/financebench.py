"""FinanceBench (Patronus AI, CC BY-NC 4.0). Downloaded when needed, never stored in this repo."""

import json

import httpx

from tenk.config import DATA

BASE = "https://raw.githubusercontent.com/patronus-ai/financebench/main/data/"


def questions(documents: set[str]) -> list[dict]:
    path = DATA / "financebench_open_source.jsonl"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(httpx.get(BASE + path.name, timeout=60).raise_for_status().text)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in rows if r["doc_name"] in documents]
