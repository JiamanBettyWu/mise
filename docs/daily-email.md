# Daily email setup

Production runs on Cloud Run at 7:30 AM Eastern. See the
[deployment and recovery guide](../deploy/daily/README.md).
The GitHub Actions workflow below is disabled and retained for rollback.
Pause Cloud Scheduler before re-enabling GitHub.

## 1. Get a Gmail App Password

A regular Gmail password won't work for SMTP. You need a one-off "app password".

1. Google Account → **Security** → enable **2-Step Verification** if not already on.
2. Visit [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Create one (any name, e.g. "mise"). Copy the 16-character password.

## 2. Configure the daily job

Put the following settings in the ignored repository-root `.env` and publish
them with the [deployment guide](../deploy/daily/README.md). Keep the GitHub
Actions repository secrets in sync if using the manual fallback.

| Secret | Value |
|---|---|
| `SUPABASE_URL` | `https://<project>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | (long jwt) |
| `ANTHROPIC_API_KEY` | `sk-ant-...` |
| `OPENWEATHERMAP_API_KEY` | (32-char hex) |
| `WEATHER_LAT` | e.g. `40.71` |
| `WEATHER_LON` | e.g. `-74.01` |
| `GMAIL_SENDER` | `you@example.com` |
| `GMAIL_APP_PASSWORD` | 16-char app password from step 1 |
| `EMAIL_RECIPIENT` | `you@example.com` |
| `FEEDBACK_SECRET` | any long random string — **must match the same secret in `.env` and Render** (signs the 👍/👎 links; Render verifies them) |
| `BACKEND_PUBLIC_URL` | `https://<your-render-app>.onrender.com` — base URL the job builds feedback links against |
| `CALENDAR_ICS_URL` | *(optional, #64)* Google Calendar "secret address in iCal format" URL. **Presence of this secret is the toggle** — set it to make the day's modes calendar-driven; leave it unset for the hardcoded three modes |

Keep `FEEDBACK_SECRET` identical in the local file, Cloud Run, Render and the
GitHub fallback. The sender signs both feedback and refinement links. Render
verifies them.

## 3. Check delivery

Use the Cloud Run check mode in the deployment guide to verify connectivity and
render all six controls without sending mail or recording recommendations.
For real deliveries, look for the completed execution and confirm receipt in Gmail.

## GitHub fallback and other schedules

The daily workflow is manual only. Pause Cloud Scheduler, wait for running
executions and confirm no email was sent for today before enabling the fallback.
**Run workflow** sends real mail and bypasses the Cloud Run date marker.
Disable the fallback again before resuming Cloud Scheduler.

- The **nightly orphaned-photo sweep** ([.github/workflows/sweep-orphaned-photos.yml](../.github/workflows/sweep-orphaned-photos.yml), `40 5 * * *` UTC) needs only `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` from the table above.
- A second cron, **Weekly preference inference** ([.github/workflows/infer-preferences.yml](../.github/workflows/infer-preferences.yml), #62), runs Sunday nights and needs **no new secrets** — it reuses `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `ANTHROPIC_API_KEY` from the table above. Trigger it the same way (Actions tab → Run workflow) to test.
