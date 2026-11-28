"""Client bridge from FastAPI to Vertex AI Agent Engine (or local ADK Runner)."""

from __future__ import annotations

import json
import os
import time
from typing import Any

from opentelemetry import trace
from opentelemetry.propagate import inject

from agent.schemas import ExamPaper
from web.telemetry import track_web_event

tracer = trace.get_tracer("paa-exam-web-ui")


def _extract_exam_json_from_text(text: str) -> ExamPaper | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        stripped = "\n".join(lines[1:-1] if lines and lines[-1].strip() == "```" else lines[1:]).strip()
    if not stripped.startswith("{"):
        return None
    try:
        data = json.loads(stripped)
        if isinstance(data, dict) and "questions" in data and len(data["questions"]) == 20:
            return ExamPaper.model_validate(data)
    except Exception:
        return None
    return None


def _extract_texts_from_event(event: Any) -> list[str]:
    texts: list[str] = []
    if isinstance(event, dict):
        content = event.get("content") or {}
        for part in content.get("parts") or []:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                texts.append(part["text"])
        if isinstance(event.get("text"), str):
            texts.append(event["text"])
    else:
        content = getattr(event, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            t = getattr(part, "text", None)
            if isinstance(t, str):
                texts.append(t)
    return texts


class ExamAgentClient:
    """Invokes the deployed Vertex AI Agent Engine ADK agent (with local runner fallback for dev)."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        location: str | None = None,
        resource_name: str | None = None,
    ) -> None:
        self.project_id = project_id or os.environ.get("GOOGLE_CLOUD_PROJECT", "")
        self.location = location or os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
        self.resource_name = (
            resource_name
            if resource_name is not None
            else os.environ.get("AGENT_ENGINE_RESOURCE_NAME", "").strip()
        )
        self._remote_agent: Any = None

    def _get_remote_agent(self) -> Any:
        if self._remote_agent is None:
            import vertexai
            from vertexai import agent_engines

            vertexai.init(project=self.project_id, location=self.location)
            self._remote_agent = agent_engines.get(self.resource_name)
        return self._remote_agent

    async def generate_exam(
        self,
        *,
        exam_id: str,
        user_id: str = "exam_taker",
        topic_focus: str = "",
    ) -> ExamPaper:
        t0 = time.perf_counter()
        payload = json.dumps(
            {
                "exam_id": exam_id,
                "topic_focus": topic_focus,
            }
        )
        carrier: dict[str, str] = {}
        inject(carrier)

        mode = "vertex_ai_agent_engine" if self.resource_name else "local_adk_runner"
        with tracer.start_as_current_span("agent_client.generate_exam") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("paa.agent_mode", mode)
            if self.resource_name:
                span.set_attribute("paa.agent_engine_resource", self.resource_name)
            if carrier.get("traceparent"):
                span.set_attribute("paa.propagated_traceparent", carrier["traceparent"])

            track_web_event(
                "agent_invocation_started",
                exam_id=exam_id,
                mode=mode,
                agent_engine_resource=self.resource_name or "local",
            )

            paper = (
                await self._call_agent_engine(payload, user_id=user_id)
                if self.resource_name
                else await self._call_local_runner(payload, user_id=user_id)
            )

            duration_ms = round((time.perf_counter() - t0) * 1000, 1)
            span.set_attribute("paa.generation_duration_ms", duration_ms)
            span.set_attribute("paa.critic_iterations", paper.critic_iterations)
            span.set_attribute("paa.model_id", paper.model_id)

            track_web_event(
                "agent_invocation_completed",
                exam_id=exam_id,
                mode=mode,
                duration_ms=duration_ms,
                model_id=paper.model_id,
                rag_corpus=paper.rag_corpus,
                critic_iterations=paper.critic_iterations,
                question_count=len(paper.questions),
            )
            return paper

    async def _call_agent_engine(self, message: str, *, user_id: str) -> ExamPaper:
        remote = self._get_remote_agent()
        last_paper: ExamPaper | None = None
        last_text: str = ""

        async for event in remote.async_stream_query(
            user_id=user_id,
            message=message,
        ):
            for text in _extract_texts_from_event(event):
                last_text = text
                parsed = _extract_exam_json_from_text(text)
                if parsed is not None:
                    last_paper = parsed

        if last_paper is None:
            raise RuntimeError(
                f"Vertex AI Agent Engine did not return a valid 20-question ExamPaper. Last output: {last_text[:400]}"
            )
        return last_paper

    async def _call_local_runner(self, message: str, *, user_id: str) -> ExamPaper:
        from google.adk.runners import InMemoryRunner
        from google.genai import types as genai_types

        from agent.exam_agent import create_root_agent

        runner = InMemoryRunner(
            agent=create_root_agent(),
            app_name="paa_exam_generator_local",
        )
        session = await runner.session_service.create_session(
            app_name="paa_exam_generator_local",
            user_id=user_id,
        )
        content = genai_types.Content(
            role="user",
            parts=[genai_types.Part(text=message)],
        )

        last_paper: ExamPaper | None = None
        last_text = ""
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session.id,
            new_message=content,
        ):
            for text in _extract_texts_from_event(event):
                last_text = text
                parsed = _extract_exam_json_from_text(text)
                if parsed is not None:
                    last_paper = parsed

        if last_paper is None:
            raise RuntimeError(
                f"Local ADK runner did not return a valid 20-question ExamPaper. Last output: {last_text[:400]}"
            )
        return last_paper
