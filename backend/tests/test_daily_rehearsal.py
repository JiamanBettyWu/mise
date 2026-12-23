"""Offline tests for the release rehearsal, on a fake cloud with several jobs."""

import copy
import importlib
import json

import pytest
from test_daily_release import (
    LIVE,
    NEW,
    NEW_SHA,
    OLD,
    OLD_SHA,
    FakeCloud,
    rel,
)

REHEARSAL = "mise-daily-rehearsal"


class SharedCloud(FakeCloud):
    """Production and rehearsal jobs side by side, sharing one registry."""

    def __init__(self, rel):
        super().__init__(rel)
        self.images = {
            OLD: ["build-0", f"git-{OLD_SHA}", "production-previous"],
            NEW: ["build-1", f"git-{NEW_SHA}", "production"],
        }
        self.spec["containers"][0]["image"] = f"{self.target.image}@{NEW}"
        self.jobs = {LIVE: self.spec}
        self.changed = []
        self.executed = []

    def gcloud(self, target, *args, timeout=None):
        command = " ".join(args)
        verb = " ".join(args[:3])
        if verb == "run jobs list":
            return json.dumps([{"metadata": {"name": name}} for name in self.jobs])
        if verb == "run jobs deploy":
            flags = dict(a[2:].split("=", 1) for a in args if "=" in a)
            spec = copy.deepcopy(self.spec)
            # Worst case: without the flag, the job keeps a marker bucket.
            if "--clear-env-vars" in args or args[3].endswith("-candidate"):
                spec["containers"][0].pop("env")
            spec["containers"][0]["image"] = flags["image"]
            spec["containers"][0]["args"] = [flags["args"]]
            self.jobs[args[3]] = spec
            self.changed.append(args[3])
            return ""
        if verb == "run jobs delete":
            del self.jobs[args[3]]
            self.changed.append(args[3])
            return ""
        if verb == "run jobs describe":
            spec = copy.deepcopy(self.jobs[args[3]])
            return json.dumps(
                {"spec": {"template": {"spec": {"template": {"spec": spec}}}}}
            )
        if verb == "run jobs update":
            flags = dict(a[2:].split("=", 1) for a in args if "=" in a)
            self.jobs[args[3]]["containers"][0]["image"] = flags["image"]
            self.changed.append(args[3])
            return ""
        if verb == "run jobs execute":
            job = self.jobs[args[3]]["containers"][0]
            self.executed.append((args[3], job["args"]))
            if job["args"] != ["check"]:
                raise self.rel.ReleaseError("execution failed")
            self.candidate_image = job["image"]
        if command.startswith("artifacts docker tags delete"):
            tag = args[4].rsplit(":", 1)[1]
            for tags in self.images.values():
                if tag in tags:
                    tags.remove(tag)
            return ""
        return super().gcloud(target, *args, timeout=timeout)


@pytest.fixture
def reh(rel, monkeypatch):
    module = importlib.import_module("rehearse")
    monkeypatch.setattr(module, "release", rel)
    monkeypatch.setattr(rel, "resolve_commit", lambda ref=None: NEW_SHA)
    monkeypatch.setattr(
        rel, "skip_reason", lambda old, new: "already deployed" if old == new else None
    )
    return module


@pytest.fixture
def shared(rel, reh, monkeypatch):
    cloud = SharedCloud(rel)
    monkeypatch.setattr(rel, "gcloud", cloud.gcloud)
    return cloud


@pytest.fixture
def target(rel, reh):
    return rel.Target("proj", reh.JOB, reh.TAG)


def test_every_demo_passes_and_production_is_untouched(reh, shared, target, capsys):
    jobs, images = copy.deepcopy((shared.jobs, shared.images))
    reh.rehearse(shared.target, target)
    out = capsys.readouterr().out
    assert out.count("PASS ") == 4
    assert "Production is exactly as it was" in out
    assert (shared.jobs, shared.images) == (jobs, images)
    assert LIVE not in shared.changed
    assert not shared.called("builds submit")


def test_send_mode_jobs_are_never_executed(reh, shared, target):
    reh.rehearse(shared.target, target)
    assert {job for job, _ in shared.executed} == {f"{REHEARSAL}-candidate"}
    assert not [args for _, args in shared.executed if args == ["send"]]


def test_job_with_a_marker_bucket_is_refused(rel, reh, shared, target):
    real = rel.describe_job

    def with_bucket(asked):
        spec = real(asked)
        if asked.job == REHEARSAL:
            spec["containers"][0]["env"] = [{"name": "DAILY_MARKERS_BUCKET"}]
        return spec

    rel.describe_job = with_bucket
    try:
        with pytest.raises(reh.RehearsalError, match="environment variables"):
            reh.rehearse(shared.target, target)
    finally:
        rel.describe_job = real


def test_broken_rollback_fails_the_rehearsal(
    rel, reh, shared, target, monkeypatch, capsys
):
    monkeypatch.setattr(rel, "roll_back", lambda *_: "Rolled back and verified it.")
    with pytest.raises(reh.RehearsalError, match="does not run sha256:old"):
        reh.rehearse(shared.target, target)
    # Left in place to look at, and production still compared.
    assert REHEARSAL in shared.jobs
    assert "Production is exactly as it was" in capsys.readouterr().out


def test_cleanup_twice_is_harmless(reh, shared, target):
    reh.set_up(shared.target, target)
    reh.clean_up(target)
    reh.clean_up(target)
    assert set(shared.jobs) == {LIVE}
    assert not reh.rehearsal_tags(shared.images)


def test_no_rehearsal_in_the_send_window(rel, reh, shared, target, monkeypatch):
    monkeypatch.setattr(rel, "in_send_window", lambda: True)
    with pytest.raises(reh.RehearsalError, match="09:00"):
        reh.rehearse(shared.target, target)
    assert not shared.changed


def test_fetches_before_comparing_commits(rel, reh, shared, target, monkeypatch):
    """GitHub may have released a commit that this clone has never fetched."""
    fetched = []
    monkeypatch.setattr(rel, "resolve_commit", lambda ref: fetched.append(ref) or ref)

    def skip_reason(old, new):
        assert new in fetched
        return "already deployed" if old == new else None

    monkeypatch.setattr(rel, "skip_reason", skip_reason)
    reh.set_up(shared.target, target)
    assert fetched == [NEW_SHA]


def test_changed_production_fails_even_if_every_demo_passed(
    reh, shared, target, monkeypatch, capsys
):
    real = reh.clean_up

    def clean_up(target):
        real(target)
        shared.images[NEW].remove("production")

    monkeypatch.setattr(reh, "clean_up", clean_up)
    with pytest.raises(reh.RehearsalError, match="PRODUCTION CHANGED"):
        reh.rehearse(shared.target, target)
    assert capsys.readouterr().out.count("PASS ") == 4


@pytest.mark.parametrize("stop", [RuntimeError("demo broke"), KeyboardInterrupt()])
def test_demo_failure_survives_a_failed_comparison(
    rel, reh, shared, target, monkeypatch, stop
):
    def demos(*_):
        def offline(_):
            raise rel.ReleaseError("network down")

        monkeypatch.setattr(rel, "registry", offline)
        raise stop

    monkeypatch.setattr(reh, "run_demos", demos)
    with pytest.raises(reh.RehearsalError) as error:
        reh.rehearse(shared.target, target)
    assert (str(stop) or "KeyboardInterrupt") in str(error.value)
    assert "network down" in str(error.value)
