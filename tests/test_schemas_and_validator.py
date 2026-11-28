"""Unit tests for exam schemas, domain blueprint, deterministic validator, and choice shuffling."""

from __future__ import annotations

import random

import pytest
from pydantic import ValidationError

from agent.blueprint import PAA_BLUEPRINT
from agent.schemas import Choice, ExamPaper, ExamQuestion
from agent.validator import (
    apply_replacements_and_validate,
    assemble_from_domain_batches,
    build_validated_exam_paper,
    shuffle_question_choices,
)


DISTINCT_SUBJECTS = [
    "CX Agent Studio deterministic pages and transition routes for banking refunds",
    "Gemini Enterprise Workflow Builder multimodal video catalog ingestion pipeline",
    "Agent Search ACL-aware enterprise SharePoint knowledge retrieval permissions",
    "Antigravity custom skills and MCP server integration for legacy Java refactoring",
    "Claude Code on Google Cloud isolated execution inside GKE gVisor sandboxes",
    "Cloud Workstations private VPC security controls and Skill Registry governance",
    "Choosing self-hosted open-weights Gemma on GKE versus SaaS Gemini Flash latency",
    "ADK ParallelAgent and SequentialAgent fan-out state synchronization patterns",
    "Agent Platform Memory Bank cross-session personalization versus Redis caching",
    "Vertex AI RAG Engine chunking overlap embeddings and semantic reranking precision",
    "Google Cloud MCP servers bridging managed Cloud SQL and BigQuery analytics",
    "Agent2Agent A2A Agent Card discovery and inter-service delegation contracts",
    "ADK LoopAgent critique refinement escalation guardrails preventing runaway costs",
    "Golden evaluation datasets and adversarial edge cases in CI/CD pipelines",
    "ADK evalset trajectory verification versus final response autorater scoring",
    "Selecting Agent Runtime versus Cloud Run versus GKE for event-driven workloads",
    "Debugging hallucinated tool parameters and high p99 latency with Cloud Trace",
    "Implementing three-legged OAuth 2.0 user consent for agent-to-tool API calls",
    "Binding Principal Access Boundary PAB ceilings to Agent Identity in IAM",
    "Enforcing prompt-injection filtering with Model Armor and Agent Gateway HITL",
]


def _make_raw_question(idx: int, domain: str, *, stem_override: str | None = None) -> dict:
    subject = DISTINCT_SUBJECTS[(idx - 1) % len(DISTINCT_SUBJECTS)]
    return {
        "domain": domain,
        "difficulty": "advanced",
        "topic": f"Topic {idx}: {subject[:40]}",
        "scenario_stem": stem_override
        or (
            f"Scenario item{idx:03d}: Your organization is architecting {subject} "
            f"on Google Cloud. Which single design choice best satisfies the requirement?"
        ),
        "choices": [
            {"label": "A", "text": f"Option A architecture for item{idx:03d}"},
            {"label": "B", "text": f"Option B architecture for item{idx:03d}"},
            {"label": "C", "text": f"Option C architecture for item{idx:03d}"},
            {"label": "D", "text": f"Option D architecture for item{idx:03d}"},
        ],
        "correct_choice": "B",
        "explanation": f"Option B is optimal for item{idx:03d} because it aligns with Google Cloud Agentic Architect best practices.",
    }


def _make_valid_domain_batches() -> dict[str, dict]:
    batches: dict[str, dict] = {}
    counter = 1
    for spec in PAA_BLUEPRINT:
        qs = []
        for _ in range(spec.question_count):
            qs.append(_make_raw_question(counter, spec.domain_id))
            counter += 1
        batches[spec.domain_id] = {"domain": spec.domain_id, "questions": qs}
    return batches


def test_blueprint_totals_20_questions() -> None:
    assert sum(spec.question_count for spec in PAA_BLUEPRINT) == 20
    assert len(PAA_BLUEPRINT) == 5


def test_assemble_and_validate_valid_20_questions() -> None:
    batches = _make_valid_domain_batches()
    assembled, issues = assemble_from_domain_batches(
        batches,
        exam_id="exam-test-1",
        model_id="gemini-3.8-flash",
        rag_corpus="projects/p/locations/us-central1/ragCorpora/1",
        rng=random.Random(42),
    )
    assert issues == []
    assert len(assembled) == 20

    paper = build_validated_exam_paper(
        assembled,
        exam_id="exam-test-1",
        model_id="gemini-3.8-flash",
        rag_corpus="projects/p/locations/us-central1/ragCorpora/1",
        critic_iterations=1,
    )
    assert len(paper.questions) == 20
    assert [q.question_id for q in paper.questions] == [f"q{i}" for i in range(1, 21)]
    for q in paper.questions:
        assert [c.label for c in q.choices] == ["A", "B", "C", "D"]
        assert q.correct_choice in ("A", "B", "C", "D")


def test_shuffle_preserves_correct_answer_text() -> None:
    raw = _make_raw_question(1, "custom_agents")
    original_correct_text = next(c["text"] for c in raw["choices"] if c["label"] == raw["correct_choice"])

    seen_labels = set()
    for seed in range(25):
        shuffled = shuffle_question_choices(raw, rng=random.Random(seed))
        assert [c["label"] for c in shuffled["choices"]] == ["A", "B", "C", "D"]
        new_correct_text = next(
            c["text"] for c in shuffled["choices"] if c["label"] == shuffled["correct_choice"]
        )
        assert new_correct_text == original_correct_text
        seen_labels.add(shuffled["correct_choice"])

    assert len(seen_labels) == 4, "Shuffling should distribute correct answers across A, B, C, D"


def test_rejects_multi_select_and_duplicate_stems() -> None:
    batches = _make_valid_domain_batches()
    batches["low_code_agents"]["questions"][0]["scenario_stem"] = (
        "Your team is configuring CX Agent Studio playbooks. Select TWO approaches to secure enterprise data."
    )
    # Force duplicate stem
    batches["low_code_agents"]["questions"][2]["scenario_stem"] = (
        batches["low_code_agents"]["questions"][1]["scenario_stem"]
    )
    _, issues = assemble_from_domain_batches(
        batches,
        exam_id="exam-bad",
        model_id="gemini-3.8-flash",
        rng=random.Random(7),
    )
    codes = {i.code for i in issues}
    assert "MULTI_SELECT_FORBIDDEN" in codes
    assert "NEAR_DUPLICATE_STEM" in codes


def test_apply_replacements_fixes_flagged_questions() -> None:
    batches = _make_valid_domain_batches()
    batches["low_code_agents"]["questions"][0]["scenario_stem"] = (
        "Your team is building a workflow. Select TWO options for handling event routes in CX Agent Studio."
    )
    assembled, issues = assemble_from_domain_batches(
        batches, exam_id="exam-fix", model_id="gemini-3.8-flash", rng=random.Random(1)
    )
    assert any(i.code == "MULTI_SELECT_FORBIDDEN" for i in issues)

    replacement = {
        **_make_raw_question(
            99,
            "low_code_agents",
            stem_override=(
                "Your support org needs strict deterministic slot collection and compliance confirmation "
                "before refunding orders in CX Agent Studio. Which workflow primitive should you configure?"
            ),
        ),
        "question_id": "q1",
    }
    updated, post_issues = apply_replacements_and_validate(
        assembled, [replacement], rng=random.Random(2)
    )
    assert post_issues == []
    assert len(updated) == 20


def test_pydantic_rejects_wrong_question_or_choice_count() -> None:
    with pytest.raises(ValidationError):
        ExamQuestion(
            question_id="q1",
            domain="custom_agents",
            domain_title="Section 3",
            difficulty="advanced",
            topic="ADK",
            scenario_stem="A" * 50,
            choices=[
                Choice(label="A", text="Choice one"),
                Choice(label="B", text="Choice two"),
                Choice(label="C", text="Choice three"),
            ],
            correct_choice="A",
            explanation="B" * 40,
        )

    batches = _make_valid_domain_batches()
    assembled, _ = assemble_from_domain_batches(batches, exam_id="e1", model_id="m1")
    with pytest.raises(ValidationError):
        build_validated_exam_paper(assembled[:19], exam_id="e1", model_id="m1")


def test_public_exam_strips_answer_key_and_explanation() -> None:
    batches = _make_valid_domain_batches()
    assembled, _ = assemble_from_domain_batches(batches, exam_id="e-pub", model_id="m1")
    paper = build_validated_exam_paper(assembled, exam_id="e-pub", model_id="m1")
    public_dump = paper.to_public().model_dump()
    assert public_dump["total_questions"] == 20
    assert len(public_dump["questions"]) == 20
    for q in public_dump["questions"]:
        assert "correct_choice" not in q
        assert "explanation" not in q
        assert len(q["choices"]) == 4
