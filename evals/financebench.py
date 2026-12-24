"""FinanceBench (Patronus AI, CC BY-NC 4.0). Downloaded when needed, never stored in this repo."""

import hashlib
import json
from dataclasses import dataclass

import httpx

from tenk.config import DATA

URL = "https://raw.githubusercontent.com/patronus-ai/financebench/main/data/financebench_open_source.jsonl"


@dataclass(frozen=True)
class Question:
    id: str
    company: str
    year: int
    text: str
    answer: str
    evidence: tuple[str, ...]
    kind: str

    @property
    def held_out(self) -> bool:
        """A fixed 30% kept for the release run. The split depends only on the question id."""
        return self.id in HELD_OUT


def _rows() -> list[dict]:
    path = DATA / "financebench_open_source.jsonl"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(httpx.get(URL, timeout=60).raise_for_status().text)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in rows if r["doc_name"].endswith("_10K")]


HELD_OUT = frozenset(
    sorted(
        (r["financebench_id"] for r in _rows()), key=lambda i: hashlib.sha256(f"tenk{i}".encode()).hexdigest()
    )[:34]
)


def questions(split: str = "all") -> list[Question]:
    """The 112 questions about annual reports. split is "dev", "held-out" or "all"."""
    found = [
        Question(
            id=r["financebench_id"],
            company=r["company"],
            year=int(r["doc_name"].split("_")[-2]),
            text=r["question"],
            answer=r["answer"],
            evidence=tuple(e["evidence_text"] for e in r["evidence"]),
            kind=r["question_type"],
        )
        for r in _rows()
    ]
    return [q for q in found if split == "all" or q.held_out == (split == "held-out")]
