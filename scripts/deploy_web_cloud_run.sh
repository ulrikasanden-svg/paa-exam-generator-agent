#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT to your GCP project ID}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE_NAME="${CLOUD_RUN_SERVICE_NAME:-paa-exam-web-ui}"
WEB_SA_EMAIL="paa-exam-web-sa@${PROJECT_ID}.iam.gserviceaccount.com"
REPO_NAME="paa-exam-repo"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${SERVICE_NAME}:latest"

AGENT_ENGINE_RESOURCE_NAME="${AGENT_ENGINE_RESOURCE_NAME:-}"
if [[ -z "${AGENT_ENGINE_RESOURCE_NAME}" && -f "${ROOT_DIR}/deployment_metadata.json" ]]; then
  AGENT_ENGINE_RESOURCE_NAME="$(python3 -c "import json; print(json.load(open('${ROOT_DIR}/deployment_metadata.json'))['agent_engine_resource_name'])")"
fi

if [[ -z "${AGENT_ENGINE_RESOURCE_NAME}" ]]; then
  echo "ERROR: AGENT_ENGINE_RESOURCE_NAME is empty. Deploy Agent Engine first via scripts/deploy_agent_engine.py." >&2
  exit 1
fi

echo "==> 1. Ensuring Artifact Registry repository ${REPO_NAME} exists..."
if ! gcloud artifacts repositories describe "${REPO_NAME}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${REPO_NAME}" \
    --repository-format=docker \
    --location="${REGION}" \
    --project="${PROJECT_ID}" \
    --description="Docker images for PAA Exam Generator UI"
fi

echo "==> 2. Building FastAPI UI container via Cloud Build..."
cp "${ROOT_DIR}/web/Dockerfile" "${ROOT_DIR}/Dockerfile"
trap 'rm -f "${ROOT_DIR}/Dockerfile"' EXIT

gcloud builds submit "${ROOT_DIR}" \
  --tag="${IMAGE_URI}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}"

echo "==> 3. Deploying Cloud Run service ${SERVICE_NAME} (authenticated / private access)..."
gcloud run deploy "${SERVICE_NAME}" \
  --image="${IMAGE_URI}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --platform=managed \
  --service-account="${WEB_SA_EMAIL}" \
  --ingress=internal-and-cloud-load-balancing \
  --no-allow-unauthenticated \
  --memory=1Gi \
  --cpu=1 \
  --timeout=300 \
  --min-instances=0 \
  --max-instances=5 \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},AGENT_ENGINE_RESOURCE_NAME=${AGENT_ENGINE_RESOURCE_NAME},STORAGE_BACKEND=firestore,FIRESTORE_DATABASE=(default),ENABLE_CLOUD_TRACE_EXPORTER=true,WEB_OTEL_SERVICE_NAME=paa-exam-web-ui"

SERVICE_URL="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format="value(status.url)")"

INVOKER_USER="${INVOKER_USER_EMAIL:-$(gcloud config get-value account 2>/dev/null || true)}"
if [[ -n "${INVOKER_USER}" ]]; then
  echo "==> 4. Granting roles/run.invoker to ${INVOKER_USER}..."
  gcloud run services add-iam-policy-binding "${SERVICE_NAME}" \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --member="user:${INVOKER_USER}" \
    --role="roles/run.invoker" \
    --quiet >/dev/null
fi

echo "==> Cloud Run deployment complete!"
echo "    Service URL (authenticated): ${SERVICE_URL}"
echo "    To open locally in browser with IAM auth:"
echo "      gcloud run services proxy ${SERVICE_NAME} --project=${PROJECT_ID} --region=${REGION} --port=8080"
