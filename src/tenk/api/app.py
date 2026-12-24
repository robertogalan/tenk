"""The web page, the REST API and the MCP server in one app."""

import json
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from tenk import db, tracing
from tenk import mcp as mcp_server
from tenk.api.service import Service
from tenk.engine.graph import MAX_QUESTION, loaded
from tenk.engine.models import KEY_NAMES, MODELS
from tenk.facts.lookup import METRICS, get_fact, year_ends
from tenk.search.search import passages, search

HERE = Path(__file__).parent
WEB = HERE / "web"
POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"

Key = Annotated[str | None, Header(alias="X-Model-Key")]


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    model: str = "gemini-3.1-flash-lite"


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=300)


def key_for(model: str, sent: str | None) -> str:
    if model not in MODELS:
        raise HTTPException(422, "Unknown model")
    key = (sent or "").strip() or os.environ.get(KEY_NAMES[MODELS[model].provider], "")
    if not key:
        raise HTTPException(
            401,
            f"This model needs a key. Add one on the page or set {KEY_NAMES[MODELS[model].provider]} in .env.",
        )
    return key


def events(source: Iterator[dict]) -> StreamingResponse:
    lines = (f"data: {json.dumps(event)}\n\n" for event in source)
    return StreamingResponse(lines, media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


def create_app() -> FastAPI:
    pool = db.pool()
    provider = tracing.start(pool)
    service = Service(pool)
    mcp_app = mcp_server.create(pool, mcp_server.sign_in_from_env()).http_app(path="/", stateless_http=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with mcp_app.lifespan(app):
            yield
        provider.shutdown()
        service.close()
        pool.close()

    app = FastAPI(title="Tenk", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
    # Only answer to known names, so another website cannot reach this server through the browser.
    hosts = os.environ.get("TENK_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        if not request.url.path.startswith("/api/docs"):
            response.headers["Content-Security-Policy"] = POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(HTTPException)
    async def problem(request: Request, error: HTTPException) -> JSONResponse:
        return JSONResponse({"message": error.detail}, error.status_code)

    @app.get("/health")
    def health() -> dict:
        with pool.connection() as conn:
            row = conn.execute("SELECT count(*), max(period_end) FROM filings").fetchone()
        assert row
        return {"status": "ok", "reports": row[0], "latest_period": str(row[1])}

    @app.get("/api/setup")
    def setup() -> dict:
        """What the page needs to start: models, whether a key is already set, and the loaded reports."""
        with pool.connection() as conn:
            reports = loaded(conn)
        return {
            "models": [
                {"id": name, "label": m.label, "provider": m.provider,
                 "key_in_env": bool(os.environ.get(KEY_NAMES[m.provider]))} for name, m in MODELS.items()
            ],
            "companies": [
                {"ticker": t, "name": n, "years": sorted(y)} for t, (n, y) in reports.items()
            ],
            "metrics": list(METRICS),
        }  # fmt: skip

    @app.post("/api/ask")
    def ask(body: Ask, key: Key = None) -> StreamingResponse:
        return events(service.ask(body.question, body.model, key_for(body.model, key)))

    @app.post("/api/ask/{run_id}/reply")
    def reply(run_id: str, body: Reply, key: Key = None) -> StreamingResponse:
        with pool.connection() as conn:
            row = conn.execute("SELECT model FROM runs WHERE id = %s", (run_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such question")
        return events(service.reply(run_id, body.text, key_for(row[0], key)))

    @app.get("/api/runs")
    def runs() -> list[dict]:
        with pool.connection() as conn:
            rows = conn.execute(
                "SELECT id, created, question, status FROM runs WHERE status <> 'running' "
                "ORDER BY created DESC LIMIT 30"
            ).fetchall()
        return [{"id": r[0], "created": r[1].isoformat(), "question": r[2], "status": r[3]} for r in rows]

    @app.get("/api/runs/{run_id}")
    def run(run_id: str) -> dict:
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT question, model, status, result, usage, ms, traces FROM runs WHERE id = %s", (run_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(404, "No such question")
            spans = conn.execute(
                "SELECT span_id, parent_id, name, extract(epoch FROM started) * 1000, ms, attributes "
                "FROM spans WHERE trace_id = ANY(%s) ORDER BY started",
                (row[6],),
            ).fetchall()
        first = float(spans[0][3]) if spans else 0.0
        return {
            "id": run_id, "question": row[0], "model": row[1], "status": row[2], "usage": row[4], "ms": row[5],
            **(row[3] or {}),
            "spans": [{"id": s[0], "parent": s[1], "name": s[2], "at": round(float(s[3]) - first, 1),
                       "ms": round(s[4], 1), "attributes": s[5]} for s in spans],
        }  # fmt: skip

    @app.get("/api/examples")
    def examples() -> list[dict]:
        """Answers recorded with a real model, so the page is useful without a key."""
        return json.loads((HERE / "examples.json").read_text())

    @app.get("/api/facts")
    def facts(ticker: str, metric: str, year: int) -> dict:
        if metric not in METRICS:
            raise HTTPException(422, "Unknown metric")
        with pool.connection() as conn:
            end = year_ends(conn, ticker.upper()).get(year)
            fact = get_fact(conn, ticker.upper(), metric, end) if end else None
        if fact is None:
            raise HTTPException(
                404, f"{ticker.upper()} reports no {metric.replace('_', ' ')} for fiscal {year}"
            )
        return {
            "value": float(fact.value), "unit": fact.unit, "period_end": str(fact.period_end),
            "concept": fact.concept, "filing": fact.accession, "earlier_values": [float(v) for v in fact.earlier_values],
        }  # fmt: skip

    @app.get("/api/search")
    def find(q: str, ticker: str | None = None, year: int | None = None, limit: int = 8) -> list[dict]:
        with pool.connection() as conn:
            only = [
                accession
                for t, (_, years) in loaded(conn).items()
                for y, accession in years.items()
                if (ticker is None or t == ticker.upper()) and (year is None or y == year)
            ]
            if not only:
                return []
            narrowed = only if ticker or year else None
            hits = search(conn, [q[:500]], narrowed, max(1, min(limit, 20)))
        return [h.__dict__ for h in hits]

    @app.get("/api/sources/{passage_id:path}")
    def source(passage_id: str) -> dict:
        with pool.connection() as conn:
            hits = passages(conn, [passage_id])
        if not hits:
            raise HTTPException(404, "No such passage")
        return hits[0].__dict__

    @app.get("/api/stats")
    def stats() -> dict:
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT count(*), count(*) FILTER (WHERE status = 'answered'), "
                "percentile_cont(0.5) WITHIN GROUP (ORDER BY ms), percentile_cont(0.95) WITHIN GROUP (ORDER BY ms), "
                "avg((usage->>'cost')::float), sum((usage->>'cost')::float) FROM runs WHERE status NOT IN ('running', 'needs_reply')"
            ).fetchone()
        assert row
        names = ("questions", "answered", "median_ms", "p95_ms", "average_cost", "total_cost")
        return dict(zip(names, row, strict=True))

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(WEB / "index.html")

    app.mount("/web", StaticFiles(directory=WEB), name="web")
    app.mount("/mcp", mcp_app)
    return app
