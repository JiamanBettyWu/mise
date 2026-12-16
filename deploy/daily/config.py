"""Publish only daily email settings from the ignored root .env to Secret Manager."""

import json
import os
import subprocess
from pathlib import Path

from dotenv import dotenv_values

KEYS = """SUPABASE_URL SUPABASE_SERVICE_ROLE_KEY ANTHROPIC_API_KEY
OPENWEATHERMAP_API_KEY WEATHER_LAT WEATHER_LON GMAIL_SENDER GMAIL_APP_PASSWORD
EMAIL_RECIPIENT FEEDBACK_SECRET BACKEND_PUBLIC_URL""".split()


def main():
    project = os.environ.get("GCP_PROJECT")
    if not project:
        raise SystemExit("Set GCP_PROJECT to the deployment project ID")
    settings = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
    missing = [key for key in KEYS if not (settings.get(key) or "").strip()]
    if missing:
        raise SystemExit("Missing: " + ", ".join(missing))
    config = {key: settings[key] for key in KEYS}
    if (settings.get("CALENDAR_ICS_URL") or "").strip():
        config["CALENDAR_ICS_URL"] = settings["CALENDAR_ICS_URL"]
    else:
        print("Calendar disabled. The job will use all daily modes.")
    subprocess.run(
        [
            "gcloud",
            "secrets",
            "versions",
            "add",
            "mise-daily-config",
            f"--project={project}",
            "--data-file=-",
        ],
        input=json.dumps(config).encode(),
        check=True,
    )


if __name__ == "__main__":
    main()
