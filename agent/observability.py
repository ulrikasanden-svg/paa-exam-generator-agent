"""OpenTelemetry tracing and Cloud Logging structured telemetry for the ADK agent."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, Optional

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_LOGGING_CONFIGURED = False
_TRACING_CONFIGURED = False

SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", "paa-exam-generator-agent")
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "")


class CloudJsonFormatter(logging.Formatter):
    """Formats logs as single-line JSON with Cloud Logging trace correlation fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "service": SERVICE_NAME,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
        }

        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        if ctx and ctx.is_valid:
            project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", PROJECT_ID)
            payload["logging.googleapis.com/trace"] = (
                f"projects/{project_id}/traces/{ctx.trace_id:032x}"
            )
            payload["logging.googleapis.com/spanId"] = f"{ctx.span_id:016x}"
            payload["logging.googleapis.com/trace_sampled"] = bool(ctx.trace_flags.sampled)

        extra_fields = getattr(record, "structured", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_structured_logging(level: int = logging.INFO) -> logging.Logger:
    """Idempotently configures JSON structured logging to stdout for Cloud Logging ingestion."""
    global _LOGGING_CONFIGURED
    logger = logging.getLogger("paa_exam")
    if not _LOGGING_CONFIGURED:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(CloudJsonFormatter())
        logger.handlers.clear()
        logger.addHandler(handler)
        logger.setLevel(level)
        logger.propagate = False
        _LOGGING_CONFIGURED = True
    return logger


def configure_cloud_tracing(service_name: str | None = None) -> trace.Tracer:
    """Configures OpenTelemetry Cloud Trace export when enabled and not already initialized."""
    global _TRACING_CONFIGURED
    resolved_service = service_name or SERVICE_NAME
    if not _TRACING_CONFIGURED:
        existing_provider = trace.get_tracer_provider()
        is_proxy = type(existing_provider).__name__ == "ProxyTracerProvider"
        if is_proxy:
            resource = Resource.create({"service.name": resolved_service})
            provider = TracerProvider(resource=resource)
            export_to_gcp = os.environ.get("ENABLE_CLOUD_TRACE_EXPORTER", "true").lower() == "true"
            if export_to_gcp and not os.environ.get("PYTEST_CURRENT_TEST") and "pytest" not in sys.modules:
                try:
                    from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

                    exporter = CloudTraceSpanExporter(
                        project_id=os.environ.get("GOOGLE_CLOUD_PROJECT", PROJECT_ID)
                    )
                    provider.add_span_processor(BatchSpanProcessor(exporter))
                except Exception as exc:  # pragma: no cover
                    configure_structured_logging().warning(
                        "cloud_trace_exporter_init_failed",
                        extra={"structured": {"error": str(exc)}},
                    )
            trace.set_tracer_provider(provider)
        _TRACING_CONFIGURED = True
    return trace.get_tracer(resolved_service)


def log_event(
    event_name: str,
    *,
    level: int = logging.INFO,
    **fields: Any,
) -> None:
    """Emits a structured, trace-correlated log event."""
    logger = configure_structured_logging()
    logger.log(level, event_name, extra={"structured": {"event": event_name, **fields}})


# ---------------------------------------------------------------------------
# ADK lifecycle callbacks for LLM/agent observability & token tracking
# ---------------------------------------------------------------------------


def before_agent_log(callback_context: Any) -> Optional[Any]:
    state = callback_context.state
    agent_name = callback_context.agent_name
    state[f"_t_start_{agent_name}"] = time.perf_counter()
    span = trace.get_current_span()
    if span and span.is_recording():
        span.set_attribute("paa.agent_name", agent_name)
        if state.get("exam_id"):
            span.set_attribute("paa.exam_id", str(state["exam_id"]))
    log_event(
        "agent_step_started",
        agent_name=agent_name,
        exam_id=state.get("exam_id"),
    )
    return None


def after_agent_log(callback_context: Any) -> Optional[Any]:
    state = callback_context.state
    agent_name = callback_context.agent_name
    t_start = state.get(f"_t_start_{agent_name}")
    duration_ms = round((time.perf_counter() - t_start) * 1000, 1) if t_start else None
    span = trace.get_current_span()
    if span and span.is_recording() and duration_ms is not None:
        span.set_attribute("paa.agent_duration_ms", duration_ms)
    log_event(
        "agent_step_completed",
        agent_name=agent_name,
        exam_id=state.get("exam_id"),
        duration_ms=duration_ms,
    )
    return None


def before_model_log(callback_context: Any, llm_request: Any) -> Optional[Any]:
    state = callback_context.state
    agent_name = callback_context.agent_name
    state[f"_llm_start_{agent_name}"] = time.perf_counter()
    model_name = getattr(llm_request, "model", None)
    log_event(
        "llm_call_started",
        agent_name=agent_name,
        exam_id=state.get("exam_id"),
        model=model_name,
    )
    return None


def after_model_log(callback_context: Any, llm_response: Any) -> Optional[Any]:
    state = callback_context.state
    agent_name = callback_context.agent_name
    t_start = state.get(f"_llm_start_{agent_name}")
    duration_ms = round((time.perf_counter() - t_start) * 1000, 1) if t_start else None

    usage = getattr(llm_response, "usage_metadata", None)
    prompt_tokens = getattr(usage, "prompt_token_count", None)
    output_tokens = getattr(usage, "candidates_token_count", None)
    thoughts_tokens = getattr(usage, "thoughts_token_count", None)
    total_tokens = getattr(usage, "total_token_count", None)

    # Accumulate total exam tokens in session state for exam-level tracking
    if isinstance(prompt_tokens, int):
        state["_total_prompt_tokens"] = int(state.get("_total_prompt_tokens", 0)) + prompt_tokens
    if isinstance(output_tokens, int):
        state["_total_output_tokens"] = int(state.get("_total_output_tokens", 0)) + output_tokens

    span = trace.get_current_span()
    if span and span.is_recording():
        if prompt_tokens is not None:
            span.set_attribute("gen_ai.usage.input_tokens", int(prompt_tokens))
        if output_tokens is not None:
            span.set_attribute("gen_ai.usage.output_tokens", int(output_tokens))
        if thoughts_tokens is not None:
            span.set_attribute("gen_ai.usage.thoughts_tokens", int(thoughts_tokens))
        if duration_ms is not None:
            span.set_attribute("paa.llm_duration_ms", duration_ms)

    log_event(
        "llm_call_completed",
        agent_name=agent_name,
        exam_id=state.get("exam_id"),
        duration_ms=duration_ms,
        prompt_tokens=prompt_tokens,
        output_tokens=output_tokens,
        thoughts_tokens=thoughts_tokens,
        total_tokens=total_tokens,
    )
    return None
