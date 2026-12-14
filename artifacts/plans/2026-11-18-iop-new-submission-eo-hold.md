# IoP New Submissions Held for the EO Check — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hold new (v1) submissions to IoP journals in `PAPER_MIGHT_HAVE_ISSUES` until EO or Director releases them, with an overdue AC for all EOs and the related fixes (wjs/specs#3186).

**Architecture:** A new check function makes `dispatch_checks` fail for IoP v1 papers, so `process_submission` lands them in PMHI (with an EO in charge). The PMHI AC map swaps "Submission to be checked" for a time-based overdue code. A new release logic class + POST views replace the old GET "Queue for review". `HandleDecision` learns to decide on papers with no review round. A template filter hides the state from authors.

**Tech Stack:** Django, django-fsm, pytest (+ freezegun), Janeway; repo `wjs-profile-project`, plugin `wjs/plugins/wjs_review`.

**Spec:** `artifacts/specs/2026-11-18-iop-new-submission-eo-hold-design.md`

## Global Constraints

- Hold switch: `wjs_submission_settings.IOP_JOURNALS` (`from plugins.wjs_submission import settings as wjs_submission_settings`), read **at call time** (tests monkeypatch the module attribute). No new setting.
- Overdue threshold: **36 hours** from `article.date_submitted`; recipients: role `"eo"` (all EO users of the journal); no `"director"` entry for PMHI.
- Rules apply to **every** PMHI paper — no condition on the journal after the paper is held.
- Release views are POST-only; GET → 405.
- No migrations.
- Tests run from `janeway/src`: `pytest --reuse-db ../../wjs-profile-project/<path>`. New tests go in `wjs/plugins/wjs_review/tests/test_iop_eo_hold.py` unless stated. Every assert carries a message (`.claude/rules/tests.md`).
- Commit steps apply only if per-change commits were chosen at flow start; otherwise leave changes in the working tree.

## Review Focus

1. A held paper whose journal is later removed from `IOP_JOURNALS`: must keep the overdue AC and must not offer "Requires resubmission" → test in Task 2 and Task 5.
2. Double click on a release button (two POSTs): the second must fail cleanly (wrong state), not assign twice → test in Task 4.
3. A director who is also an author of the held paper: must not see or run the release → test in Task 4.
4. Author withdrawing a held paper after 36 h: overdue AC resolved → test in Task 2.
5. Held paper with `date_submitted` exactly 36 h ago (boundary): AC present (">= 36 h") → test in Task 2.

---

### Task 1: Hold IoP v1 submissions in PMHI with an EO in charge

**Files:**
- Modify: `wjs/plugins/wjs_review/events/checks.py`
- Modify: `wjs/defaults/settings.py:192` (`WJS_REVIEW_CHECK_FUNCTIONS`)
- Modify: `wjs/plugins/wjs_review/events/handlers.py:75-98` (`dispatch_checks`)
- Test: `wjs/plugins/wjs_review/tests/test_iop_eo_hold.py` (create)

**Interfaces:**
- Produces: `hold_iop_submission_for_eo_check(article: submission_models.Article) -> bool` (dotted path `plugins.wjs_review.events.checks.hold_iop_submission_for_eo_check`); fixture `held_article` (in the new test module) = a submitted article of an IoP journal processed through `process_submission`, in PMHI.

- [ ] **Step 1: Write the failing tests**

```python
def test_iop_v1_is_held_with_eo_in_charge(fake_request, article, eo_user, monkeypatch):
    monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [article.journal.code])
    # run process_submission as in test_correction.py::test_author_handle_correction_run
    assert workflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES, "IoP v1 must be held"
    assert workflow.eo_in_charge, "held paper must have an EO in charge"
    assert not WjsEditorAssignment.objects.filter(article=article).exists(), "no editor while held"

def test_non_iop_journal_not_held(...):      # IOP_JOURNALS = [] → EDITOR_SELECTED / EDITOR_TO_BE_SELECTED
def test_iop_correction_not_held(...):        # correction section (see test_correction.py) → not PMHI
def test_hold_check_after_blacklist_check(settings):
    checks = settings.WJS_REVIEW_CHECK_FUNCTIONS[None]
    assert checks.index("plugins.wjs_review.events.checks.hold_iop_submission_for_eo_check") > checks.index(
        "plugins.wjs_review.events.checks.check_blacklisted_authors"), "blacklist AC must still be evaluated"
def test_blacklist_ac_on_held_paper(...):     # blacklisted author + IoP → PMHI and BLACKLISTED_AUTHOR AC for EO (reuse fixtures of test_blacklisted_author.py)
```

- [ ] **Step 2: Run tests, verify they fail** — `pytest --reuse-db ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_iop_eo_hold.py -v` → FAIL (state is EDITOR_*, check not found).

- [ ] **Step 3: Implement** `hold_iop_submission_for_eo_check` in `events/checks.py`: return `False` iff `article.journal.code in wjs_submission_settings.IOP_JOURNALS and not is_correction(article)`. Append its dotted path after `check_blacklisted_authors` in `WJS_REVIEW_CHECK_FUNCTIONS[None]`. In `dispatch_checks`, call `dispatch_eo_assignment(article=article)` before `return None`; update its docstring.

- [ ] **Step 4: Run tests, verify they pass**; also run `test_correction.py`, `test_blacklisted_author.py`, `test_submission.py` → PASS.

- [ ] **Step 5: Commit** — `feat(review): hold IoP v1 submissions for the EO check`

---

### Task 2: Overdue AC replaces "Submission to be checked"

**Files:**
- Modify: `wjs/plugins/wjs_review/conditions.py`
- Modify: `wjs/plugins/wjs_review/ac_service.py` (constants ~L97, `TIME_BASED_AC_CODES` ~L197, `STATE_ROLE_AC_MAP` L806, priority table used by `get_ac_priority`, evaluators ~L1331)
- Test: `test_iop_eo_hold.py`; update any test referencing `SUBMISSION_TO_CHECK` (`grep -rn submission_to_check wjs/`)

**Interfaces:**
- Consumes: `held_article` (Task 1).
- Produces: `ac_service.SUBMISSION_CHECK_OVERDUE = "submission_check_overdue"`; `conditions.SUBMISSION_CHECK_OVERDUE_HOURS = 36`; `conditions.submission_check_is_overdue(article: Article) -> str` (message or `""`).

- [ ] **Step 1: Write the failing tests** (use `freezegun.freeze_time` relative to `article.date_submitted`; trigger with the `rebuild_attention_conditions` command or `ACStateEvaluator(state=..., article=...).evaluate_time_based()`)

```python
def test_no_submission_to_check_ac_on_held_paper(held_article, eo_user):
    # after rebuild: no AC with code "submission_to_check" for anyone
def test_overdue_absent_before_36h(held_article, eo_user):            # at +35h → no SUBMISSION_CHECK_OVERDUE
def test_overdue_present_at_36h_for_every_eo(held_article, eo_user, create_jcom_user, eo_group, director):
    # second EO user; at exactly +36h → AC active for both EOs, none for director
def test_overdue_kept_after_switch_off(held_article, eo_user, monkeypatch):
    # IOP_JOURNALS = [] after hold; at +40h → AC still present
def test_overdue_resolved_on_withdraw(held_article, eo_user, fake_request):
    # at +40h AC present; author withdraws (existing withdraw logic) → AC resolved
```

- [ ] **Step 2: Run, verify FAIL.**
- [ ] **Step 3: Implement.** Add the code + docstring ("EO: a held new submission has not been checked within 36 h"), add it to `TIME_BASED_AC_CODES`; PMHI map → `[SUBMISSION_CHECK_OVERDUE, BLACKLISTED_AUTHOR]`; priority entry next to the other EO time-based codes; `_evaluate_submission_check_overdue(self, roles)` upserts/resolves per role like `_evaluate_appeal_late`; condition returns e.g. `"Submission check overdue ({hours} h since submission)"` when `now - date_submitted >= 36h`. Remove `SUBMISSION_TO_CHECK` constant, evaluator and priority entry.
- [ ] **Step 4: Run new tests + `test_attentionconditions*.py` + `test_blacklisted_author.py` → PASS.**
- [ ] **Step 5: Commit** — `feat(review): overdue AC for held submissions, drop submission_to_check`

---

### Task 3: Decisions on held papers (no review round)

**Files:**
- Modify: `wjs/plugins/wjs_review/logic.py` (`HandleDecision`: `run` ~L3174, `_store_decision` L3086, `_handle_latex_pdf` L3097, `check_conditions`/`check_article_conditions`, `__post_init__`; `_not_suitable_article` L2915)
- Modify: `wjs/plugins/wjs_review/forms.py` (`DecisionForm` choices in PMHI)
- Modify: `wjs/plugins/wjs_review/templatetags/wjs_review.py:1022-1036` (`get_final_decision_or_withdrawn_date`)
- Test: `test_iop_eo_hold.py`

**Interfaces:**
- Consumes: `held_article` (Task 1), `SUBMISSION_CHECK_OVERDUE` (Task 2).
- Produces: `HandleDecision` handlers accept `decision: EditorDecision | None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_eo_marks_held_paper_not_suitable(held_article, eo_user, fake_request):
    # HandleDecision(..., admin_form=True, form_data={"decision": NOT_SUITABLE, ...}).run()
    assert workflow.state == ArticleWorkflow.ReviewStates.NOT_SUITABLE, "..."
    assert not EditorDecision.objects.filter(workflow=workflow).exists(), "no review round → no EditorDecision"
    assert Message.objects.filter(article=held_article).exists(), "not-suitable is logged in the timeline"
def test_not_suitable_resolves_overdue_ac(...):          # at +40h AC active → after decision none active
def test_archived_date_for_held_not_suitable(...):        # get_final_decision_or_withdrawn_date(workflow) != ""
def test_requires_resubmission_rejected_on_held_paper(...):
    # HandleDecision with REQUIRES_RESUBMISSION in PMHI raises the class's validation error; state unchanged
def test_decision_form_has_no_requires_resubmission_in_pmhi(...):
```

- [ ] **Step 2: Run, verify FAIL** (IntegrityError / DoesNotExist).
- [ ] **Step 3: Implement.** In `run`, if `article.current_review_round_object() is None`: `decision = None`, skip `_handle_latex_pdf` and `_mark_send_review_file`; pass `None` to the handler. Audit `_not_suitable_article`, `_get_message_context`, `_log_not_suitable`, `_delete_editor_reminders`, `__post_init__` for dereferences of the decision/editor assignment and guard them. Reject `REQUIRES_RESUBMISSION` when `workflow.state == PAPER_MIGHT_HAVE_ISSUES` in the conditions check (same error type as other condition failures); drop that choice from `DecisionForm` in PMHI. In `get_final_decision_or_withdrawn_date`, fall back to `workflow.latest_state_change.strftime("%d-%b")` when no decision is found and the state is NOT_SUITABLE.
- [ ] **Step 4: Run new tests + `test_logic.py -k "admin_decision or decision"` → PASS** (existing assigned-article tests unchanged).
- [ ] **Step 5: Commit** — `fix(review): allow EO decisions on held papers without a review round`

---

### Task 4: Release held submissions (auto/manual) via POST

**Files:**
- Modify: `wjs/plugins/wjs_review/models.py` (new transition near L1105; `release_held_submission` helper near `process_submission` L118)
- Modify: `wjs/plugins/wjs_review/permissions.py` (new helper)
- Modify: `wjs/plugins/wjs_review/logic.py` (new class; delete `AdminActions` ~L3605-3705)
- Modify: `wjs/plugins/wjs_review/views.py` (new view; delete `ArticleAdminDispatchAssignment` L1829-1859 and its import at L126)
- Modify: `wjs/plugins/wjs_review/urls.py` (new URL; delete `wjs_article_dispatch_assignment` L184-188)
- Test: `test_iop_eo_hold.py`; delete `test_logic.py::test_handle_issues_to_selected*` (L1688-1875) and `test_views_base.py::test_wjs_article_dispatch_assignment` (L288)

**Interfaces:**
- Consumes: `held_article`, `SUBMISSION_CHECK_OVERDUE`.
- Produces:
  - `permissions.has_admin_or_any_director_role_by_article(instance: ArticleWorkflow, user: Account) -> bool` = `has_admin_role_by_article or has_any_director_role_by_article`.
  - `models.release_held_submission(workflow, **kwargs) -> ReviewStates`: `dispatch_assignment(article)` → EDITOR_SELECTED; else `create_director_reminders(workflow)` → EDITOR_TO_BE_SELECTED.
  - Transition `ArticleWorkflow.admin_releases_held_submission()`: source PMHI, target `GET_STATE(release_held_submission, states=[EDITOR_SELECTED, EDITOR_TO_BE_SELECTED])`, permission `has_admin_or_any_director_role_by_article`.
  - `admin_deems_issues_not_important` permission → `has_admin_or_any_director_role_by_article`.
  - `logic.ReleaseHeldSubmission(workflow: ArticleWorkflow, user: Account, request: HttpRequest, mode: str)`; `ReleaseHeldSubmission.AUTO = "auto"`, `.MANUAL = "manual"`; `run() -> ArticleWorkflow`; raises `ValueError` on wrong state/user/mode.
  - View `ReleaseHeldSubmissionView` (POST only), URL name `wjs_release_held_submission`, path `release_held_submission/<int:pk>/<str:mode>/`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("user_fixture", ["eo_user", "director"])
def test_auto_release_with_editor(...):     # editor available → EDITOR_SELECTED; editor notified (mail/message); 1 log message with requeue_article_subject and actor
def test_auto_release_without_editor(...):  # no editor matches → EDITOR_TO_BE_SELECTED; director reminders exist
def test_manual_release(...):               # → EDITOR_TO_BE_SELECTED; reminders; log; no editor assignment
def test_release_resolves_overdue_ac(...):  # at +40h, both modes
def test_release_refused_for_author_and_editor(...):     # ValueError, state unchanged
def test_release_refused_for_director_who_is_author(...):
def test_release_refused_in_wrong_state(...):            # EDITOR_TO_BE_SELECTED → ValueError
def test_second_release_fails(...):                      # run twice → second raises, one assignment only
def test_release_view_get_not_allowed(client, held_article, eo_user):  # GET → 405
def test_release_view_post_redirects(client, ...):       # POST → 302 to wjs_article_details, state changed
```

- [ ] **Step 2: Run, verify FAIL.**
- [ ] **Step 3: Implement.** `ReleaseHeldSubmission.run()`: `transaction.atomic()`; lock with `ArticleWorkflow.objects.select_for_update().get(pk=...)`; check `has_transition_perm` on the transition for the mode (auto → `admin_releases_held_submission`, manual → `admin_deems_issues_not_important`); run it and save; for manual, `create_director_reminders(workflow)`; log with `requeue_article_subject`/`requeue_article_body` exactly as `AdminActions._log_reassign` did (move/adapt that method); `ac_service.resolve_all_for_article(article, codes=[SUBMISSION_CHECK_OVERDUE])`; `ACStateEvaluator(state=workflow.state, article=article).evaluate_all()`. View modelled on `EOConfirmsProductionReady` (`views__production.py:683-703`), `http_method_names = ["post"]`, success/error message, redirect to `wjs_article_details`. Delete the old class, view, URL and tests.
- [ ] **Step 4: Run new tests + `test_logic.py` + `test_views_base.py` → PASS.**
- [ ] **Step 5: Commit** — `feat(review): release held submissions with automatic or manual editor selection`

---

### Task 5: Article page actions, author label, lists

**Files:**
- Modify: `wjs/plugins/wjs_review/states.py:1072-1096` (`PaperMightHaveIssues.article_actions`)
- Modify: `wjs/plugins/wjs_review/templatetags/wjs_review.py` (new filter); `templatetags/wjs_articles.py` if `article_css_classes` needs the same treatment
- Modify: `wjs/plugins/wjs_review/templates/wjs_review/details/sections/title.html`, `templates/wjs_review/lists/elements/table_item_status.html`
- Test: `test_iop_eo_hold.py`

**Interfaces:**
- Consumes: URL `wjs_release_held_submission`, `has_admin_or_any_director_role_by_article` (Task 4).
- Produces: filter `state_label_for(workflow: ArticleWorkflow, user: Account) -> str` in `wjs_review` tag library.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("who", ["eo_user", "director", "author"])
def test_article_page_renders_for_held_paper(client, held_article, who):  # GET wjs_article_details → 200
def test_actions_on_held_paper_for_eo(...):     # labels: "Release – assign editor automatically", "Release – select editor manually", "Mark as not suitable"; NOT "Requires resubmission", NOT "Queue for review"
def test_actions_on_held_paper_for_director(...):  # both release labels; NOT "Mark as not suitable"
def test_no_actions_for_author(...):             # none of the above labels
def test_author_sees_submitted(client, held_article):   # author page/list contain "Submitted", not "Paper might have issues"
def test_eo_sees_paper_might_have_issues(...):
def test_requires_resubmission_hidden_after_switch_off(...):  # IOP_JOURNALS = [] → still hidden
def test_status_filter_lists_pmhi(client, held_article, eo_user):
    # EOPending with ?search=1&eo_in_charge= → "PaperMightHaveIssues" among status choices; paper listed
```

- [ ] **Step 2: Run, verify FAIL** (TypeError on render today).
- [ ] **Step 3: Implement.** Actions: remove "Requires resubmission" and "Queue for review"; "Mark as not suitable" permission `permissions.has_admin_role_by_article`; add two `ArticleAction(..., is_post=True, view_name="wjs_release_held_submission", ...)` with the mode passed as the URL kwarg (check how `ArticleAction` builds URLs: kwargs vs `querystring_params`; if only `pk` is supported, use two URL names instead), permission `has_admin_or_any_director_role_by_article`. Filter: return `ArticleWorkflow.ReviewStates.SUBMITTED.label` when state is PMHI and the user is neither admin/EO (`has_admin_role_by_article`) nor any director (`has_any_director_role_by_article`); else `workflow.state_label`. Use it in both templates; make the badge CSS not reveal PMHI to the author.
- [ ] **Step 4: Run new tests + `test_views.py`, `test_actions.py`, `test_filterset.py` → PASS.**
- [ ] **Step 5: Commit** — `feat(review): held-paper actions and neutral status for authors`

---

### Task 6: Full-area regression run

- [ ] **Step 1:** `pytest --reuse-db -n7 ../../wjs-profile-project/wjs/plugins/wjs_review/tests` → all PASS (compare any failure with `wjs-develop` before attributing it).
- [ ] **Step 2:** `pre-commit run --all-files` in the repo → PASS.
