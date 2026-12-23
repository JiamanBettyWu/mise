# Session log

Reverse-chronological journal of what got done each working session. This is
history; for **what to do next** see [TODO.md](TODO.md), for tracked work see
[GitHub Issues](https://github.com/JiamanBettyWu/mise/issues), and for
non-obvious gotchas see [LEARNINGS.md](LEARNINGS.md).

> Append a new dated entry at the top after each working session / merged PR.
> Keep TODO.md lean — only the current-state pointer there links back here.

Older entries, and the closed-PR ledger up to PR #186, are archived in
[`sessions/`](sessions/). Links to local files inside archived entries were
written for the repo root, so they no longer open from there.

---

## 2026-12-23 — The daily email releases itself, and rollback works on real Google Cloud (#181 closed)

**Automatic releases are on.** Betty confirmed the Dec 23 email and its photo rows looked right, so `DAILY_RELEASES` was set to `on` at 10:30 Eastern. The first fully automatic release came from merging PR #188: `Tests` passed, then the [release run](https://github.com/JiamanBettyWu/mise/actions/runs/51401284376) released `8660cf5`, build `71eda81b-960f-4251-b280-e3fef15c6431`, digest `sha256:686f9f938cd5…`, in under three minutes from the merge. A separate look at Google Cloud confirmed send mode, the 07:30 schedule and `production-previous` on `23c4774`. Merging PR #187 then showed a [correct skip](https://github.com/JiamanBettyWu/mise/actions/runs/51404898084), because no daily input changed.

**We built a missed-release detector, then dropped it.** #181 asked for detection independent of the release workflow. The first version of PR #187 (`d83d26f`) had a `release.py missed` command, a scheduled workflow, and a script for a read-only account with its own login pool. Betty asked if a daily job was really necessary. It wasn't: a missed release only means slightly older code until the next merge, and failed tests or releases already fail their run. The one likely silent case was a release deferred between 07:00 and 08:59 Eastern, so that now fails its run instead of only warning. #181 records the dropped criterion under "Out of scope". The accepted gap is a release that never starts, for example because the workflow is disabled. `release.py plan` shows it. The detector's account, pool and access script never ran on Google Cloud.

**The rehearsal.** `deploy/daily/rehearse.py` runs the real release code on a temporary `mise-daily-rehearsal` job, moving between production's current and previous images, so it builds nothing. It can't send email: nothing runs that job, and without `DAILY_MARKERS_BUCKET` `jobs/cloud_daily.py` crashes before making an outfit. The final run, from `7729bc3`, passed all four demos: failed candidate check, mismatch with rollback, cancellation (SIGTERM after the image and tag moved) with rollback, and a successful release. Production was identical before and after, and the temporary jobs and tags are deleted. We ran it from Betty's Mac because `mise-releaser` can't create jobs and we didn't want to give it more access.

**The calendar error, and three wrong turns.** The first two rehearsal runs both stopped at the third demo because the candidate check couldn't read the calendar feed. The log said only `UpstreamHTTPError`.
- First it was called a brief glitch and rerun. The same step failed again, so the rerun taught us little.
- Then we suspected a rate limit, and tested it with six requests from Cloud Run and two from the Mac. All eight worked, so we dropped the idea.
- After PR #188 started logging the status, the third run showed it was a 429 after all, in two of three real checks. The first came about 12 minutes after the previous calendar request from Cloud Run, so our own requests may not be the whole cause. Shared Cloud Run addresses are a guess `(unverified)`.

The 429 can also hit the 07:30 email, which would then use all outfit modes without saying why. The logs show the calendar working on Dec 17 and Dec 21 to 23. [#189](https://github.com/JiamanBettyWu/mise/issues/189) covers retries.

**Making the release check match the email.** The email survives a calendar failure, but the check blocked the release. [PR #188](https://github.com/JiamanBettyWu/mise/pull/188) took three versions, because `/code-review` found the first two let too much through: first parsing bugs and broken links, then malformed links such as `webcal://`, which have no status code. The final rule lists what may pass (timeouts, connection errors, server errors, 429), and everything else blocks. A mistyped hostname still looks like an outage and passes with a warning. We accepted that.

**Other review results.** `/code-review` on PR #187 found three issues in `rehearse.py`, all fixed in `7aa9758` with tests: it compared commits before fetching, it only warned if production had changed, and a second error could hide the first. The review of #188 also found that `calendar_modes` can log event text when the feed can't be parsed. That is older than this work. Cloud Run logs are private, but the disabled fallback workflow would write to public Actions logs. It is part of #189.

**Validation.** Offline suite 447 passed, 1 skipped. CI passed on both PRs and on main. See the three newest December entries in [LEARNINGS.md](LEARNINGS.md).

**Still unproven.** A deferred release failing its run on GitHub, a rollback run by `mise-releaser`, and queueing several releases.

---

## Closed-PR ledger

A compressed index of what shipped, grouped by session (newest first). Full
narrative for each is in the dated entries above. PR #186 and earlier are in
[`sessions/`](sessions/).

- **2026-12-23** — [PR #187](https://github.com/JiamanBettyWu/mise/pull/187) rehearses release failures on a separate job and makes deferred releases fail their run. PR 3 of 3 for [#181](https://github.com/JiamanBettyWu/mise/issues/181), now closed.
- **2026-12-23** — [PR #188](https://github.com/JiamanBettyWu/mise/pull/188) stops a brief calendar outage from blocking a release. It was the first fully automatic release. Also for [#181](https://github.com/JiamanBettyWu/mise/issues/181).
