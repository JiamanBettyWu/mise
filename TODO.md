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

**Shipped 2026-12-21**

- [#181](https://github.com/JiamanBettyWu/mise/issues/181) (PR 2 of 3) → [PR #185](https://github.com/JiamanBettyWu/mise/pull/185) added a GitHub workflow that releases the daily email after CI. It is off until `DAILY_RELEASES` is `on`, and its Google Cloud access isn't set up yet.
- [#181](https://github.com/JiamanBettyWu/mise/issues/181) (PR 1 of 3) → [PR #184](https://github.com/JiamanBettyWu/mise/pull/184) added `deploy/daily/release.py`. The first supervised release put `55762d1` live that night.
- [PR #183](https://github.com/JiamanBettyWu/mise/pull/183) trimmed shared agent instructions and linked the technical guides.

**Open manual follow-ups**

- Check that the Dec 22 07:30 email arrives with its buttons and links. It is the first full run of the new image. If it is missing or wrong, see [Recovery](deploy/daily/README.md#recovery).
- Click a refinement link (#144) and check the landing page and history row (see below).
- After one week, check Cloud costs excluding trial credits. Review billing before the March 17 trial expiry.
- Check Monday’s inference run (#178/#149) for `wrote N, removed M prior`, the first `inference_runs` row and the Profile empty-state outcome.
- Check the next scheduled install for `Using CPython 3.11.17` (#171).
- Watch the first Render Anthropic call after #176 for a TLS error specific to Anthropic. The SDK now uses the OS trust store.
- In Render (#167), remove unused `GMAIL_SENDER`, `GMAIL_APP_PASSWORD` and `EMAIL_RECIPIENT` if set. Confirm `SERPAPI_API_KEY` is set.
- After #150’s secret-safe logging fix deploys, rotate SerpAPI, OpenWeatherMap and the Google Calendar secret ICS URL everywhere, including Secret Manager.
- Re-run the two `mcp_server` product demos after the SerpAPI quota resets (429).

See [SESSIONS.md](SESSIONS.md) for details and [AGENTS.md](AGENTS.md) for environment rules.

---

## Needs attention

- **CI upkeep** — [Dec 20 run](https://github.com/JiamanBettyWu/mise/actions/runs/50691284751) warned that `actions/checkout@v4` and `astral-sh/setup-uv@v5` target Node 20. Review upgrades. 350 passed, one opt-in live test skipped.
- **Journal link** — the Issues link in the `SESSIONS.md` header still points to `wardrobe-ai`. Confirm switching it to `mise`.
- **Rollback is unproven on real Google Cloud.** The first release succeeded, so it never ran. PR 3 rehearses it.
- **Pushing to main will control the daily email** once the workflow has access. Confirm two-factor login is on for the GitHub account.

## Next time I sit down, pick one

1. **Turn on GitHub releases for #181.** After a good Dec 22 email, follow [Set up access](deploy/daily/README.md#set-up-access) from step 2.
   Agents need Betty's OK before running `github-access.sh`. Keep `DAILY_RELEASES` off until a run started from GitHub says `Released`.
   Then PR 3: missed-release detector and failure demos on a rehearsal job, never on `mise-daily`.
2. **Check a refinement (#144/#145/#154).** Confirm the revised outfit appears, `item_ids` changed, the verdict cleared and `config.refined` is true.
   Look for `outfit_refine_route` and `outfit_refine` in `llm_usage`. Check web turn 2+ for cache reads.
3. **Re-run the overdue diversity report** using the [README command](README.md#diagnostics--evals-run-from-the-repo-root).
   Diff against `backend/evals/reports/diversity/2026-07-09.md` to assess satin-skirt alternation (#135).
   Baseline bottoms entropy 0.902, median gap 3d, repeats within 3d 61%.
4. **Watch a newly added item** for a week. If it never appears, revisit the deferred multiplier in [#159](https://github.com/JiamanBettyWu/mise/issues/159).
   Bulk adds dilute the prompt. Check the Cloud Run log near the candidate pool.
5. **Curate weekly inference (#62).** Keep tagging verdicts. In Profile, dismiss incorrect patterns (blocks re-emission) or use “Edit & own” to promote one to a hard preference.
   Check the review heartbeat for stale runs and watch for a shift toward open footwear in athleisure before adjusting the learned preferences prompt.
6. **Check a real-event morning (#64).** Look for `calendar: N event(s) → modes: …` in Cloud Run and the calendar explanation in the email.
7. **Sport-sandal experiment.** Tag bad Elevated picks with `specific_items` thumbs down. If they persist after several tags, revisit `SMALL_CATEGORY_MAX` (5→4) in `outfit_history.py`. Exclude athleisure.
8. **Spot-check catalog warmth (#18).** Correct inaccurate ratings. Backfill preserves non-null values.
9. **[#4](https://github.com/JiamanBettyWu/mise/issues/4)** — tune trip planner prompts after using the planner for Oaxaca.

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
