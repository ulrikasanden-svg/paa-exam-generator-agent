# Google Cloud Certified Professional Agentic Architect (PAA) — Structured Exam Reference

This reference accompanies the official Google Cloud Professional Agentic Architect Certification Exam Guide PDF and summarizes the five exam domains and in-scope Google Cloud tools.

## Section 1: Building agents using low-code tools (~13% of exam)
- **1.1 Configuring agentic workflows and behavior using low-code tools**
  - State-based workflows: pages, transition routes, and event handlers in **Gemini Enterprise Workflow Builder (formerly Agent Designer)** and **Customer Experience Agent Studio (CX Agent Studio)**.
  - Use deterministic state-machine pages/routes when strict transactional order, compliance checks, or exact slot-filling are required; use generative Playbooks for open-ended reasoning and flexible conversation handling.
  - System instructions and in-console prompt templates using few-shot examples and chain-of-thought reasoning.
- **1.2 Connecting enterprise data to Gemini Enterprise**
  - Securely querying proprietary enterprise data sources via **Gemini Enterprise** and **Agent Search (formerly Vertex AI Search)** with ACL/identity-aware retrieval.
  - Ingesting and processing unstructured multimodal data (video, audio, images, PDFs) into agentic workflows.

## Section 2: Using coding agents for application development (~17% of exam)
- **2.1 Using coding agents effectively**
  - Configuring coding agents (**Antigravity** CLI/SDK/App and **Claude Code on Google Cloud**) with **Model Context Protocol (MCP)** servers, custom skills, and developer tools.
  - Executing coding agents inside secure sandboxes using **Google Kubernetes Engine (GKE)** (e.g., gVisor sandboxed pods), **Cloud Workstations** in private VPCs, and **Antigravity** sandboxes.
  - Using coding agents for refactoring source code, optimizing execution runtimes, and patching application-layer security vulnerabilities.
- **2.2 Customizing coding agents for enterprise workflows**
  - Authoring reusable **skills**, **plugins**, **extension hooks**, **rules**, and **subagents** in Antigravity, and sharing them via **Skill Registry**.
  - Augmenting Antigravity with **Agents CLI in Agent Platform** to build, scale, govern, and optimize deployed agents.

## Section 3: Developing custom agents (~33% of exam)
- **3.1 Designing and building agentic workflows in code**
  - Model selection trade-offs: Large Language Models (LLMs) vs. Small Language Models (SLMs), self-hosted (e.g., open-weights models from **Model Garden** on GKE/Vertex AI) vs. SaaS (**Gemini LLMs**), and OSS vs. proprietary models considering latency, cost, data residency, and reasoning depth.
  - Custom agent engineering using **Agent Development Kit (ADK)**: `LlmAgent`, `SequentialAgent`, `ParallelAgent`, `LoopAgent`, `BaseAgent`, structured `output_schema`, `FunctionTool`, `AgentTool`, lifecycle callbacks (`before_model_callback`, `after_model_callback`, `before_tool_callback`, `after_tool_callback`), and session state.
  - Sessions and memory: **Agent Platform Memory Bank** for long-term cross-session user memory, managed sessions (`VertexAiSessionService`), **Memorystore for Redis**, **Firestore**, and **Cloud SQL** for operational/application state.
  - Configuring skills using **Agents CLI** (plugins, agent mode vs. human-in-the-loop mode).
- **3.2 Integrating enterprise domain knowledge**
  - Production **RAG Engine** pipelines and vector retrieval: document chunking strategies, embedding models, vector similarity scoring, hybrid search, and reranking using **Agent Retrieval and Vector Search**.
  - Fine-grained agent permissions with **Agent Identity**.
  - Prebuilt and custom capability integration using **Agent Registry** and **Google Cloud MCP servers** to connect agents to managed databases (**BigQuery**, **Cloud SQL**, **Firestore**, **Cloud Storage**), API integrations, and third-party SaaS tools.
- **3.3 Orchestrating and coordinating agentic workflows**
  - Agentic protocols: **Model Context Protocol (MCP)** for agent-to-tool/data interoperability, and **Agent2Agent (A2A)** for inter-agent discovery (Agent Cards), delegation, and multi-agent collaboration across services.
  - Selecting multi-agent topologies (sequential pipelines, parallel fan-out/fan-in, critique-refinement loops, and graph/DAG workflows) coordinated via **Agent Identity**, **Agent Registry**, **Agent Runtime (formerly Agent Engine)**, and agent policies.

## Section 4: Evaluating and deploying agentic workflows (~22% of exam)
- **4.1 Evaluating agents in development and in production**
  - Constructing golden datasets covering representative tasks, boundary prompts, and adversarial edge cases.
  - Continuous evaluation pipelines verifying tool execution trajectories against success criteria.
  - Selecting evaluation tooling: **ADK evaluation tooling (`evalset`)** for trajectory and final-response verification, **Agent Platform Gen AI evaluation service** (pointwise/pairwise LLM-as-a-judge), and custom autoraters.
  - Evaluating both agent response quality and RAG retrieval quality (groundedness, faithfulness, recall/precision).
- **4.2 Deploying and scaling production workloads**
  - Choosing the optimal runtime:
    - **Agent Runtime (formerly Agent Engine)**: managed serverless Python ADK runtime with native sessions, Memory Bank, OTel tracing, and zero container management.
    - **Cloud Run**: containerized custom agents, MCP servers, web frontends, event-driven Pub/Sub/Eventarc triggers, and scale-to-zero HTTP APIs.
    - **Google Kubernetes Engine (GKE)**: custom GPU node pools for self-hosted open-weights models, gVisor agent sandboxing, complex networking, and fine-grained scheduling.
  - Troubleshooting production agent failures: model/prompt drift, tool invocation latency, infinite reasoning loops, hallucinated tool arguments, and schema errors.
  - Observability and optimization using **Google Cloud Observability (Cloud Logging and Cloud Trace)** with OpenTelemetry spans (`invoke_agent`, `call_llm`, `execute_tool`) and **BigQuery** analytics.

## Section 5: Securing and governing agentic workflows (~15% of exam)
- **5.1 Configuring agent security and governance**
  - Authentication and secure tool execution using **OAuth 2.0** (2-legged service auth and 3-legged delegated user consent) for agent-to-tool API calls.
  - Enforcing resource access ceilings by binding **Principal Access Boundary (PAB)** policies to **Agent Identity**.
  - Deploying **Agent Gateway** to proxy, monitor, rate-limit, and audit agent traffic across internal and external tools/models.
  - Centralized governance and policy enforcement via **Agent Registry** (cataloging approved agents/MCP servers) and **Model Armor**.
- **5.2 Implementing secure agent behavior and execution**
  - Safety guardrails against prompt injection, jailbreaking, PII leakage, and unsafe tool actions using **Model Armor**, **Sensitive Data Protection (SDP)**, **Agent Gateway**, and **Human-in-the-Loop (HITL)** approval gates for high-impact mutations.
  - Secure data access and end-to-end **identity propagation** through **Agent Gateway** and **Agent Registry** so downstream data stores enforce the caller's actual permissions.
