"""Deterministic validation, deduplication, and choice shuffling for 20-question exams."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any

from agent.blueprint import DOMAIN_SPEC_BY_ID, PAA_BLUEPRINT
from agent.schemas import Choice, ExamPaper, ExamQuestion

FORBIDDEN_STEM_PATTERNS = (
    re.compile(r"\bselect\s+(two|three|all|multiple|2|3)\b", re.IGNORECASE),
    re.compile(r"\bchoose\s+(two|three|all|multiple|2|3)\b", re.IGNORECASE),
    re.compile(r"\bpick\s+(two|three|all|2|3)\b", re.IGNORECASE),
)

FORBIDDEN_CHOICE_PATTERNS = (
    re.compile(r"\ball of the above\b", re.IGNORECASE),
    re.compile(r"\bnone of the above\b", re.IGNORECASE),
    re.compile(r"\bboth [a-d] and [a-d]\b", re.IGNORECASE),
)

_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")


@dataclass(frozen=True)
class ValidationIssue:
    question_id: str
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "question_id": self.question_id,
            "code": self.code,
            "message": self.message,
        }


def _stem_tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def shuffle_question_choices(
    question: dict[str, Any], rng: random.Random | None = None
) -> dict[str, Any]:
    """Randomizes choice order while keeping labels A-D in sequence and remapping correct_choice."""
    rng = rng or random.Random()
    raw_choices = question.get("choices", [])
    if len(raw_choices) != 4:
        return question

    correct_label = str(question.get("correct_choice", "")).strip().upper()
    indexed = []
    for c in raw_choices:
        lbl = str(c.get("label", "")).strip().upper()
        txt = str(c.get("text", "")).strip()
        indexed.append((txt, lbl == correct_label))

    if sum(1 for _, is_corr in indexed if is_corr) != 1:
        return question

    rng.shuffle(indexed)
    labels = ["A", "B", "C", "D"]
    new_choices = [{"label": lbl, "text": txt} for lbl, (txt, _) in zip(labels, indexed)]
    new_correct = next(
        lbl for lbl, (_, is_corr) in zip(labels, indexed) if is_corr
    )
    return {
        **question,
        "choices": new_choices,
        "correct_choice": new_correct,
    }


def validate_single_question_dict(q: dict[str, Any], qid: str) -> list[ValidationIssue]:
    """Checks structural and phrasing invariants for one question."""
    issues: list[ValidationIssue] = []
    stem = str(q.get("scenario_stem", "")).strip()
    if len(stem) < 30:
        issues.append(ValidationIssue(qid, "STEM_TOO_SHORT", "Scenario stem is too short."))
    for pat in FORBIDDEN_STEM_PATTERNS:
        if pat.search(stem):
            issues.append(
                ValidationIssue(
                    qid,
                    "MULTI_SELECT_FORBIDDEN",
                    f"Stem contains multi-select phrasing matching '{pat.pattern}'. Must have exactly 1 correct answer.",
                )
            )

    choices = q.get("choices", [])
    if not isinstance(choices, list) or len(choices) != 4:
        issues.append(
            ValidationIssue(
                qid, "CHOICE_COUNT", f"Expected exactly 4 choices, got {len(choices) if isinstance(choices, list) else type(choices).__name__}."
            )
        )
        return issues

    labels = [str(c.get("label", "")).strip().upper() for c in choices]
    if labels != ["A", "B", "C", "D"]:
        issues.append(
            ValidationIssue(
                qid, "CHOICE_LABELS", f"Choice labels must be ['A','B','C','D'], got {labels}."
            )
        )

    texts = [str(c.get("text", "")).strip() for c in choices]
    if any(len(t) < 3 for t in texts):
        issues.append(ValidationIssue(qid, "CHOICE_EMPTY", "One or more choices is empty/too short."))
    if len({t.lower() for t in texts}) != 4:
        issues.append(ValidationIssue(qid, "DUPLICATE_CHOICES", "All 4 choices must be distinct."))

    for txt in texts:
        for pat in FORBIDDEN_CHOICE_PATTERNS:
            if pat.search(txt):
                issues.append(
                    ValidationIssue(
                        qid,
                        "META_CHOICE_FORBIDDEN",
                        f"Choice '{txt}' uses forbidden meta-choice wording.",
                    )
                )

    correct = str(q.get("correct_choice", "")).strip().upper()
    if correct not in ("A", "B", "C", "D"):
        issues.append(
            ValidationIssue(
                qid, "INVALID_CORRECT_CHOICE", f"correct_choice '{correct}' is not one of A, B, C, D."
            )
        )

    explanation = str(q.get("explanation", "")).strip()
    if len(explanation) < 20:
        issues.append(
            ValidationIssue(qid, "EXPLANATION_TOO_SHORT", "Explanation must be at least 20 characters.")
        )
    return issues


def assemble_from_domain_batches(
    domain_batches: dict[str, dict[str, Any]],
    *,
    exam_id: str,
    model_id: str,
    rag_corpus: str = "",
    rng: random.Random | None = None,
) -> tuple[list[dict[str, Any]], list[ValidationIssue]]:
    """Merges the 5 domain batches in blueprint order, normalizes IDs, shuffles choices, and returns issues."""
    rng = rng or random.Random()
    assembled: list[dict[str, Any]] = []
    issues: list[ValidationIssue] = []

    q_index = 1
    for spec in PAA_BLUEPRINT:
        batch = domain_batches.get(spec.domain_id) or {}
        raw_qs = batch.get("questions") if isinstance(batch, dict) else []
        if not isinstance(raw_qs, list):
            raw_qs = []

        if len(raw_qs) < spec.question_count:
            issues.append(
                ValidationIssue(
                    f"domain:{spec.domain_id}",
                    "DOMAIN_SHORTFALL",
                    f"Domain '{spec.domain_id}' generated {len(raw_qs)} questions, expected {spec.question_count}.",
                )
            )
        # Trim extras if an LLM returned more than its quota
        selected = raw_qs[: spec.question_count]
        for raw_q in selected:
            qid = f"q{q_index}"
            q_index += 1
            normalized = shuffle_question_choices(
                {
                    "question_id": qid,
                    "domain": spec.domain_id,
                    "domain_title": spec.title,
                    "difficulty": raw_q.get("difficulty", "advanced")
                    if raw_q.get("difficulty") in ("intermediate", "advanced")
                    else "advanced",
                    "topic": str(raw_q.get("topic", spec.title)).strip(),
                    "scenario_stem": str(raw_q.get("scenario_stem", "")).strip(),
                    "choices": raw_q.get("choices", []),
                    "correct_choice": str(raw_q.get("correct_choice", "")).strip().upper(),
                    "explanation": str(raw_q.get("explanation", "")).strip(),
                },
                rng=rng,
            )
            issues.extend(validate_single_question_dict(normalized, qid))
            assembled.append(normalized)

    issues.extend(detect_duplicate_stems(assembled))
    if len(assembled) != 20:
        issues.append(
            ValidationIssue(
                "exam",
                "TOTAL_COUNT_MISMATCH",
                f"Expected exactly 20 total questions, assembled {len(assembled)}.",
            )
        )
    return assembled, issues


def detect_duplicate_stems(
    questions: list[dict[str, Any]], threshold: float = 0.72
) -> list[ValidationIssue]:
    """Flags any pairs of questions whose scenario stems are overly similar."""
    issues: list[ValidationIssue] = []
    token_sets = [_stem_tokens(str(q.get("scenario_stem", ""))) for q in questions]
    for i in range(len(questions)):
        for j in range(i + 1, len(questions)):
            sim = _jaccard(token_sets[i], token_sets[j])
            if sim >= threshold:
                qid_i = questions[i].get("question_id", f"q{i+1}")
                qid_j = questions[j].get("question_id", f"q{j+1}")
                issues.append(
                    ValidationIssue(
                        qid_j,
                        "NEAR_DUPLICATE_STEM",
                        f"{qid_j} is too similar to {qid_i} (Jaccard={sim:.2f}). Rewrite with a distinct scenario.",
                    )
                )
    return issues


def apply_replacements_and_validate(
    current_questions: list[dict[str, Any]],
    replacements: list[dict[str, Any]],
    *,
    rng: random.Random | None = None,
) -> tuple[list[dict[str, Any]], list[ValidationIssue]]:
    """Applies refined replacement questions by question_id, re-shuffles choices, and re-validates."""
    rng = rng or random.Random()
    by_id: dict[str, dict[str, Any]] = {
        q["question_id"]: dict(q) for q in current_questions if "question_id" in q
    }

    for rep in replacements:
        qid = str(rep.get("question_id", "")).strip()
        if not qid:
            continue
        domain = rep.get("domain")
        if domain not in DOMAIN_SPEC_BY_ID and qid in by_id:
            domain = by_id[qid]["domain"]
        if domain not in DOMAIN_SPEC_BY_ID:
            continue
        spec = DOMAIN_SPEC_BY_ID[domain]
        updated = shuffle_question_choices(
            {
                "question_id": qid,
                "domain": spec.domain_id,
                "domain_title": spec.title,
                "difficulty": rep.get("difficulty", "advanced")
                if rep.get("difficulty") in ("intermediate", "advanced")
                else "advanced",
                "topic": str(rep.get("topic", spec.title)).strip(),
                "scenario_stem": str(rep.get("scenario_stem", "")).strip(),
                "choices": rep.get("choices", []),
                "correct_choice": str(rep.get("correct_choice", "")).strip().upper(),
                "explanation": str(rep.get("explanation", "")).strip(),
            },
            rng=rng,
        )
        by_id[qid] = updated

    ordered = [by_id[f"q{i}"] for i in range(1, 21) if f"q{i}" in by_id]
    issues: list[ValidationIssue] = []
    for q in ordered:
        issues.extend(validate_single_question_dict(q, q["question_id"]))
    issues.extend(detect_duplicate_stems(ordered))
    if len(ordered) != 20:
        issues.append(
            ValidationIssue(
                "exam",
                "TOTAL_COUNT_MISMATCH",
                f"Expected exactly 20 questions after refinement, got {len(ordered)}.",
            )
        )
    return ordered, issues


def build_validated_exam_paper(
    questions: list[dict[str, Any]],
    *,
    exam_id: str,
    model_id: str,
    rag_corpus: str = "",
    critic_iterations: int = 0,
) -> ExamPaper:
    """Constructs and strictly validates the final ExamPaper Pydantic model."""
    validated_questions = [
        ExamQuestion(
            question_id=q["question_id"],
            domain=q["domain"],
            domain_title=q["domain_title"],
            difficulty=q["difficulty"],
            topic=q["topic"],
            scenario_stem=q["scenario_stem"],
            choices=[Choice(label=c["label"], text=c["text"]) for c in q["choices"]],
            correct_choice=q["correct_choice"],
            explanation=q["explanation"],
        )
        for q in questions
    ]
    return ExamPaper(
        exam_id=exam_id,
        model_id=model_id,
        rag_corpus=rag_corpus,
        critic_iterations=critic_iterations,
        questions=validated_questions,
    )
