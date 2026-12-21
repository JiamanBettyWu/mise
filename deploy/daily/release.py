"""Release the daily email image: build, check a candidate, switch, verify, roll back.

    python deploy/daily/release.py plan      # what would happen, read-only
    python deploy/daily/release.py verify    # is the live job healthy, read-only
    python deploy/daily/release.py release   # do it

The live job is only ever changed by swapping its image, so it stays in send
mode throughout. Candidates are checked in a separate job. Standard library
only, so CI can run this without installing the backend.
"""

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
REGION = "us-east1"
SECRET = "mise-daily-config"
TRIGGER = "mise-daily"  # Rehearsals check this one too, so they need no trigger.
SCHEDULE = ("30 7 * * *", "America/New_York")
BUILD_TIMEOUT_S = 15 * 60


class ReleaseError(Exception):
    """The release failed. The message says what state production is in."""


@dataclass(frozen=True)
class Target:
    """What to release to. A rehearsal passes its own job and production tag."""

    project: str
    job: str = "mise-daily"
    tag: str = "production"

    @property
    def candidate(self):
        return f"{self.job}-candidate"

    @property
    def previous_tag(self):
        # cleanup.json keeps every tag starting with "production".
        return f"{self.tag}-previous"

    @property
    def image(self):
        return f"{REGION}-docker.pkg.dev/{self.project}/mise-daily/outfit"


def run(*args, ok=(0,)):
    """Run a command quietly. Its output appears only if it fails."""
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if result.returncode not in ok:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        raise ReleaseError(f"{' '.join(args[:4])} failed: {detail}")
    return result


# --- git ---------------------------------------------------------------------


def git(*args, ok=(0,)):
    return run("git", *args, ok=ok)


INPUTS = "deploy/daily/inputs.txt"


def inputs():
    return (ROOT / INPUTS).read_text().split()


def is_ancestor(older, newer):
    result = git("merge-base", "--is-ancestor", older, newer, ok=(0, 1))
    return result.returncode == 0


def resolve_commit(ref):
    """Full SHA of a commit that is on main. Unmerged code is never released."""
    git("fetch", "--quiet", "origin", "main")
    sha = git("rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()
    if not is_ancestor(sha, "FETCH_HEAD"):
        raise ReleaseError(f"{sha[:7]} is not on origin/main. Nothing was changed.")
    return sha


def skip_reason(deployed, sha):
    """Why `sha` needs no release, or None if it does."""
    if deployed is None:
        return None  # No recorded commit to compare with, so release.
    if deployed == sha:
        return "already deployed"
    # rc 0 = this clone has the commit. It won't after a rewritten branch.
    if git("cat-file", "-e", f"{deployed}^{{commit}}", ok=(0, 1, 128)).returncode:
        return None
    if is_ancestor(sha, deployed):
        return f"older than the deployed {deployed[:7]}"
    # The list itself counts: adding a file to it changes what gets packaged.
    paths = (INPUTS, *inputs())
    diff = git("diff", "--quiet", deployed, sha, "--", *paths, ok=(0, 1))
    return None if diff.returncode else f"no daily inputs changed since {deployed[:7]}"


# --- Google Cloud ------------------------------------------------------------


def gcloud(target, *args):
    return run("gcloud", *args, f"--project={target.project}", "--quiet").stdout


def gcloud_json(target, *args):
    return json.loads(gcloud(target, *args, "--format=json"))


def registry(target):
    """Every image digest in the registry with its tags."""
    rows = gcloud_json(
        target, "artifacts", "docker", "images", "list", target.image, "--include-tags"
    )
    images = {}
    for row in rows:
        tags = row.get("tags") or []
        images[row["version"]] = tags.split(",") if isinstance(tags, str) else tags
    return images


def digest_for(images, tag):
    return next((digest for digest, tags in images.items() if tag in tags), None)


def commit_for(images, digest):
    shas = [t[4:] for t in images.get(digest, []) if t.startswith("git-")]
    if len(shas) > 1:
        raise ReleaseError(f"{digest} is tagged with several commits: {shas}")
    return shas[0] if shas else None


def set_tag(target, digest, tag):
    gcloud(
        target,
        *("artifacts", "docker", "tags", "add"),
        *(f"{target.image}@{digest}", f"{target.image}:{tag}"),
    )


def describe_job(target):
    """The job's task spec: image, args, env, secrets, limits, service account."""
    job = gcloud_json(
        target, "run", "jobs", "describe", target.job, f"--region={REGION}"
    )
    return job["spec"]["template"]["spec"]["template"]["spec"]


def container(spec):
    return spec["containers"][0]


def without_image(spec):
    spec = copy.deepcopy(spec)
    container(spec).pop("image")
    return spec


def live_digest(spec, images):
    """Digest the job runs, or None if the registry no longer has that image."""
    ref = container(spec)["image"]
    if "@" in ref:
        digest = ref.split("@")[1]
        return digest if digest in images else None
    return digest_for(images, ref.rsplit(":", 1)[1])


def secret_version(spec):
    """Config version the live job mounts, so the candidate is checked with it."""
    mounted = {mount["name"] for mount in container(spec)["volumeMounts"]}
    for volume in spec["volumes"]:
        secret = volume.get("secret", {})
        if volume["name"] in mounted and secret.get("secretName") == SECRET:
            return secret["items"][0]["key"]
    raise ReleaseError(f"The live job does not mount {SECRET}. Nothing was changed.")


def set_image(target, digest):
    gcloud(
        target,
        *("run", "jobs", "update", target.job, f"--region={REGION}"),
        f"--image={target.image}@{digest}",
    )


# --- release steps -----------------------------------------------------------


def delivery_problems(target, spec):
    """Reasons the next morning's email would not be sent."""
    problems = []
    if container(spec).get("args") != ["send"]:
        problems.append(f"{target.job} is not in send mode")
    trigger = gcloud_json(
        target, "scheduler", "jobs", "describe", TRIGGER, f"--location={REGION}"
    )
    if trigger["state"] != "ENABLED":
        problems.append(f"Scheduler is {trigger['state']}")
    if (trigger["schedule"], trigger["timeZone"]) != SCHEDULE:
        problems.append(
            f"Scheduler runs at {trigger['schedule']} {trigger['timeZone']}"
        )
    return problems


def release_problems(target, digest, sha, settings):
    """Compare production with what a release or rollback meant to leave behind."""
    spec, images = describe_job(target), registry(target)
    problems = delivery_problems(target, spec)
    if live_digest(spec, images) != digest:
        problems.append(f"{target.job} does not run {digest}")
    if digest_for(images, target.tag) != digest:
        problems.append(f"the {target.tag} tag does not point to {digest}")
    if commit_for(images, digest) != sha:
        problems.append(f"{digest} is not tagged with commit {sha}")
    if without_image(spec) != settings:
        problems.append(f"{target.job} settings other than the image changed")
    return problems


def in_send_window(now=None):
    """The hours when the scheduled job may send (see jobs/cloud_daily.py)."""
    now = now or datetime.now(ZoneInfo(SCHEDULE[1]))
    return 7 <= now.hour < 9


def build(target, sha):
    """Build exactly the committed inputs at `sha` and return the image digest."""
    tag = f"git-{sha}"
    if existing := digest_for(registry(target), tag):
        print(f"Reusing the image already built from {sha[:7]}")
        return existing
    with tempfile.TemporaryDirectory() as stage:
        archive = Path(stage, "source.tar")
        git("archive", "-o", str(archive), sha, "--", *inputs())
        source = Path(stage, "source")
        source.mkdir()
        run("tar", "-xf", str(archive), "-C", str(source))
        (source / "deploy/daily/Dockerfile").rename(source / "Dockerfile")
        python = (source / "backend/.python-version").read_text().strip()
        account = f"mise-builder@{target.project}.iam.gserviceaccount.com"
        submitted = gcloud_json(
            target,
            *("builds", "submit", str(source), "--async", f"--region={REGION}"),
            f"--config={ROOT / 'deploy/daily/build.yaml'}",
            f"--service-account=projects/{target.project}/serviceAccounts/{account}",
            f"--substitutions=_PYTHON_VERSION={python},_GIT_SHA={sha}",
        )
    build_id = submitted["id"]
    print(f"Cloud Build {build_id} started for {sha[:7]}")
    deadline = time.monotonic() + BUILD_TIMEOUT_S
    while True:
        status = gcloud_json(
            target, "builds", "describe", build_id, f"--region={REGION}"
        )["status"]
        if status == "SUCCESS":
            break
        if status not in ("PENDING", "QUEUED", "WORKING"):
            raise ReleaseError(f"Build {build_id}: {status}. Production is unchanged.")
        if time.monotonic() > deadline:
            raise ReleaseError(f"Build {build_id} timed out. Production is unchanged.")
        time.sleep(5)
    images = registry(target)
    digest = digest_for(images, tag)
    if digest is None or build_id not in images[digest]:
        raise ReleaseError(
            f"Build {build_id} did not tag its image. Production is unchanged."
        )
    return digest


def check_candidate(target, digest, version):
    """Run check mode in its own job. With no marker bucket it can't claim a date."""
    gcloud(
        target,
        *("run", "jobs", "deploy", target.candidate, f"--region={REGION}"),
        f"--image={target.image}@{digest}",
        f"--service-account=mise-daily@{target.project}.iam.gserviceaccount.com",
        f"--set-secrets=/secrets/daily/config={SECRET}:{version}",
        *("--tasks=1", "--max-retries=0", "--task-timeout=300s"),
        *("--cpu=1", "--memory=1Gi", "--args=check"),
    )
    try:
        gcloud(
            target,
            *("run", "jobs", "execute", target.candidate),
            *(f"--region={REGION}", "--wait"),
        )
    except ReleaseError as error:
        raise ReleaseError(
            f"Candidate check failed. Production is unchanged. {error}"
        ) from error


def switch(target, digest, sha, old_digest, old_sha, settings):
    """Point production at `digest`, verify, and undo everything on any failure."""
    if old_digest:
        set_tag(target, old_digest, target.previous_tag)
    try:
        set_image(target, digest)
        set_tag(target, digest, target.tag)
        if problems := release_problems(target, digest, sha, settings):
            raise ReleaseError("; ".join(problems))
    # BaseException so Ctrl-C between the two updates also rolls back.
    except BaseException as error:
        reason = str(error) or type(error).__name__
        if not old_digest:
            raise ReleaseError(
                f"Release failed and there is no previous image to restore: {reason}"
            ) from error
        try:
            set_image(target, old_digest)
            set_tag(target, old_digest, target.tag)
            problems = release_problems(target, old_digest, old_sha, settings)
        except Exception as rollback_error:
            problems = [str(rollback_error)]
        if problems:
            raise ReleaseError(
                f"ROLLBACK INCOMPLETE, fix by hand: {'; '.join(problems)}. "
                f"The release failed because: {reason}"
            ) from error
        raise ReleaseError(
            f"Rolled back to {old_digest} and verified it. "
            f"The release failed because: {reason}"
        ) from error


def release(target, ref="HEAD", force=False):
    """Returns "released", "skipped" or "deferred". Raises ReleaseError on failure."""
    sha = resolve_commit(ref)
    spec, images = describe_job(target), registry(target)
    old_digest = live_digest(spec, images)
    old_sha = commit_for(images, old_digest)
    reason = skip_reason(old_sha, sha)
    if reason and not force:
        print(f"Skipping {sha[:7]}: {reason}")
        return "skipped"
    # A paused or check-mode job was left that way by someone. Don't build on it.
    if problems := delivery_problems(target, spec):
        raise ReleaseError(
            f"Production was unhealthy before the release, so nothing was changed: "
            f"{'; '.join(problems)}"
        )
    if in_send_window():
        print("Deferred: no releases from 07:00 to 08:59 Eastern")
        return "deferred"
    if not old_digest:
        print("Warning: the live image is missing, so a failure can't be rolled back")
    digest = build(target, sha)
    check_candidate(target, digest, secret_version(spec))
    # The build and check take minutes, so look again right before switching.
    if in_send_window():
        print("Deferred: the 07:00 to 08:59 Eastern send window opened")
        return "deferred"
    if describe_job(target) != spec:
        raise ReleaseError(
            "The live job changed during this release. Left it as it is now."
        )
    switch(target, digest, sha, old_digest, old_sha, without_image(spec))
    print(f"Released {sha[:7]} as {digest}")
    return "released"


def plan(target, ref="HEAD"):
    sha = resolve_commit(ref)
    images = registry(target)
    deployed = commit_for(images, live_digest(describe_job(target), images))
    reason = skip_reason(deployed, sha)
    print(f"Deployed commit: {deployed or 'not recorded'}")
    print(f"Would skip {sha[:7]}: {reason}" if reason else f"Would release {sha[:7]}")


def verify(target):
    """Health of the live job as it is, whichever commit it runs."""
    spec, images = describe_job(target), registry(target)
    problems = delivery_problems(target, spec)
    digest = live_digest(spec, images)
    if digest is None:
        problems.append(f"{target.job}'s image is missing from the registry")
    elif digest_for(images, target.tag) != digest:
        problems.append(f"the {target.tag} tag does not point to the live image")
    if problems:
        raise ReleaseError("; ".join(problems))
    print(f"{target.job} is healthy: {digest}")
    print(f"Deployed commit: {commit_for(images, digest) or 'not recorded'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["plan", "verify", "release"])
    parser.add_argument("--commit", default="HEAD", help="commit on main")
    parser.add_argument(
        "--force", action="store_true", help="release even if older or unchanged"
    )
    parser.add_argument("--job", default=Target.job)
    parser.add_argument("--tag", default=Target.tag)
    args = parser.parse_args(argv)
    project = os.environ.get("GCP_PROJECT")
    if not project:
        raise SystemExit("Set GCP_PROJECT to the deployment project ID")
    if (args.job == Target.job) != (args.tag == Target.tag):
        raise SystemExit("A rehearsal needs both its own --job and its own --tag")
    target = Target(project, args.job, args.tag)
    try:
        if args.command == "release":
            release(target, args.commit, args.force)
        elif args.command == "plan":
            plan(target, args.commit)
        else:
            verify(target)
    except ReleaseError as error:
        raise SystemExit(f"FAILED: {error}")


if __name__ == "__main__":
    main()
