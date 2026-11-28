#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT to your GCP project ID}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"

gcloud compute forwarding-rules delete paa-exam-https-rule --global --project="${PROJECT_ID}" --quiet 2>/dev/null || true
gcloud compute target-https-proxies delete paa-exam-https-proxy --global --project="${PROJECT_ID}" --quiet 2>/dev/null || true
gcloud compute ssl-certificates delete paa-exam-ssl-cert --global --project="${PROJECT_ID}" --quiet 2>/dev/null || true
gcloud compute url-maps delete paa-exam-url-map --global --project="${PROJECT_ID}" --quiet 2>/dev/null || true
gcloud compute backend-services delete paa-exam-web-backend --global --project="${PROJECT_ID}" --quiet 2>/dev/null || true
gcloud compute network-endpoint-groups delete paa-exam-web-neg --region="${REGION}" --project="${PROJECT_ID}" --quiet 2>/dev/null || true
gcloud compute addresses delete paa-exam-lb-ip --global --project="${PROJECT_ID}" --quiet 2>/dev/null || true

echo "Load balancer resources cleanup complete."
