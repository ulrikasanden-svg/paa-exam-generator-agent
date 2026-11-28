"""Deploys the PAA Exam Generator ADK agent to Vertex AI Agent Engine with Cloud Trace enabled."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import vertexai
from google import genai
from vertexai import agent_engines
from vertexai.agent_engines import AdkApp

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from agent.exam_agent import create_root_agent  # noqa: E402

PROJECT_ID = os.environ["GOOGLE_CLOUD_PROJECT"]
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", f"{PROJECT_ID}-paa-exam-assets")
DISPLAY_NAME = os.environ.get("AGENT_ENGINE_DISPLAY_NAME", "paa-exam-generator-agent")
AGENT_SA_EMAIL = os.environ.get(
    "AGENT_SA_EMAIL", f"paa-exam-agent-sa@{PROJECT_ID}.iam.gserviceaccount.com"
)
RAG_METADATA_PATH = ROOT_DIR / "rag_metadata.json"
DEPLOY_METADATA_PATH = ROOT_DIR / "deployment_metadata.json"

MODEL_LOCATION = os.environ.get("MODEL_LOCATION", "global")
CANDIDATE_MODELS = [
    os.environ.get("MODEL_ID", "").strip(),
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
]


def resolve_working_model_id() -> tuple[str, str]:
    """Probes Vertex AI (global, then regional) to pick a verified active Gemini model ID."""
    for loc in (MODEL_LOCATION, LOCATION):
        client = genai.Client(vertexai=True, project=PROJECT_ID, location=loc)
        for model_id in [m for m in CANDIDATE_MODELS if m]:
            try:
                resp = client.models.generate_content(
                    model=model_id,
                    contents="Reply with OK.",
                )
                if resp and resp.text:
                    print(f"Verified active Gemini model in {loc}: {model_id}")
                    return model_id, loc
            except Exception as exc:
                print(f"Model candidate '{model_id}' unavailable in {loc}: {str(exc)[:140]}")
    raise RuntimeError(
        f"None of the candidate Gemini models {CANDIDATE_MODELS} succeeded in {PROJECT_ID}."
    )


def load_rag_corpus_name() -> str:
    if os.environ.get("RAG_CORPUS_NAME"):
        return os.environ["RAG_CORPUS_NAME"].strip()
    if RAG_METADATA_PATH.exists():
        meta = json.loads(RAG_METADATA_PATH.read_text())
        return meta.get("rag_corpus_name", "").strip()
    raise RuntimeError(
        "RAG_CORPUS_NAME not set and rag_metadata.json not found. Run scripts/setup_rag_corpus.py first."
    )


def main() -> None:
    os.chdir(ROOT_DIR)
    rag_corpus_name = load_rag_corpus_name()
    model_id, model_location = resolve_working_model_id()

    vertexai.init(
        project=PROJECT_ID,
        location=LOCATION,
        staging_bucket=f"gs://{BUCKET_NAME}",
    )

    adk_app = AdkApp(
        agent=create_root_agent(model_id=model_id, model_location=model_location),
        enable_tracing=True,
    )

    env_vars = {
        "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY": "true",
        "OTEL_SEMCONV_STABILITY_OPT_IN": "gen_ai_latest_experimental",
        "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": "EVENT_ONLY",
        "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": "false",
        "ENABLE_CLOUD_TRACE_EXPORTER": "true",
        "OTEL_SERVICE_NAME": "paa-exam-generator-agent",
        "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
        "RAG_LOCATION": LOCATION,
        "RAG_CORPUS_NAME": rag_corpus_name,
        "MODEL_ID": model_id,
        "MODEL_LOCATION": model_location,
    }

    requirements = [
        "google-adk>=1.14.0",
        "google-cloud-aiplatform[agent_engines,adk]>=1.115.0",
        "google-cloud-logging>=3.11.0",
        "opentelemetry-api>=1.28.0",
        "opentelemetry-sdk>=1.28.0",
        "opentelemetry-exporter-gcp-trace>=1.8.0",
        "pydantic>=2.9.0",
    ]

    # Check whether we are updating an existing deployment or creating a new one
    existing_resource = None
    if DEPLOY_METADATA_PATH.exists():
        prev = json.loads(DEPLOY_METADATA_PATH.read_text())
        existing_resource = prev.get("agent_engine_resource_name")

    if existing_resource and os.environ.get("FORCE_NEW_AGENT_ENGINE", "").lower() != "true":
        print(f"Updating existing Vertex AI Agent Engine: {existing_resource} ...")
        remote_agent = agent_engines.update(
            resource_name=existing_resource,
            agent_engine=adk_app,
            requirements=requirements,
            extra_packages=["agent"],
            display_name=DISPLAY_NAME,
            description=(
                "Google Cloud Professional Agentic Architect 20-question exam generator "
                "grounded in Vertex AI RAG Engine with Cloud Trace & Cloud Logging."
            ),
            env_vars=env_vars,
            service_account=AGENT_SA_EMAIL,
        )
    else:
        print(f"Deploying new Vertex AI Agent Engine '{DISPLAY_NAME}' in {PROJECT_ID}/{LOCATION}...")
        remote_agent = agent_engines.create(
            agent_engine=adk_app,
            requirements=requirements,
            extra_packages=["agent"],
            display_name=DISPLAY_NAME,
            description=(
                "Google Cloud Professional Agentic Architect 20-question exam generator "
                "grounded in Vertex AI RAG Engine with Cloud Trace & Cloud Logging."
            ),
            env_vars=env_vars,
            service_account=AGENT_SA_EMAIL,
        )

    metadata = {
        "project_id": PROJECT_ID,
        "location": LOCATION,
        "display_name": DISPLAY_NAME,
        "agent_engine_resource_name": remote_agent.resource_name,
        "model_id": model_id,
        "rag_corpus_name": rag_corpus_name,
        "service_account": AGENT_SA_EMAIL,
        "deployed_at": datetime.now(timezone.utc).isoformat(),
    }
    DEPLOY_METADATA_PATH.write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"SUCCESS! Deployed Agent Engine: {remote_agent.resource_name}")
    print(f"Saved deployment metadata to {DEPLOY_METADATA_PATH}")


if __name__ == "__main__":
    main()
