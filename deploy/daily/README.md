# Daily outfit on Cloud Run

The mise-daily job runs in us-east1. Cloud Scheduler uses America/New_York at
07:30. The scheduler account can invoke this job. The runtime account can read
the daily config secret and create date markers in the private marker bucket.
The builder can read staged sources, write logs and push the image.

## Prerequisites

Export `GCP_PROJECT` with the target project ID and verify the active gcloud account.
These scripts assume an existing project with Cloud Build, Artifact Registry,
Cloud Run, Cloud Storage, Secret Manager and Cloud Scheduler enabled.

- Use the `mise-daily` Docker repository in us-east1. Apply `cleanup.json` as its
  cleanup policy. Give `mise-builder` read access to staged sources, write access
  to that repository and permission to write build logs.
- Give `mise-daily` Secret Accessor on `mise-daily-config` and Object Creator on
  the private bucket named `PROJECT_ID-daily-PROJECT_NUMBER`.
- Give `mise-scheduler` Run Invoker on the deployed job. The deployer must be
  allowed to use the respective service accounts and to create and update
  Artifact Registry tags. The repository must allow mutable tags.

## Rebuild from the repository root

1. Run `bash deploy/daily/build.sh`. It packages committed inputs from HEAD after
   checking that the branch contains the latest main. Record the successful Cloud Build ID. Docker runs remotely.
2. For a config change, run `uv --project backend run --frozen python deploy/daily/config.py`.
   It publishes only the daily settings from the root .env. Record the version.
   Keep the feedback signing key in sync with Render. Disable obsolete versions
   after testing and check the six-version free allowance.
3. Pause the scheduler before updating. Run
   `bash deploy/daily/deploy.sh BUILD_ID SECRET_VERSION`. This leaves the job
   in check mode. It verifies reads and Gmail login without sending or running
   generation. Review Cloud Run execution logs. Never print secret values.
   If tagging fails, the job stays in check mode. Keep Scheduler paused,
   fix tag permissions or immutability, and rerun step 3. Before enabling
   delivery, verify that the build ID and `production` tag share a digest
   with `gcloud artifacts docker images list us-east1-docker.pkg.dev/$GCP_PROJECT/mise-daily/outfit --include-tags`.
4. For initial setup only, `bash deploy/daily/schedule.sh` creates the paused
   trigger. The scheduler account needs roles/run.invoker on this job.
5. Verify no GitHub daily run is pending and disable that workflow before
   enabling delivery. Run `gcloud run jobs update mise-daily --args=send --region=us-east1 --project="$GCP_PROJECT"`
   and `gcloud scheduler jobs resume mise-daily --location=us-east1 --project="$GCP_PROJECT"`
   if paused. Check the first morning in Cloud Run and Gmail. Scheduler success
   only confirms the trigger was accepted.

## Recovery

Pause Cloud Scheduler and wait for active executions to finish before
using the manual GitHub fallback. Only Cloud Run observes the date marker. Between 07:00 and
08:59 Eastern it claims the local date before generation. If execution fails
after claiming, automatic retries cannot send a duplicate. Check Gmail and
outfit history before any manual resend. An operator can remove that day's
marker if no message was sent. The runtime cannot delete markers.

Artifact Registry keeps the newest build and the image tagged production.
The deploy script moves that tag after a successful check. Other images become
eligible for deletion after a day. Rebuild expired images from source.

## One manual delivery

To send outside the normal window, run this once from a Mac with the Google
Cloud CLI. This generates a real outfit and writes to outfit history. The
execution override expires at Eastern midnight and honors the same date marker.

```sh
gcloud run jobs execute mise-daily --region=us-east1 --project="$GCP_PROJECT" \
  --args="send-on,$(TZ=America/New_York date +%F)" --wait
```
