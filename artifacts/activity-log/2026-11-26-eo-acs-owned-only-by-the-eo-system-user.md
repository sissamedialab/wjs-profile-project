## 2026-11-26 — EO attention conditions owned only by the EO system user, with shared dismissal
**What:** Every "eo" attention condition is now stored once, on the journal's EO system user, instead of once per EO person. Any EO person, on any journal, can dismiss or restore it for the whole office. The panel shows "Dismissed by <name>". A one-shot command, `cleanup_eo_attention_conditions [--dry-run]`, resolves the old per-person rows.
**Why:** wjs-help#207, following up !1473 (note 73280): apply to all EO ACs what `HAS_UNREAD_MESSAGE` already did. Per-person copies duplicated every EO AC, and since #3272 they made dismissal personal, so one EO person setting an AC aside didn't tell the others it had been handled.
**Decisions:**
- **Single choke point.** Only the EO branch of `_get_users_for_role` changed. The ~20 `upsert_for_role("eo")` / `resolve_for_role("eo")` call sites needed no edits.
- **Shared dismissal (option A).** One rule, `ac_service.can_toggle_dismissal` (the owner, or `has_eo_role` for an EO system user row), is used by the `dismissible` flag, the view and the logic. There is no journal check: EO works across journals (!1649).
- **Explicit action.** The toggle request carries `action` (dismiss/restore), so two people on stale pages can't undo each other: a repeated click is a no-op under the row lock. A request without `action` shows "This page is out of date: reload it and try again."
- **`dismissed_by`.** A nullable FK, `SET_NULL`, added by migration 0027. It is set on dismiss, cleared on restore, and cleared when a resolved AC is raised again.
- **`visible_to` keeps its fallback subquery.** An EO person who is also the paper's director, editor or typesetter sees their personal row of that role, not the shared copy as well.
- **Cleanup via a management command, not a data migration.** It needs the role logic. It uses `compute_role_for_article` directly (exact for a one-shot) and keeps any row that the person's current role produces. It ignores EO group membership, so former EO members are cleaned up too. Personal dismissals are not carried over to the shared row.
- **Base branch `wjs-develop`**, not !1646. The overlap is small, and whichever MR merges second updates the per-person EO assertions in !1646's `test_iop_eo_hold.py`.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | general-purpose (builder check of the design) | ≈102k | ≈1.5m |
| Implementation | subagent-driven-development, Sonnet implementers (6 tasks + 1 fix round + final fix wave) | ≈615k | ≈74m (≈35m of it full-suite runs) |
| Review | Sonnet task reviewers and scoped re-reviews (6) | ≈434k | ≈2.5m |
| Review | Opus task reviewers (Task 3 permission rule, Task 5 cleanup) | ≈176k | ≈2m |
| Review | Opus final whole-branch review | ≈158k | ≈4.5m |

**Considered & dropped:**
- Rewriting each EO call site around a new `upsert_for_eo` helper: same result, ~20 edits.
- Keeping per-person rows and syncing the dismissal across them: doesn't meet the work item.
- Personal dismissal on a shared row: would need a "dismissed by" table, bringing per-person data back.
- EO ACs not dismissible: would undo part of #3272 for EO.
- Limiting the toggle right to the paper's journal: EO is cross-journal.
- Fixing the cross-journal typesetter listings: the user accepted it as a known limitation.
**Follow-ups:**
- After deploy, run `cleanup_eo_attention_conditions --dry-run`, then without `--dry-run`, in a quiet period: the run isn't atomic. Until it runs, the old per-person rows stay visible and are no longer refreshed. On the local dev DB the dry run found 190 rows.
- Known limitation: for EO, the typesetter listings (which span journals) show only the current journal's shared EO ACs.
- Merge order with !1646 (IoP hold, asserts per-person EO rows) and !1649 (per-person stopgap, superseded by this work; its `get_eo_system_user_emails()` helper becomes removable).
- Pre-existing, not ours: `makemigrations --check` reports 5 proxy models in `advanced_admin` with no migration (since eebdb414).
- Parked minors: the cleanup recomputes the role per row; the per-article AC page doesn't show `dismissed_by`.
- Gotchas: `pre-commit run --all-files` skips untracked files, so lint new files with `--files`. Locally, `-n7` exhausts Postgres locks (use `-n2`). The local site must be reached through `jcom.local:8000`, not `127.0.0.1/JCOM/`.
**Checks:** Eval: 80% — artifacts/evaluations/2026-11-26-eo-acs-system-user-only.md. Full `wjs_review` suite: 1825 passed, 0 failed. Ad hoc Playwright check passed (dismiss by one EO person, seen by another as "Dismissed by…", restore). Web quality audit skipped (mode b).
**Refs:**
- wjs/wjs-help#207
- Related MRs: !1473, !1622 (#3272), !1646, !1649
- Spec: artifacts/specs/2026-11-26-eo-acs-system-user-only-design.md
- Plan: artifacts/plans/2026-11-26-eo-acs-system-user-only.md
