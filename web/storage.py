"""Server-side storage for generated exams (answer keys) and graded attempts."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Protocol

from opentelemetry import trace

from agent.schemas import ExamPaper, ExamResult

tracer = trace.get_tracer("paa-exam-web-ui")


class ExamRepository(Protocol):
    def save_exam(self, paper: ExamPaper, *, trace_id: str | None = None, created_by: str | None = None) -> None:
        ...

    def get_exam(self, exam_id: str) -> ExamPaper | None:
        ...

    def save_attempt(
        self,
        result: ExamResult,
        *,
        answers: dict[str, str],
        duration_seconds: int | None = None,
        trace_id: str | None = None,
        submitted_by: str | None = None,
    ) -> None:
        ...

    def list_recent_attempts(self, limit: int = 20) -> list[dict[str, Any]]:
        ...


class InMemoryExamRepository:
    """In-memory repository for unit tests and offline development."""

    def __init__(self) -> None:
        self._exams: dict[str, ExamPaper] = {}
        self._attempts: list[dict[str, Any]] = []

    def save_exam(
        self,
        paper: ExamPaper,
        *,
        trace_id: str | None = None,
        created_by: str | None = None,
    ) -> None:
        self._exams[paper.exam_id] = paper

    def get_exam(self, exam_id: str) -> ExamPaper | None:
        return self._exams.get(exam_id)

    def save_attempt(
        self,
        result: ExamResult,
        *,
        answers: dict[str, str],
        duration_seconds: int | None = None,
        trace_id: str | None = None,
        submitted_by: str | None = None,
    ) -> None:
        self._attempts.append(
            {
                "attempt_id": result.attempt_id,
                "exam_id": result.exam_id,
                "correct_count": result.correct_count,
                "total_questions": result.total_questions,
                "score_percent": result.score_percent,
                "passed_benchmark": result.passed_benchmark,
                "duration_seconds": duration_seconds,
                "domain_scores": [d.model_dump() for d in result.domain_scores],
                "answers": answers,
                "trace_id": trace_id,
                "submitted_by": submitted_by,
                "submitted_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    def list_recent_attempts(self, limit: int = 20) -> list[dict[str, Any]]:
        return list(reversed(self._attempts[-limit:]))


class FirestoreExamRepository:
    """Google Cloud Firestore repository isolating answer keys server-side and tracking attempts."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        database: str | None = None,
        exams_collection: str = "paa_exams",
        attempts_collection: str = "paa_attempts",
    ) -> None:
        from google.cloud import firestore

        self.project_id = project_id or os.environ.get("GOOGLE_CLOUD_PROJECT", "")
        self.database = database or os.environ.get("FIRESTORE_DATABASE", "(default)")
        self.exams_collection = exams_collection
        self.attempts_collection = attempts_collection
        self._client = firestore.Client(project=self.project_id, database=self.database)

    def save_exam(
        self,
        paper: ExamPaper,
        *,
        trace_id: str | None = None,
        created_by: str | None = None,
    ) -> None:
        with tracer.start_as_current_span("firestore.save_exam") as span:
            span.set_attribute("paa.exam_id", paper.exam_id)
            span.set_attribute("db.system", "firestore")
            doc = {
                **paper.model_dump(),
                "trace_id": trace_id,
                "created_by": created_by,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            self._client.collection(self.exams_collection).document(paper.exam_id).set(doc)

    def get_exam(self, exam_id: str) -> ExamPaper | None:
        with tracer.start_as_current_span("firestore.get_exam") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("db.system", "firestore")
            snap = self._client.collection(self.exams_collection).document(exam_id).get()
            if not snap.exists:
                return None
            data = snap.to_dict() or {}
            return ExamPaper.model_validate(data)

    def save_attempt(
        self,
        result: ExamResult,
        *,
        answers: dict[str, str],
        duration_seconds: int | None = None,
        trace_id: str | None = None,
        submitted_by: str | None = None,
    ) -> None:
        with tracer.start_as_current_span("firestore.save_attempt") as span:
            span.set_attribute("paa.exam_id", result.exam_id)
            span.set_attribute("paa.attempt_id", result.attempt_id)
            span.set_attribute("paa.correct_count", result.correct_count)
            span.set_attribute("db.system", "firestore")
            doc = {
                "attempt_id": result.attempt_id,
                "exam_id": result.exam_id,
                "correct_count": result.correct_count,
                "total_questions": result.total_questions,
                "score_percent": result.score_percent,
                "passed_benchmark": result.passed_benchmark,
                "duration_seconds": duration_seconds,
                "domain_scores": [d.model_dump() for d in result.domain_scores],
                "question_outcomes": [
                    {
                        "question_id": r.question_id,
                        "domain": r.domain,
                        "selected_choice": r.selected_choice,
                        "correct_choice": r.correct_choice,
                        "is_correct": r.is_correct,
                    }
                    for r in result.reviews
                ],
                "answers": answers,
                "trace_id": trace_id,
                "submitted_by": submitted_by,
                "submitted_at": datetime.now(timezone.utc).isoformat(),
            }
            self._client.collection(self.attempts_collection).document(result.attempt_id).set(doc)

    def list_recent_attempts(self, limit: int = 20) -> list[dict[str, Any]]:
        from google.cloud import firestore

        with tracer.start_as_current_span("firestore.list_recent_attempts"):
            query = (
                self._client.collection(self.attempts_collection)
                .order_by("submitted_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            return [doc.to_dict() for doc in query.stream()]
