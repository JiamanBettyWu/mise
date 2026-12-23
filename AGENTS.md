# AGENTS.md

## Session start

- Use “Current state” in [TODO.md](TODO.md). Read it if Baton hasn't
  already supplied it.
- GitHub Issues and Projects track work. For a scoped issue, start with
  the issue body. For “what's next?”, read the latest [journal entry](SESSIONS.md).
  When resuming work, read the relevant dated entry.

## Common commands

Run from `backend/` unless indicated. Use [README.md](README.md#local-development)
for setup, frontend commands and evaluation examples.

```bash
uv sync
uv run uvicorn main:app --reload --port 8000
uv run pytest                                  # offline, free
uv run black . ../jobs && uv run isort . ../jobs
```

- Set `SKIP_PURCHASE_SEARCH=1` on the dev server to conserve SerpAPI quota.
  Other live calls still run.
- `RUN_E2E=1 uv run pytest` uses live APIs. The trip and recommendation evals
  make paid Claude calls even though the scenarios are offline.
  The diversity report reads live history for free. Commit saved reports.
- From the repo root, `uv --project backend run python jobs/backfill_warmth.py --dry-run`
  previews changes. Removing `--dry-run` writes to the database.
- **Running `jobs/daily_outfit.py` sends real email.** See the
  [daily runbook](deploy/daily/README.md) for deployment checks and manual delivery.

## Architecture map

Read the relevant service and guide before changing a flow.

- **Daily outfits** — [recommend.py](backend/services/recommend.py) runs
  straight-line Python shared by web generation and the daily job.
  See the [algorithm](docs/recommendation-algorithm.md) for weather filtering,
  sampling, prompt signals and calendar modes.
- **Trip planning** — [trip_planner.py](backend/services/trip_planner.py).
  Read the [graph guide](docs/trip-planner.md) before changing the parallel
  join, forecast fallback, search or streaming order.
- **Refinement** — [outfit_refine.py](backend/services/outfit_refine.py).
  [Web and email](docs/outfit-refinement-design.md) share the current history
  row. Only web turns share conversation state. Preserve verdict clearing
  and the `refined` marker when replacing items.
- **Weekly inference** — [preference_inference.py](backend/services/preference_inference.py).
  Read [feedback design D8](docs/feedback-loop-design.md#d8--weekly-preference-inference-re-derive-cite-never-overwrite-62)
  before changing evidence, rejected preferences, insert-before-delete ordering
  or run logging. Learned preferences yield to user-authored constraints.

## Project guardrails

- Use one root `.env`. Resolve it relative to `__file__`. A second
  `backend/.env` can silently change settings across entry points.
- [Auth](backend/auth.py) gates protected routers with `require_password`.
  The [web client](frontend/src/services/api.js) stores the shared password
  in `localStorage` and sends `X-App-Password` against `APP_PASSWORD`.
- Keep the [Supabase service role](backend/db/supabase.py) server-side.
  It bypasses row-level security. Every new table migration must include
  `alter table public.<table> enable row level security;`.
  [CI checks RLS enable statements and table names](backend/tests/test_sql_rls.py).
  Manually verify that the migration grants no public access through policies.
- Always run [ensure_under_limit](backend/services/image.py) on uploads,
  even after client resizing. Store the converted bytes using their returned
  MIME type and send the same bytes to vision.
- When changing `OUTFIT_SYSTEM_PROMPT`, append the SHA-256, date, PR and
  description to the [prompt registry](backend/evals/prompt_versions.md).
  Preserve old entries for historical cohorts.
  [CI checks registration](backend/tests/test_config_fingerprint.py).

## Deploy surface

- [Python environment](docs/deploy.md#why-the-python-pins-matter) — keep
  `backend/uv.lock` and `backend/.python-version` as the shared pins.
  Omit `python-version` from `setup-uv` to avoid overriding the interpreter.
  Use `uv sync --locked` in CI, `uv sync --frozen --no-dev` in production
  and `uv run --no-sync` after production installs.
- Render (backend) and Vercel (`frontend/`) auto-deploy from `main`.
  Change Render settings in its dashboard and mirror them in
  [render.yaml](render.yaml). Render ignores that file.
  Apply required database migrations before deployment.
- Cloud Scheduler invokes [Cloud Run](deploy/daily/README.md) at 07:30
  America/New_York. **Merging does not update the daily email by itself.**
  With the repository variable `DAILY_RELEASES` set to `on`, the
  [release workflow](.github/workflows/release-daily.yml) releases daily changes
  after CI passes on main. Otherwise run `deploy/daily/release.py release`.
  `check-daily-release.yml` runs twice a day and fails if a release was missed.
  Keep the GitHub daily workflow (`daily-outfit.yml`) disabled for rollback.
  Read daily logs with `gcloud run jobs logs read mise-daily --region=us-east1`.
  Weekly inference and photo cleanup run on GitHub Actions
  (`gh run view <id> --log`).
- Keep `FEEDBACK_SECRET` identical in root `.env`, Cloud Run's Secret Manager
  config, Render and GitHub rollback secrets. Cloud Run signs links and
  Render verifies them. Set `BACKEND_PUBLIC_URL` for links.
  `CALENDAR_ICS_URL` enables [calendar modes](docs/daily-email.md).
  Cached feeds may miss same-morning additions.

## Project conventions

- Read [DESIGN.md](DESIGN.md) before UI work. Update its principles,
  vocabulary or decisions log in the same commit as the visual change.
- Update technical docs in the same PR as code. Keep durable environment
  rules here. Link to implementation details and rationale in guides or code.
- Branch per issue (`feat/issue-N-...` or `fix/...`). Use `Closes #N` in PRs.
  In this solo repo, skip self-approval and use Merge directly.
- Labels include `enhancement`, `bug`, `tech-debt`, `prompt-tuning`, `langgraph`.

### Session handoff

- Before ending a substantive session, suggest the Baton handoff command
  for the current host (`$baton:handoff` in Codex, `/baton:handoff` in Claude Code).
  Wait for Betty to explicitly request a handoff before updating `TODO.md`, `SESSIONS.md`, or
  `LEARNINGS.md`. Merging a PR does not trigger a handoff.
- During handoff, follow the Baton skill and preserve these project conventions.
  Add one dated entry at the top of `SESSIONS.md` covering the whole session.
  Link each merged PR and record it with its associated issue, if any, in the
  closed-PR ledger.
- Refresh “Current state” and “Next time I sit down” in `TODO.md`. Remove
  completed work from pending lists. Keep “Current state” in two bullet groups,
  **Shipped &lt;date&gt;** (one issue → PR per bullet) and **Open manual follow-ups**.
  Limit each bullet to about three lines and link to `SESSIONS.md` for detail.
- Propose non-obvious lessons before writing handoff files. Only append
  confirmed entries to `LEARNINGS.md`, in chronological order, using two
  informal first-person lines per entry.
- After committing the handoff on `main`, push it. This overrides Baton's
  “Do not push” rule. If other unpushed commits would go with it, list them and
  ask first. Never force-push.
- Then delete stale local branches. A branch is stale only if its PR is merged and
  its tip is the PR's final commit (`headRefOid` in `gh pr list --state merged`).
  These need `git branch -D`, because squash merges make `-d` refuse. List any
  other leftover branches and stashes, and leave them alone.
