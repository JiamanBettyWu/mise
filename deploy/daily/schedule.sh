#!/bin/bash
# Provision while the Cloud Run job is still in check mode.
set -euo pipefail
: "${GCP_PROJECT:?Set GCP_PROJECT to the deployment project ID}"
gcloud scheduler jobs create http mise-daily --project="$GCP_PROJECT" --location=us-east1 \
  --schedule='30 7 * * *' --time-zone=America/New_York \
  --uri="https://run.googleapis.com/v2/projects/${GCP_PROJECT}/locations/us-east1/jobs/mise-daily:run" \
  --http-method=POST --headers=Content-Type=application/json --message-body='{}' \
  --oauth-service-account-email="mise-scheduler@${GCP_PROJECT}.iam.gserviceaccount.com" \
  --max-retry-attempts=0
gcloud scheduler jobs pause mise-daily --project="$GCP_PROJECT" --location=us-east1
