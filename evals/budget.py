"""A hard stop on eval spending, kept in a file so it holds across runs."""

import json
import os
import threading

from tenk.config import DATA

LIMIT = float(os.environ.get("TENK_EVAL_BUDGET", "3"))
FILE = DATA / "eval-spend.json"
_lock = threading.Lock()


class BudgetSpent(RuntimeError):
    pass


def spent() -> float:
    return json.loads(FILE.read_text())["usd"] if FILE.exists() else 0.0


def check() -> None:
    if spent() >= LIMIT:
        raise BudgetSpent(f"Eval budget of ${LIMIT:.2f} is used up. Raise TENK_EVAL_BUDGET to continue.")


def add(usd: float) -> None:
    with _lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps({"usd": round(spent() + usd, 6)}))
