"""Offline tests for the Cloud Run wrapper, no credentials or email required."""

import importlib
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from zoneinfo import ZoneInfo

import httpx
import pytest


@pytest.fixture
def job(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "jobs"))
    return importlib.import_module("cloud_daily")


@pytest.mark.parametrize("status, expected", [(200, True), (412, False), (403, None)])
def test_atomic_claim(job, monkeypatch, status, expected):
    monkeypatch.setenv("DAILY_MARKERS_BUCKET", "test-bucket")
    token = Mock()
    token.raise_for_status.return_value.json.return_value = {"access_token": "fake"}
    monkeypatch.setattr(job.httpx, "get", Mock(return_value=token))
    post = Mock(
        return_value=httpx.Response(
            status, request=httpx.Request("POST", "https://example.org")
        )
    )
    monkeypatch.setattr(job.httpx, "post", post)
    if expected is None:
        with pytest.raises(httpx.HTTPStatusError):
            job.claim_day("2026-12-17")
    else:
        assert job.claim_day("2026-12-17") is expected
    assert post.call_args.kwargs["params"]["ifGenerationMatch"] == "0"


@pytest.mark.parametrize(
    "mode,hour,claimed,sends",
    [
        ("check", 7, True, 0),
        ("send", 6, True, 0),
        ("send", 7, True, 1),
        ("send", 8, False, 0),
        ("send", 9, True, 0),
        ("send-on 2026-12-17", 10, True, 1),
        ("send-on 2026-12-17", 10, False, 0),
        ("send-on 2026-12-16", 7, True, 0),
    ],
)
def test_dispatch(job, monkeypatch, mode, hour, claimed, sends):
    daily = SimpleNamespace(
        TZ=ZoneInfo("America/New_York"), main=Mock(), logging=Mock()
    )
    monkeypatch.setitem(sys.modules, "daily_outfit", daily)
    monkeypatch.setattr(Path, "read_text", lambda self: "{}")
    monkeypatch.setattr(sys, "argv", ["cloud_daily.py", *mode.split()])
    monkeypatch.setattr(
        job, "datetime", Mock(now=Mock(return_value=datetime(2026, 12, 17, hour)))
    )
    monkeypatch.setattr(job, "claim_day", Mock(return_value=claimed))
    monkeypatch.setattr(job, "check", Mock())
    if mode == "send-on 2026-12-16":
        with pytest.raises(SystemExit):
            job.main()
        job.claim_day.assert_not_called()
        daily.main.assert_not_called()
        return
    job.main()
    assert daily.main.call_count == sends
    assert job.check.called == (mode == "check")
    assert job.claim_day.called == (
        mode.startswith("send-on") or (mode == "send" and 7 <= hour < 9)
    )


def test_cloud_email_preview(job, monkeypatch):
    monkeypatch.setenv("FEEDBACK_SECRET", "test-only")
    monkeypatch.setenv("BACKEND_PUBLIC_URL", "https://example.org")
    daily = importlib.import_module("daily_outfit")
    job.check_email(daily)

    attach = daily._attach_feedback_links

    def feedback_only(outfits):
        attach(outfits)
        outfits[0].pop("refine_urls")

    monkeypatch.setattr(daily, "_attach_feedback_links", feedback_only)
    with pytest.raises(RuntimeError, match="Missing email actions"):
        job.check_email(daily)


@pytest.mark.parametrize("calendar", [None, "https://example.org/calendar"])
def test_publish_only_daily_settings(monkeypatch, calendar):
    import json
    import runpy

    path = Path(__file__).resolve().parents[2] / "deploy/daily/config.py"
    config = runpy.run_path(str(path))
    env = {key: "fake" for key in config["KEYS"]}
    env["APP_PASSWORD"] = "unrelated"
    if calendar:
        env["CALENDAR_ICS_URL"] = calendar
    monkeypatch.setenv("GCP_PROJECT", "test-project")
    monkeypatch.setitem(config["main"].__globals__, "dotenv_values", lambda _: env)
    publish = Mock()
    monkeypatch.setattr(config["subprocess"], "run", publish)
    config["main"]()
    payload = json.loads(publish.call_args.kwargs["input"])
    assert "APP_PASSWORD" not in payload
    assert payload.get("CALENDAR_ICS_URL") == calendar
    assert "--project=test-project" in publish.call_args.args[0]
    assert "fake" not in " ".join(publish.call_args.args[0])
    del env["FEEDBACK_SECRET"]
    with pytest.raises(SystemExit, match="FEEDBACK_SECRET"):
        config["main"]()
    publish.assert_called_once()


@pytest.mark.parametrize("mode", ["send", "send-on 2026-12-17"])
def test_job_without_a_marker_bucket_cannot_send(job, monkeypatch, mode):
    """The release rehearsal's job is in send mode and relies on this."""
    daily = SimpleNamespace(
        TZ=ZoneInfo("America/New_York"), main=Mock(), logging=Mock()
    )
    monkeypatch.setitem(sys.modules, "daily_outfit", daily)
    monkeypatch.setattr(Path, "read_text", lambda self: "{}")
    monkeypatch.setattr(sys, "argv", ["cloud_daily.py", *mode.split()])
    monkeypatch.setattr(
        job, "datetime", Mock(now=Mock(return_value=datetime(2026, 12, 17, 7)))
    )
    monkeypatch.setattr(job.httpx, "get", MagicMock())
    monkeypatch.delenv("DAILY_MARKERS_BUCKET", raising=False)
    with pytest.raises(KeyError, match="DAILY_MARKERS_BUCKET"):
        job.main()
    daily.main.assert_not_called()


def test_published_config_never_names_the_marker_bucket(monkeypatch):
    """The job loads the config as environment variables, so it could add one."""
    path = Path(__file__).resolve().parents[2] / "deploy/daily"
    monkeypatch.syspath_prepend(str(path))
    assert "DAILY_MARKERS_BUCKET" not in importlib.import_module("config").KEYS
