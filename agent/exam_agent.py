"""Google ADK multi-agent pipeline for generating 20 PAA sample exam questions."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
import uuid
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, LlmAgent, LoopAgent, ParallelAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.models import Gemini
from google.genai import types as genai_types
from opentelemetry import trace
from pydantic import PrivateAttr

from agent.blueprint import DomainSpec, PAA_BLUEPRINT
from agent.observability import (
    after_agent_log,
    after_model_log,
    before_agent_log,
    before_model_log,
    configure_cloud_tracing,
    configure_structured_logging,
    log_event,
)
from agent.rag_retriever import retrieve_domain_context
from agent.schemas import (
    LlmCriticReport,
    LlmDomainBatch,
    LlmRefinedBatch,
)
from agent.validator import (
    apply_replacements_and_validate,
    assemble_from_domain_batches,
    build_validated_exam_paper,
)

DEFAULT_MODEL_ID = os.environ.get("MODEL_ID", "gemini-3.8-flash")
DEFAULT_MODEL_LOCATION = os.environ.get("MODEL_LOCATION", "global")
tracer = trace.get_tracer("paa-exam-generator-agent")


def _build_gemini_model(model_id: str, model_location: str) -> Gemini:
    """Creates an ADK Gemini model pinned to the active Vertex AI model location (e.g. global)."""
    return Gemini(
        model=model_id,
        client_kwargs={"vertexai": True, "location": model_location},
        retry_options=genai_types.HttpRetryOptions(initial_delay=1, attempts=3),
    )


def _extract_request_params(ctx: InvocationContext) -> dict[str, Any]:
    """Parses optional JSON request metadata (exam_id, seed, topic_focus) from user input."""
    text = ""
    if ctx.user_content and ctx.user_content.parts:
        text = "".join(getattr(p, "text", "") or "" for p in ctx.user_content.parts).strip()
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {"raw_prompt": text}


def _coerce_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("```"):
            lines = stripped.splitlines()
            stripped = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


class RagContextFetcherAgent(BaseAgent):
    """Concurrently fetches Vertex AI RAG Engine context for all 5 PAA exam domains."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        params = _extract_request_params(ctx)
        exam_id = str(params.get("exam_id") or ctx.session.state.get("exam_id") or uuid.uuid4())
        topic_focus = str(params.get("topic_focus") or "").strip()
        corpus_name = os.environ.get("RAG_CORPUS_NAME", "").strip()

        ctx.session.state["exam_id"] = exam_id
        ctx.session.state["topic_focus"] = topic_focus or "Balanced coverage across all official exam topics."
        ctx.session.state["rag_corpus"] = corpus_name
        ctx.session.state["critic_iterations"] = 0
        ctx.session.state["_pipeline_start"] = time.perf_counter()

        with tracer.start_as_current_span("exam.fetch_rag_contexts") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("rag.corpus", corpus_name or "unset")

            results = await asyncio.gather(
                *[
                    asyncio.to_thread(
                        retrieve_domain_context,
                        spec,
                        exam_id=exam_id,
                        corpus_name=corpus_name,
                    )
                    for spec in PAA_BLUEPRINT
                ]
            )

            rag_summary = {}
            for result in results:
                domain_id = result["domain"]
                ctx.session.state[f"rag_context_{domain_id}"] = result["context_text"]
                rag_summary[domain_id] = {
                    "source": result["source"],
                    "chunk_count": result["chunk_count"],
                }
            ctx.session.state["rag_summary"] = rag_summary

            log_event(
                "rag_contexts_ready",
                exam_id=exam_id,
                rag_corpus=corpus_name or "unset",
                rag_summary=rag_summary,
            )

        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            content=genai_types.Content(
                role="model",
                parts=[genai_types.Part(text=f"Prepared grounded RAG contexts for exam {exam_id}.")],
            ),
        )


def _make_domain_generator_agent(spec: DomainSpec, model_id: str, model_location: str) -> LlmAgent:
    """Creates a schema-enforced LlmAgent dedicated to one official PAA exam domain."""
    instruction = f"""You are a senior Google Cloud Certified Professional Agentic Architect exam author.

Generate EXACTLY {spec.question_count} realistic, professional-level multiple-choice exam questions for:
- Domain ID: "{spec.domain_id}"
- Section: {spec.title} (official exam weight ~{spec.official_weight_pct}%)
- Additional focus guidance: {{topic_focus}}

Authoritative Exam Guide & RAG Grounding Context:
{{rag_context_{spec.domain_id}}}

STRICT REQUIREMENTS (every single question MUST satisfy ALL rules):
1. Return EXACTLY {spec.question_count} questions in `questions`, all with `domain` set to "{spec.domain_id}".
2. Each question must present a concrete, realistic enterprise Google Cloud scenario (2-4 sentences) asking for the single best architectural decision, troubleshooting step, or configuration.
3. Each question MUST have EXACTLY 4 choices labeled "A", "B", "C", "D" in order.
4. ONLY ONE choice may be unambiguously correct (`correct_choice` must be one of "A", "B", "C", "D"). The other 3 choices must be plausible distractors representing common misconceptions or suboptimal GCP choices.
5. NEVER create "Select TWO", "Choose all that apply", "All of the above", or "None of the above" questions.
6. Every question in your batch must cover a DIFFERENT sub-topic from the grounding context (no duplicate scenarios).
7. Use real in-scope Google Cloud services from the grounding context (e.g., ADK, Agent Runtime, Agent Gateway, Agent Identity + PAB, Agent Registry, Model Armor, MCP, A2A, RAG Engine, CX Agent Studio, Workflow Builder, Cloud Run, GKE, Cloud Trace, Cloud Logging, Gen AI evaluation service, Antigravity, Memory Bank).
8. Provide a clear, concise `explanation` stating why the correct choice is optimal and briefly why the key distractors are inferior.
"""
    return LlmAgent(
        name=f"gen_{spec.domain_id}",
        model=_build_gemini_model(model_id, model_location),
        instruction=instruction,
        include_contents="none",
        generate_content_config=genai_types.GenerateContentConfig(
            temperature=0.7,
            max_output_tokens=16384,
        ),
        output_schema=LlmDomainBatch,
        output_key=f"batch_{spec.domain_id}",
        before_agent_callback=before_agent_log,
        after_agent_callback=after_agent_log,
        before_model_callback=before_model_log,
        after_model_callback=after_model_log,
    )


class ExamAssemblerAgent(BaseAgent):
    """Deterministically merges 5 domain batches into 20 shuffled questions and runs structural checks."""

    model_id: str = DEFAULT_MODEL_ID

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        exam_id = str(ctx.session.state.get("exam_id", uuid.uuid4()))
        rag_corpus = str(ctx.session.state.get("rag_corpus", ""))

        with tracer.start_as_current_span("exam.assemble_and_validate") as span:
            span.set_attribute("paa.exam_id", exam_id)
            batches = {
                spec.domain_id: _coerce_dict(ctx.session.state.get(f"batch_{spec.domain_id}"))
                for spec in PAA_BLUEPRINT
            }
            assembled, issues = assemble_from_domain_batches(
                batches,
                exam_id=exam_id,
                model_id=self.model_id,
                rag_corpus=rag_corpus,
                rng=random.Random(),
            )
            issue_dicts = [i.to_dict() for i in issues]
            ctx.session.state["assembled_questions"] = assembled
            ctx.session.state["assembled_questions_json"] = json.dumps(assembled, indent=2)
            ctx.session.state["validation_issues"] = issue_dicts
            ctx.session.state["validation_issues_json"] = json.dumps(issue_dicts, indent=2)

            span.set_attribute("paa.assembled_count", len(assembled))
            span.set_attribute("paa.deterministic_issue_count", len(issue_dicts))
            log_event(
                "exam_assembled",
                exam_id=exam_id,
                assembled_count=len(assembled),
                deterministic_issue_count=len(issue_dicts),
                issues=issue_dicts[:10],
            )

        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            content=genai_types.Content(
                role="model",
                parts=[
                    genai_types.Part(
                        text=f"Assembled {len(assembled)} questions with {len(issue_dicts)} structural issues."
                    )
                ],
            ),
        )


def _make_critic_agent(model_id: str, model_location: str) -> LlmAgent:
    return LlmAgent(
        name="exam_quality_critic",
        model=_build_gemini_model(model_id, model_location),
        instruction="""You are a rigorous Google Cloud certification psychometric reviewer.

Audit this 20-question Professional Agentic Architect sample exam:
{assembled_questions_json}

Deterministic validator issues already detected (if any):
{validation_issues_json}

Audit EVERY question for:
1. Single unambiguous correct answer: confirm ONLY ONE choice (A, B, C, or D) is technically correct and matches `correct_choice`.
2. No multi-select wording ("Select TWO", "All of the above", "None of the above").
3. Technical accuracy for Google Cloud Agentic Architect services (ADK, Agent Runtime, Agent Gateway, Agent Identity/PAB, Agent Registry, Model Armor, MCP, A2A, RAG Engine, CX Agent Studio, Cloud Run, GKE, Cloud Trace/Logging).
4. Distinct scenarios across all 20 questions and exact 4 distinct choices per question.
5. Include ANY question_id mentioned in the deterministic validator issues.

Set `approved = true` and `defects = []` ONLY if ALL 20 questions pass with zero deterministic issues and zero accuracy/ambiguity flaws.
Otherwise set `approved = false` and list ONLY the specific defective questions in `defects` with concise `fix_guidance`.
""",
        include_contents="none",
        generate_content_config=genai_types.GenerateContentConfig(
            temperature=0.1,
            max_output_tokens=16384,
        ),
        output_schema=LlmCriticReport,
        output_key="critic_report",
        before_agent_callback=before_agent_log,
        after_agent_callback=after_agent_log,
        before_model_callback=before_model_log,
        after_model_callback=after_model_log,
    )


class QaDecisionGateAgent(BaseAgent):
    """Exits the QA LoopAgent via escalate=True when deterministic and critic checks both pass."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        exam_id = str(ctx.session.state.get("exam_id", ""))
        iteration = int(ctx.session.state.get("critic_iterations", 0)) + 1
        ctx.session.state["critic_iterations"] = iteration

        report = _coerce_dict(ctx.session.state.get("critic_report"))
        det_issues = ctx.session.state.get("validation_issues") or []
        approved = bool(report.get("approved")) and len(det_issues) == 0
        defects = report.get("defects") or []

        with tracer.start_as_current_span("exam.qa_decision_gate") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("paa.critic_iteration", iteration)
            span.set_attribute("paa.critic_approved", approved)
            span.set_attribute("paa.defect_count", len(defects))
            span.set_attribute("paa.deterministic_issue_count", len(det_issues))

            log_event(
                "exam_qa_gate_evaluated",
                exam_id=exam_id,
                iteration=iteration,
                approved=approved,
                critic_defect_count=len(defects),
                deterministic_issue_count=len(det_issues),
                summary=report.get("summary", ""),
            )

        if approved:
            yield Event(
                invocation_id=ctx.invocation_id,
                author=self.name,
                actions=EventActions(escalate=True),
                content=genai_types.Content(
                    role="model",
                    parts=[genai_types.Part(text=f"Exam approved on QA iteration {iteration}.")],
                ),
            )
            return

        # Prepare targeted defect list for the surgical refiner
        ctx.session.state["refinement_instructions_json"] = json.dumps(
            {
                "critic_defects": defects,
                "deterministic_issues": det_issues,
            },
            indent=2,
        )
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            content=genai_types.Content(
                role="model",
                parts=[
                    genai_types.Part(
                        text=f"QA iteration {iteration} found {len(defects)} critic defects and {len(det_issues)} structural issues; refining."
                    )
                ],
            ),
        )


def _make_refiner_agent(model_id: str, model_location: str) -> LlmAgent:
    return LlmAgent(
        name="exam_surgical_refiner",
        model=_build_gemini_model(model_id, model_location),
        instruction="""You are repairing specific defective questions in a 20-question Google Cloud Professional Agentic Architect exam.

Current assembled questions:
{assembled_questions_json}

Defects and structural issues to fix:
{refinement_instructions_json}

Rules:
- Return replacement questions ONLY for the flagged question_ids (or missing question_ids q1..q20 if a shortfall occurred) inside `replacements`.
- Preserve each question's `question_id` and `domain`.
- Every replacement MUST have EXACTLY 4 distinct choices labeled "A", "B", "C", "D" and ONLY ONE unambiguous `correct_choice`.
- NEVER use "Select TWO", "All of the above", or "None of the above".
- Include a clear, accurate `explanation`.
""",
        include_contents="none",
        generate_content_config=genai_types.GenerateContentConfig(
            temperature=0.4,
            max_output_tokens=16384,
        ),
        output_schema=LlmRefinedBatch,
        output_key="refined_batch",
        before_agent_callback=before_agent_log,
        after_agent_callback=after_agent_log,
        before_model_callback=before_model_log,
        after_model_callback=after_model_log,
    )


class ApplyRefinementsAgent(BaseAgent):
    """Applies refined replacement questions, re-shuffles their choices, and re-runs deterministic validation."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        exam_id = str(ctx.session.state.get("exam_id", ""))
        current_questions = ctx.session.state.get("assembled_questions") or []
        refined_batch = _coerce_dict(ctx.session.state.get("refined_batch"))
        replacements = refined_batch.get("replacements") or []

        with tracer.start_as_current_span("exam.apply_refinements") as span:
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("paa.replacement_count", len(replacements))
            updated, issues = apply_replacements_and_validate(
                current_questions,
                replacements,
                rng=random.Random(),
            )
            issue_dicts = [i.to_dict() for i in issues]
            ctx.session.state["assembled_questions"] = updated
            ctx.session.state["assembled_questions_json"] = json.dumps(updated, indent=2)
            ctx.session.state["validation_issues"] = issue_dicts
            ctx.session.state["validation_issues_json"] = json.dumps(issue_dicts, indent=2)

            span.set_attribute("paa.post_refinement_issue_count", len(issue_dicts))
            log_event(
                "exam_refinements_applied",
                exam_id=exam_id,
                replacement_count=len(replacements),
                remaining_issue_count=len(issue_dicts),
            )

        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            content=genai_types.Content(
                role="model",
                parts=[
                    genai_types.Part(
                        text=f"Applied {len(replacements)} refined questions; remaining issues: {len(issue_dicts)}."
                    )
                ],
            ),
        )


class ExamGeneratorPipelineAgent(BaseAgent):
    """Top-level ADK orchestrator coordinating RAG fetch, parallel domain generation, QA loop, and finalization."""

    model_id: str = DEFAULT_MODEL_ID
    model_location: str = DEFAULT_MODEL_LOCATION
    _rag_fetcher: RagContextFetcherAgent = PrivateAttr()
    _parallel_generators: ParallelAgent = PrivateAttr()
    _assembler: ExamAssemblerAgent = PrivateAttr()
    _qa_loop: LoopAgent = PrivateAttr()

    def model_post_init(self, __context: Any) -> None:
        super().model_post_init(__context)
        self._rag_fetcher = RagContextFetcherAgent(name="rag_context_fetcher")
        self._parallel_generators = ParallelAgent(
            name="parallel_domain_generators",
            sub_agents=[
                _make_domain_generator_agent(spec, self.model_id, self.model_location)
                for spec in PAA_BLUEPRINT
            ],
        )
        self._assembler = ExamAssemblerAgent(
            name="exam_assembler_validator",
            model_id=self.model_id,
        )
        self._qa_loop = LoopAgent(
            name="exam_qa_loop",
            sub_agents=[
                _make_critic_agent(self.model_id, self.model_location),
                QaDecisionGateAgent(name="qa_decision_gate"),
                _make_refiner_agent(self.model_id, self.model_location),
                ApplyRefinementsAgent(name="apply_refinements"),
            ],
            max_iterations=2,
        )
        self.sub_agents = [
            self._rag_fetcher,
            self._parallel_generators,
            self._assembler,
            self._qa_loop,
        ]

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "TRUE"
        configure_structured_logging()
        configure_cloud_tracing("paa-exam-generator-agent")

        with tracer.start_as_current_span("exam.generate_pipeline") as span:
            # Stage 1: Grounding via Vertex AI RAG Engine
            async for event in self._rag_fetcher.run_async(ctx):
                yield event

            exam_id = str(ctx.session.state.get("exam_id", ""))
            span.set_attribute("paa.exam_id", exam_id)
            span.set_attribute("paa.model_id", self.model_id)

            # Stage 2: Parallel generation across the 5 official PAA domains
            async for event in self._parallel_generators.run_async(ctx):
                yield event

            # Stage 3: Deterministic assembly, choice shuffling, and validation
            async for event in self._assembler.run_async(ctx):
                yield event

            # Stage 4: Bounded Critic + Surgical Refiner loop (escalate exits only the loop)
            try:
                async for event in self._qa_loop.run_async(ctx):
                    # Strip escalate flag before bubbling so the finalizer always runs
                    if event.actions and event.actions.escalate:
                        event = event.model_copy(
                            update={"actions": event.actions.model_copy(update={"escalate": None})}
                        )
                    yield event
            except Exception as exc:
                existing_qs = ctx.session.state.get("assembled_questions") or []
                existing_issues = ctx.session.state.get("validation_issues") or []
                span.record_exception(exc)
                span.set_attribute("paa.qa_loop_fallback", True)
                log_event(
                    "exam_qa_loop_error_fallback",
                    level=logging.WARNING,
                    exam_id=exam_id,
                    error=str(exc),
                    assembled_count=len(existing_qs),
                    deterministic_issue_count=len(existing_issues),
                )
                if len(existing_qs) != 20 or len(existing_issues) > 0:
                    raise

            # Stage 5: Final strict Pydantic validation & canonical JSON payload
            questions = ctx.session.state.get("assembled_questions") or []
            paper = build_validated_exam_paper(
                questions,
                exam_id=exam_id,
                model_id=self.model_id,
                rag_corpus=str(ctx.session.state.get("rag_corpus", "")),
                critic_iterations=int(ctx.session.state.get("critic_iterations", 0)),
            )

            t_start = ctx.session.state.get("_pipeline_start")
            total_duration_ms = round((time.perf_counter() - t_start) * 1000, 1) if t_start else None
            total_prompt_tokens = int(ctx.session.state.get("_total_prompt_tokens", 0))
            total_output_tokens = int(ctx.session.state.get("_total_output_tokens", 0))

            span.set_attribute("paa.question_count", len(paper.questions))
            span.set_attribute("paa.critic_iterations", paper.critic_iterations)
            span.set_attribute("paa.total_prompt_tokens", total_prompt_tokens)
            span.set_attribute("paa.total_output_tokens", total_output_tokens)
            if total_duration_ms is not None:
                span.set_attribute("paa.total_duration_ms", total_duration_ms)

            log_event(
                "exam_generation_completed",
                exam_id=paper.exam_id,
                model_id=paper.model_id,
                rag_corpus=paper.rag_corpus,
                question_count=len(paper.questions),
                critic_iterations=paper.critic_iterations,
                total_duration_ms=total_duration_ms,
                total_prompt_tokens=total_prompt_tokens,
                total_output_tokens=total_output_tokens,
            )

            paper_json = paper.model_dump_json()
            ctx.session.state["final_exam_json"] = paper_json

            yield Event(
                invocation_id=ctx.invocation_id,
                author=self.name,
                content=genai_types.Content(
                    role="model",
                    parts=[genai_types.Part(text=paper_json)],
                ),
            )


def create_root_agent(
    model_id: str | None = None,
    model_location: str | None = None,
) -> ExamGeneratorPipelineAgent:
    return ExamGeneratorPipelineAgent(
        name="paa_exam_generator",
        model_id=model_id or os.environ.get("MODEL_ID", DEFAULT_MODEL_ID),
        model_location=model_location or os.environ.get("MODEL_LOCATION", DEFAULT_MODEL_LOCATION),
    )


root_agent = create_root_agent()
