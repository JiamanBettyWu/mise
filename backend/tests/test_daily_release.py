"""Offline tests for the daily email release tool.

FakeCloud keeps the state gcloud would (job, tags, scheduler), so tests assert
on what production ends up as rather than on the commands issued.
"""

import copy
import importlib
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

OLD, NEW = "sha256:old", "sha256:new"
OLD_SHA, NEW_SHA = "a" * 40, "b" * 40
LIVE, CANDIDATE = "mise-daily", "mise-daily-candidate"


@pytest.fixture
def rel(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "deploy/daily"
    monkeypatch.syspath_prepend(str(path))
    module = importlib.import_module("release")
    monkeypatch.setattr(
        module, "time", SimpleNamespace(sleep=lambda _: None, monotonic=time.monotonic)
    )
    monkeypatch.setattr(module, "in_send_window", lambda now=None: False)
    return module


class FakeCloud:
    def __init__(self, rel):
        self.rel = rel
        self.target = rel.Target("proj")
        self.images = {OLD: ["build-0", f"git-{OLD_SHA}", "production"]}
        self.spec = {
            "containers": [
                {
                    "args": ["send"],
                    "env": [{"name": "DAILY_MARKERS_BUCKET", "value": "bucket"}],
                    "image": f"{self.target.image}:build-0",
                    "volumeMounts": [{"mountPath": "/secrets/daily", "name": "v2"}],
                }
            ],
            # The live job really does carry a stale, unmounted volume.
            "volumes": [
                {"name": "v1", "secret": self._secret("1")},
                {"name": "v2", "secret": self._secret("2")},
            ],
        }
        self.scheduler = {
            "state": "ENABLED",
            "schedule": "30 7 * * *",
            "timeZone": "America/New_York",
        }
        self.build_status = "SUCCESS"
        self.calls = []
        self.candidate_image = None
        self.failed_tag_creates = 0
        self.executions = []
        self.hooks = {}  # command prefix -> function run before the command

    @staticmethod
    def _secret(version):
        return {"secretName": "mise-daily-config", "items": [{"key": version}]}

    def execution(self, image, status="True"):
        return {
            "metadata": {
                "creationTimestamp": f"2026-12-21T10:0{len(self.executions)}Z"
            },
            "spec": {"template": {"spec": {"containers": [{"image": image}]}}},
            "status": {"conditions": [{"type": "Completed", "status": status}]},
        }

    @property
    def live(self):
        return self.rel.live_digest(self.spec, self.images)

    @property
    def production(self):
        return self.rel.digest_for(self.images, "production")

    def called(self, prefix):
        return [call for call in self.calls if call.startswith(prefix)]

    def gcloud(self, target, *args, timeout=None):
        command = " ".join(args)
        self.calls.append(command)
        for prefix, hook in self.hooks.items():
            if command.startswith(prefix):
                hook()
        flags = dict(
            a[2:].split("=", 1) for a in args if a.startswith("--") and "=" in a
        )
        if command.startswith("artifacts docker images list"):
            return json.dumps(
                [{"version": d, "tags": tags} for d, tags in self.images.items()]
            )
        if command.startswith("artifacts docker tags add"):
            digest, tag = args[4].split("@")[1], args[5].rsplit(":", 1)[1]
            for tags in self.images.values():
                if tag in tags:
                    tags.remove(tag)
            # Like gcloud: the old tag is already deleted when creating fails.
            if self.failed_tag_creates:
                self.failed_tag_creates -= 1
                raise self.rel.ReleaseError("tag create failed")
            self.images[digest].append(tag)
        elif command.startswith("run jobs describe"):
            spec = copy.deepcopy(self.spec)
            return json.dumps(
                {"spec": {"template": {"spec": {"template": {"spec": spec}}}}}
            )
        elif command.startswith("run jobs update"):
            assert args[3] == LIVE
            self.spec["containers"][0]["image"] = flags["image"]
        elif command.startswith("scheduler jobs describe"):
            return json.dumps(self.scheduler)
        elif command.startswith("run jobs deploy"):
            self.candidate_image = flags["image"]
        elif command.startswith("run jobs executions list"):
            # gcloud does not return these in date order.
            return json.dumps(self.executions)
        elif command.startswith("run jobs execute"):
            self.executions.insert(0, self.execution(self.candidate_image))
        elif command.startswith("builds submit"):
            return json.dumps({"id": "build-1"})
        elif command.startswith("builds describe"):
            if self.build_status == "SUCCESS":
                self.images[NEW] = ["build-1", f"git-{NEW_SHA}"]
            return json.dumps({"status": self.build_status})
        else:
            raise AssertionError(f"Unexpected gcloud command: {command}")
        return ""


@pytest.fixture
def cloud(rel, monkeypatch):
    cloud = FakeCloud(rel)
    monkeypatch.setattr(rel, "gcloud", cloud.gcloud)
    monkeypatch.setattr(rel, "resolve_commit", lambda ref=None: NEW_SHA)
    monkeypatch.setattr(rel, "skip_reason", lambda deployed, sha: None)

    def fake_run(*args, ok=(0,), timeout=None):
        # Stand in for `git archive` and `tar` with the two files build() reads.
        if args[0] == "tar":
            source = Path(args[-1])
            (source / "deploy/daily").mkdir(parents=True)
            (source / "deploy/daily/Dockerfile").touch()
            (source / "backend").mkdir()
            (source / "backend/.python-version").write_text("3.11\n")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(rel, "run", fake_run)
    return cloud


def fail(message="boom"):
    def hook():
        raise importlib.import_module("release").ReleaseError(message)

    return hook


def assert_rolled_back(cloud):
    assert cloud.live == cloud.production == OLD
    assert cloud.spec["containers"][0]["args"] == ["send"]


# --- the release -------------------------------------------------------------


def test_release_switches_after_the_candidate_passes(rel, cloud):
    settings = rel.without_image(cloud.spec)
    assert rel.release(cloud.target) == "released"
    assert cloud.live == cloud.production == NEW
    assert "production-previous" in cloud.images[OLD]
    assert rel.without_image(cloud.spec) == settings
    # Pinned by digest, so moving a tag later can't change what the job runs.
    assert cloud.spec["containers"][0]["image"].endswith(f"@{NEW}")
    order = [
        next(i for i, call in enumerate(cloud.calls) if call.startswith(prefix))
        for prefix in ("run jobs deploy", "run jobs execute", "run jobs update")
    ]
    assert order == sorted(order)


def test_candidate_uses_live_config_and_cannot_send_or_claim(rel, cloud):
    rel.release(cloud.target)
    (deploy,) = cloud.called("run jobs deploy")
    assert f" {CANDIDATE} " in deploy
    assert "--args=check" in deploy
    assert "mise-daily-config:2" in deploy
    assert "DAILY_MARKERS_BUCKET" not in deploy
    (execute,) = cloud.called("run jobs execute ")
    assert f" {CANDIDATE} " in execute


@pytest.mark.parametrize("step", ["run jobs deploy", "run jobs execute "])
def test_failed_candidate_never_touches_production(rel, cloud, step):
    cloud.hooks[step] = fail()
    before = copy.deepcopy(cloud.spec)
    with pytest.raises(rel.ReleaseError):
        rel.release(cloud.target)
    assert cloud.spec == before
    assert cloud.production == OLD
    assert not cloud.called("run jobs update")


def test_failed_build_never_reaches_the_candidate(rel, cloud):
    cloud.build_status = "FAILURE"
    with pytest.raises(rel.ReleaseError, match="Production is unchanged"):
        rel.release(cloud.target)
    assert not cloud.called("run jobs")[1:]  # only the initial describe
    assert_rolled_back(cloud)


@pytest.fixture
def actions(tmp_path, monkeypatch):
    """Run as if in GitHub Actions. Returns readers for the run page and outputs."""
    files = {}
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
        files[name] = tmp_path / name
        files[name].touch()
        monkeypatch.setenv(name, str(files[name]))
    monkeypatch.setenv("GCP_PROJECT", "secret-project")
    return SimpleNamespace(
        page=files["GITHUB_STEP_SUMMARY"].read_text,
        outputs=files["GITHUB_OUTPUT"].read_text,
    )


def test_run_page_ties_commit_build_and_digest_together(rel, cloud, actions):
    rel.main(["release"])
    assert f"Released commit {NEW_SHA}, build build-1, {NEW}" in actions.page()
    assert actions.outputs() == "result=released\n"


def test_run_page_says_a_release_was_skipped(rel, cloud, actions, monkeypatch):
    monkeypatch.setattr(rel, "skip_reason", lambda deployed, sha: "older")
    rel.main(["release"])
    assert "Skipping bbbbbbb: older" in actions.page()
    assert actions.outputs() == "result=skipped\n"


@pytest.mark.parametrize("opens", ["before the build", "during the check"])
def test_deferred_release_can_be_flagged(rel, cloud, actions, monkeypatch, opens):
    answers = iter([True] if opens == "before the build" else [False, True])
    monkeypatch.setattr(rel, "in_send_window", lambda: next(answers))
    rel.main(["release"])
    assert actions.outputs() == "result=deferred\n"


@pytest.mark.parametrize(
    "broken, link",
    [
        ("build", "/cloud-build/builds;region=us-east1/build-1"),
        ("check", f"/run/jobs/details/us-east1/{CANDIDATE}/executions"),
    ],
)
def test_failure_links_to_its_log(rel, cloud, actions, capsys, broken, link):
    if broken == "build":
        cloud.build_status = "FAILURE"
    else:
        cloud.hooks["run jobs execute "] = fail()
    with pytest.raises(SystemExit) as stopped:
        rel.main(["release"])
    assert stopped.value.code == 1
    assert "FAILED: " in capsys.readouterr().err
    failure = actions.page().split("FAILED: ")[1]
    assert f"https://console.cloud.google.com{link}" in failure
    # The page is public.
    assert "secret-project" not in actions.page()
    assert actions.outputs() == "result=failed\n"


def test_retry_reuses_the_image_already_built(rel, cloud):
    cloud.images[NEW] = ["build-1", f"git-{NEW_SHA}"]
    assert rel.release(cloud.target) == "released"
    assert not cloud.called("builds submit")


# --- rollback ----------------------------------------------------------------


def test_mismatch_after_switching_rolls_back(rel, cloud, monkeypatch):
    """The production tag does not end up on the new image."""
    real = rel.set_tag

    def ignore_new(target, digest, tag):
        if digest != NEW:
            real(target, digest, tag)

    monkeypatch.setattr(rel, "set_tag", ignore_new)
    with pytest.raises(rel.ReleaseError, match="Rolled back.*production tag"):
        rel.release(cloud.target)
    assert_rolled_back(cloud)


def test_failure_after_the_tag_moved_restores_image_and_tag(rel, cloud):
    cloud.hooks["scheduler jobs describe"] = lambda: cloud.scheduler.update(
        state="PAUSED" if cloud.live == NEW else "ENABLED"
    )
    with pytest.raises(rel.ReleaseError, match="Rolled back.*Scheduler is PAUSED"):
        rel.release(cloud.target)
    assert_rolled_back(cloud)


def test_failure_between_image_and_tag_rolls_back(rel, cloud, monkeypatch):
    real = rel.set_tag

    def broken(target, digest, tag):
        if digest == NEW:
            raise rel.ReleaseError("denied")
        real(target, digest, tag)

    monkeypatch.setattr(rel, "set_tag", broken)
    with pytest.raises(rel.ReleaseError, match="Rolled back"):
        rel.release(cloud.target)
    assert_rolled_back(cloud)


def test_pause_during_the_switch_is_not_a_failed_rollback(rel, cloud):
    cloud.hooks["run jobs update"] = lambda: cloud.scheduler.update(state="PAUSED")
    with pytest.raises(rel.ReleaseError) as error:
        rel.release(cloud.target)
    assert str(error.value).startswith("Rolled back")
    assert "Email may still not be sent: Scheduler is PAUSED" in str(error.value)
    assert_rolled_back(cloud)


def test_switch_that_never_happened_is_not_a_failed_rollback(rel, cloud):
    cloud.hooks["run jobs update"] = fail("network")
    with pytest.raises(rel.ReleaseError, match="^Rolled back.*network"):
        rel.release(cloud.target)
    assert_rolled_back(cloud)


def test_failed_rollback_says_so(rel, cloud, monkeypatch):
    real = rel.set_image

    def only_forward(target, digest):
        if digest == OLD:
            raise rel.ReleaseError("permission denied")
        real(target, digest)

    monkeypatch.setattr(rel, "set_image", only_forward)
    cloud.hooks["scheduler jobs describe"] = lambda: cloud.scheduler.update(
        state="PAUSED" if cloud.live == NEW else "ENABLED"
    )
    with pytest.raises(rel.ReleaseError, match="ROLLBACK INCOMPLETE.*permission") as e:
        rel.release(cloud.target)
    assert f"runs outfit@{NEW} and the production tag points to {OLD}" in str(e.value)
    assert cloud.production == OLD  # the tag is restored even though the image wasn't


STOP_SIGNALS = [signal.SIGINT, signal.SIGTERM, signal.SIGHUP]


@pytest.mark.parametrize("number", STOP_SIGNALS)
@pytest.mark.parametrize(
    "step", ["run jobs update", "artifacts docker tags add", "scheduler jobs describe"]
)
def test_stop_signal_never_leads_to_a_release(rel, cloud, number, step):
    """Every matching command gets a signal, including those of the rollback."""
    cloud.images["sha256:older"] = ["production-previous"]
    handler = signal.getsignal(number)

    def kill():
        # Outside the switch the default applies, which would end pytest.
        if signal.getsignal(number) is not handler:
            os.kill(os.getpid(), number)

    cloud.hooks[step] = kill
    with pytest.raises(rel.ReleaseError, match=f"stopped by {number.name}"):
        rel.release(cloud.target)
    assert_rolled_back(cloud)
    assert cloud.images["sha256:older"] == ["production-previous"]
    assert signal.getsignal(number) is handler
    # Stopped at the backup tag, so the live job was never touched.
    if step == "artifacts docker tags add":
        assert not cloud.called("run jobs update")


def test_rollback_survives_a_closed_terminal(rel, cloud, monkeypatch):
    cloud.hooks["run jobs update"] = fail("network")

    class Closed:
        def write(self, _):
            raise OSError("terminal is gone")

        flush = write

    monkeypatch.setattr(rel.sys, "stderr", Closed())
    with pytest.raises(rel.ReleaseError, match="^Rolled back"):
        rel.release(cloud.target)


def test_hung_command_times_out_with_its_children(rel, tmp_path):
    late = tmp_path / "late"
    # Like gcloud, a shell script whose child does the work.
    script = f"(sleep 1; touch {late}) & wait"
    started = time.monotonic()
    with pytest.raises(rel.ReleaseError, match="no answer in 0.2s"):
        rel.run("sh", "-c", script, timeout=0.2)
    assert time.monotonic() - started < 0.9
    time.sleep(1.2)
    assert not late.exists()


def test_every_gcloud_call_has_a_timeout(rel, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rel, "run", lambda *a, **kw: seen.update(kw) or SimpleNamespace(stdout="")
    )
    rel.gcloud(rel.Target("proj"), "info")
    assert seen["timeout"] > 0


def test_commands_do_not_share_the_terminal_session(rel):
    code = "import os; print(os.getsid(0))"
    assert int(rel.run(sys.executable, "-c", code).stdout) != os.getsid(0)


def test_tag_move_that_worked_but_reported_an_error(rel, cloud, monkeypatch):
    real = rel.add_tag

    def lost_answer(*args):
        real(*args)
        raise rel.ReleaseError("connection dropped")

    monkeypatch.setattr(rel, "add_tag", lost_answer)
    assert rel.release(cloud.target) == "released"
    assert "production-previous" in cloud.images[OLD]


def test_production_tag_is_restored_when_listing_fails(rel, cloud, monkeypatch):
    real, failures = rel.registry, []

    def flaky(target):
        # The check after the switch fails, then the rollback's first lookup.
        if cloud.production == NEW and len(failures) < 2:
            failures.append(1)
            raise rel.ReleaseError("temporary")
        return real(target)

    monkeypatch.setattr(rel, "registry", flaky)
    with pytest.raises(rel.ReleaseError, match="^Rolled back.*temporary"):
        rel.release(cloud.target)
    assert len(failures) == 2
    assert_rolled_back(cloud)


def test_rollback_gives_the_older_backup_its_tag_back(rel, cloud):
    cloud.images["sha256:older"] = ["production-previous"]
    cloud.hooks["scheduler jobs describe"] = lambda: cloud.scheduler.update(
        state="PAUSED" if cloud.live == NEW else "ENABLED"
    )
    with pytest.raises(rel.ReleaseError, match="Rolled back"):
        rel.release(cloud.target)
    assert_rolled_back(cloud)
    assert cloud.images["sha256:older"] == ["production-previous"]


def test_failed_backup_tag_is_put_back(rel, cloud):
    cloud.images["sha256:older"] = ["production-previous"]
    cloud.failed_tag_creates = 1
    with pytest.raises(rel.ReleaseError, match="Stopped before switching") as error:
        rel.release(cloud.target)
    assert "missing" not in str(error.value)
    assert cloud.images["sha256:older"] == ["production-previous"]
    assert not cloud.called("run jobs update")


def test_lost_backup_tag_is_reported(rel, cloud):
    cloud.images["sha256:older"] = ["production-previous"]
    cloud.failed_tag_creates = 2
    with pytest.raises(rel.ReleaseError, match="missing.*sha256:older unprotected"):
        rel.release(cloud.target)
    assert not cloud.called("run jobs update")


def test_tag_already_in_place_is_not_touched(rel, cloud):
    rel.set_tag(cloud.target, OLD, "production")
    assert not cloud.called("artifacts docker tags add")


def test_failure_without_a_backup_says_what_is_live(rel, cloud):
    cloud.images.clear()
    cloud.hooks["artifacts docker tags add"] = fail("tag denied")
    with pytest.raises(rel.ReleaseError, match="tag denied") as e:
        rel.release(cloud.target)
    assert f"runs outfit@{NEW} and the production tag points to None" in str(e.value)


def test_rerun_finishes_an_interrupted_switch(rel, cloud, monkeypatch):
    """The process died after moving the image but before moving the tag."""
    monkeypatch.setattr(rel, "skip_reason", lambda deployed, sha: "already deployed")
    cloud.images[OLD].append("production-previous")
    cloud.images[NEW] = ["build-1", f"git-{NEW_SHA}"]
    cloud.spec["containers"][0]["image"] = f"{cloud.target.image}@{NEW}"
    assert rel.release(cloud.target) == "released"
    assert cloud.live == cloud.production == NEW
    assert "production-previous" in cloud.images[OLD]
    assert rel.release(cloud.target) == "skipped"


def test_forcing_the_live_commit_keeps_the_backup(rel, cloud, monkeypatch):
    monkeypatch.setattr(rel, "resolve_commit", lambda ref=None: OLD_SHA)
    cloud.images["sha256:older"] = ["production-previous"]
    assert rel.release(cloud.target, force=True) == "released"
    assert cloud.images["sha256:older"] == ["production-previous"]


def test_missing_live_image_can_still_be_replaced(rel, cloud):
    """Dec 18-20: registry cleanup had deleted the image production ran."""
    cloud.images.clear()
    assert rel.release(cloud.target) == "released"
    assert cloud.live == cloud.production == NEW


# --- when not to release -----------------------------------------------------


@pytest.mark.parametrize("broken", ["check mode", "paused", "wrong time"])
def test_unhealthy_production_stops_the_release(rel, cloud, broken):
    if broken == "check mode":
        cloud.spec["containers"][0]["args"] = ["check"]
    elif broken == "paused":
        cloud.scheduler["state"] = "PAUSED"
    else:
        cloud.scheduler["timeZone"] = "Etc/UTC"
    with pytest.raises(rel.ReleaseError, match="nothing was changed"):
        rel.release(cloud.target)
    assert not cloud.called("builds submit")


def test_concurrent_change_is_left_alone(rel, cloud):
    def someone_else():
        cloud.spec["containers"][0]["args"] = ["check"]

    cloud.hooks["run jobs execute "] = someone_else
    with pytest.raises(rel.ReleaseError, match="changed during this release"):
        rel.release(cloud.target)
    assert not cloud.called("run jobs update")


def test_pause_during_the_check_stops_before_switching(rel, cloud):
    cloud.hooks["run jobs execute "] = lambda: cloud.scheduler.update(state="PAUSED")
    with pytest.raises(rel.ReleaseError, match="Production is unchanged.*PAUSED"):
        rel.release(cloud.target)
    assert not cloud.called("run jobs update")


@pytest.mark.parametrize("image,status", [("img@sha256:other", "True"), (NEW, "False")])
def test_check_must_have_run_this_image(rel, cloud, image, status):
    """An overlapping release swapped the shared candidate job's image."""
    cloud.hooks["run jobs executions list"] = lambda: cloud.executions.append(
        cloud.execution(image if "@" in image else f"img@{image}", status)
    )
    with pytest.raises(rel.ReleaseError, match="Another release may be running"):
        rel.release(cloud.target)
    assert not cloud.called("run jobs update")


def test_build_works_without_a_live_job(rel, cloud, capsys):
    cloud.hooks["run jobs"] = fail("no such job")
    rel.build_only(cloud.target)
    assert f"git-{NEW_SHA}" in capsys.readouterr().out


@pytest.mark.parametrize("opens", ["before", "during"])
def test_no_switch_in_the_send_window(rel, cloud, monkeypatch, opens):
    answers = iter([True] if opens == "before" else [False, True])
    monkeypatch.setattr(rel, "in_send_window", lambda: next(answers))
    assert rel.release(cloud.target) == "deferred"
    assert not cloud.called("run jobs update")
    assert bool(cloud.called("builds submit")) == (opens == "during")


@pytest.mark.parametrize(
    "hour,minute,expected", [(6, 59, False), (7, 0, True), (8, 59, True), (9, 0, False)]
)
def test_send_window_hours(hour, minute, expected, monkeypatch):
    path = Path(__file__).resolve().parents[2] / "deploy/daily"
    monkeypatch.syspath_prepend(str(path))
    release = importlib.import_module("release")
    assert release.in_send_window(datetime(2026, 12, 21, hour, minute)) is expected


def test_skip_needs_force(rel, cloud, monkeypatch):
    monkeypatch.setattr(rel, "skip_reason", lambda deployed, sha: "older")
    assert rel.release(cloud.target) == "skipped"
    assert rel.release(cloud.target, force=True) == "released"


# --- commit rules, against a real repository ---------------------------------


@pytest.fixture
def repo(rel, tmp_path, monkeypatch):
    """A clone whose main has a daily change, then a docs-only change."""
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()

    def git(*args, cwd=origin):
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.org")
        return subprocess.run(
            ["git", *identity, *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(path, text):
        file = origin / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        git("add", ".")
        git("commit", "-qm", text)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    listed = (rel.ROOT / rel.INPUTS).read_text().split()
    commit("deploy/daily/inputs.txt", "\n".join(listed))
    shas = SimpleNamespace(
        first=commit("backend/services/recommend.py", "one"),
        prompt=commit("backend/services/recommend.py", "two"),
        docs=commit("deploy/daily/README.md", "docs"),
    )
    shas.listed = commit("deploy/daily/inputs.txt", "\n".join([*listed, "extra.py"]))
    git("switch", "-qc", "feature", shas.docs)  # diverges from main
    shas.unmerged = commit("backend/services/recommend.py", "three")
    git("switch", "-q", "main")
    git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    monkeypatch.setattr(rel, "ROOT", clone)
    return shas


def test_skip_rules(rel, repo):
    assert rel.skip_reason(None, repo.docs) is None
    assert rel.skip_reason(repo.first, repo.docs) is None
    assert rel.skip_reason(repo.docs, repo.docs) == "already deployed"
    assert "older" in rel.skip_reason(repo.docs, repo.first)
    assert "no daily inputs" in rel.skip_reason(repo.prompt, repo.docs)
    assert rel.skip_reason(repo.docs, repo.listed) is None  # packaging list changed


def test_commit_must_contain_the_deployed_one(rel, repo):
    rel.git("fetch", "-q", "origin", "feature")
    with pytest.raises(rel.ReleaseError, match="lacks changes"):
        rel.skip_reason(repo.listed, repo.unmerged)
    with pytest.raises(rel.ReleaseError, match="full history"):
        rel.skip_reason("f" * 40, repo.docs)


def test_defaults_to_github_main_not_a_stale_local_one(rel, repo):
    rel.git("reset", "-q", "--hard", repo.first)
    assert rel.resolve_commit() == repo.listed


def test_packaging_list_comes_from_the_commit(rel, repo):
    (rel.ROOT / rel.INPUTS).write_text("local-edit.py")
    assert "extra.py" in rel.inputs(repo.listed)
    assert "extra.py" not in rel.inputs(repo.docs)
    rel.git("rm", "-q", "-f", rel.INPUTS)
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.org")
    rel.git(*identity, "commit", "-qm", "no list")
    with pytest.raises(rel.ReleaseError, match="predates"):
        rel.inputs("HEAD")


def test_only_main_can_be_released(rel, repo):
    assert rel.resolve_commit() == rel.resolve_commit("HEAD") == repo.listed
    with pytest.raises(rel.ReleaseError, match="not on origin/main"):
        rel.resolve_commit("origin/feature")


# --- missed releases ---------------------------------------------------------


@pytest.fixture
def deployed(rel, repo, monkeypatch):
    """Make the live job run a commit of the real repository."""
    cloud = FakeCloud(rel)
    monkeypatch.setattr(rel, "gcloud", cloud.gcloud)

    def deploy(sha, tagged=True):
        cloud.images = {
            OLD: ["build-0", f"git-{sha}", *(["production"] if tagged else [])]
        }
        return cloud.target

    return deploy


def minutes_after(rel, sha, minutes):
    return int(rel.git("log", "-1", "--format=%ct", sha).stdout) + minutes * 60


def test_unreleased_change_is_missed_after_a_while(rel, repo, deployed, actions):
    target = deployed(repo.first)
    rel.missed(target, now=minutes_after(rel, repo.prompt, 89))
    assert actions.outputs() == "result=pending\n"
    with pytest.raises(rel.ReleaseError, match=f"{repo.prompt[:7]} reached main 1.5"):
        rel.missed(target, now=minutes_after(rel, repo.prompt, 90))


def test_docs_only_commits_are_not_missed(rel, repo, deployed, actions, monkeypatch):
    monkeypatch.setattr(rel, "resolve_commit", lambda: repo.docs)
    rel.missed(deployed(repo.prompt), now=minutes_after(rel, repo.docs, 9999))
    assert actions.outputs() == "result=current\n"


def test_newer_change_does_not_restart_the_wait(rel, repo):
    """Otherwise frequent merges would hide a release that keeps failing."""
    first, _ = rel.oldest_unreleased(repo.first, repo.listed)
    assert first == repo.prompt


def test_unfinished_switch_is_missed(rel, repo, deployed):
    target = deployed(repo.listed, tagged=False)
    with pytest.raises(rel.ReleaseError, match="not fully released"):
        rel.missed(target, now=minutes_after(rel, repo.listed, 90))


def test_missing_live_image_is_reported(rel, repo, deployed):
    """Dec 18-20 again: nothing to compare with must not pass."""
    target = deployed(repo.listed)
    rel.gcloud.__self__.images.clear()
    with pytest.raises(rel.ReleaseError, match="missing from the registry"):
        rel.missed(target)


def test_missed_exits_with_an_error_and_changes_nothing(
    rel, repo, deployed, monkeypatch
):
    cloud = deployed(repo.first) and rel.gcloud.__self__
    monkeypatch.setenv("GCP_PROJECT", "proj")
    monkeypatch.setattr(rel, "MISSED_AFTER_S", 0)
    with pytest.raises(SystemExit) as stopped:
        rel.main(["missed"])
    assert stopped.value.code == 1
    reads = ("run jobs describe", "artifacts docker images list")
    assert all(call.startswith(reads) for call in cloud.calls)


# --- inputs list -------------------------------------------------------------


def test_inputs_cover_everything_the_image_copies(rel):
    """A module missing from the list would be absent from the image."""
    listed = (rel.ROOT / rel.INPUTS).read_text().split()
    tracked = rel.git("ls-files", "--", *listed).stdout.split()
    for pattern in listed:
        assert rel.git("ls-files", "--", pattern).stdout, f"{pattern} matches nothing"
    needed = rel.git("ls-files", "backend/services", "backend/db").stdout.split()
    assert {path for path in needed if path.endswith(".py")} <= set(tracked)
    assert not [path for path in tracked if path.endswith((".md", ".sql"))]


def test_rehearsal_cannot_borrow_a_production_name(rel, monkeypatch):
    monkeypatch.setenv("GCP_PROJECT", "proj")
    with pytest.raises(SystemExit, match="rehearsal"):
        rel.main(["release", "--job", "mise-daily-rehearsal"])
