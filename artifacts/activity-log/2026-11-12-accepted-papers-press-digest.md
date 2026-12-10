## 2026-11-12 — Weekly digest of accepted papers for the press office
**What:** On fixed weekdays per journal (JCOM Fri, JCAP/JSTAT Wed+Fri), one email per journal to `jnews@sissamedialab.it` lists the papers accepted since the previous digest. New `send_accepted_papers_digest` command, run daily at 08:00 by `install_wjs_cron`.
**Why:** The press office plans coverage around recent acceptances; until now WJS only notified it at publication (#1705) and at withdrawal after acceptance (#2032).
**Decisions:**
- Schedule and recipients in the Django setting `WJS_ACCEPTED_PAPERS_PRESS_DIGEST` (EO decision, not editable from admin); subject/body are journal settings.
- Per-journal `AcceptedPapersDigest.last_sent` (Newsletter pattern): the first run only records the start; a failed send keeps `last_sent`, so the next run retries the whole period; an empty period still advances it.
- Papers filtered by `date_accepted` in `(last_sent, now]` **and** by the new `states_when_article_is_considered_accepted`. The issue suggested the production states + `PUBLISHED`, but that list misses `SEND_TO_EDITOR_FOR_CHECK` and `PUBLICATION_IN_PROGRESS`. The state filter is required because `rollback_acceptance` keeps `date_accepted`.
- The command ends the period 5 minutes before the run (`SETTLE_DELAY`), so an acceptance whose transaction is still open is listed next time instead of being skipped forever (found by the final review).
- `--force` skips only the weekday check; unlike the newsletter's `force` it does not reset the period.
- Open questions answered with the issue's defaults: authors separated by commas only (shared `article_authors_string`), cron at 08:00.
- Migration 0024 hand-written: `makemigrations` also emits pre-existing proxy-model drift unrelated to this change.
- e2e: no frontend-interactive surface, Playwright skipped (mode: skip).
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | superpowers:brainstorming (inline) | ≈25k | ≈10m |
| Design | superpowers:writing-plans (inline) | ≈20k | ≈8m |
| Implementation | superpowers:executing-plans (inline) | ≈90k | ≈45m (incl. 19m full suite) |
| Review | code-reviewer subagent (opus) | ≈93k | ≈2m |
| Review | code-eval, doc-sync (inline) | ≈10k | ≈3m |

**Considered & dropped:** setting a lag inside the service (would change every test's period bounds; the command is the only place that captures `now`); `select_for_update` against concurrent runs (deferred, see below).
**Follow-ups:**
- Deferred review minors: concurrent runs (cron + manual `--force`) can send the same digest twice; the command exits 0 even when a journal failed; configured codes with no `Journal` row are skipped silently; titles with inline markup (`<i>`, `<sub>`) show escaped tags, as in the #2032 email; N+1 queries for the author list.
- Migration number 0024 collides with other unmerged branches: renumber whichever merges second.
- Deploy: migrate, run the settings setup command, run `install_wjs_cron` once.
- Update the wiki page Notifications/Accepted papers digest (issue DoD).
- Local env: `pytest_freezegun` imports `distutils` (gone in py3.13), so tests run with `-p no:freezegun`.
**Refs:** wjs/specs#1099; spec `artifacts/specs/2026-11-11-accepted-papers-press-digest-design.md`; plan `artifacts/plans/2026-11-11-accepted-papers-press-digest.md`. Eval: 80% — artifacts/evaluations/2026-11-12-accepted-papers-press-digest.md
