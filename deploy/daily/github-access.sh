#!/bin/bash
# Let the release workflow on main log in to Google Cloud, without a stored key.
# Safe to rerun: it creates what is missing and updates the rest.
set -euo pipefail
: "${GCP_PROJECT:?Set GCP_PROJECT to the deployment project ID}"
region=us-east1
github_repo=JiamanBettyWu/mise
repo_id=1232408487 # Unlike the name, GitHub never gives this to another repository.
workflow="$github_repo/.github/workflows/release-daily.yml@refs/heads/main"
releaser="mise-releaser@$GCP_PROJECT.iam.gserviceaccount.com"
member="serviceAccount:$releaser"

g() { gcloud "$@" --project="$GCP_PROJECT" --quiet; }
exists() { g "$@" >/dev/null 2>&1; }

number=$(gcloud projects describe "$GCP_PROJECT" --format="value(projectNumber)")
for job in mise-daily mise-daily-candidate; do
  if ! exists run jobs describe "$job" --region="$region"; then
    # Access is granted per job, so the releaser can't create or touch others.
    echo "Can't find the $job job. Run release.py release once by hand first." >&2
    exit 1
  fi
done

g services enable sts.googleapis.com iamcredentials.googleapis.com

if ! exists iam service-accounts describe "$releaser"; then
  g iam service-accounts create mise-releaser --display-name="Daily email releases from GitHub"
  sleep 10 # A new account can't be granted anything for a few seconds.
fi

# Custom roles, because the built-in ones also allow deleting the live image or
# running mise-daily, which sends email.
role() {
  local action=create
  if exists iam roles describe "$1"; then action=update; fi
  g iam roles "$action" "$1" --title="$2" --permissions="$3" --stage=GA >/dev/null
}
role miseReleaser "Mise releaser: build and read" \
  cloudbuild.builds.create,cloudbuild.builds.get,cloudscheduler.jobs.get,resourcemanager.projects.get,run.executions.get,run.executions.list,run.operations.get,serviceusage.services.use,storage.buckets.list
role miseReleaserJobs "Mise releaser: update a job" run.jobs.get,run.jobs.update
# No artifactregistry.versions.delete. Moving a tag does need tags.delete.
role miseReleaserTags "Mise releaser: move image tags" \
  artifactregistry.dockerimages.get,artifactregistry.dockerimages.list,artifactregistry.packages.get,artifactregistry.repositories.downloadArtifacts,artifactregistry.repositories.get,artifactregistry.tags.create,artifactregistry.tags.delete,artifactregistry.tags.get,artifactregistry.tags.list,artifactregistry.tags.update,artifactregistry.versions.get,artifactregistry.versions.list

custom="projects/$GCP_PROJECT/roles"
gcloud projects add-iam-policy-binding "$GCP_PROJECT" --member="$member" \
  --role="$custom/miseReleaser" --condition=None --quiet >/dev/null
g artifacts repositories add-iam-policy-binding mise-daily --location="$region" \
  --member="$member" --role="$custom/miseReleaserTags" >/dev/null
for job in mise-daily mise-daily-candidate; do
  g run jobs add-iam-policy-binding "$job" --region="$region" \
    --member="$member" --role="$custom/miseReleaserJobs" >/dev/null
done
# Only the candidate may be run.
g run jobs add-iam-policy-binding mise-daily-candidate --region="$region" \
  --member="$member" --role=roles/run.invoker >/dev/null
# Upload build sources.
for storage_role in storage.objectCreator storage.legacyBucketReader; do
  g storage buckets add-iam-policy-binding "gs://${GCP_PROJECT}_cloudbuild" \
    --member="$member" --role="roles/$storage_role" >/dev/null
done
# Never the default compute account: it is a project editor.
for account in mise-builder mise-daily; do
  g iam service-accounts add-iam-policy-binding \
    "$account@$GCP_PROJECT.iam.gserviceaccount.com" \
    --member="$member" --role=roles/iam.serviceAccountUser >/dev/null
done

# Trust GitHub logins from this one workflow on main, and nothing else on GitHub.
if ! exists iam workload-identity-pools describe github --location=global; then
  g iam workload-identity-pools create github --location=global --display-name=GitHub
fi
action=create-oidc
if exists iam workload-identity-pools providers describe release-daily \
  --location=global --workload-identity-pool=github; then action=update-oidc; fi
g iam workload-identity-pools providers "$action" release-daily \
  --location=global --workload-identity-pool=github \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
  --attribute-condition="assertion.repository_id == '$repo_id' && assertion.ref == 'refs/heads/main' && assertion.workflow_ref == '$workflow'"
g iam service-accounts add-iam-policy-binding "$releaser" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$number/locations/global/workloadIdentityPools/github/attribute.repository_id/$repo_id" >/dev/null

echo "Done. Now give GitHub the project, as secrets so public logs hide it:"
echo "  gh secret set GCP_PROJECT --body $GCP_PROJECT"
echo "  gh secret set GCP_PROJECT_NUMBER --body $number"
