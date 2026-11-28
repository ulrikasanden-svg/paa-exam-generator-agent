"""Official Google Cloud Professional Agentic Architect (PAA) exam blueprint."""

from __future__ import annotations

from dataclasses import dataclass

from agent.schemas import DomainId


@dataclass(frozen=True)
class DomainSpec:
    domain_id: DomainId
    section_number: int
    title: str
    official_weight_pct: int
    question_count: int
    rag_query: str
    fallback_guidance: str


PAA_BLUEPRINT: tuple[DomainSpec, ...] = (
    DomainSpec(
        domain_id="low_code_agents",
        section_number=1,
        title="Section 1: Building agents using low-code tools",
        official_weight_pct=13,
        question_count=3,
        rag_query=(
            "Section 1 low-code tools Gemini Enterprise Workflow Builder Agent Designer "
            "CX Agent Studio state-based workflows pages transition routes event handlers "
            "prompt templates Agent Search multimodal unstructured data"
        ),
        fallback_guidance=(
            "1.1 Configuring state-based workflows (pages, transition routes, event handlers) "
            "using Gemini Enterprise Workflow Builder (Agent Designer) and CX Agent Studio; "
            "in-console system instructions, few-shot and chain-of-thought prompt templates. "
            "1.2 Connecting enterprise proprietary data via Gemini Enterprise and Agent Search; "
            "ingesting and processing unstructured multimodal data (video, audio, images)."
        ),
    ),
    DomainSpec(
        domain_id="coding_agents",
        section_number=2,
        title="Section 2: Using coding agents for application development",
        official_weight_pct=17,
        question_count=3,
        rag_query=(
            "Section 2 coding agents Antigravity Claude Code on Google Cloud MCP servers "
            "custom skills secure sandboxes GKE Cloud Workstations refactor code patch "
            "vulnerabilities plugins extensions hooks rules subagents Skill Registry Agents CLI"
        ),
        fallback_guidance=(
            "2.1 Configuring coding agents (Antigravity, Claude Code on Google Cloud) with MCP "
            "servers, custom skills, and tools; running coding agents in secure sandboxes "
            "(GKE, Cloud Workstations, Antigravity); refactoring, runtime optimization, and "
            "patching application-layer vulnerabilities. "
            "2.2 Creating skills, plugins, extension hooks, rules, and subagents using Antigravity; "
            "Skill Registry; augmenting Antigravity with Agents CLI to build, scale, govern, and optimize."
        ),
    ),
    DomainSpec(
        domain_id="custom_agents",
        section_number=3,
        title="Section 3: Developing custom agents",
        official_weight_pct=33,
        question_count=7,
        rag_query=(
            "Section 3 custom agents LLM vs SLM self-hosted SaaS OSS proprietary Model Garden "
            "Agent Development Kit ADK Memory Bank managed sessions Memorystore Redis Firestore "
            "RAG Engine Vector Search Agent Retrieval embeddings reranking Agent Identity "
            "Agent Registry Google Cloud MCP servers Agent2Agent A2A sequential parallel graph workflow"
        ),
        fallback_guidance=(
            "3.1 Selecting language models (LLM vs SLM, self-hosted vs SaaS, OSS vs proprietary); "
            "building custom agents with ADK (LlmAgent, SequentialAgent, ParallelAgent, LoopAgent); "
            "sessions and memory (Agent Platform Memory Bank, managed sessions, Redis/Firestore/Cloud SQL); "
            "Agents CLI skills and agent vs human mode. "
            "3.2 RAG Engine, Vector Search, Agent Retrieval (chunking, embeddings, similarity, reranking); "
            "Agent Identity permissions; Agent Registry and Google Cloud MCP servers. "
            "3.3 Orchestrating multiagent handoffs using MCP, Agent2Agent (A2A), parallel/sequential/graph "
            "workflows, Agent Identity, Agent Registry, Agent Runtime, and agent policies."
        ),
    ),
    DomainSpec(
        domain_id="evaluation_deployment",
        section_number=4,
        title="Section 4: Evaluating and deploying agentic workflows",
        official_weight_pct=22,
        question_count=4,
        rag_query=(
            "Section 4 evaluating deploying golden data edge cases continuous evaluation tool execution "
            "ADK evalset Gen AI evaluation service custom autoraters response retrieval quality "
            "Agent Runtime Cloud Run GKE troubleshooting drift latency reasoning loops "
            "Cloud Logging Cloud Trace observability hallucinations"
        ),
        fallback_guidance=(
            "4.1 Golden test sets and adversarial edge cases; continuous evaluation of tool execution; "
            "ADK evalset, Agent Platform Gen AI evaluation service, and custom autoraters; "
            "evaluating response quality and RAG retrieval quality. "
            "4.2 Selecting optimal runtime (Agent Runtime vs Cloud Run vs GKE) for cost/scale/workloads; "
            "troubleshooting drift, tool invocation latency, agent reasoning loops, hallucinations, and "
            "system failures using Cloud Logging and Cloud Trace."
        ),
    ),
    DomainSpec(
        domain_id="security_governance",
        section_number=5,
        title="Section 5: Securing and governing agentic workflows",
        official_weight_pct=15,
        question_count=3,
        rag_query=(
            "Section 5 securing governing OAuth 2.0 authentication agent-to-tool API calls "
            "Principal Access Boundary PAB Agent Identity Agent Gateway monitor traffic track agents "
            "Agent Registry Model Armor Sensitive Data Protection guardrails human-in-the-loop HITL "
            "identity propagation"
        ),
        fallback_guidance=(
            "5.1 Agent-to-tool authentication using OAuth 2.0; Principal Access Boundary (PAB) "
            "policies with Agent Identity; Agent Gateway traffic monitoring and agent tracking; "
            "governance and policy enforcement via Agent Registry and Model Armor. "
            "5.2 Safety frameworks and guardrails (Agent Gateway, Model Armor, Sensitive Data Protection, "
            "human-in-the-loop HITL); secure data access and identity propagation via Agent Gateway and Agent Registry."
        ),
    ),
)

DOMAIN_SPEC_BY_ID: dict[DomainId, DomainSpec] = {spec.domain_id: spec for spec in PAA_BLUEPRINT}

assert sum(spec.question_count for spec in PAA_BLUEPRINT) == 20, "Blueprint must total 20 questions."
