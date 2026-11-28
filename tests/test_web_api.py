"""API and UI tests for FastAPI endpoints, 20/20 submission gating, grading, and answer-key isolation."""

from __future__ import annotations

import random

from fastapi.testclient import TestClient

from agent.blueprint import PAA_BLUEPRINT
from agent.schemas import ExamPaper
from agent.validator import assemble_from_domain_batches, build_validated_exam_paper
from web.main import create_app
from web.storage import InMemoryExamRepository


from tests.test_schemas_and_validator import DISTINCT_SUBJECTS


class FakeAgentClient:
    resource_name = "projects/test-gcp-project/locations/us-central1/reasoningEngines/fake"

    async def generate_exam(
        self, *, exam_id: str, user_id: str = "tester", topic_focus: str = ""
    ) -> ExamPaper:
        batches = {}
        idx = 1
        for spec in PAA_BLUEPRINT:
            qs = []
            for _ in range(spec.question_count):
                subject = DISTINCT_SUBJECTS[(idx - 1) % len(DISTINCT_SUBJECTS)]
                qs.append(
                    {
                        "domain": spec.domain_id,
                        "difficulty": "advanced",
                        "topic": f"Topic {idx}",
                        "scenario_stem": (
                            f"Case item{idx:03d}: Architecting {subject} "
                            f"({topic_focus or 'standard'}). Which approach is optimal?"
                        ),
                        "choices": [
                            {"label": "A", "text": f"Alpha choice item{idx:03d}"},
                            {"label": "B", "text": f"Beta choice item{idx:03d}"},
                            {"label": "C", "text": f"Gamma choice item{idx:03d}"},
                            {"label": "D", "text": f"Delta choice item{idx:03d}"},
                        ],
                        "correct_choice": "A",
                        "explanation": f"Alpha choice item{idx:03d} follows Google Cloud Agentic Architect best practices.",
                    }
                )
                idx += 1
            batches[spec.domain_id] = {"domain": spec.domain_id, "questions": qs}

        assembled, issues = assemble_from_domain_batches(
            batches, exam_id=exam_id, model_id="gemini-3.8-flash", rng=random.Random(123)
        )
        assert not issues
        return build_validated_exam_paper(
            assembled,
            exam_id=exam_id,
            model_id="gemini-3.8-flash",
            rag_corpus="projects/test-gcp-project/locations/us-central1/ragCorpora/1",
            critic_iterations=1,
        )


def _build_test_client() -> tuple[TestClient, InMemoryExamRepository]:
    repo = InMemoryExamRepository()
    app = create_app(repository=repo, agent_client=FakeAgentClient())
    return TestClient(app), repo


def test_index_page_renders_disabled_submit_button() -> None:
    client, _ = _build_test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Professional Agentic Architect" in resp.text
    assert 'id="submit-exam-btn"' in resp.text
    assert "disabled" in resp.text


def test_generate_exam_strips_answers_and_rejects_partial_submission() -> None:
    client, repo = _build_test_client()

    # 1. Generate 20-question exam with W3C traceparent propagation
    traceparent = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    gen_resp = client.post(
        "/api/exams",
        json={"topic_focus": "Model Armor"},
        headers={"traceparent": traceparent},
    )
    assert gen_resp.status_code == 200
    body = gen_resp.json()
    exam = body["exam"]
    assert exam["total_questions"] == 20
    assert len(exam["questions"]) == 20
    for q in exam["questions"]:
        assert len(q["choices"]) == 4
        assert "correct_choice" not in q
        assert "explanation" not in q

    exam_id = exam["exam_id"]
    stored_paper = repo.get_exam(exam_id)
    assert stored_paper is not None

    # 2. Attempt submitting only 19 answers -> MUST be rejected with 400
    partial_answers = {f"q{i}": "A" for i in range(1, 20)}
    bad_resp = client.post(
        f"/api/exams/{exam_id}/submit",
        json={"answers": partial_answers, "duration_seconds": 120},
    )
    assert bad_resp.status_code == 400
    detail = bad_resp.json()["detail"]
    assert detail["error"] == "ALL_20_QUESTIONS_REQUIRED"
    assert detail["missing_question_ids"] == ["q20"]

    # 3. Submit all 20 answers: answer first 15 correctly and last 5 wrong
    full_answers = {}
    for idx, q in enumerate(stored_paper.questions, start=1):
        if idx <= 15:
            full_answers[q.question_id] = q.correct_choice
        else:
            wrong = next(lbl for lbl in ("A", "B", "C", "D") if lbl != q.correct_choice)
            full_answers[q.question_id] = wrong

    ok_resp = client.post(
        f"/api/exams/{exam_id}/submit",
        json={"answers": full_answers, "duration_seconds": 420},
        headers={"traceparent": traceparent},
    )
    assert ok_resp.status_code == 200
    result = ok_resp.json()["result"]
    assert result["correct_count"] == 15
    assert result["total_questions"] == 20
    assert result["score_percent"] == 75.0
    assert result["passed_benchmark"] is True
    assert len(result["domain_scores"]) == 5
    assert len(result["reviews"]) == 20

    # Verify attempt was tracked in repository
    attempts = repo.list_recent_attempts()
    assert len(attempts) == 1
    assert attempts[0]["correct_count"] == 15
    assert attempts[0]["exam_id"] == exam_id


def test_async_exam_job_polling_flow() -> None:
    client, _ = _build_test_client()
    start_resp = client.post("/api/exams/jobs", json={"topic_focus": "ADK"})
    assert start_resp.status_code == 202
    job_id = start_resp.json()["job_id"]

    # Poll until completed
    final = None
    for _ in range(20):
        poll = client.get(f"/api/exams/jobs/{job_id}")
        assert poll.status_code == 200
        data = poll.json()
        if data["status"] != "running":
            final = data
            break
    assert final is not None
    assert final["status"] == "completed"
    assert final["exam"]["total_questions"] == 20
    assert len(final["exam"]["questions"]) == 20

