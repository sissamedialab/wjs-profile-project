# EO attention conditions owned by the EO system user only

Issue: wjs/wjs-help#207 (work item). Related: wjs/wjs-profile-project!1473 (note 73280, origin of the idea),
wjs/specs#3272 (AC dismissal, backend and frontend !1622), wjs/wjs-profile-project!1646 (specs#3186, open),
wjs/wjs-profile-project!1649 (specs#3447, open: the per-person stopgap this work replaces).

Language: English (confirmed). Base branch: `wjs-develop` (confirmed).

## Intent

Today every attention condition (AC) for the "eo" role is written once for the journal's EO system user
(`get_eo_user`) **and** once for every human in the EO group who has an `AccountRole` on the journal
(`ac_service._get_users_for_role`, EO branch). `HAS_UNREAD_MESSAGE` is the only exception: for EO it is a single
row owned by the EO system user (`unread_message_ac_owner`).

The goal is to apply the `HAS_UNREAD_MESSAGE` model to **all** EO ACs: an EO AC is a property of the article for
the editorial office as a whole, stored once, on the EO system user. Every EO person sees it and can act on it;
what one EO person does to it (dismiss, restore) is seen by all of them.

## Goals

- G1. Every AC written for the "eo" role is stored only for the EO system user of the article's journal.
- G2. Every EO person (anyone for whom `has_eo_role(user)` is true) sees the EO system user's ACs of the journal,
  as today, but without the "only if you have no row of your own" fallback.
- G3. Dismissal of an EO AC is **shared** (option A, chosen): any EO person can dismiss or restore an EO system
  user's AC; the new status is seen by all EO people.
- G4. The AC records who dismissed it (`dismissed_by`); the attention panel shows "Dismissed by <name>" on shared
  rows.
- G5. Existing per-person EO rows are cleaned up, so that no EO person keeps a stale duplicate.

## Non-goals

- No change to ACs for other roles (editor, director, reviewer, author, typesetter): they stay per person, with
  personal dismissal.
- No change to `HAS_UNREAD_MESSAGE` (already system-user-owned; still never dismissible).
- No change to which EO ACs exist, their conditions, messages or priorities (`STATE_ROLE_AC_MAP` is untouched).
- No routing of EO ACs to the "EO in charge" (`ArticleWorkflow.eo_in_charge`): out of scope.
- No timeline/log entry for dismissals.

## Anti-goals

- An EO person who also holds another role on a paper (editor, reviewer, author, typesetter, director; see
  `role_cache.compute_role_for_article`) must **not** lose the ACs of that other role, neither at runtime nor in
  the cleanup.
- A personal dismissal by one EO person must not silently hide an AC from the whole office during the migration
  (see D5).
- No EO AC may become impossible to dismiss for EO people (the read-only system row of today must become
  actionable).

## Constraints

- All EO writes and resolutions already go through `upsert_for_role` / `resolve_for_role` /
  `resolve_for_role_batch` with role `"eo"` (ac_service, logic.py, logic__production.py, the evaluator,
  `evaluate_blacklisted_author`). No call site writes an EO AC with `upsert_ac` directly.
- Dismissal ownership is checked in three places today: `_attention_conditions_by_article` (`dismissible` flag),
  `ToggleAttentionConditionDismissalView.test_func`, `ToggleAttentionConditionDismissal._check_conditions`.
- `upsert_ac` keeps a DISMISSED row dismissed and turns any other non-active status back to ACTIVE.
- MR !1646 (specs#3186), still open and based on `wjs-develop`, raises `SUBMISSION_CHECK_OVERDUE` "for all EOs" and
  its tests (`tests/test_iop_eo_hold.py`, around lines 119–145) assert rows on a human EO user. Whichever MR is
  merged second updates those assertions to the EO system user. Textual overlap is expected to be minimal
  (different hunks of `ac_service.py`).
- MR !1649 (specs#3447), still open and based on `wjs-develop`, is the stopgap for this work. It changes the same
  EO branch of `_get_users_for_role` to write a row for every active EO group member (no `AccountRole` filter,
  excluding other journals' system accounts via a new `get_eo_system_user_emails()`), and touches `managers.py`,
  `test_attentionconditions.py` and `CLAUDE.md`. If it merges first, rebasing this work conflicts in those hunks.
  This design's version wins, the helper is removed if nothing else uses it, and the D5 cleanup also resolves the
  per-person rows it created. If this work merges first, !1649 is superseded and can be closed.

## Approaches considered

1. **Single choke point (chosen).** Change the EO branch of `_get_users_for_role` to return only the EO system
   user; introduce one permission helper for "may act on this AC"; add `dismissed_by`; simplify `visible_to`; clean
   up existing rows. All ~20 EO call sites follow without edits.
2. **Per call-site switch** (a new `upsert_for_eo` helper used everywhere). Same outcome, ~20 call sites touched,
   and `_get_users_for_role("eo")` would keep returning a list nobody should use. Rejected.
3. **Keep per-person rows, synchronise dismissal across copies.** Does not meet the work item (rows for every EO
   person remain). Rejected.

Shared-dismissal options considered: A shared (chosen), B personal on a shared row (needs a "dismissed by" table,
reintroduces per-person data), C EO ACs not dismissible (undoes part of #3272 for EO).

## Design (decided)

### D1. Write path

`_get_users_for_role(article, "eo")` returns `[get_eo_user(article)]`. Docstrings/comments describing the old
"system user + humans" behaviour are updated. `upsert_for_role`, `resolve_for_role`, `resolve_for_role_batch` need
no change.

### D2. Who may act on an AC

A single helper (name left to the builder, e.g. `ac_service.can_toggle_dismissal(ac, user)` or a method on
`AttentionCondition`) returns true when:

- `ac.user_id == user.pk` (own AC, as today), **or**
- `ac.user_id == get_eo_user(ac.article).pk` **and** `has_eo_role(user)` (shared EO AC).

**Decided:** EO is cross-journal (see !1649), so there is no journal check. Any EO person may dismiss or restore
the shared EO ACs of any journal, just as they can already see them.

It is used by:

- `_attention_conditions_by_article` to set `dismissible` (replacing `ac.user_id == user.pk`);
- `ToggleAttentionConditionDismissalView.test_func`;
- `ToggleAttentionConditionDismissal._check_conditions` (the error message becomes something like "You cannot
  dismiss this attention condition."; wording is the builder's).

The `HAS_UNREAD_MESSAGE` and status checks in `_check_conditions` stay as they are.

### D3. `dismissed_by`

- New field on `AttentionCondition`: `dismissed_by = ForeignKey(Account, null=True, blank=True,
  on_delete=SET_NULL, related_name="+")`. Schema migration `0027_...` (no data).
- `ToggleAttentionConditionDismissal.run`: on dismiss, set `dismissed_by = self.user`; on restore, set it to
  `None`. Both saved with `update_fields`.
- **No more blind flip** *(builder's call)*: with a shared row, two EO people on stale panels would undo each
  other. The request carries the intended action (`dismiss` / `restore`, from the button's `hx-vals`, validated by
  the form). The logic applies it under the existing `select_for_update`. If the row is already in the target
  state, nothing is written and the panel is re-rendered with the current state; this is not an error.
- `upsert_ac`: when a row goes back to ACTIVE (re-raised after being resolved/expired/suppressed), clear
  `dismissed_by`. A DISMISSED row that stays dismissed keeps it.
- Resolvers do not need to clear it (a resolved row is not displayed; it is cleared when re-raised).
- The field applies to every AC, not only EO ones (personal dismissals record their owner); only the display is
  limited to shared rows (D4).

### D4. Read path and panel

- `AttentionConditionQuerySet.visible_to`: the rule stays as it is (own rows, plus the EO system user's rows for
  `HAS_UNREAD_MESSAGE` and for any code the viewer has no displayable row of their own for on that article), but
  the docstring is rewritten. The `own_displayable_row` subquery now has a different purpose. An EO person who also
  holds another role on the paper (director, editor, typesetter; `compute_role_for_article` never returns "eo")
  gets their own row for codes that role shares with EO: director {EDITOR_NOT_SELECTED,
  NEEDS_ASSIGNMENT_ESCALATED, REVIEWER_LATE_ESCALATED, EDITOR_IS_LATE}, editor {AUTHOR_REVISION_LATE_ESCALATED,
  AUTHOR_METADATA_LATE_ESCALATED}, typesetter {TYPESETTER_LATE}. The subquery keeps the shared copy from being
  shown next to that personal row with a second Dismiss button. *(Builder's call: the personal row, addressed to
  the person in their own role, wins; this preserves today's behaviour.)*
- `get_article_attention_conditions` / `get_articles_attention_conditions`: add `select_related("dismissed_by")`
  so the panel does not query per row.
- `attention_panel.html`, dismissed list: when `ac.dismissed_by` is set and differs from the viewer, show
  "Dismissed by <full name>" next to the message (translatable; exact markup is the builder's, following the
  existing panel style).

### D5. Cleanup of existing per-person EO rows

A one-shot management command (e.g. `cleanup_eo_attention_conditions`), run once after deploy and listed in the MR
"Required actions" as a manual step. It must be idempotent. It looks at every row with status ACTIVE or DISMISSED
whose user is **not** the EO system user of the article's journal and whose code is an EO code (any code listed
for role `"eo"` in `STATE_ROLE_AC_MAP`, in any state, plus `PRODUCTION_EXPORT_SEND_FAILED`). It resolves the row
**unless** that user currently holds a role on that article for which the same code is mapped in
`STATE_ROLE_AC_MAP`, in any state. The role comes from `get_or_refresh_role_cache_entry`, normalised
*(builder's call)*: `current-reviewer` → `reviewer`, `coauthor` → `author`, `past editor` → no role.

The filter deliberately does not look at EO group membership *(builder's call)*. That way it also cleans up rows
left on people who have since left the EO group, which `visible_to` would otherwise keep showing them. The rule
stays safe because a row that a current role legitimately produces is always kept. The command prints the count
of resolved rows and supports `--dry-run`.

Personal dismissals on the resolved rows are **not** carried over to the shared row (it stays as it is, normally
ACTIVE): one person's dismissal must not hide the AC from the whole office. The EO system user already has every
EO row (it was always included in the EO branch), so no AC disappears.

Why a command and not a data migration: the decision needs the role cache and live `ac_service` constants, which
historical models in a `RunPython` migration cannot use reliably.

**Addendum (2026-12-02, after the MR review, decided by the team in !1670):** D5 is superseded on two points.
(1) Personal dismissals **are** carried over: dismissing takes a deliberate action, so when at least one EO person
had dismissed their copy and the shared row is still ACTIVE, the shared row becomes DISMISSED, with the most recent
dismisser as `dismissed_by`. An already dismissed shared row keeps its dismisser; a resolved one is left alone.
(2) The per-person rows are **deleted** instead of resolved, in any status (already resolved ones included), so that
the per-article AC page no longer lists stale copies. The role check is kept, the role is computed with
`compute_role_for_article`, and the whole run is one transaction. The command stays manual, with `--dry-run`.

### D6. Tests

- Update the existing tests that rely on per-person EO rows or personal EO dismissal, notably in
  `tests/test_attentionconditions.py`: `test_eo_member_sees_each_normal_ac_once`, `test_eo_dismissal_is_personal`
  (becomes "EO dismissal is shared"), `test_eo_without_personal_row_sees_system_row_read_only` (becomes
  "dismissible"), `test_article_attention_marks_fallback_rows_not_dismissible`, plus EO assertions in the other
  `test_attentionconditions_*.py`, `test_blacklisted_author.py`, `test_production.py`,
  `test_resend_production_zip.py`, `test_checks_after_acceptance.py`, `test_late_acs_disabled_reminders.py`,
  `test_ready_for_typesetter_timeline.py` where they filter on a human EO user. Some tests call `upsert_ac`
  directly for EO codes on human users (`test_attentionconditions_accepted.py:162`,
  `test_resend_production_zip.py:195`): move them to the EO system user.
- New tests: EO writes create only the system user's row; any EO person can dismiss/restore a system-user AC and
  the change is visible to another EO person; a non-EO user cannot toggle a system-user AC (view returns 403, logic
  raises); `dismissed_by` set/cleared on dismiss/restore/re-raise; panel shows "Dismissed by"; cleanup command
  resolves duplicate EO rows, keeps rows of another role held by an EO person, is idempotent, honours `--dry-run`.
  Also: an EO person who is the journal's director sees a shared code once (their personal row); a stale "dismiss"
  on an already dismissed row is a no-op, not a restore.

### D7. Docs

Update `wjs/plugins/wjs_review/CLAUDE.md` (sections on dismissal and on EO ACs, around lines 105–150) and the
docstrings touched above. While there, fix the outdated names already in that file: `ArticleAttention` →
`ArticleAttentionConditions`, `get_article_attention()` → `get_article_attention_conditions()`,
`article_attention` filter → `article_attention_conditions`, `_prefetched_attention` →
`_prefetched_attention_conditions`.

## Left to the builder

- Name and location of the permission helper (D2) and of the cleanup command (D5).
- Exact wording of the error message and of the "Dismissed by" label, and their markup.
- How to compute the set of EO codes in the command (derive from `STATE_ROLE_AC_MAP` rather than hard-code).
- Whether the per-article AC list page for EO (`views.py`, `by_user_and_relevance`) shows `dismissed_by`
  (optional, nice to have).
