# Google Cloud Professional Agentic Architect — Practice Exam Generator Agent

An end-to-end agentic web application built with **Google Agent Development Kit (ADK)**, **Vertex AI Agent Engine**, **Vertex AI RAG Engine**, **Firestore**, **FastAPI + Jinja2**, and **OpenTelemetry (Cloud Trace + Cloud Logging)**.

It dynamically generates **20 sample exam questions** (4 choices each, exactly 1 correct answer) aligned to the official **Google Cloud Certified Professional Agentic Architect (PAA)** exam guide, enforces answering all 20 questions before submission, grades server-side, and provides full distributed tracing and structured logging.

## Architecture

- **Multi-Agent ADK Pipeline (`agent/`)** deployed to **Vertex AI Agent Engine**:
  1. `RagContextFetcherAgent` queries **Vertex AI RAG Engine** concurrently across all 5 official PAA exam domains.
  2. `ParallelAgent` runs 5 schema-enforced `LlmAgent`s in parallel matching official weights (`3 + 3 + 7 + 4 + 3 = 20` questions).
  3. `ExamAssemblerAgent` deterministically merges the 20 questions, shuffles choice order (`A`–`D`), checks for duplicate stems, and blocks multi-select or meta-choice phrasing.
  4. `LoopAgent` (`max_iterations=2`) runs an LLM Quality Critic + surgical Refiner, exiting early via `escalate=True` once all 20 questions pass.
- **FastAPI + Jinja2 Web UI (`web/`)** deployed to **Cloud Run**:
  - Uses proxy-safe async job polling (`POST /api/exams/jobs` + `GET /api/exams/jobs/{job_id}`) with live elapsed progress.
  - Stores full exam papers and answer keys server-side in **Firestore** (`paa_exams`) and strips `correct_choice` and `explanation` from browser payloads.
  - Disables the **Submit Exam** button in the UI until `20 / 20` questions are answered **and** enforces `20 / 20` server-side (`HTTP 400` on partial submissions).
  - Persists graded attempts & per-question outcomes in **Firestore** (`paa_attempts`).
- **Observability & Tracking**:
  - **Cloud Trace**: W3C `traceparent` propagated from browser → FastAPI (`FastAPIInstrumentor`) → Firestore & Vertex AI Agent Engine (`AdkApp(enable_tracing=True)` + `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true`).
  - **Cloud Logging**: Trace-correlated JSON structured logs (`logging.googleapis.com/trace`, `spanId`) for RAG lookups, LLM latencies/tokens (prompt, output, and thinking tokens), critic iterations, exam generation, rejected incomplete submissions, and graded scores.

## Prerequisites

- Python 3.12+
- Google Cloud CLI (`gcloud`) authenticated with Application Default Credentials:
  ```bash
  gcloud auth login
  gcloud auth application-default login
  ```
- A Google Cloud project with billing enabled and a Firestore `(default)` Native database.

## Local Setup & Tests

```bash
git clone https://github.com/<YOUR_GITHUB_USERNAME>/<REPO_NAME>.git
cd <REPO_NAME>

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run unit & API tests
pytest -v
```

## Deploy to Google Cloud

```bash
export GOOGLE_CLOUD_PROJECT="your-gcp-project-id"
export GOOGLE_CLOUD_LOCATION="us-central1"

# 1. Provision APIs, GCS bucket, least-privilege service accounts, and upload PAA exam guide
./scripts/setup_gcp.sh

# 2. Switch RAG Engine to Serverless mode, create corpus, and import PAA exam guide
.venv/bin/python scripts/setup_rag_corpus.py

# 3. Deploy the ADK multi-agent pipeline to Vertex AI Agent Engine
.venv/bin/python scripts/deploy_agent_engine.py

# 4. Build & deploy the authenticated FastAPI + Jinja2 UI to Cloud Run
./scripts/deploy_web_cloud_run.sh
```

## Run the UI Locally Against Deployed Agent Engine & Firestore

```bash
export GOOGLE_CLOUD_PROJECT="your-gcp-project-id"
export GOOGLE_CLOUD_LOCATION="us-central1"
export AGENT_ENGINE_RESOURCE_NAME="$(python3 -c 'import json; print(json.load(open("deployment_metadata.json"))["agent_engine_resource_name"])')"
export STORAGE_BACKEND="firestore"
export ENABLE_CLOUD_TRACE_EXPORTER="true"

.venv/bin/uvicorn web.main:app --host 0.0.0.0 --port 8080
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
