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

## Release a code change

`release.py` releases the latest main on GitHub, whatever is checked out locally.
`--commit` picks another commit on main. Run it from the repository root.
`plan`, `verify` and `missed` are read-only.

```sh
python3 deploy/daily/release.py plan      # would main be released, and why
python3 deploy/daily/release.py missed    # fail if a daily change is overdue
python3 deploy/daily/release.py release   # build, check, switch, verify
python3 deploy/daily/release.py verify    # is the live job healthy
```

A release goes through these steps:

1. Skip if nothing in [inputs.txt](inputs.txt) changed since the deployed commit,
   or if the commit is older. Refuse a commit that lacks changes already deployed,
   such as the tip of an old merged branch. `inputs.txt` is also the list of files packaged into
   the image, so add new daily files there.
2. Build the commit with Cloud Build. The image gets a build ID tag and a
   `git-<sha>` tag, which ties commit, build and digest together.
3. Run check mode in a separate `mise-daily-candidate` job, using the config
   version the live job uses. It has no marker bucket, so it cannot claim a date.
   Confirm that the check ran this image and not one from an overlapping release.
4. Tag the old image `production-previous`, then change only the image on
   `mise-daily`. The job stays in send mode.
5. Verify the digest, commit, `production` tag, job settings and schedule.
   On any failure, restore the old image and tags, and verify them. Ctrl-C
   stops the release after the current step, with a rollback if needed. It has no
   effect during a rollback.

If a release dies partway, run `release` again. It finishes a switch that moved the
image but not the tag.

Releases are deferred from 07:00 to 08:59 Eastern and refused if the job is
paused or in check mode. The candidate check does not generate an outfit, so it
cannot catch a bad prompt.

## Releases from GitHub

The [release workflow](../../.github/workflows/release-daily.yml) runs the same
`release.py release` after `Tests` passes on main, for the commit that was tested.
The run page shows the commit, build ID and digest, or why nothing was released.
A failed release fails the run and links to its Google Cloud log.

**On/off switch.** Automatic releases need the repository variable
`DAILY_RELEASES` to be `on`. Turn them off before changing the config by hand.

```sh
gh variable set DAILY_RELEASES --body on   # or off
```

**By hand.** `gh workflow run release-daily.yml -f command=plan` works with the
switch off. `verify` and `release` work too. `release` takes the latest main, so
check that `Tests` passed on it.

**Deferred releases are not retried.** A merge between 07:00 and 08:59 Eastern shows
a warning on the run. Run `release` after 09:00, or let the next merge pick it up.
The check below fails that evening if neither happened.

**Avoid cancelling a run that is switching images.** GitHub kills it after 10
seconds, before a rollback can finish. The run then waits a minute and reports what
`verify` found. Run `release` again even if it says healthy, because Google Cloud may
still finish a change it had accepted.

### Set up access

The workflow logs in as `mise-releaser` with Workload Identity Federation: GitHub
vouches for the run and Google Cloud returns a short-lived login, so no key is
stored. Only this workflow on main is accepted.

1. Run `release.py release` by hand once. It creates `mise-daily-candidate`, and
   access is granted per job.
2. Run `bash deploy/daily/github-access.sh` as the project owner. It can be rerun.
   Then run the two `gh secret set` commands it prints. Keep both values as secrets,
   not variables: Actions logs are public and gcloud errors can contain them.
3. Wait a few minutes. Until Google Cloud applies the new access, the login fails with
   a 403 on `getAccessToken`. Then run the workflow by hand with `plan`, then
   `verify`. This proves only the login and the read permissions.
4. After the next change to a daily input, run it with `release` and wait for a run
   that says `Released`. A skipped run doesn't test the permissions to build and switch.
5. Set `DAILY_RELEASES` to `on` and watch the first automatic run.

`mise-releaser` can't delete images, or run `mise-daily` directly. It can still put
any image on that job, and that image can read the daily config and send email. So
whoever can push to main can too. Never let it act as the default compute account,
which can edit the whole project.

## Missed releases

The [missed-release check](../../.github/workflows/check-daily-release.yml) runs every
evening (23:17 UTC) and before dawn (09:47 UTC), ahead of the next email. It fails if a daily change reached main over 90
minutes ago and isn't fully live, whatever the cause: a deferred or failed release,
failed tests, `DAILY_RELEASES` being off, or a deliberate rollback. It never releases
anything. GitHub notifies whoever last edited its schedule, if their notification
settings allow it.

When it fails, look at the release runs first. If nothing is wrong there, run
`gh workflow run release-daily.yml -f command=release` outside the send window. After
a deliberate rollback, it keeps failing until the bad commit is reverted on main.

It has its own workflow, account and login pool, so it still works if the release
workflow is broken or disabled, and it can't change anything. GitHub turns off
schedules in public repositories after 60 days without activity.

To set up access, run `bash deploy/daily/checker-access.sh` as the project owner before
the workflow reaches main, or its first scheduled run fails at login. Once it is on
main, run `gh workflow run check-daily-release.yml`. It uses the same two GitHub
secrets.

## Rehearse a release and its failures

`rehearse.py` runs the real release code in Google Cloud on a separate
`mise-daily-rehearsal` job. Run it after changing `release.py`, outside the send
window, as the project owner. The releaser account can't create jobs.

```sh
python3 deploy/daily/rehearse.py run       # every demo, then clean up
python3 deploy/daily/rehearse.py cleanup   # after a run that stopped partway
```

It shows a missed release, a failed candidate check, a mismatch and a cancellation
that both roll back, and a successful release. It moves between the live image and
`production-previous`, so it builds nothing and needs both to exist. At the end it
confirms that `mise-daily` and its tags are as they were.

The rehearsal job is in send mode with the real config, because `release.py` requires
both. It can't send: nothing runs it, and without `DAILY_MARKERS_BUCKET` it crashes
before making an outfit. **Never add that variable to it or to the shared config.**

## Change the config or set up the job

`deploy.sh` leaves the live job in check mode, so use it only here.

1. Run `uv --project backend run --frozen python deploy/daily/config.py`.
   It publishes only the daily settings from the root .env. Record the version.
   Keep the feedback signing key in sync with Render. Disable obsolete versions
   after testing and check the six-version free allowance.
2. If there is no image yet, or the job is broken and needs a code fix, run
   `python3 deploy/daily/release.py build`. It needs no live job and prints the image tag.
3. Pause the scheduler. Run
   `bash deploy/daily/deploy.sh IMAGE_TAG SECRET_VERSION`, where `IMAGE_TAG` is a
   build ID or `git-<sha>` tag. It verifies reads and Gmail login without sending
   or running generation. Review Cloud Run execution logs. Never print secret values.
   If tagging fails, the job stays in check mode. Keep Scheduler paused,
   fix tag permissions or immutability, and rerun this step.
4. For initial setup only, `bash deploy/daily/schedule.sh` creates the paused
   trigger. The scheduler account needs roles/run.invoker on this job.
5. Verify no GitHub daily run is pending and disable that workflow before
   enabling delivery. Run `gcloud run jobs update mise-daily --args=send --region=us-east1 --project="$GCP_PROJECT"`
   and `gcloud scheduler jobs resume mise-daily --location=us-east1 --project="$GCP_PROJECT"`
   if paused. Then run `release.py verify`. Check the first morning in Cloud Run
   and Gmail. Scheduler success only confirms the trigger was accepted.

## Recovery

**Before going back to an older image, turn automatic releases off.** Otherwise the
next merge to main, even a docs-only one, releases the bad code again. Wait for
running and queued releases to finish. Turn them on again only once the bad commit is
reverted on main.

```sh
gh variable set DAILY_RELEASES --body off
gh run list --workflow release-daily.yml
```

**A bad release that passed its checks**, such as a poor prompt: revert the commit
on main and release that. To go back sooner, turn automatic releases off, then run
`python3 deploy/daily/release.py release --commit GOOD_SHA --force`. It rebuilds the
image if cleanup has deleted it. The next release from main replaces it. For commits
from before `inputs.txt` existed, use the `production-previous` commands below.

**`ROLLBACK INCOMPLETE`**: the message lists what is wrong. Turn automatic releases
off as above. Point the job at the
`production-previous` image, move the `production` tag to it, then run `verify`.

```sh
image="us-east1-docker.pkg.dev/$GCP_PROJECT/mise-daily/outfit"
gcloud run jobs update mise-daily --region=us-east1 --project="$GCP_PROJECT" --image="$image:production-previous"
gcloud artifacts docker tags add "$image:production-previous" "$image:production" --project="$GCP_PROJECT"
```

**Falling back to GitHub.** Pause Cloud Scheduler and wait for active executions to finish before
using the manual GitHub fallback. Only Cloud Run observes the date marker. Between 07:00 and
08:59 Eastern it claims the local date before generation. If execution fails
after claiming, automatic retries cannot send a duplicate. Check Gmail and
outfit history before any manual resend. An operator can remove that day's
marker if no message was sent. The runtime cannot delete markers.

Artifact Registry keeps the newest build and images whose tag starts with
`production`, including `production-previous`. Other images become eligible for
deletion after a day. Rebuild expired images from source.

## One manual delivery

To send outside the normal window, run this once from a Mac with the Google
Cloud CLI. This generates a real outfit and writes to outfit history. The
execution override expires at Eastern midnight and honors the same date marker.

```sh
gcloud run jobs execute mise-daily --region=us-east1 --project="$GCP_PROJECT" \
  --args="send-on,$(TZ=America/New_York date +%F)" --wait
```
