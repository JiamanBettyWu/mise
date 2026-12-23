#!/bin/bash
# Let the missed-release check on main read the live job, without a stored key.
# Safe to rerun: it creates what is missing and updates the rest.
set -euo pipefail
: "${GCP_PROJECT:?Set GCP_PROJECT to the deployment project ID}"
region=us-east1
github_repo=JiamanBettyWu/mise
repo_id=1232408487 # Unlike the name, GitHub never gives this to another repository.
workflow="$github_repo/.github/workflows/check-daily-release.yml@refs/heads/main"
checker="mise-release-checker@$GCP_PROJECT.iam.gserviceaccount.com"
# Its own pool. mise-releaser trusts every login from this repository in the
# "github" pool, so a second workflow there could also change production.
pool=github-checks

g() { gcloud "$@" --project="$GCP_PROJECT" --quiet; }
exists() { g "$@" >/dev/null 2>&1; }

number=$(gcloud projects describe "$GCP_PROJECT" --format="value(projectNumber)")

if ! exists iam service-accounts describe "$checker"; then
  g iam service-accounts create mise-release-checker --display-name="Missed daily release check"
  sleep 10 # A new account can't be granted anything for a few seconds.
fi

# Read access to one job and one image repository, and nothing on the project.
g run jobs add-iam-policy-binding mise-daily --region="$region" \
  --member="serviceAccount:$checker" --role=roles/run.viewer >/dev/null
g artifacts repositories add-iam-policy-binding mise-daily --location="$region" \
  --member="serviceAccount:$checker" --role=roles/artifactregistry.reader >/dev/null

if ! exists iam workload-identity-pools describe "$pool" --location=global; then
  g iam workload-identity-pools create "$pool" --location=global --display-name="GitHub checks"
fi
action=create-oidc
if exists iam workload-identity-pools providers describe check-daily-release \
  --location=global --workload-identity-pool="$pool"; then action=update-oidc; fi
g iam workload-identity-pools providers "$action" check-daily-release \
  --location=global --workload-identity-pool="$pool" \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
  --attribute-condition="assertion.repository_id == '$repo_id' && assertion.ref == 'refs/heads/main' && assertion.workflow_ref == '$workflow'"
g iam service-accounts add-iam-policy-binding "$checker" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$number/locations/global/workloadIdentityPools/$pool/attribute.repository_id/$repo_id" >/dev/null

echo "Done. Wait a few minutes. Once the workflow is on main: gh workflow run check-daily-release.yml"
