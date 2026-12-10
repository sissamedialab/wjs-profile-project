## 2026-11-19 — Hold IoP new submissions for the EO check (specs#3186)
**What:** New (v1) submissions to journals in `IOP_JOURNALS` now stop in "Paper might have issues" (with an EO in charge) until EO or Director releases them, automatically (journal's assignment rule) or manually (Editor to be selected). A 36 h time-based overdue AC goes to all EOs; the author sees "Submitted".
**Why:** The EO must check pdf vs metadata (affiliation, access mode, #473) before the review starts; the state existed but was unreachable, its article page crashed, and "Queue for review" was a buggy GET.
**Decisions:**
- Hold = one more check function after `check_blacklisted_authors` (blacklist AC still fires); `dispatch_checks` assigns the EO in charge also on failure.
- PMHI rules apply to every PMHI paper, never re-checking `IOP_JOURNALS` (switch-off safe); `submission_to_check` removed, `submission_check_overdue` takes its slot in the PMHI map, so existing exits (HandleDecision, withdrawal) already resolve it.
- `HandleDecision` stores no `EditorDecision` when there is no review round (option A, no migration); archived lists fall back to `latest_state_change`. "Requires resubmission" rejected server-side in PMHI (#3389).
- `ReleaseHeldSubmission` (POST, `select_for_update`, `has_transition_perm`) replaces `AdminActions`/"Queue for review"; reuses the `requeue_article_*` settings for the log.
- One rule `permissions.hides_state_from_user` drives both label and badge CSS.
- Final review found "Mark as not suitable" still crashing through the decision view in LaTeX-report journals (JCAP): LaTeX conversion/preview now require an editor assignment.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | general-purpose (builder check) | ≈118k | ≈3m |
| Review | general-purpose, opus (final whole-branch review) | ≈202k | ≈6m |

**Considered & dropped:** dedicated hold setting (kept `IOP_JOURNALS`, as in the issue); nullable `EditorDecision.review_round` or a placeholder round; `post_transition` receiver for AC cleanup; user-aware `state_label` property.
**Follow-ups:** deferred minors from the final review (DecisionForm still lists "Requires resubmission" in PMHI; staff-not-EO 403 on "Mark as not suitable"; no confirm on release buttons; one error message for permission vs state; scope the no-review-round branch to PMHI; stronger "Submitted" assertion). Under `-n3` the full suite shows DB-flush errors in transactional tests (pass serially). Local `janeway` venv: wjs-themes/wjs-submission installed editable from local checkouts.
**Refs:** wjs/specs#3186 (note_81122, note_82755); spec `artifacts/specs/2026-11-18-iop-new-submission-eo-hold-design.md`; plan `artifacts/plans/2026-11-18-iop-new-submission-eo-hold.md`. Eval: 76% — artifacts/evaluations/2026-11-19-iop-new-submission-eo-hold.md
