"""OpenTelemetry spans, kept in Postgres so the app can show how an answer was made.

Set OTEL_EXPORTER_OTLP_ENDPOINT to also send them to any OpenTelemetry tool.
"""

import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from psycopg_pool import ConnectionPool


class PostgresExporter(SpanExporter):
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = []
        for s in spans:
            context = s.get_span_context()
            ours = s.instrumentation_scope is not None and s.instrumentation_scope.name == "tenk"
            if not ours or context is None or s.start_time is None or s.end_time is None:
                continue
            rows.append(
                (
                    f"{context.trace_id:032x}",
                    f"{context.span_id:016x}",
                    f"{s.parent.span_id:016x}" if s.parent else None,
                    s.name,
                    datetime.fromtimestamp(s.start_time / 1e9, UTC),
                    (s.end_time - s.start_time) / 1e6,
                    json.dumps(dict(s.attributes or {})),
                )
            )
        with self.pool.connection() as conn, conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO spans VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", rows
            )
        return SpanExportResult.SUCCESS


def start(pool: ConnectionPool) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": "tenk"}))
    provider.add_span_processor(SimpleSpanProcessor(PostgresExporter(pool)))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return provider
