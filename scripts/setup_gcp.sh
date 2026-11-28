#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT to your GCP project ID}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
BUCKET_NAME="${GCS_BUCKET_NAME:-${PROJECT_ID}-paa-exam-assets}"
AGENT_SA_NAME="paa-exam-agent-sa"
WEB_SA_NAME="paa-exam-web-sa"
AGENT_SA_EMAIL="${AGENT_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
WEB_SA_EMAIL="${WEB_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> Setting up GCP resources in project=${PROJECT_ID}, region=${REGION}"

echo "==> 1. Ensuring required APIs are enabled..."
gcloud services enable \
  aiplatform.googleapis.com \
  vectorsearch.googleapis.com \
  cloudtrace.googleapis.com \
  logging.googleapis.com \
  telemetry.googleapis.com \
  firestore.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  storage-api.googleapis.com \
  --project="${PROJECT_ID}"

echo "==> 2. Creating GCS bucket gs://${BUCKET_NAME} (for staging & PAA exam guide RAG corpus)..."
if ! gcloud storage buckets describe "gs://${BUCKET_NAME}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET_NAME}" \
    --project="${PROJECT_ID}" \
    --location="${REGION}" \
    --uniform-bucket-level-access
else
  echo "    Bucket gs://${BUCKET_NAME} already exists."
fi

echo "==> 3. Creating least-privilege service accounts..."
if ! gcloud iam service-accounts describe "${AGENT_SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${AGENT_SA_NAME}" \
    --project="${PROJECT_ID}" \
    --display-name="PAA Exam Generator Agent Engine SA"
fi

if ! gcloud iam service-accounts describe "${WEB_SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${WEB_SA_NAME}" \
    --project="${PROJECT_ID}" \
    --display-name="PAA Exam Generator FastAPI Cloud Run SA"
fi

echo "==> 4. Binding IAM roles for Agent Engine SA (${AGENT_SA_EMAIL})..."
for role in \
  roles/aiplatform.user \
  roles/vectorsearch.viewer \
  roles/cloudtrace.agent \
  roles/logging.logWriter \
  roles/monitoring.metricWriter \
  roles/storage.objectViewer; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${AGENT_SA_EMAIL}" \
    --role="${role}" \
    --quiet >/dev/null
done

echo "==> 5. Binding IAM roles for Web UI Cloud Run SA (${WEB_SA_EMAIL})..."
for role in \
  roles/aiplatform.user \
  roles/datastore.user \
  roles/cloudtrace.agent \
  roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${WEB_SA_EMAIL}" \
    --role="${role}" \
    --quiet >/dev/null
done

echo "==> 6. Granting Vertex AI Service Agents access to Cloud Trace, Logging, and GCS..."
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format="value(projectNumber)")"
RE_SA="service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com"
for role in \
  roles/cloudtrace.agent \
  roles/logging.logWriter \
  roles/storage.objectViewer; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${RE_SA}" \
    --role="${role}" \
    --quiet >/dev/null
done

# Ensure Vertex AI RAG Engine service identity can read the GCS corpus bucket (if already provisioned)
RAG_SA="service-${PROJECT_NUMBER}@gcp-sa-vertex-rag.iam.gserviceaccount.com"
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${RAG_SA}" \
  --role="roles/storage.objectViewer" \
  --quiet >/dev/null 2>&1 || echo "    Note: RAG service agent will be bound after first RAG corpus creation if not yet provisioned."

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${RE_SA}" \
  --role="roles/storage.objectAdmin" \
  --quiet >/dev/null

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${AGENT_SA_EMAIL}" \
  --role="roles/storage.objectViewer" \
  --quiet >/dev/null

echo "==> 7. Downloading official PAA exam guide PDF (if missing) & uploading corpus to gs://${BUCKET_NAME}/corpus/..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PDF_PATH="${ROOT_DIR}/data/professional_agentic_architect_exam_guide_english.pdf"
if [[ ! -f "${PDF_PATH}" ]]; then
  curl -fsSL -o "${PDF_PATH}" \
    "https://services.google.com/fh/files/misc/professional_agentic_architect_exam_guide_english.pdf"
fi
gcloud storage cp \
  "${PDF_PATH}" \
  "${ROOT_DIR}/data/paa_architecture_reference.md" \
  "gs://${BUCKET_NAME}/corpus/" \
  --project="${PROJECT_ID}"

echo "==> GCP base infrastructure setup complete."
echo "    GCS Bucket: gs://${BUCKET_NAME}"
echo "    Agent SA:   ${AGENT_SA_EMAIL}"
echo "    Web SA:     ${WEB_SA_EMAIL}"
