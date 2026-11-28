"""Creates (or reuses) the Vertex AI RAG Engine corpus grounded in the official PAA exam guide."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import vertexai
from google.cloud import aiplatform_v1beta1 as aip_beta
from vertexai import rag

PROJECT_ID = os.environ["GOOGLE_CLOUD_PROJECT"]
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", f"{PROJECT_ID}-paa-exam-assets")
CORPUS_DISPLAY_NAME = os.environ.get("RAG_CORPUS_DISPLAY_NAME", "paa-exam-guide-corpus")

ROOT_DIR = Path(__file__).resolve().parent.parent
METADATA_PATH = ROOT_DIR / "rag_metadata.json"


def ensure_serverless_rag_mode() -> None:
    """Switches Vertex AI RAG Engine in the target region to Serverless mode if needed."""
    client = aip_beta.VertexRagDataServiceClient(
        client_options={"api_endpoint": f"{LOCATION}-aiplatform.googleapis.com"}
    )
    config_name = f"projects/{PROJECT_ID}/locations/{LOCATION}/ragEngineConfig"
    current = client.get_rag_engine_config(name=config_name)
    print(f"Current RagEngineConfig: {current}")

    # Check if already configured for serverless mode
    if getattr(current.rag_managed_db_config, "serverless", None) is not None and (
        "serverless" in str(current.rag_managed_db_config).lower()
    ):
        print("RAG Engine is already in Serverless mode.")
        return

    print(f"Switching RAG Engine in {LOCATION} to Serverless mode...")
    new_config = aip_beta.RagEngineConfig(
        name=config_name,
        rag_managed_db_config=aip_beta.RagManagedDbConfig(
            serverless=aip_beta.RagManagedDbConfig.Serverless()
        ),
    )
    op = client.update_rag_engine_config(rag_engine_config=new_config)
    updated = op.result(timeout=600)
    print(f"Updated RagEngineConfig: {updated}")


def main() -> None:
    ensure_serverless_rag_mode()
    vertexai.init(project=PROJECT_ID, location=LOCATION)

    # Check if corpus already exists
    corpus = None
    for existing in rag.list_corpora():
        if existing.display_name == CORPUS_DISPLAY_NAME:
            corpus = existing
            print(f"Reusing existing RAG corpus: {corpus.name}")
            break

    if corpus is None:
        print(f"Creating Vertex AI RAG Engine corpus '{CORPUS_DISPLAY_NAME}' in {LOCATION}...")
        corpus = rag.create_corpus(
            display_name=CORPUS_DISPLAY_NAME,
            description=(
                "Official Google Cloud Professional Agentic Architect (PAA) Certification "
                "Exam Guide PDF and structured architecture reference."
            ),
        )
        print(f"Created RAG corpus: {corpus.name}")

    # Grant the newly provisioned Vertex AI RAG Engine service agent read access to the GCS bucket
    project_number = subprocess.check_output(
        ["gcloud", "projects", "describe", PROJECT_ID, "--format=value(projectNumber)"],
        text=True,
    ).strip()
    rag_sa = f"service-{project_number}@gcp-sa-vertex-rag.iam.gserviceaccount.com"
    print(f"Ensuring RAG Engine service agent {rag_sa} has objectViewer on gs://{BUCKET_NAME}...")
    bind = subprocess.run(
        [
            "gcloud",
            "storage",
            "buckets",
            "add-iam-policy-binding",
            f"gs://{BUCKET_NAME}",
            f"--project={PROJECT_ID}",
            f"--member=serviceAccount:{rag_sa}",
            "--role=roles/storage.objectViewer",
            "--quiet",
        ],
        capture_output=True,
        text=True,
    )
    if bind.returncode == 0:
        print("Granted objectViewer to RAG Engine service agent; waiting 10s for IAM propagation...")
        time.sleep(10)
    else:
        print(f"Note: RAG SA bucket binding returned ({bind.returncode}): {bind.stderr.strip()}")

    gcs_paths = [
        f"gs://{BUCKET_NAME}/corpus/professional_agentic_architect_exam_guide_english.pdf",
        f"gs://{BUCKET_NAME}/corpus/paa_architecture_reference.md",
    ]
    print(f"Importing exam guide files into {corpus.name}...")
    import_resp = rag.import_files(
        corpus_name=corpus.name,
        paths=gcs_paths,
        transformation_config=rag.TransformationConfig(
            chunking_config=rag.ChunkingConfig(
                chunk_size=512,
                chunk_overlap=100,
            )
        ),
    )
    print(
        f"Imported {getattr(import_resp, 'imported_rag_files_count', 'unknown')} files "
        f"(skipped: {getattr(import_resp, 'skipped_rag_files_count', 0)})."
    )

    # Smoke-test retrieval via v1beta1 (required for Serverless RAG Engine mode)
    test_query = "What tools are in scope for Section 5 securing and governing agentic workflows?"
    rag_client = aip_beta.VertexRagServiceClient(
        client_options={"api_endpoint": f"{LOCATION}-aiplatform.googleapis.com"}
    )
    resp = rag_client.retrieve_contexts(
        request=aip_beta.RetrieveContextsRequest(
            parent=f"projects/{PROJECT_ID}/locations/{LOCATION}",
            vertex_rag_store=aip_beta.RetrieveContextsRequest.VertexRagStore(
                rag_resources=[
                    aip_beta.RetrieveContextsRequest.VertexRagStore.RagResource(
                        rag_corpus=corpus.name
                    )
                ]
            ),
            query=aip_beta.RagQuery(
                text=test_query,
                rag_retrieval_config=aip_beta.RagRetrievalConfig(top_k=3),
            ),
        )
    )
    chunks = list(getattr(getattr(resp, "contexts", None), "contexts", []) or [])
    print(f"Smoke test retrieval returned {len(chunks)} chunks.")
    if chunks:
        print("Top snippet preview:", chunks[0].text[:240].replace("\n", " "))

    metadata = {
        "project_id": PROJECT_ID,
        "location": LOCATION,
        "display_name": CORPUS_DISPLAY_NAME,
        "rag_corpus_name": corpus.name,
        "source_gcs_paths": gcs_paths,
    }
    METADATA_PATH.write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"Saved RAG metadata to {METADATA_PATH}")


if __name__ == "__main__":
    main()
