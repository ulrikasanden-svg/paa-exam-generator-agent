"""Vertex AI RAG Engine retriever for Professional Agentic Architect exam grounding."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from opentelemetry import trace

from agent.blueprint import DomainSpec
from agent.observability import log_event

tracer = trace.get_tracer("paa-exam-generator-agent")

_RAG_CLIENTS: dict[str, Any] = {}


def _get_rag_client(location: str) -> Any:
    if location not in _RAG_CLIENTS:
        from google.cloud import aiplatform_v1beta1 as aip_beta

        _RAG_CLIENTS[location] = aip_beta.VertexRagServiceClient(
            client_options={"api_endpoint": f"{location}-aiplatform.googleapis.com"}
        )
    return _RAG_CLIENTS[location]


def retrieve_domain_context(
    spec: DomainSpec,
    *,
    exam_id: str | None = None,
    corpus_name: str | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    """Queries Vertex AI RAG Engine (Serverless v1beta1) for official PAA exam guide chunks.

    Falls back to the curated official blueprint excerpt if RAG_CORPUS_NAME is unset
    or retrieval fails, while recording telemetry on the active span and in Cloud Logging.
    """
    resolved_corpus = (corpus_name or os.environ.get("RAG_CORPUS_NAME", "")).strip()
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
    location = os.environ.get("RAG_LOCATION", "us-central1")
    t0 = time.perf_counter()

    with tracer.start_as_current_span("rag.retrieve_context") as span:
        span.set_attribute("paa.domain", spec.domain_id)
        span.set_attribute("rag.corpus", resolved_corpus or "unset")
        if exam_id:
            span.set_attribute("paa.exam_id", exam_id)

        if not resolved_corpus:
            span.set_attribute("rag.fallback_used", True)
            span.set_attribute("rag.chunk_count", 0)
            log_event(
                "rag_fallback_no_corpus",
                level=logging.WARNING,
                exam_id=exam_id,
                domain=spec.domain_id,
            )
            return {
                "domain": spec.domain_id,
                "source": "fallback_blueprint",
                "chunk_count": 0,
                "context_text": spec.fallback_guidance,
            }

        try:
            from google.cloud import aiplatform_v1beta1 as aip_beta

            client = _get_rag_client(location)
            parent = f"projects/{project_id}/locations/{location}"
            request = aip_beta.RetrieveContextsRequest(
                parent=parent,
                vertex_rag_store=aip_beta.RetrieveContextsRequest.VertexRagStore(
                    rag_resources=[
                        aip_beta.RetrieveContextsRequest.VertexRagStore.RagResource(
                            rag_corpus=resolved_corpus
                        )
                    ]
                ),
                query=aip_beta.RagQuery(
                    text=spec.rag_query,
                    rag_retrieval_config=aip_beta.RagRetrievalConfig(top_k=top_k),
                ),
            )
            response = client.retrieve_contexts(request=request)

            chunks: list[str] = []
            contexts_container = getattr(response, "contexts", None)
            items = getattr(contexts_container, "contexts", None) or []
            for item in items:
                text = (getattr(item, "text", "") or "").strip()
                source_uri = getattr(item, "source_uri", "") or ""
                if text:
                    header = f"[Source: {source_uri}]" if source_uri else "[Source: PAA Corpus]"
                    chunks.append(f"{header}\n{text}")

            duration_ms = round((time.perf_counter() - t0) * 1000, 1)
            span.set_attribute("rag.chunk_count", len(chunks))
            span.set_attribute("rag.duration_ms", duration_ms)

            if not chunks:
                span.set_attribute("rag.fallback_used", True)
                log_event(
                    "rag_empty_results_fallback",
                    level=logging.WARNING,
                    exam_id=exam_id,
                    domain=spec.domain_id,
                    corpus=resolved_corpus,
                    duration_ms=duration_ms,
                )
                return {
                    "domain": spec.domain_id,
                    "source": "fallback_blueprint",
                    "chunk_count": 0,
                    "context_text": spec.fallback_guidance,
                }

            span.set_attribute("rag.fallback_used", False)
            log_event(
                "rag_retrieval_completed",
                exam_id=exam_id,
                domain=spec.domain_id,
                corpus=resolved_corpus,
                chunk_count=len(chunks),
                duration_ms=duration_ms,
            )
            combined = (
                f"Official Domain Scope ({spec.title}):\n{spec.fallback_guidance}\n\n"
                "Retrieved RAG Engine Grounding Chunks:\n"
                + "\n\n---\n\n".join(chunks)
            )
            return {
                "domain": spec.domain_id,
                "source": "vertex_ai_rag_engine",
                "chunk_count": len(chunks),
                "context_text": combined,
            }

        except Exception as exc:
            duration_ms = round((time.perf_counter() - t0) * 1000, 1)
            span.record_exception(exc)
            span.set_attribute("rag.fallback_used", True)
            span.set_attribute("rag.chunk_count", 0)
            log_event(
                "rag_retrieval_error_fallback",
                level=logging.WARNING,
                exam_id=exam_id,
                domain=spec.domain_id,
                corpus=resolved_corpus,
                duration_ms=duration_ms,
                error=str(exc),
            )
            return {
                "domain": spec.domain_id,
                "source": "fallback_blueprint",
                "chunk_count": 0,
                "context_text": spec.fallback_guidance,
            }
