"""The calendar, recommendation date and email must agree after UTC midnight."""

from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from services import outfit_refine, outfit_time


@pytest.mark.parametrize(
    "utc,expected",
    [
        ("2026-12-16T03:45:00+00:00", "2026-12-15"),
        ("2026-12-16T04:59:59+00:00", "2026-12-15"),
        ("2026-12-16T05:00:00+00:00", "2026-12-16"),
        ("2026-06-10T03:49:28+00:00", "2026-06-09"),
        ("2026-06-10T04:00:00+00:00", "2026-06-10"),
    ],
)
def test_outfit_day(monkeypatch, utc, expected):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "jobs"))
    import daily_outfit as daily

    instant = datetime.fromisoformat(utc)
    day = date.fromisoformat(expected)
    monkeypatch.setattr(outfit_time, "datetime", Mock(now=instant.astimezone))
    assert outfit_time.outfit_today() == day
    monkeypatch.setenv("EMAIL_RECIPIENT", "test@example.org")
    monkeypatch.setattr(daily, "calendar_modes", Mock(return_value=([], "", "")))
    monkeypatch.setattr(
        daily, "recommend", Mock(return_value={"outfits": [], "weather": {}})
    )
    monkeypatch.setattr(daily, "render_outfit_email", Mock(return_value="preview"))
    monkeypatch.setattr(daily, "send_html_email", Mock())
    daily.main(now=instant)
    assert daily.calendar_modes.call_args.kwargs["now"].date() == day
    assert daily.recommend.call_args.kwargs["today"] == day
    assert daily.send_html_email.call_args.kwargs["subject"].endswith(
        day.strftime("%a %b %-d")
    )

    db = Mock()
    row = {"recommended_on": expected, "item_ids": ["item"], "weather": {"temp": 5}}
    db.table().select().eq().execute.return_value.data = [row]
    monkeypatch.setattr(outfit_refine, "supabase", lambda: db)
    assert outfit_refine._load_row("id", "swap")[0] == row
    row["recommended_on"] = "2026-01-01"
    with pytest.raises(outfit_refine.RefineError, match="today"):
        outfit_refine._load_row("id", "swap")
