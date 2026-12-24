"""Runs one question from start to finish, for the evals and the command line."""

import time
import uuid
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from tenk.engine.graph import Context, build, usage_dict
from tenk.engine.models import Model, Usage


def answer(
    question: str,
    pool: ConnectionPool,
    model: str,
    key: str,
    use_facts: bool = True,
    graph: Any = None,
    across: Any = "off",
) -> dict[str, Any]:
    """The result, with usage and time. A clarifying question ends the run with status "needs_reply"."""
    graph = graph or build(InMemorySaver())
    usage = Usage()
    context = Context(
        pool=pool, model=Model(model, SecretStr(key)), usage=usage, use_facts=use_facts, across=across
    )
    start = time.monotonic()
    config = {"configurable": {"thread_id": uuid.uuid4().hex}}
    state = graph.invoke({"question": question}, config, context=context)
    result = state.get("result")
    if result is None:
        asked = state["__interrupt__"][0].value["question"]
        result = {"status": "needs_reply", "answer": asked, "value": None, "claims": [], "sources": []}
    trail = {
        k: state.get(k) for k in ("plan", "analysis", "calculation_errors", "problems", "rounds", "drafts")
    }
    retrieved = [p["text"] for p in state.get("passages", [])]
    return {
        **result,
        "usage": usage_dict(usage, model),
        "seconds": round(time.monotonic() - start, 1),
        "trail": trail,
        "retrieved": retrieved,
    }
