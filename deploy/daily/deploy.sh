#!/bin/bash
# Deploy in check mode. Sending requires an explicit cutover.
set -euo pipefail
: "${GCP_PROJECT:?Set GCP_PROJECT to the deployment project ID}"
: "${1:?Pass the Cloud Build ID}" "${2:?Pass the Secret Manager version}"
number=$(gcloud projects describe "$GCP_PROJECT" --format="value(projectNumber)")
gcloud run jobs deploy mise-daily --region=us-east1 --project="$GCP_PROJECT" \
  --image="us-east1-docker.pkg.dev/${GCP_PROJECT}/mise-daily/outfit:$1" \
  --service-account="mise-daily@${GCP_PROJECT}.iam.gserviceaccount.com" \
  --set-secrets="/secrets/daily/config=mise-daily-config:$2" \
  --set-env-vars="DAILY_MARKERS_BUCKET=${GCP_PROJECT}-daily-${number}" \
  --tasks=1 --max-retries=0 --task-timeout=300s --cpu=1 --memory=1Gi \
  --args=check --quiet
gcloud run jobs execute mise-daily --project="$GCP_PROJECT" --region=us-east1 --wait

# Keep the previous production image protected until the new check succeeds.
image="us-east1-docker.pkg.dev/${GCP_PROJECT}/mise-daily/outfit"
gcloud artifacts docker tags add "$image:$1" "$image:production" \
  --project="$GCP_PROJECT" --quiet
