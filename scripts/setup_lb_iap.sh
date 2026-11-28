#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT to your GCP project ID}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE_NAME="${CLOUD_RUN_SERVICE_NAME:-paa-exam-web-ui}"
USER_EMAIL="${IAP_USER_EMAIL:-$(gcloud config get-value account 2>/dev/null || true)}"

IP_NAME="paa-exam-lb-ip"
NEG_NAME="paa-exam-web-neg"
BACKEND_NAME="paa-exam-web-backend"
URL_MAP_NAME="paa-exam-url-map"
SSL_CERT_NAME="paa-exam-ssl-cert"
HTTPS_PROXY_NAME="paa-exam-https-proxy"
FWD_RULE_NAME="paa-exam-https-rule"

echo "==> 1. Reserving global external static IP (${IP_NAME})..."
if ! gcloud compute addresses describe "${IP_NAME}" --global --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute addresses create "${IP_NAME}" \
    --ip-version=IPV4 \
    --global \
    --project="${PROJECT_ID}"
fi
LB_IP="$(gcloud compute addresses describe "${IP_NAME}" --global --project="${PROJECT_ID}" --format="value(address)")"
DOMAIN="${CUSTOM_DOMAIN:-paa-exam-${LB_IP//./-}.nip.io}"
echo "    Static IP: ${LB_IP}"
echo "    Hostname:  ${DOMAIN}"

echo "==> 2. Creating Serverless NEG (${NEG_NAME}) for Cloud Run service ${SERVICE_NAME}..."
if ! gcloud compute network-endpoint-groups describe "${NEG_NAME}" --region="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute network-endpoint-groups create "${NEG_NAME}" \
    --region="${REGION}" \
    --network-endpoint-type=serverless \
    --cloud-run-service="${SERVICE_NAME}" \
    --project="${PROJECT_ID}"
fi

echo "==> 3. Creating External Managed Backend Service (${BACKEND_NAME}) with IAP enabled..."
if ! gcloud compute backend-services describe "${BACKEND_NAME}" --global --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute backend-services create "${BACKEND_NAME}" \
    --load-balancing-scheme=EXTERNAL_MANAGED \
    --global \
    --iap=enabled \
    --project="${PROJECT_ID}"
else
  gcloud compute backend-services update "${BACKEND_NAME}" \
    --global \
    --iap=enabled \
    --project="${PROJECT_ID}"
fi

echo "==> 4. Attaching Serverless NEG to Backend Service..."
if ! gcloud compute backend-services describe "${BACKEND_NAME}" --global --project="${PROJECT_ID}" --format="value(backends[].group)" | grep -q "${NEG_NAME}"; then
  gcloud compute backend-services add-backend "${BACKEND_NAME}" \
    --global \
    --network-endpoint-group="${NEG_NAME}" \
    --network-endpoint-group-region="${REGION}" \
    --project="${PROJECT_ID}"
fi

echo "==> 5. Creating URL Map (${URL_MAP_NAME})..."
if ! gcloud compute url-maps describe "${URL_MAP_NAME}" --global --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute url-maps create "${URL_MAP_NAME}" \
    --default-service="${BACKEND_NAME}" \
    --global \
    --project="${PROJECT_ID}"
fi

echo "==> 6. Creating Google-managed SSL Certificate (${SSL_CERT_NAME}) for ${DOMAIN}..."
if ! gcloud compute ssl-certificates describe "${SSL_CERT_NAME}" --global --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute ssl-certificates create "${SSL_CERT_NAME}" \
    --domains="${DOMAIN}" \
    --global \
    --project="${PROJECT_ID}"
fi

echo "==> 7. Creating Target HTTPS Proxy (${HTTPS_PROXY_NAME})..."
if ! gcloud compute target-https-proxies describe "${HTTPS_PROXY_NAME}" --global --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute target-https-proxies create "${HTTPS_PROXY_NAME}" \
    --ssl-certificates="${SSL_CERT_NAME}" \
    --url-map="${URL_MAP_NAME}" \
    --global \
    --project="${PROJECT_ID}"
fi

echo "==> 8. Creating Global Forwarding Rule (${FWD_RULE_NAME}) on port 443..."
if ! gcloud compute forwarding-rules describe "${FWD_RULE_NAME}" --global --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute forwarding-rules create "${FWD_RULE_NAME}" \
    --load-balancing-scheme=EXTERNAL_MANAGED \
    --network-tier=PREMIUM \
    --address="${IP_NAME}" \
    --target-https-proxy="${HTTPS_PROXY_NAME}" \
    --global \
    --ports=443 \
    --project="${PROJECT_ID}"
fi

echo "==> 9. Binding IAM permissions for IAP Service Agent and User Access..."
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format="value(projectNumber)")"
IAP_SA="service-${PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com"

# Trigger IAP service identity creation if not yet present
gcloud services enable iap.googleapis.com --project="${PROJECT_ID}" >/dev/null

# Allow IAP service agent to invoke private Cloud Run service
gcloud run services add-iam-policy-binding "${SERVICE_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --member="serviceAccount:${IAP_SA}" \
  --role="roles/run.invoker" \
  --quiet >/dev/null 2>&1 || echo "    Note: IAP service agent (${IAP_SA}) binding pending provisioning."

# Grant user IAP access on the backend service
gcloud iap web add-iam-policy-binding \
  --resource-type=backend-services \
  --service="${BACKEND_NAME}" \
  --member="user:${USER_EMAIL}" \
  --role="roles/iap.httpsResourceAccessor" \
  --project="${PROJECT_ID}" \
  --quiet

echo "==> External HTTPS Load Balancer + Serverless NEG + IAP configured!"
echo "    URL:      https://${DOMAIN}"
echo "    IP:       ${LB_IP}"
echo "    Check SSL certificate status (may take 10-20 min to become ACTIVE):"
echo "      gcloud compute ssl-certificates describe ${SSL_CERT_NAME} --global --project=${PROJECT_ID} --format='yaml(managed)'"
