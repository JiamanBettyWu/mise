# TODO

The concise "what's next" for mise. **[GitHub Issues](https://github.com/JiamanBettyWu/mise/issues)** + the
**Projects board** are the
source of truth for tracked work; this file is the forward-looking scratchpad.

- **Session history** (what got done, when) lives in **[SESSIONS.md](SESSIONS.md)**.
- **Conventions** (branch naming, solo-merge, labels, the post-PR doc sweep) live
  in [AGENTS.md](AGENTS.md) → "Project conventions".

> If a scratch idea matures, promote it to a GitHub Issue and delete the line.

---

## Current state

**Shipped 2026-12-20 (latest session)**

- [PR #182](https://github.com/JiamanBettyWu/mise/pull/182) protects the production image. The reviewed daily build passed the no-send check and Scheduler is enabled.

**Open manual follow-ups:**

- **Dec 21** — confirm one morning email arrives with both feedback buttons and all four refinement links.
- **After one week** — check Cloud costs excluding trial credits. Review billing before the March 17 trial expiry to avoid an interruption.
- **Glance at Monday's inference cron log after #178 (#149)** — the `[done]`
  line should read `wrote N, removed M prior`, `select * from inference_runs`
  should show its first row, and the Profile "Learned" empty state (if still
  empty) should name an outcome instead of the bare sentence.
- **Watch the first Anthropic call on Render after #176** (next trip plan or
  web recommendation). The SDK now verifies TLS via `truststore` (OS store, not
  certifi); an Anthropic-only certificate error while OWM/SerpAPI/Supabase
  work is the tell. Green = nothing to do.
- **Click a refine chip in the next daily email (#144)** — confirm the landing
  page shows the revised outfit and the row's `config` gained `refined: true`.

- **Render dashboard cleanup (#167):** delete `GMAIL_SENDER`,
  `GMAIL_APP_PASSWORD`, `EMAIL_RECIPIENT` if set (nothing on Render reads
  them); confirm `SERPAPI_API_KEY` is set.
- **Glance at the next scheduled cron log** — the install step should say
  `Using CPython 3.11.17` (first scheduled run since #171 changed how the
  crons pick Python).
- **After #150's secret-safe logging fix deploys, rotate URL-carried
  credentials** in every configured location: SerpAPI, OpenWeatherMap, and the
  Google Calendar secret ICS URL. Deploy first so the replacements cannot be
  written straight back into logs.
- **SerpAPI quota exhausted (429)** — re-run the two `mcp_server` demos for real
  products once it resets.
- **Re-run `diversity_report.py --exclude-default --save`** and diff against the
  2026-07-09 report.

Full detail lives in [SESSIONS.md](SESSIONS.md); durable environment facts
live in [AGENTS.md](AGENTS.md), not here.

---

## Needs attention

- **CI upkeep** — [Dec 20 run](https://github.com/JiamanBettyWu/mise/actions/runs/50691284751) warned that `actions/checkout@v4` and `astral-sh/setup-uv@v5` target Node 20. Review upgrades. 350 passed, one opt-in live test skipped.
- **Journal link** — the Issues link in the `SESSIONS.md` header still points to `wardrobe-ai`. Confirm switching it to `mise`.
- **Credentials** — the daily settings, including the calendar feed, now live in Secret Manager too. Include it in the pending rotation above.
- **Local cleanup** — autostash `2bd4881` contains pre-merge documentation edits. Review before discarding it. Do not reapply it over the merged docs.

## Next time I sit down, pick one

1. **Watch whether a newly added item actually gets picked (#159).** Add
   something and glance at the next few mornings. If a fresh piece shows up
   within a week, the prompt lever was enough and the deferred
   `NEW_ITEM_BOOST` multiplier stays unbuilt; if it doesn't, that's the
   trigger to build it (~1.5× decaying over 14 days, spec in
   [#159](https://github.com/JiamanBettyWu/mise/issues/159)). Caveat when
   reading it: every existing item has a real `created_at`, so a recent bulk
   add would name several items at once and dilute the nudge — the Cloud Run
   log shows the block's contents near the candidate-pool line.
2. **Spot-check the #145/#154 data trail after a refined day** — the flows ran
   live, but glance once at the row: `item_ids` updated + verdict cleared,
   `config` gained `refined: true`, `llm_usage` has
   `outfit_refine_route`/`outfit_refine` rows, and whether turn 2+ shows
   cache reads on `outfit_refine` (the new `cache_control` split at work).
3. **Re-run `diversity_report.py --exclude-default --save` (overdue — was
   planned for late July)** and
   git-diff against `backend/evals/reports/diversity/2026-07-09.md` — confirm
   the #135 fix breaks the satin-skirt alternation in production (watch
   bottoms entropy 0.902, median gap 3d, % repeats ≤3d 61%).
4. **Let the weekly inference job (#62) accumulate, and curate it.** The Sunday
   cron (`20 1 * * 1`) re-derives inferred prefs from the whole verdict history
   each week — keep clicking/tagging thumbs; volume is the whole game. Each week
   glance at Profile → *Learned from your feedback*: dismiss any statement that
   doesn't ring true (that **tombstones** it — the job won't re-emit it), or
   "Edit & own" to promote it to a hard pref. The "reviewed N days ago"
   heartbeat flags if the cron ever stops.
5. **Confirm inferred prefs actually shift generation** — they ride the prompt as
   *soft* "Learned preferences", so watch whether athleisure picks drift toward
   open footwear over the next several days. Lever if too weak/strong: the
   "Learned preferences" bullet in `claude.py`.
6. **Check the first real-event morning for #64's events path** — the empty-day
   path is verified live; on a morning with calendar events the Cloud Run log
   should show `calendar: N event(s) → modes: …` and the email should carry the
   📅 explanation line.
7. **The sport-sandal experiment** (decided 2026-06-12): the footwear floor
   works; the model just keeps *choosing* the sandal. Plan: tag the sandal with a
   `specific_items` 👎 when it's a bad pick and let the multiplier suppress it.
   If it still dominates after a few tagged verdicts, the principled fix is
   `SMALL_CATEGORY_MAX` 5→4 in `outfit_history.py`. NB: the first #62 run *liked*
   the sandal in athleisure — keep the experiment scoped to Elevated/dressy.
8. **Spot-check inferred warmth values in the catalog UI** — open a handful of
   items and correct any rating that looks off (corrections stick; backfill never
   overwrites non-null). The prompt reasons over these numbers daily (#18).
9. **[#4](https://github.com/JiamanBettyWu/mise/issues/4)** — tune trip
   planner prompts after a real trip (best done *after* actually using the
   planner for Oaxaca).

Deferred for later — [#181](https://github.com/JiamanBettyWu/mise/issues/181) automates daily releases, rollback and version checks.

Other tracked-but-not-urgent: [#1](https://github.com/JiamanBettyWu/mise/issues/1)
(catalog by categories), [#136](https://github.com/JiamanBettyWu/mise/issues/136) (cross-family
LLM judge + thumbs calibration, split from the now-shipped #118; learning-track),
[#155](https://github.com/JiamanBettyWu/mise/issues/155)
(per-turn outfit snapshots in the refine state so "go back to the original
shoes" works — deferred until a real undo moment),
[#146](https://github.com/JiamanBettyWu/mise/issues/146) (Insights
dashboard: drift trends + usage, multi-user-ready). See the
[issue list](https://github.com/JiamanBettyWu/mise/issues) for status.

---

## Scratch — not yet promoted

Things I might do but aren't worth an issue yet. Move up to Issues when they
firm up.

- **"Undismiss" affordance for rejected inferred-pref tombstones** (from
  #149's context): all 5 inferred prefs ever produced are `rejected`, several
  likely from #61/#62 UI testing, which blocks re-emergence and keeps weekly
  runs at 0. Today resurrection is a manual DB status flip. File if the empty
  panel keeps nagging.

- **Option A multi-photo upload** (select N photos, one item per photo) — sibling
  of [#24](https://github.com/JiamanBettyWu/mise/issues/24)'s B-lite path.
  File separately if pursued.
- V2 ideas (deferred from trip planner spec): day-by-day outfits,
  multi-destination.

---

## Larger plans (not in the issue tracker yet)

Plans too big for a single issue. Each gets split into a sequence of issues/PRs
when we're ready.

- **[Multi-user support](docs/multi-user-plan.md)** — let 3-5 friends use their
  own wardrobes. Deferred until the "friend-ready" milestone (see doc for the
  gating checklist).
