"""FastAPI + Jinja2 web application for the Google Cloud PAA 20-Question Practice Exam."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from opentelemetry import context as otel_context, trace
from pydantic import BaseModel, Field

from agent.blueprint import PAA_BLUEPRINT
from agent.schemas import (
    DomainScore,
    ExamPaper,
    ExamResult,
    ExamSubmission,
    PublicExam,
    QuestionReview,
)
from web.agent_client import ExamAgentClient
from web.storage import ExamRepository, FirestoreExamRepository, InMemoryExamRepository
from web.telemetry import current_trace_id_hex, setup_web_observability, track_web_event

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

PASS_BENCHMARK_CORRECT = 14  # 70% of 20


class CreateExamRequest(BaseModel):
    topic_focus: str = Field(default="", max_length=240)


class GenerateExamResponse(BaseModel):
    exam: PublicExam
    trace_id: str | None = None


class ExamJobResponse(BaseModel):
    job_id: str
    exam_id: str
    status: Literal["running", "completed", "failed"]
    elapsed_seconds: float
    trace_id: str | None = None
    exam: PublicExam | None = None
    error: str | None = None


class SubmitExamResponse(BaseModel):
    result: ExamResult
    trace_id: str | None = None


def _resolve_user_identity(request: Request) -> str:
    """Extracts user identity from IAP/Cloud Run headers if available."""
    for header in ("x-goog-authenticated-user-email", "x-forwarded-user"):
        val = request.headers.get(header)
        if val:
            return val.split(":")[-1]
    return "authenticated_user"


def grade_exam(paper: ExamPaper, submission: ExamSubmission) -> ExamResult:
    """Deterministically validates 20/20 completion and computes exact score & domain breakdown."""
    expected_ids = {q.question_id for q in paper.questions}
    submitted_ids = set(submission.answers.keys())

    missing_ids = sorted(expected_ids - submitted_ids, key=lambda x: int(x[1:]) if x[1:].isdigit() else 999)
    extra_ids = sorted(submitted_ids - expected_ids)
    if missing_ids or extra_ids:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "ALL_20_QUESTIONS_REQUIRED",
                "message": "You must answer all 20 questions before submitting the exam.",
                "answered_count": len(submitted_ids & expected_ids),
                "required_count": 20,
                "missing_question_ids": missing_ids,
                "unexpected_question_ids": extra_ids,
            },
        )

    reviews: list[QuestionReview] = []
    domain_correct: dict[str, int] = {spec.domain_id: 0 for spec in PAA_BLUEPRINT}
    domain_total: dict[str, int] = {spec.domain_id: 0 for spec in PAA_BLUEPRINT}
    correct_count = 0

    for idx, q in enumerate(paper.questions, start=1):
        selected = submission.answers[q.question_id]
        is_correct = selected == q.correct_choice
        if is_correct:
            correct_count += 1
            domain_correct[q.domain] = domain_correct.get(q.domain, 0) + 1
        domain_total[q.domain] = domain_total.get(q.domain, 0) + 1

        reviews.append(
            QuestionReview(
                question_id=q.question_id,
                number=idx,
                domain=q.domain,
                domain_title=q.domain_title,
                topic=q.topic,
                scenario_stem=q.scenario_stem,
                choices=q.choices,
                selected_choice=selected,
                correct_choice=q.correct_choice,
                is_correct=is_correct,
                explanation=q.explanation,
            )
        )

    domain_scores = [
        DomainScore(
            domain=spec.domain_id,
            domain_title=spec.title,
            correct=domain_correct.get(spec.domain_id, 0),
            total=domain_total.get(spec.domain_id, 0),
            percent=round(
                (domain_correct.get(spec.domain_id, 0) / domain_total[spec.domain_id]) * 100.0, 1
            )
            if domain_total.get(spec.domain_id, 0) > 0
            else 0.0,
        )
        for spec in PAA_BLUEPRINT
    ]

    score_percent = round((correct_count / 20.0) * 100.0, 1)
    return ExamResult(
        attempt_id=str(uuid.uuid4()),
        exam_id=paper.exam_id,
        correct_count=correct_count,
        total_questions=20,
        score_percent=score_percent,
        passed_benchmark=correct_count >= PASS_BENCHMARK_CORRECT,
        domain_scores=domain_scores,
        reviews=reviews,
    )


def create_app(
    *,
    repository: ExamRepository | None = None,
    agent_client: ExamAgentClient | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Google Cloud Professional Agentic Architect — Practice Exam Agent",
        version="0.1.0",
    )
    tracer = setup_web_observability(app)

    if repository is None:
        storage_backend = os.environ.get("STORAGE_BACKEND", "firestore").lower()
        if (
            storage_backend == "memory"
            or os.environ.get("PYTEST_CURRENT_TEST")
            or "pytest" in sys.modules
        ):
            repository = InMemoryExamRepository()
        else:
            repository = FirestoreExamRepository()

    if agent_client is None:
        agent_client = ExamAgentClient()

    app.state.repository = repository
    app.state.agent_client = agent_client
    app.state.exam_jobs: dict[str, dict[str, Any]] = {}

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "unconfigured")
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "blueprint": PAA_BLUEPRINT,
                "project_id": project_id,
                "agent_mode": "Vertex AI Agent Engine"
                if app.state.agent_client.resource_name
                else "Local ADK Runner",
            },
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "project_id": os.environ.get("GOOGLE_CLOUD_PROJECT", ""),
            "location": os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
            "agent_engine_configured": bool(app.state.agent_client.resource_name),
            "storage_backend": type(app.state.repository).__name__,
        }

    @app.post("/api/exams", response_model=GenerateExamResponse)
    async def create_exam(
        request: Request,
        body: CreateExamRequest | None = None,
    ) -> GenerateExamResponse:
        exam_id = str(uuid.uuid4())
        user_id = _resolve_user_identity(request)
        topic_focus = body.topic_focus.strip() if body else ""
        t0 = time.perf_counter()

        with tracer.start_as_current_span("api.create_exam") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("paa.user_id", user_id)

            track_web_event(
                "exam_generation_requested",
                exam_id=exam_id,
                user_id=user_id,
                has_topic_focus=bool(topic_focus),
            )

            try:
                paper = await app.state.agent_client.generate_exam(
                    exam_id=exam_id,
                    user_id=user_id,
                    topic_focus=topic_focus,
                )
            except Exception as exc:
                span.record_exception(exc)
                track_web_event(
                    "exam_generation_failed",
                    level=logging.ERROR,
                    exam_id=exam_id,
                    user_id=user_id,
                    error=str(exc),
                )
                raise HTTPException(
                    status_code=502,
                    detail={"error": "EXAM_GENERATION_FAILED", "message": str(exc)},
                ) from exc

            trace_id = current_trace_id_hex()
            app.state.repository.save_exam(paper, trace_id=trace_id, created_by=user_id)
            duration_ms = round((time.perf_counter() - t0) * 1000, 1)

            span.set_attribute("paa.total_duration_ms", duration_ms)
            span.set_attribute("paa.question_count", len(paper.questions))
            track_web_event(
                "exam_persisted_and_served",
                exam_id=paper.exam_id,
                user_id=user_id,
                duration_ms=duration_ms,
                model_id=paper.model_id,
                rag_corpus=paper.rag_corpus,
                critic_iterations=paper.critic_iterations,
                trace_id=trace_id,
            )

            return GenerateExamResponse(
                exam=paper.to_public(),
                trace_id=trace_id,
            )

    @app.post("/api/exams/jobs", response_model=ExamJobResponse, status_code=202)
    async def start_exam_job(
        request: Request,
        body: CreateExamRequest | None = None,
    ) -> ExamJobResponse:
        """Starts exam generation asynchronously so reverse proxies never hit idle timeouts."""
        job_id = str(uuid.uuid4())
        exam_id = str(uuid.uuid4())
        user_id = _resolve_user_identity(request)
        topic_focus = body.topic_focus.strip() if body else ""
        trace_id = current_trace_id_hex()
        started = time.perf_counter()

        job_record: dict[str, Any] = {
            "job_id": job_id,
            "exam_id": exam_id,
            "status": "running",
            "started_at": started,
            "trace_id": trace_id,
            "exam": None,
            "error": None,
        }
        app.state.exam_jobs[job_id] = job_record
        parent_ctx = otel_context.get_current()

        async def _run_job() -> None:
            token = otel_context.attach(parent_ctx)
            try:
                with tracer.start_as_current_span("api.create_exam_job") as span:
                    span.set_attribute("paa.job_id", job_id)
                    span.set_attribute("paa.exam_id", exam_id)
                    span.set_attribute("paa.user_id", user_id)
                    track_web_event(
                        "exam_generation_requested",
                        job_id=job_id,
                        exam_id=exam_id,
                        user_id=user_id,
                        has_topic_focus=bool(topic_focus),
                    )
                    paper = await app.state.agent_client.generate_exam(
                        exam_id=exam_id,
                        user_id=user_id,
                        topic_focus=topic_focus,
                    )
                    app.state.repository.save_exam(paper, trace_id=trace_id, created_by=user_id)
                    duration_ms = round((time.perf_counter() - started) * 1000, 1)
                    span.set_attribute("paa.total_duration_ms", duration_ms)
                    span.set_attribute("paa.question_count", len(paper.questions))
                    track_web_event(
                        "exam_persisted_and_served",
                        job_id=job_id,
                        exam_id=paper.exam_id,
                        user_id=user_id,
                        duration_ms=duration_ms,
                        model_id=paper.model_id,
                        rag_corpus=paper.rag_corpus,
                        critic_iterations=paper.critic_iterations,
                        trace_id=trace_id,
                    )
                    job_record["exam"] = paper.to_public()
                    job_record["status"] = "completed"
            except Exception as exc:
                track_web_event(
                    "exam_generation_failed",
                    level=logging.ERROR,
                    job_id=job_id,
                    exam_id=exam_id,
                    user_id=user_id,
                    error=str(exc),
                )
                job_record["error"] = str(exc)
                job_record["status"] = "failed"
            finally:
                otel_context.detach(token)

        asyncio.create_task(_run_job())
        return ExamJobResponse(
            job_id=job_id,
            exam_id=exam_id,
            status="running",
            elapsed_seconds=0.0,
            trace_id=trace_id,
        )

    @app.get("/api/exams/jobs/{job_id}", response_model=ExamJobResponse)
    async def get_exam_job(job_id: str) -> ExamJobResponse:
        job = app.state.exam_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail={"error": "JOB_NOT_FOUND"})
        return ExamJobResponse(
            job_id=job["job_id"],
            exam_id=job["exam_id"],
            status=job["status"],
            elapsed_seconds=round(time.perf_counter() - job["started_at"], 1),
            trace_id=job["trace_id"],
            exam=job["exam"],
            error=job["error"],
        )

    @app.post("/api/exams/{exam_id}/submit", response_model=SubmitExamResponse)
    async def submit_exam(
        exam_id: str,
        submission: ExamSubmission,
        request: Request,
    ) -> SubmitExamResponse:
        user_id = _resolve_user_identity(request)
        trace_id = current_trace_id_hex()

        with tracer.start_as_current_span("api.submit_exam") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("paa.user_id", user_id)
            span.set_attribute("paa.submitted_answer_count", len(submission.answers))

            paper = app.state.repository.get_exam(exam_id)
            if paper is None:
                track_web_event(
                    "exam_submission_not_found",
                    level=logging.WARNING,
                    exam_id=exam_id,
                    user_id=user_id,
                )
                raise HTTPException(status_code=404, detail={"error": "EXAM_NOT_FOUND"})

            try:
                result = grade_exam(paper, submission)
            except HTTPException as exc:
                span.set_attribute("paa.submission_rejected", True)
                track_web_event(
                    "exam_submission_rejected_incomplete",
                    level=logging.WARNING,
                    exam_id=exam_id,
                    user_id=user_id,
                    submitted_answer_count=len(submission.answers),
                    detail=exc.detail,
                )
                raise

            app.state.repository.save_attempt(
                result,
                answers=submission.answers,
                duration_seconds=submission.duration_seconds,
                trace_id=trace_id,
                submitted_by=user_id,
            )

            span.set_attribute("paa.attempt_id", result.attempt_id)
            span.set_attribute("paa.correct_count", result.correct_count)
            span.set_attribute("paa.score_percent", result.score_percent)
            span.set_attribute("paa.passed_benchmark", result.passed_benchmark)

            track_web_event(
                "exam_submitted_and_graded",
                exam_id=exam_id,
                attempt_id=result.attempt_id,
                user_id=user_id,
                correct_count=result.correct_count,
                total_questions=result.total_questions,
                score_percent=result.score_percent,
                passed_benchmark=result.passed_benchmark,
                duration_seconds=submission.duration_seconds,
                domain_scores=[d.model_dump() for d in result.domain_scores],
                question_correctness={r.question_id: r.is_correct for r in result.reviews},
                trace_id=trace_id,
            )

            return SubmitExamResponse(result=result, trace_id=trace_id)

    @app.get("/api/attempts/recent")
    async def recent_attempts() -> dict[str, Any]:
        return {"attempts": app.state.repository.list_recent_attempts(limit=10)}

    return app


app = create_app()
