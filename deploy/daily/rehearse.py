"""Rehearse a release and its failures on a separate job in real Google Cloud.

    python deploy/daily/rehearse.py run       # set up, run every demo, clean up
    python deploy/daily/rehearse.py cleanup   # after a run that stopped partway

Runs release.py itself, moving a rehearsal job between the two images production
already has, so nothing is built. Run it as the project owner.

No email can be sent. release.py insists on send mode and the real config, but this
job has no schedule, is never executed (only its candidate is, in check mode), and
has no marker bucket, so jobs/cloud_daily.py would crash before making an outfit.
"""

import argparse
import os
import signal
from contextlib import contextmanager
from unittest import mock

import release

JOB = "mise-daily-rehearsal"
# cleanup.json protects tags starting with "production", so cleanup can't delete
# the old image halfway through.
TAG = "production-rehearsal"


class RehearsalError(Exception):
    """A demo did not end the way it should."""


def rehearsal_tags(images):
    return [tag for tags in images.values() for tag in tags if tag.startswith(TAG)]


def production(live):
    """Everything a rehearsal must leave alone."""
    images = release.registry(live)
    kept = {
        digest: sorted(tag for tag in tags if not tag.startswith(TAG))
        for digest, tags in images.items()
    }
    return release.describe_job(live), kept


def set_up(live, target):
    """Put the rehearsal job on production's previous image. Returns both releases."""
    spec, images = release.describe_job(live), release.registry(live)
    new = release.live_digest(spec, images)
    old = release.digest_for(images, live.previous_tag)
    old_sha, new_sha = (release.commit_for(images, digest) for digest in (old, new))
    unusable = "Needs a live and a previous image with different daily inputs"
    if not (old_sha and new_sha):
        raise RehearsalError(unusable)
    # Fetches first: GitHub may have released a commit this clone doesn't have.
    release.resolve_commit(new_sha)
    if release.skip_reason(old_sha, new_sha):
        raise RehearsalError(unusable)
    release.gcloud(
        target,
        *("run", "jobs", "deploy", target.job, f"--region={release.REGION}"),
        f"--image={target.image}@{old}",
        f"--service-account=mise-daily@{target.project}.iam.gserviceaccount.com",
        f"--set-secrets=/secrets/daily/config={release.SECRET}:"
        f"{release.secret_version(spec)}",
        "--clear-env-vars",  # No marker bucket, so it can't send.
        *("--tasks=1", "--max-retries=0", "--task-timeout=300s"),
        *("--cpu=1", "--memory=1Gi", "--args=send"),
    )
    if release.container(release.describe_job(target)).get("env"):
        raise RehearsalError(f"{target.job} has environment variables, expected none")
    release.set_tag(target, old, target.tag)
    return (old, old_sha), (new, new_sha)


# --- faults ------------------------------------------------------------------


@contextmanager
def candidate_fails():
    """The candidate really runs, and exits with an error on an unknown argument."""
    real = release.gcloud

    def gcloud(target, *args, **kwargs):
        args = ["--args=fail-on-purpose" if a == "--args=check" else a for a in args]
        return real(target, *args, **kwargs)

    with mock.patch.object(release, "gcloud", gcloud):
        yield


@contextmanager
def tag_stays_behind(new):
    """The job gets the new image, but the production tag never moves."""
    real = release.set_tag

    def set_tag(target, digest, tag):
        if (digest, tag) != (new, target.tag):
            real(target, digest, tag)

    with mock.patch.object(release, "set_tag", set_tag):
        yield


@contextmanager
def cancelled_after_switching(new):
    """A stop signal arrives once both the job and the tag have moved."""
    real = release.set_tag

    def set_tag(target, digest, tag):
        real(target, digest, tag)
        if (digest, tag) == (new, target.tag):
            os.kill(os.getpid(), signal.SIGTERM)

    with mock.patch.object(release, "set_tag", set_tag):
        yield


# --- demos -------------------------------------------------------------------


def expect_failure(action, *phrases):
    try:
        result = action()
    except release.ReleaseError as error:
        if all(phrase in str(error) for phrase in phrases):
            return str(error)
        raise RehearsalError(f"Failed for another reason: {error}") from error
    raise RehearsalError(f"Expected a failure, but got: {result}")


def expect_on(target, image, settings):
    problems = release.image_problems(target, *image, settings)
    if problems:
        raise RehearsalError("; ".join(problems))


def run_demos(target, old, new):
    digest, sha = new
    settings = release.without_image(release.describe_job(target))

    def attempt_release():
        return release.release(target, sha)

    def passed(name, detail):
        print(f"\nPASS {name}\n     {detail}\n", flush=True)

    with candidate_fails():
        detail = expect_failure(attempt_release, "Candidate check failed", "unchanged")
    expect_on(target, old, settings)
    passed("failed candidate check leaves the job alone", detail)

    with tag_stays_behind(digest):
        detail = expect_failure(attempt_release, "Rolled back", "tag does not point")
    expect_on(target, old, settings)
    passed("mismatch after switching is rolled back", detail)

    with cancelled_after_switching(digest):
        detail = expect_failure(attempt_release, "Rolled back", "stopped by SIGTERM")
    expect_on(target, old, settings)
    passed("cancelled release is rolled back", detail)

    if (result := attempt_release()) != "released":
        raise RehearsalError(f"The final release was {result}")
    expect_on(target, new, settings)
    passed("release succeeds", f"{target.job} runs {digest}")


def clean_up(target):
    """Delete the rehearsal's jobs and tags. Never images: production uses them."""
    jobs = release.gcloud_json(
        target, "run", "jobs", "list", f"--region={release.REGION}"
    )
    names = {job["metadata"]["name"] for job in jobs}
    for job in (target.job, target.candidate):
        if job in names:
            release.gcloud(
                target, "run", "jobs", "delete", job, f"--region={release.REGION}"
            )
    for tag in rehearsal_tags(release.registry(target)):
        release.gcloud(
            target, "artifacts", "docker", "tags", "delete", f"{target.image}:{tag}"
        )
    print("Deleted the rehearsal jobs and tags")


def check_production(live, before):
    if production(live) != before:
        raise RehearsalError(
            f"PRODUCTION CHANGED. Unless a real release ran meanwhile, the rehearsal "
            f"did it. {release.production_state(live)}"
        )
    print("Production is exactly as it was")


def rehearse(live, target):
    if release.in_send_window():
        raise RehearsalError("Releases are deferred until 09:00 Eastern. Try then.")
    before = production(live)
    problems = []
    try:
        old, new = set_up(live, target)
        run_demos(target, old, new)
        clean_up(target)
    except (Exception, KeyboardInterrupt) as error:
        # Leaves the rehearsal job to be looked at.
        problems.append(str(error) or type(error).__name__)
    # Always compare, and report it next to a demo's failure, not instead of it.
    problems += release.attempt(check_production, live, before)
    if problems:
        raise RehearsalError("\n".join(problems))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["run", "cleanup"])
    args = parser.parse_args(argv)
    project = os.environ.get("GCP_PROJECT")
    if not project:
        raise SystemExit("Set GCP_PROJECT to the deployment project ID")
    target = release.Target(project, JOB, TAG)
    try:
        if args.command == "run":
            rehearse(release.Target(project), target)
        else:
            clean_up(target)
    except (RehearsalError, release.ReleaseError) as error:
        raise SystemExit(f"FAILED: {error}\nWhen done, run: rehearse.py cleanup")


if __name__ == "__main__":
    main()
