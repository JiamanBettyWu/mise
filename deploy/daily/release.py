"""Release the daily email image: build, check a candidate, switch, verify, roll back.

    python deploy/daily/release.py plan      # what would happen, read-only
    python deploy/daily/release.py verify    # is the live job healthy, read-only
    python deploy/daily/release.py missed    # fail if a change is overdue, read-only
    python deploy/daily/release.py release   # do it
    python deploy/daily/release.py build     # only build, for setting up the job

Commands use the latest commit on GitHub's main unless given --commit.

The live job is only ever changed by swapping its image, so it stays in send
mode throughout. Candidates are checked in a separate job. Standard library
only, so CI can run this without installing the backend.
"""

import argparse
import copy
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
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
# Tests, then a release that may run for its full 60 minutes or wait in the queue.
MISSED_AFTER_S = 90 * 60
CONSOLE = "https://console.cloud.google.com"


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


def report(text, result=None, stream=None):
    """Print, and in GitHub Actions also add to the run page and set `result`."""
    print(text, file=stream, flush=True)
    summary, output = (
        os.environ.get(name) for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT")
    )
    if summary:
        with open(summary, "a") as file:
            file.write(f"{text}\n\n")
    if result and output:
        with open(output, "a") as file:
            file.write(f"result={result}\n")


def build_log(build_id):
    # No project in the link: Actions logs are public and it isn't.
    return f"{CONSOLE}/cloud-build/builds;region={REGION}/{build_id}"


def run(*args, ok=(0,), timeout=None):
    """Run a command quietly. Its output appears only if it fails."""
    # Its own session, so Ctrl-C reaches this script and not the command. Then
    # nothing but this function decides when a command is cut short.
    process = subprocess.Popen(
        args,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    name = " ".join(args[:4])
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except BaseException as error:
        # The whole group: gcloud is a shell script that starts Python.
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        if isinstance(error, subprocess.TimeoutExpired):
            raise ReleaseError(f"{name} gave no answer in {timeout}s") from error
        raise
    if process.returncode not in ok:
        detail = (stderr or stdout).strip()[-2000:]
        raise ReleaseError(f"{name} failed: {detail}")
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


# --- git ---------------------------------------------------------------------


def git(*args, ok=(0,)):
    return run("git", *args, ok=ok)


INPUTS = "deploy/daily/inputs.txt"


def inputs(sha):
    """The packaging list as committed at `sha`, never the working copy."""
    shown = git("show", f"{sha}:{INPUTS}", ok=(0, 128))
    if shown.returncode:
        raise ReleaseError(
            f"{sha[:7]} predates {INPUTS}, so this tool can't build it. "
            "Nothing was changed."
        )
    return shown.stdout.split()


def daily_paths(sha):
    """What counts as a daily change. The list itself does: it sets what is packaged."""
    return (INPUTS, *inputs(sha))


def is_ancestor(older, newer):
    result = git("merge-base", "--is-ancestor", older, newer, ok=(0, 1))
    return result.returncode == 0


def resolve_commit(ref=None):
    """Full SHA of `ref`, or of the latest main on GitHub, not the local copy."""
    git("fetch", "--quiet", "origin", "main")
    sha = git("rev-parse", "--verify", f"{ref or 'FETCH_HEAD'}^{{commit}}")
    sha = sha.stdout.strip()
    if not is_ancestor(sha, "FETCH_HEAD"):
        raise ReleaseError(f"{sha[:7]} is not on origin/main. Nothing was changed.")
    return sha


def skip_reason(deployed, sha):
    """Why `sha` needs no release, or None if it does."""
    if deployed is None:
        return None  # No recorded commit to compare with, so release.
    if deployed == sha:
        return "already deployed"
    if git("cat-file", "-e", f"{deployed}^{{commit}}", ok=(0, 1, 128)).returncode:
        raise ReleaseError(
            f"This clone lacks the deployed commit {deployed[:7]}, so it can't tell "
            "which is newer. Fetch the full history. Nothing was changed."
        )
    if is_ancestor(sha, deployed):
        return f"older than the deployed {deployed[:7]}"
    if not is_ancestor(deployed, sha):
        # The tip of a merged branch is on main but can lack main's other work.
        raise ReleaseError(
            f"{sha[:7]} lacks changes in the deployed {deployed[:7]}. Release the "
            "latest main instead. Nothing was changed."
        )
    diff = git("diff", "--quiet", deployed, sha, "--", *daily_paths(sha), ok=(0, 1))
    return None if diff.returncode else f"no daily inputs changed since {deployed[:7]}"


def oldest_unreleased(deployed, sha):
    """The first daily change on main after `deployed`: its SHA and commit time."""
    # First parents only, so a merged branch counts from when it reached main.
    log = ("log", "--first-parent", "--format=%H %ct")
    found = git(*log, f"{deployed}..{sha}", "--", *daily_paths(sha)).stdout
    # Empty when `sha` is itself deployed and only its switch is unfinished.
    found = found or git(*log, "-1", sha).stdout
    commit, committed = found.splitlines()[-1].split()
    return commit, int(committed)


# --- Google Cloud ------------------------------------------------------------


def gcloud(target, *args, timeout=180):
    command = ("gcloud", *args, f"--project={target.project}", "--quiet")
    return run(*command, timeout=timeout).stdout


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


def build_for(target, images, digest):
    """The build ID tag, which is the one that is neither a commit nor a role."""
    # Not target.tag: a rehearsal shares its images with production.
    others = ("git-", Target.tag)
    ids = [tag for tag in images[digest] if not tag.startswith(others)]
    return ids[0] if ids else "not recorded"


def add_tag(target, digest, tag):
    gcloud(
        target,
        *("artifacts", "docker", "tags", "add"),
        *(f"{target.image}@{digest}", f"{target.image}:{tag}"),
    )


def set_tag(target, digest, tag):
    """Move a tag. gcloud deletes the old one first, so put it back on failure."""
    holder = None
    # If the lookup fails, still try the move: a rollback may depend on it.
    with suppress(ReleaseError):
        holder = digest_for(registry(target), tag)
    if holder == digest:
        return
    try:
        add_tag(target, digest, tag)
        return
    except ReleaseError as error:
        failure = error
    try:
        now = digest_for(registry(target), tag)
        if now == digest:
            return  # It worked, and only the answer got lost.
        if now is None and holder:
            add_tag(target, holder, tag)
    except ReleaseError as error:
        raise ReleaseError(
            f"{failure} The {tag} tag may now be missing, which leaves "
            f"{holder or 'its image'} unprotected from cleanup. Check it by hand. "
            f"{error}"
        ) from failure
    raise failure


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


def image_problems(target, digest, sha, settings):
    """Compare the job and tags with what a switch or rollback meant to leave."""
    spec, images = describe_job(target), registry(target)
    problems = []
    if live_digest(spec, images) != digest:
        problems.append(f"{target.job} does not run {digest}")
    if digest_for(images, target.tag) != digest:
        problems.append(f"the {target.tag} tag does not point to {digest}")
    if commit_for(images, digest) != sha:
        problems.append(f"{digest} is not tagged with commit {sha}")
    if without_image(spec) != settings:
        problems.append(f"{target.job} settings other than the image changed")
    return problems


@contextmanager
def signals_held():
    """Collect stop signals so they can be acted on between steps, not mid-step."""
    held = []

    def hold(number, _frame):
        held.append(signal.Signals(number).name)

    numbers = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    handlers = {number: signal.signal(number, hold) for number in numbers}
    try:
        yield held
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)


def stop_if_asked(held):
    if held:
        raise ReleaseError(f"stopped by {held[0]}")


def attempt(check, *args):
    """Run a check while handling a failure, turning its own error into a problem."""
    try:
        return check(*args) or []
    except Exception as error:
        return [str(error)]


def production_state(target):
    """One sentence on what is live, for error messages."""
    try:
        image = container(describe_job(target))["image"].rsplit("/", 1)[1]
        tagged = digest_for(registry(target), target.tag)
    except Exception as error:
        return f"Could not read what production runs: {error}"
    return f"{target.job} runs {image} and the {target.tag} tag points to {tagged}."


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
        git("archive", "-o", str(archive), sha, "--", *inputs(sha))
        source = Path(stage, "source")
        source.mkdir()
        run("tar", "-xf", str(archive), "-C", str(source))
        (source / "deploy/daily/Dockerfile").rename(source / "Dockerfile")
        python = (source / "backend/.python-version").read_text().strip()
        account = f"mise-builder@{target.project}.iam.gserviceaccount.com"
        submitted = gcloud_json(
            target,
            *("builds", "submit", str(source), "--async", f"--region={REGION}"),
            f"--config={source / 'deploy/daily/build.yaml'}",
            f"--service-account=projects/{target.project}/serviceAccounts/{account}",
            f"--substitutions=_PYTHON_VERSION={python},_GIT_SHA={sha}",
        )
    build_id = submitted["id"]
    log = build_log(build_id)
    report(f"Cloud Build {build_id} started for {sha[:7]}: {log}")
    deadline = time.monotonic() + BUILD_TIMEOUT_S
    while True:
        status = gcloud_json(
            target, "builds", "describe", build_id, f"--region={REGION}"
        )["status"]
        if status == "SUCCESS":
            break
        if status not in ("PENDING", "QUEUED", "WORKING"):
            raise ReleaseError(
                f"Build {build_id}: {status}. Production is unchanged. Log: {log}"
            )
        if time.monotonic() > deadline:
            raise ReleaseError(
                f"Build {build_id} timed out. Production is unchanged. Log: {log}"
            )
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
            timeout=600,  # Longer than the 300s the check itself may take.
        )
    except ReleaseError as error:
        raise ReleaseError(
            f"Candidate check failed. Production is unchanged. Log: {CONSOLE}/run/"
            f"jobs/details/{REGION}/{target.candidate}/executions {error}"
        ) from error
    # An overlapping release could have put its own image in the candidate job.
    runs = gcloud_json(
        target,
        *("run", "jobs", "executions", "list"),
        *(f"--job={target.candidate}", f"--region={REGION}"),
    )
    latest = max(runs, key=lambda run: run["metadata"]["creationTimestamp"])
    checked = container(latest["spec"]["template"]["spec"])["image"]
    passed = any(
        condition["type"] == "Completed" and condition["status"] == "True"
        for condition in latest["status"]["conditions"]
    )
    if not (passed and checked.endswith(f"@{digest}")):
        raise ReleaseError(
            f"The last candidate check was not a pass of {digest}. Another release "
            "may be running. Production is unchanged."
        )


def switch(target, digest, sha, old_digest, old_sha, settings):
    """Point production at `digest`, verify, and undo everything on any failure.

    Ctrl-C, a closed terminal or a cancelled CI run takes effect after the current
    step, and never during a rollback.
    """
    # Finishing an interrupted release: the live image is already the new one, so
    # it is no backup, and production-previous must keep the one it has.
    backup = old_digest if old_digest != digest else None
    with signals_held() as held:
        older_backup = digest_for(registry(target), target.previous_tag)
        try:
            if backup:
                set_tag(target, backup, target.previous_tag)
            stop_if_asked(held)
        except ReleaseError as error:
            warnings = restore_older_backup(target, older_backup)
            raise ReleaseError(
                f"Stopped before switching. The job and the {target.tag} tag are "
                f"unchanged. {' '.join([str(error), *warnings])}"
            ) from error
        try:
            set_image(target, digest)
            stop_if_asked(held)
            set_tag(target, digest, target.tag)
            stop_if_asked(held)
            problems = image_problems(target, digest, sha, settings)
            problems += delivery_problems(target, describe_job(target))
            if problems:
                raise ReleaseError("; ".join(problems))
            stop_if_asked(held)
        except Exception as error:
            reason = str(error) or type(error).__name__
            if not backup:
                message = (
                    f"Release failed with no other image to restore: {reason}. "
                    f"{production_state(target)} Once fixed, run release again to "
                    "finish."
                )
            else:
                # Printing fails if the terminal is gone. Roll back regardless.
                notice = "Release failed. Rolling back, Ctrl-C has no effect until done"
                attempt(lambda: print(notice, file=sys.stderr, flush=True))
                result = roll_back(target, backup, old_sha, settings, older_backup)
                message = f"{result} The release failed because: {reason}"
            raise ReleaseError(message) from error


def restore_older_backup(target, older_backup):
    """Give production-previous back to the image that had it before the release."""
    if not older_backup:
        return []
    return attempt(set_tag, target, older_backup, target.previous_tag)


def roll_back(target, backup, old_sha, settings, older_backup):
    """Restore the image and tags. Returns what happened, for the error message."""
    # Try both even if one fails, then judge by what production really is.
    failures = attempt(set_image, target, backup)
    failures += attempt(set_tag, target, backup, target.tag)
    problems = attempt(image_problems, target, backup, old_sha, settings)
    if problems:
        # production-previous stays on the backup: the manual steps need it there.
        return (
            f"ROLLBACK INCOMPLETE, fix by hand: {'; '.join(problems + failures)}. "
            f"{production_state(target)}"
        )
    # Neither of these undoes the rollback, so report them apart from its result.
    warnings = restore_older_backup(target, older_backup)
    if blocked := attempt(lambda: delivery_problems(target, describe_job(target))):
        warnings.append(f"Email may still not be sent: {'; '.join(blocked)}.")
    return " ".join([f"Rolled back to {backup} and verified it.", *warnings])


def next_step(target, sha, live, images):
    """The commit to release and, if it needs no release, why."""
    deployed = commit_for(images, live)
    reason = skip_reason(deployed, sha)
    if reason and digest_for(images, target.tag) != live:
        print(
            f"The {target.tag} tag is not on the live image. Finishing {deployed[:7]}"
        )
        return deployed, None
    return sha, reason


def release(target, ref=None, force=False):
    """Returns "released", "skipped" or "deferred". Raises ReleaseError on failure."""
    sha = resolve_commit(ref)
    spec, images = describe_job(target), registry(target)
    old_digest = live_digest(spec, images)
    if not force:
        sha, reason = next_step(target, sha, old_digest, images)
        if reason:
            report(f"Skipping {sha[:7]}: {reason}", "skipped")
            return "skipped"
    # A paused or check-mode job was left that way by someone. Don't build on it.
    if problems := delivery_problems(target, spec):
        raise ReleaseError(
            f"Production was unhealthy before the release, so nothing was changed: "
            f"{'; '.join(problems)}"
        )
    if in_send_window():
        report("Deferred: no releases from 07:00 to 08:59 Eastern", "deferred")
        return "deferred"
    if not old_digest:
        print("Warning: the live image is missing, so a failure can't be rolled back")
    digest = build(target, sha)
    # Read before switching: a failed lookup must not follow a good release.
    build_id = build_for(target, registry(target), digest)
    check_candidate(target, digest, secret_version(spec))
    # The build and check take minutes, so look again right before switching.
    if in_send_window():
        report("Deferred: the 07:00 to 08:59 Eastern send window opened", "deferred")
        return "deferred"
    if describe_job(target) != spec:
        raise ReleaseError(
            "The live job changed during this release. Left it as it is now."
        )
    if problems := delivery_problems(target, spec):
        raise ReleaseError(
            f"Production is unchanged. During the release: {'; '.join(problems)}"
        )
    old_sha = commit_for(images, old_digest)
    switch(target, digest, sha, old_digest, old_sha, without_image(spec))
    report(f"Released commit {sha}, build {build_id}, {digest}", "released")
    return "released"


def build_only(target, ref=None):
    """Build without needing a live job, for first setup or a broken job."""
    sha = resolve_commit(ref)
    print(f"Built {build(target, sha)}\nImage tag: git-{sha}")


def plan(target, ref=None):
    sha = resolve_commit(ref)
    images = registry(target)
    live = live_digest(describe_job(target), images)
    print(f"Deployed commit: {commit_for(images, live) or 'not recorded'}")
    sha, reason = next_step(target, sha, live, images)
    print(f"Would skip {sha[:7]}: {reason}" if reason else f"Would release {sha[:7]}")


def missed(target, now=None):
    """Fail if main has a daily change that should be live by now, whatever the cause."""
    main_sha = resolve_commit()
    images = registry(target)
    live = live_digest(describe_job(target), images)
    deployed = commit_for(images, live)
    if deployed is None:
        raise ReleaseError(
            f"Can't tell which commit {target.job} runs. Its image is missing from "
            "the registry or has no commit tag."
        )
    sha, reason = next_step(target, main_sha, live, images)
    if reason:
        report(f"Nothing missed. Main is {main_sha[:7]}: {reason}", "current")
        return
    first, committed = oldest_unreleased(deployed, sha)
    minutes = int((now or datetime.now().timestamp()) - committed) // 60
    if minutes * 60 < MISSED_AFTER_S:
        report(f"{first[:7]} is {minutes} min old, may still be releasing", "pending")
        return
    raise ReleaseError(
        f"Missed release: {first[:7]} reached main {minutes / 60:.1f} hours ago and "
        f"is not fully released. {target.job} runs {deployed[:7]}."
    )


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
    commands = ["plan", "verify", "missed", "release", "build"]
    parser.add_argument("command", choices=commands)
    parser.add_argument("--commit", help="commit on main, by default its latest")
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
    if args.command == "missed" and args.commit:
        raise SystemExit("missed always compares with the latest main")
    target = Target(project, args.job, args.tag)
    try:
        if args.command == "release":
            release(target, args.commit, args.force)
        elif args.command == "build":
            build_only(target, args.commit)
        elif args.command == "plan":
            plan(target, args.commit)
        elif args.command == "missed":
            missed(target)
        else:
            verify(target)
    except ReleaseError as error:
        report(f"FAILED: {error}", "failed", sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
