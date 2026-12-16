#!/bin/bash
set -euo pipefail
: "${GCP_PROJECT:?Set GCP_PROJECT to the deployment project ID}"
cd "$(dirname "$0")/../.."
git fetch origin main
if ! git merge-base --is-ancestor FETCH_HEAD HEAD; then
  echo "Update this branch with the latest origin/main before building." >&2
  exit 1
fi
# Never package untracked scripts, local edits, credentials or unrelated files.
if ! git diff --quiet HEAD -- backend/db backend/services backend/{.python-version,pyproject.toml,uv.lock,schemas.py,observability.py} jobs/{cloud_daily,daily_outfit}.py deploy/daily; then
  echo "Commit deployment inputs before building." >&2
  exit 1
fi
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git archive HEAD backend/{.python-version,pyproject.toml,uv.lock,schemas.py,observability.py} \
  'backend/db/*.py' 'backend/services/*.py' jobs/{cloud_daily,daily_outfit}.py \
  deploy/daily/Dockerfile | tar -x -C "$stage"
mv "$stage/deploy/daily/Dockerfile" "$stage/"
gcloud builds submit "$stage" --project="$GCP_PROJECT" --region=us-east1 \
  --service-account="projects/${GCP_PROJECT}/serviceAccounts/mise-builder@${GCP_PROJECT}.iam.gserviceaccount.com" \
  --substitutions="_PYTHON_VERSION=$(cat "$stage/backend/.python-version")" \
  --config=deploy/daily/build.yaml
