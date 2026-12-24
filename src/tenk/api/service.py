"""Runs questions for the web page and stores what happened. The model key is never stored."""

import json
import logging
import queue
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from opentelemetry import trace
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from tenk.config import DATABASE_URL
from tenk.engine.graph import Context, build, usage_dict
from tenk.engine.models import Model, ModelError, Usage

log = logging.getLogger("tenk")
tracer = trace.get_tracer("tenk")
Event = dict[str, Any]


class Service:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool
        options = {"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}
        self._saver_pool: ConnectionPool = ConnectionPool(DATABASE_URL, max_size=8, kwargs=options, open=True)
        self.saver = PostgresSaver(self._saver_pool)  # type: ignore[arg-type]
        self.saver.setup()
        self.graph = build(self.saver)

    def close(self) -> None:
        self._saver_pool.close()

    def ask(self, question: str, model: str, key: str) -> Iterator[Event]:
        run_id = uuid.uuid4().hex
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO runs (id, question, model, status) VALUES (%s, %s, %s, 'running')",
                (run_id, question, model),
            )
        yield {"type": "started", "id": run_id}
        yield from self._go(run_id, {"question": question}, model, key)

    def reply(self, run_id: str, text: str, key: str) -> Iterator[Event]:
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE runs SET status = 'running' WHERE id = %s AND status = 'needs_reply' RETURNING model",
                (run_id,),
            ).fetchone()
        if row is None:
            yield {"type": "error", "message": "This question is not waiting for a reply."}
            return
        yield from self._go(run_id, Command(resume=text), row[0], key)

    def _go(self, run_id: str, start: Any, model: str, key: str) -> Iterator[Event]:
        """Runs in its own thread: a trace has to stay in one thread, and the web server moves between
        threads while it streams. The run also finishes and is stored if the browser goes away."""
        events: queue.Queue[Event | None] = queue.Queue()

        def work() -> None:
            try:
                for event in self._run(run_id, start, model, key):
                    events.put(event)
            finally:
                events.put(None)

        threading.Thread(target=work, name=f"run-{run_id[:8]}", daemon=True).start()
        while (event := events.get()) is not None:
            yield event

    def _run(self, run_id: str, start: Any, model: str, key: str) -> Iterator[Event]:
        usage = Usage()
        context = Context(pool=self.pool, model=Model(model, SecretStr(key)), usage=usage)
        config: Any = {"configurable": {"thread_id": run_id}}
        began = time.monotonic()
        final: Event = {"type": "error", "message": "The run stopped before it finished."}
        status, result = "failed", None
        span = tracer.start_span("question", attributes={"run": run_id, "model": model})
        try:
            with trace.use_span(span):
                for update in self.graph.stream(start, config, context=context, stream_mode="updates"):
                    for node, change in update.items():
                        if node == "__interrupt__":
                            status = "needs_reply"
                            asked = change[0].value["question"]
                            final = {"type": "ask", "id": run_id, "question": asked}
                            continue
                        yield {"type": "step", "node": node, "note": _note(node, change or {})}
                        if change and change.get("result"):
                            result = change["result"]
                            status = result["status"]
        except ModelError as error:
            final = {"type": "error", "message": str(error)}
        except Exception as error:
            # The message could contain request details, so only the type is logged.
            log.error("run %s failed: %s", run_id, type(error).__name__)
            final = {"type": "error", "message": "Something went wrong while answering. Try again."}
        finally:
            span.end()
            ms = int((time.monotonic() - began) * 1000)
            self._store(run_id, status, result, usage, model, ms, f"{span.get_span_context().trace_id:032x}")
            if status != "needs_reply":
                self.saver.delete_thread(run_id)
        if result:
            final = {"type": "result", "id": run_id, **result, "usage": usage_dict(usage, model), "ms": ms}
        yield final

    def _store(
        self, run_id: str, status: str, result: Any, usage: Usage, model: str, ms: int, trace_id: str
    ) -> None:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT usage FROM runs WHERE id = %s", (run_id,)).fetchone()
            before = row[0] if row else {}
            total = Usage(*(before.get(k, 0) for k in ("calls", "input_tokens", "output_tokens")))
            total.add(usage)
            conn.execute(
                "UPDATE runs SET status = %s, result = %s, usage = %s, ms = ms + %s, "
                "traces = array_append(traces, %s) WHERE id = %s",
                (status, json.dumps(result) if result else None, json.dumps(usage_dict(total, model)), ms,
                 trace_id, run_id),
            )  # fmt: skip


def _note(node: str, change: dict) -> str:
    """One line about what a step did."""
    match node:
        case "plan":
            targets = change["plan"]["targets"]
            return ", ".join(f"{t['ticker']} {' '.join(map(str, t['years']))}".strip() for t in targets)
        case "look_up_figures":
            return f"{len(change['facts'])} reported figures"
        case "find_passages" | "search_again":
            return f"{len(change['passages'])} passages"
        case "check_evidence":
            made = change["analysis"]
            return "Evidence is enough" if made["enough"] else f"Missing: {made['missing']}"[:160]
        case "calculate":
            return f"{len(change['calculations'])} calculations"
        case "verify":
            return (
                "Sent back: " + change["problems"][0][:140]
                if change["problems"]
                else "All numbers have a source"
            )
    return ""
