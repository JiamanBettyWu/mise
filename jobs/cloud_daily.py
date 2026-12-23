"""Cloud Run entry point. Default to a non-sending connectivity check."""

import json
import os
import smtplib
import ssl
import sys
from datetime import datetime
from pathlib import Path

import httpx


def claim_day(day):
    """Only the first execution for a local date may write its marker."""
    token = (
        httpx.get(
            "http://metadata.google.internal/computeMetadata/v1/instance/"
            "service-accounts/default/token",
            headers={"Metadata-Flavor": "Google"},
        )
        .raise_for_status()
        .json()["access_token"]
    )
    bucket = os.environ["DAILY_MARKERS_BUCKET"]
    result = httpx.post(
        f"https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o",
        params={"uploadType": "media", "name": day, "ifGenerationMatch": "0"},
        headers={"Authorization": f"Bearer {token}"},
        content=b"claimed",
    )
    if result.status_code == 412:
        return False
    result.raise_for_status()
    return True


def check_email(daily):
    """Exercise link signing and rendering without contacting the feedback API."""
    outfits = [
        {
            "history_id": "00000000-0000-4000-8000-000000000000",
            "items": [{"name": "Sample", "photo_url": "https://example.org/item"}],
        }
    ]
    daily._attach_feedback_links(outfits)
    html = daily.render_outfit_email(
        weather=dict(
            temp_high_c=20,
            temp_low_c=10,
            conditions="clear",
            precip_chance=0,
            wind_kmh=1,
        ),
        outfits=outfits,
        date_label="Preview",
    )
    labels = (
        "Good pick",
        "Not for me",
        "Swap the shoes",
        "More casual",
        "Too cold",
        "Too warm",
    )
    if (
        any(label not in html for label in labels)
        or html.count("/feedback/refine/") != 4
    ):
        raise RuntimeError("Missing email actions")
    print("Email preview OK: two feedback links and four refinement links")


def check_calendar(url, tz):
    """Let a brief outage pass, since the email falls back to all outfit modes."""
    from services.calendar import todays_events
    from services.http_errors import UpstreamHTTPError

    try:
        todays_events(url, tz)
    except UpstreamHTTPError as error:
        print(f"WARNING: {error}")
        # Any 4xx but "too many requests" means a wrong or reset link, which would
        # turn calendar modes off for good. Parsing errors block a release too.
        if error.status and 400 <= error.status < 500 and error.status != 429:
            raise
        print("Carrying on: the email would use all outfit modes")
    else:
        print("Calendar OK")


def check(daily):
    check_email(daily)
    from db.supabase import client
    from services.claude import client as claude
    from services.weather import get_today

    client().table("profile").select("home_lat").limit(1).execute()
    print("Supabase OK")
    get_today()
    print("Weather OK")
    claude().models.list(limit=1)
    print("Anthropic authentication OK")
    if os.getenv("CALENDAR_ICS_URL"):
        check_calendar(os.environ["CALENDAR_ICS_URL"], daily.TZ)
    else:
        print("Calendar disabled")
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(os.environ["GMAIL_SENDER"], os.environ["GMAIL_APP_PASSWORD"])
    print("Gmail login OK, no email sent")


def main():
    os.environ.update(json.loads(Path("/secrets/daily/config").read_text()))
    import daily_outfit as daily

    # httpx logs full request URLs at INFO, including calendar and weather keys.
    daily.logging.getLogger("httpx").setLevel(daily.logging.WARNING)
    if sys.argv[1:] == ["check"]:
        return check(daily)
    now = datetime.now(daily.TZ)
    # A manual execution override expires at local midnight. It still claims
    # the same date as a scheduled send, so it cannot send a second outfit.
    manual = sys.argv[1:] == ["send-on", now.date().isoformat()]
    if not manual and sys.argv[1:] != ["send"]:
        raise SystemExit("Expected check, send, or send-on with today's Eastern date")
    if not manual and not 7 <= now.hour < 9:
        print("Outside the Eastern morning window, skipping")
        return
    if not claim_day(now.date().isoformat()):
        print("Already claimed today, skipping")
        return
    return daily.main(now=now)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        sys.exit(f"Daily job failed: {type(error).__name__}")
