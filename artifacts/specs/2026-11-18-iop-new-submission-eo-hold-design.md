# IoP new submissions held for the EO check — design

- **Date:** 2026-11-18
- **Issue:** wjs/specs#3186 ("As EO I need to check and sometimes act on all newly submitted papers (IoP journals only)")
- **Project:** wjs-profile-project (`wjs/plugins/wjs_review`) — one branch, one MR
- **Language:** English
- **Source of truth:** the issue description (updated 2026-11-18 with note_82755) plus the decisions recorded
  below under "Decisions taken during review". The decisions are documented in the MR, not in the issue.

## Intent

A few EO people check every new (v1) submission to the IoP journals (JCAP now; JSTAT and JINST later) before an
editor is assigned: they compare the pdf with the article metadata and the timeline (#473), and may fix the
affiliation and access mode or write to the author. Today the review process starts immediately, so the check
happens too late. The paper must be **blocked** between submission and editor assignment until the EO (or the
Director) releases it. The manual check is temporary — until the checks in #473 are automated — so it must be easy
to switch off per journal.

## Goals

1. A v1 submission in a journal listed in `SUBMISSION_IOP_JOURNALS` lands in the existing state
   `PAPER_MIGHT_HAVE_ISSUES` ("Paper might have issues", PMHI) instead of being assigned to an editor. Revisions,
   corrections (errata/addenda) and wjapp imports are not held; other journals behave as today.
2. On hold, an EO in charge is assigned with the standard rule.
3. No "Submission to be checked" attention condition (AC) on held papers. The existing "Blacklisted author" AC stays.
   The Director sees no AC for this state.
4. A time-based "overdue" AC appears for **all EO users of the journal** (not the Director) at the first nightly run
   after 36 h from submission. It is resolved on **every** exit from PMHI.
5. The article page renders for EO, Director and author (today it crashes in PMHI).
6. The author sees "Submitted", never "Paper might have issues".
7. Two POST actions release the paper, for EO and Director:
   - **Release – assign editor automatically**: run the journal's assignment rule → "Editor selected" (editor
     notified as usual) or, if none is found, "Editor to be selected" + director reminders.
   - **Release – select editor manually**: → "Editor to be selected" + director reminders; the existing
     "Select new Editor" action is then used.
   Both log the release with the actor and resolve the overdue AC.
8. While held, the EO also sees "Mark as not suitable". "Requires resubmission" is not shown in PMHI.
9. Removing a journal from `SUBMISSION_IOP_JOURNALS` stops holding new submissions; no code change.

## Non-goals

- Revisions with an affiliation change (#3185); the article-page affiliation/access-mode form (separate issue);
  recomputing access-mode eligibility on affiliation change; automatic hold/release checks (#1253); changes to the
  editor-assignment rules (#1245); the "Requires resubmission" flow for held papers (#3389); enabling JSTAT/JINST
  (`SUBMISSION_IOP_JOURNALS` stays `["JCAP"]`).
- Affiliation / access-mode editing: already possible in the advanced admin, and `ArticleSubmission.save()` already
  respects `license_override` / `rights_override` (wjs-submission). No code change here; covered by functional test
  steps 4–5 only.
- Evaluating the overdue AC more often than nightly (36–60 h window accepted).

## Anti-goals

- Any AC on held papers other than "Blacklisted author" and "overdue": the checkers work from the Status filter, and
  extra ACs confuse the EO in charge.
- Rules that depend on the journal being in `SUBMISSION_IOP_JOURNALS` *after* the paper is held: papers already held
  when a journal is removed from the setting must keep behaving the same until released.
- Leaving an overdue AC active after the paper left PMHI (NotSuitable/Withdrawn are not in `STATE_AC_MAP`, so the
  nightly rebuild would never clear it).
- Release reachable via GET.

## Constraints and facts from the code (wjs-develop 138e7dc7)

- `process_submission` (models.py:112-127) maps `dispatch_checks` → `True` EDITOR_SELECTED, `False`
  EDITOR_TO_BE_SELECTED + `create_director_reminders`, `None` PMHI.
- `dispatch_checks` (events/handlers.py:75-98) returns `None` at the first falsy check, **before**
  `dispatch_eo_assignment`. Check functions come from `settings.WJS_REVIEW_CHECK_FUNCTIONS`
  (`{None: (always_accept, check_blacklisted_authors)}`); both always return True, so today PMHI is unreachable and,
  after this change, **every PMHI paper is a held paper**.
- Precedents: `wjs_submission_settings.IOP_JOURNALS` is already used in logic.py:1931; `is_correction` from
  `plugins.wjs_submission.workflow` in events/assignment.py.
- ACs: `STATE_ROLE_AC_MAP[("PaperMightHaveIssues", "eo")] = [SUBMISSION_TO_CHECK, BLACKLISTED_AUTHOR]`
  (ac_service.py:806). `ACStateEvaluator._evaluate_code` dispatches to `_evaluate_<code>(roles)`; time-based codes are
  listed in `TIME_BASED_AC_CODES`; priorities come from `get_ac_priority`. `"eo"` resolves to all EO users of the
  journal (`_get_users_for_role`).
- Existing exits already clear the leaving state's ACs: `HandleDecision.run` (not suitable, requires resubmission)
  resolves `STATE_AC_MAP[initial_state]` for all users (logic.py:3195-3204); withdrawal resolves all ACs
  (logic.py:4497).
- PMHI article actions (states.py:1072-1096) use `base_permissions.has_eo_role(user)`, called by `ArticleButton` as
  `permission(workflow, user)` → TypeError for every viewer.
- "Queue for review" = `AdminActions._queue_for_assignment` (logic.py:~3610-3705) via `ArticleAdminDispatchAssignment`
  (views.py:1829, GET) — buggy (state stays EDITOR_TO_BE_SELECTED, no reminders, UnboundLocalError for other
  decisions). Its log uses the settings `requeue_article_subject` / `requeue_article_body`
  ("No blocking issues found" / "This submission has been checked for possible issues. The review process may
  start.").
- Model for the release: `ConfirmProductionReadiness` (logic__production.py:192-221) + `EOConfirmsProductionReady`
  (views__production.py:683-703); POST buttons via `ArticleAction(..., is_post=True)`.
- PMHI transitions out (models.py): `admin_deems_issues_not_important` → EDITOR_TO_BE_SELECTED,
  `admin_deems_paper_not_suitable`, `admin_or_system_requires_revision`, all `has_admin_role_by_article`
  (staff or EO, not Director). Author withdrawal from PMHI is allowed.
- Author label: `state_value` returns the raw state outside the "working on" states; `state_label` is a cached
  property, not user-aware. It is rendered in `details/sections/title.html` and
  `lists/elements/table_item_status.html` (and `issue/table_article.html`, staff-only).
- Lists: `EOPending` forces `eo_in_charge=request.user` for EOs with workload unless `search=1` is in the GET; the
  "Search" button sends `search=1`, "EO in charge" has an "All" option, and pagination keeps the querystring.
  `DirectorPending` already lists PMHI papers. The Status filter choices are built from the states in the list's
  queryset.
- `states_where_article_is_considered_editor_completed` contains PMHI but is only used for per-editor counts based
  on editor assignments; held papers have none → no impact.

## Approaches considered

**Overdue AC cleanup on exit**
- *A (chosen):* register the new code in the PMHI map and rely on the existing per-exit cleanup (HandleDecision,
  withdrawal) plus an explicit resolve in the new release logic. Consistent with the codebase rule that business
  logic resolves ACs eagerly; no new mechanism. Future exits (#3389) going through HandleDecision are covered.
- *B:* a `post_transition` receiver resolving the code whenever `source == PMHI`. Catches every exit, but adds a
  second AC hook mechanism the codebase doesn't use and runs inside every transition.

**"Submission to be checked" on held papers**
- *A (chosen, decision 2):* replace `SUBMISSION_TO_CHECK` with the overdue code in the PMHI map; remove the now-dead
  constant and evaluator.
- *B:* keep it in the map with a journal-based exclusion — rejected: breaks on switch-off (anti-goal).

**Release**
- *A (chosen):* one logic class with an auto/manual mode, two POST views (or one view with a mode), modelled on
  `ConfirmProductionReadiness`; delete `AdminActions`, `ArticleAdminDispatchAssignment` and its URL.
- *B:* fix `AdminActions` in place — rejected: GET-based, wrong state handling, shape doesn't fit two modes.

**Author label**
- *A (chosen):* a template filter (e.g. `workflow|state_label_for:user`) returning the "Submitted" label when the
  state is PMHI and the user is not EO/staff/Director; used in `title.html` and `table_item_status.html`.
- *B:* make `state_label` user-aware — rejected: cached property used in many places without a user.

## The design

### 1. Hold
- New check in `events/checks.py`, e.g. `hold_iop_submission_for_eo_check(article) -> bool`: returns `False` when
  `article.journal.code in wjs_submission_settings.IOP_JOURNALS` and `not is_correction(article)`; otherwise `True`.
- Append it **after** `check_blacklisted_authors` in `WJS_REVIEW_CHECK_FUNCTIONS[None]` (wjs/defaults/settings.py),
  so the blacklist AC is still evaluated.
- `dispatch_checks`: when a check fails, call `dispatch_eo_assignment(article=article)` before returning `None`.

### 2. ACs (ac_service.py, conditions.py)
- New code, e.g. `SUBMISSION_CHECK_OVERDUE = "submission_check_overdue"`, docstring "EO: a held new submission has
  not been checked within 36 h". Add it to `TIME_BASED_AC_CODES`.
- `STATE_ROLE_AC_MAP[("PaperMightHaveIssues", "eo")] = [SUBMISSION_CHECK_OVERDUE, BLACKLISTED_AUTHOR]`. No
  `"director"` entry. Priority via the existing `get_ac_priority` table (add an entry if the table needs one).
- Condition in `conditions.py`, e.g. `submission_check_is_overdue(article) -> str`: returns a message when the
  article has been submitted for at least 36 h (from `article.date_submitted`), otherwise `""`. Threshold as a
  module-level constant (36 h).
- Evaluator `_evaluate_submission_check_overdue(roles)`: upsert for each role when the condition holds, resolve
  otherwise (pattern of `_evaluate_appeal_late`).
- Remove `SUBMISSION_TO_CHECK` (constant, evaluator, any priority entry) and update tests referencing it.

### 3. Article page actions (states.py)
- `PaperMightHaveIssues.article_actions`:
  - remove "Requires resubmission" (the transition and the decision stay for #3389). Hiding the button is not
    enough: `ArticleAdminDecision` takes `?decision=` from GET and `DecisionForm` keeps the choice, so
    `HandleDecision` must also **reject** `REQUIRES_RESUBMISSION` when the workflow is in PMHI, with a clear error
    (and the form should not offer it in PMHI). Tested;
  - "Mark as not suitable": permission `permissions.has_admin_role_by_article` (EO/staff only — decision 4);
  - replace "Queue for review" with two POST actions, "Release – assign editor automatically" and
    "Release – select editor manually", permission EO/staff **or** Director (by article).

### 4. Release (logic.py, models.py, views.py, urls.py)
- Transitions from PMHI:
  - automatic: new transition with a `GET_STATE` target computed like `process_submission` minus the checks:
    `dispatch_assignment` → EDITOR_SELECTED; otherwise EDITOR_TO_BE_SELECTED + `create_director_reminders`;
  - manual: reuse `admin_deems_issues_not_important` (→ EDITOR_TO_BE_SELECTED), director reminders created by the
    logic.
  - Permission of both: admin (staff/EO) or director by article.
- Logic class, e.g. `ReleaseHeldSubmission(workflow, user, mode)` with `mode in {"auto", "manual"}`:
  inside `transaction.atomic()`, lock the workflow (`select_for_update`, as in `HandleDecision`), check state and
  permission (`has_transition_perm`), run the transition, save, log the release with the actor using
  `requeue_article_subject/body` (same call shape as `AdminActions._log_reassign`), resolve
  `SUBMISSION_CHECK_OVERDUE` for all users, then evaluate the ACs of the new state (as `AdminActions.run` does).
  Raises on wrong state/user.
- View: POST-only (`http_method_names = ["post"]` or only `post` defined), modelled on `EOConfirmsProductionReady`;
  redirects to the article page with a success/error message. GET → 405.
- Delete `AdminActions`, `ArticleAdminDispatchAssignment`, the `wjs_article_dispatch_assignment` URL and their tests;
  keep the `requeue_article_*` settings (reused).

### 5. Author label (templatetags/wjs_review.py, templates)
- Filter `state_label_for(workflow, user)`: if `workflow.state == PMHI` and the user is not EO/staff/Director of the
  journal, return `ReviewStates.SUBMITTED.label`; otherwise `workflow.state_label`.
- Use it in `details/sections/title.html` and `lists/elements/table_item_status.html`. The CSS class of the badge
  should not reveal the state to the author either (use the Submitted one in the same case) — builder to check
  `article_css_classes`.

### 6. "Mark as not suitable" on a held paper (HandleDecision, logic.py; templatetags)
Today it crashes: a held paper has no review round (rounds are created on editor assignment, logic.py:314), while
`HandleDecision._store_decision` creates an `EditorDecision` with a non-null `review_round` FK (models.py:1609,
`unique_together=("workflow","review_round","decision")`), and `_handle_latex_pdf` calls
`WjsEditorAssignment.objects.get_current()` (raises `DoesNotExist`). Existing tests use an assigned article.

Chosen (option A, a.bravetti): when the article has **no review round**, `HandleDecision.run` does not store an
`EditorDecision` and skips `_handle_latex_pdf` (and anything else that needs the decision or the editor assignment);
the transition, the timeline log, `decline_article`, the `ON_ARTICLE_DECLINED` event and the AC cleanup of the
leaving state run as usual. No migration.
- Handlers receive `decision=None` in that case; check that `_not_suitable_article`, `_get_message_context`,
  `__post_init__` and the logging don't dereference the decision or the editor assignment.
- Side effect to fix: the archived lists show the decision date via `get_final_decision_or_withdrawn_date`
  (templatetags/wjs_review.py:1022-1036), which reads `EditorDecision`. Fall back to `latest_state_change` (as done
  for WITHDRAWN) when no decision is found, at least for NOT_SUITABLE.
- Rejected: (B) nullable `review_round` (migration, constraint, `__str__`, readers such as `rollback_acceptance`);
  (C) a placeholder review round (fake round numbering and stats).

### 7. Tests (pytest, existing fixtures)
- v1 in an IoP journal → PMHI with an EO in charge; other journal, correction → not held. Revisions/imports don't go
  through `process_submission` (no test needed beyond existing).
- Held paper: no `SUBMISSION_TO_CHECK`-like AC after `rebuild_attention_conditions`; blacklist AC still fires.
- Overdue: absent before 36 h; present after 36 h for every EO, absent for the Director; resolved on each release
  mode, on "Mark as not suitable" and on withdrawal.
- Switch-off: a held paper whose journal is removed from the setting keeps the overdue AC and no
  "Requires resubmission".
- Status filter choices include PMHI when a held paper is in the EO list.
- Article page renders in PMHI for EO, Director, author; author sees "Submitted"; actions shown per role;
  "Requires resubmission" never shown, and rejected if posted directly in PMHI; Director doesn't see "Mark as not
  suitable".
- "Mark as not suitable" on a held paper (no review round, no editor assignment) succeeds → NOT_SUITABLE, overdue AC
  resolved, no `EditorDecision` stored, timeline log present, archived list shows a date.
- Release: auto with editor found → EDITOR_SELECTED; auto with none → EDITOR_TO_BE_SELECTED + reminders; manual →
  EDITOR_TO_BE_SELECTED + reminders; log entry with actor; fails for author/editor, wrong state, GET.
- Update `test_handle_issues_to_selected`.

## Decisions taken during review (to be documented in the MR)

- **2:** the PMHI rules (no "Submission to be checked", overdue AC, "Requires resubmission" hidden) apply to every
  PMHI paper; `SUBMISSION_IOP_JOURNALS` only decides whether a new v1 is held.
- **3:** the "Blacklisted author" AC stays on held papers (all EOs).
- **4:** "Mark as not suitable" on held papers is for the EO only, not the Director.
- **6:** the overdue AC is resolved on every exit from PMHI (release, not suitable, withdrawal).
- **7:** the Director finds held papers in "Pending preprints" (DirectorPending), filterable by Status.
- **8:** notifications unchanged: author gets the normal submission confirmation; editor nothing until assignment;
  any existing EO-in-charge notification still fires.
- **9.1:** checkers who are not EO in charge pick "EO in charge = All" and click Search; pagination keeps it.
- **9.4:** PMHI in `states_where_article_is_considered_editor_completed` has no impact (held papers have no editor
  assignment).
- note_82755: the overdue AC goes to all EOs (already in the issue).
- **Builder check, switch:** the hold reuses `wjs_submission_settings.IOP_JOURNALS` (`SUBMISSION_IOP_JOURNALS`), as
  written in the issue; no dedicated setting. Switching off the hold for a journal therefore also switches off the
  other IoP behaviours for that journal — accepted.
- **Builder check, "Requires resubmission":** rejected server-side in PMHI, not only hidden.
- **Builder check, deployment:** no deployment override of `WJS_REVIEW_CHECK_FUNCTIONS` is expected; adding the
  check to the `None` entry of `wjs/defaults/settings.py` is enough.

- **Builder check, "Mark as not suitable" on held papers (option A):** a held paper has no review round, so no
  `EditorDecision` is stored for it; everything else in the decision runs as usual. See design §6.

## Left to the builder

- Exact names of the check, AC code, condition, logic class, views and URLs.
- One view with a mode parameter vs two views.
- AC message wording and priority value (consistent with neighbouring EO ACs).
- Button labels' exact rendering and ordering on the article page.
