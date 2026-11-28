"""Pydantic data contracts for exam generation, validation, API payloads, and grading."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

ChoiceLabel = Literal["A", "B", "C", "D"]
DomainId = Literal[
    "low_code_agents",
    "coding_agents",
    "custom_agents",
    "evaluation_deployment",
    "security_governance",
]
DifficultyLevel = Literal["intermediate", "advanced"]


# ---------------------------------------------------------------------------
# Gemini-safe structured output schemas (no additionalProperties / regexes)
# ---------------------------------------------------------------------------


class LlmChoice(BaseModel):
    label: ChoiceLabel
    text: str


class LlmQuestion(BaseModel):
    domain: DomainId
    difficulty: DifficultyLevel
    topic: str
    scenario_stem: str
    choices: list[LlmChoice]
    correct_choice: ChoiceLabel
    explanation: str


class LlmDomainBatch(BaseModel):
    domain: DomainId
    questions: list[LlmQuestion]


class LlmQuestionDefect(BaseModel):
    question_id: str
    issue: str
    fix_guidance: str


class LlmCriticReport(BaseModel):
    approved: bool
    summary: str
    defects: list[LlmQuestionDefect]


class LlmRefinedQuestion(BaseModel):
    question_id: str
    domain: DomainId
    difficulty: DifficultyLevel
    topic: str
    scenario_stem: str
    choices: list[LlmChoice]
    correct_choice: ChoiceLabel
    explanation: str


class LlmRefinedBatch(BaseModel):
    replacements: list[LlmRefinedQuestion]


# ---------------------------------------------------------------------------
# Strict runtime-validated domain models (enforced after LLM output)
# ---------------------------------------------------------------------------


class Choice(BaseModel):
    label: ChoiceLabel
    text: str = Field(min_length=3, max_length=600)


class ExamQuestion(BaseModel):
    question_id: str = Field(min_length=2, max_length=16)
    domain: DomainId
    domain_title: str = Field(min_length=3, max_length=120)
    difficulty: DifficultyLevel
    topic: str = Field(min_length=2, max_length=160)
    scenario_stem: str = Field(min_length=30, max_length=2000)
    choices: list[Choice] = Field(min_length=4, max_length=4)
    correct_choice: ChoiceLabel
    explanation: str = Field(min_length=20, max_length=2000)

    @model_validator(mode="after")
    def validate_single_answer_four_choices(self) -> "ExamQuestion":
        labels = [c.label for c in self.choices]
        if labels != ["A", "B", "C", "D"]:
            raise ValueError(
                f"Question {self.question_id}: choices must have exact labels ['A', 'B', 'C', 'D'], got {labels}."
            )
        normalized_texts = {c.text.strip().lower() for c in self.choices}
        if len(normalized_texts) != 4:
            raise ValueError(
                f"Question {self.question_id}: all 4 choice texts must be distinct."
            )
        if self.correct_choice not in ("A", "B", "C", "D"):
            raise ValueError(
                f"Question {self.question_id}: invalid correct_choice '{self.correct_choice}'."
            )
        return self


class ExamPaper(BaseModel):
    exam_id: str
    certification: str = "Google Cloud Certified Professional Agentic Architect"
    model_id: str
    rag_corpus: str = ""
    critic_iterations: int = 0
    questions: list[ExamQuestion] = Field(min_length=20, max_length=20)

    @model_validator(mode="after")
    def validate_twenty_unique_questions(self) -> "ExamPaper":
        if len(self.questions) != 20:
            raise ValueError(f"Exam must have exactly 20 questions, got {len(self.questions)}.")
        expected_ids = [f"q{i}" for i in range(1, 21)]
        actual_ids = [q.question_id for q in self.questions]
        if actual_ids != expected_ids:
            raise ValueError(
                f"Question IDs must be strictly q1..q20 in order, got {actual_ids}."
            )
        return self

    def to_public(self) -> "PublicExam":
        """Returns a browser-safe copy with correct_choice and explanation stripped."""
        return PublicExam(
            exam_id=self.exam_id,
            certification=self.certification,
            total_questions=20,
            questions=[
                PublicQuestion(
                    question_id=q.question_id,
                    number=idx,
                    domain=q.domain,
                    domain_title=q.domain_title,
                    difficulty=q.difficulty,
                    topic=q.topic,
                    scenario_stem=q.scenario_stem,
                    choices=q.choices,
                )
                for idx, q in enumerate(self.questions, start=1)
            ],
        )


# ---------------------------------------------------------------------------
# Public API request & response contracts (answer key never leaks pre-submit)
# ---------------------------------------------------------------------------


class PublicQuestion(BaseModel):
    question_id: str
    number: int = Field(ge=1, le=20)
    domain: DomainId
    domain_title: str
    difficulty: DifficultyLevel
    topic: str
    scenario_stem: str
    choices: list[Choice] = Field(min_length=4, max_length=4)


class PublicExam(BaseModel):
    exam_id: str
    certification: str
    total_questions: Literal[20] = 20
    questions: list[PublicQuestion] = Field(min_length=20, max_length=20)


class ExamSubmission(BaseModel):
    answers: dict[str, ChoiceLabel]
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)


class DomainScore(BaseModel):
    domain: DomainId
    domain_title: str
    correct: int
    total: int
    percent: float


class QuestionReview(BaseModel):
    question_id: str
    number: int
    domain: DomainId
    domain_title: str
    topic: str
    scenario_stem: str
    choices: list[Choice]
    selected_choice: ChoiceLabel
    correct_choice: ChoiceLabel
    is_correct: bool
    explanation: str


class ExamResult(BaseModel):
    attempt_id: str
    exam_id: str
    correct_count: int = Field(ge=0, le=20)
    total_questions: Literal[20] = 20
    score_percent: float = Field(ge=0.0, le=100.0)
    passed_benchmark: bool
    domain_scores: list[DomainScore]
    reviews: list[QuestionReview] = Field(min_length=20, max_length=20)
