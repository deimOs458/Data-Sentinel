#!/usr/bin/env bash
# Deploy to Cloud Run: Gemini via Google Cloud, runtime secrets from Secret Manager.
set -euo pipefail
PROJECT=${PROJECT:?set PROJECT}
REGION=${REGION:-us-central1}
SVC=datasentinel-voice
: "${SNOWFLAKE_ACCOUNT:?}" "${SNOWFLAKE_USER:?}" "${SNOWFLAKE_PASSWORD:?}"
LLM_PROVIDER=${LLM_PROVIDER:-gemini}
GCP_LOCATION=${GCP_LOCATION:-global}
GEMINI_MODEL=${GEMINI_MODEL:-gemini-3.5-flash-lite}
GCS_UPLOAD_BUCKET=${GCS_UPLOAD_BUCKET:-sandbox-datasentinel-raw}
GCS_UPLOAD_PREFIX=${GCS_UPLOAD_PREFIX:-invoices/incoming}
gcloud config set project "$PROJECT"
gcloud services enable run.googleapis.com aiplatform.googleapis.com storage.googleapis.com secretmanager.googleapis.com cloudbuild.googleapis.com
printf '%s' "$SNOWFLAKE_PASSWORD" | gcloud secrets create snowflake-password --data-file=- 2>/dev/null \
  || printf '%s' "$SNOWFLAKE_PASSWORD" | gcloud secrets versions add snowflake-password --data-file=-
SA="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role=roles/aiplatform.user >/dev/null
gcloud secrets add-iam-policy-binding snowflake-password --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor >/dev/null
gcloud storage buckets add-iam-policy-binding "gs://$GCS_UPLOAD_BUCKET" \
  --member="serviceAccount:$SA" --role=roles/storage.objectCreator >/dev/null
gcloud run deploy "$SVC" --source . --region "$REGION" --no-allow-unauthenticated \
  --set-env-vars "DATA_BACKEND=snowflake,LLM_PROVIDER=$LLM_PROVIDER,GCP_PROJECT=$PROJECT,GCP_LOCATION=$GCP_LOCATION,GEMINI_MODEL=$GEMINI_MODEL,GCS_UPLOAD_BUCKET=$GCS_UPLOAD_BUCKET,GCS_UPLOAD_PREFIX=$GCS_UPLOAD_PREFIX,SNOWFLAKE_ACCOUNT=$SNOWFLAKE_ACCOUNT,SNOWFLAKE_USER=$SNOWFLAKE_USER" \
  --set-secrets "SNOWFLAKE_PASSWORD=snowflake-password:latest"
# Grant Cloud Run Invoker only to intended users or put IAP / enterprise SSO in front.
