"""OpenTelemetry Cloud Trace and trace-correlated Cloud Logging for the FastAPI web app."""

from __future__ import annotations

import logging
import os
from typing import Any

from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.propagate import set_global_textmap
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from agent.observability import (
    configure_cloud_tracing,
    configure_structured_logging,
    log_event,
)

WEB_SERVICE_NAME = os.environ.get("WEB_OTEL_SERVICE_NAME", "paa-exam-web-ui")


def setup_web_observability(fastapi_app: Any) -> trace.Tracer:
    """Configures W3C trace propagation, Cloud Trace export, FastAPI instrumentation, and JSON logs."""
    configure_structured_logging()
    set_global_textmap(TraceContextTextMapPropagator())
    tracer = configure_cloud_tracing(WEB_SERVICE_NAME)

    if not getattr(fastapi_app.state, "otel_instrumented", False):
        FastAPIInstrumentor.instrument_app(fastapi_app)
        try:
            HTTPXClientInstrumentor().instrument()
        except Exception:
            pass
        fastapi_app.state.otel_instrumented = True

    return tracer


def current_trace_id_hex() -> str | None:
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        return f"{ctx.trace_id:032x}"
    return None


def track_web_event(event_name: str, *, level: int = logging.INFO, **fields: Any) -> None:
    """Emits a structured Cloud Logging tracking event with automatic trace correlation."""
    log_event(event_name, level=level, component="web_bff", **fields)
