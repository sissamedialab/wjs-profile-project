# JCAP recommendation labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On JCAP, the reviewer "Recommendation" dropdown offers Accept / Minor revision / Major revision / Not to be published, and all pages showing a JCAP recommendation use these labels.

**Architecture:** Add `JCAPReportForm(JCOMReportForm)` that overrides `RECOMMENDATION_CHOICES` and redeclares `recommendation`, keeping the stored keys `publish`, `revise_minor`, `revise_major`, `reject`. Register it for `"JCAP"` in `WJS_REVIEW_CUSTOM_REPORT_FORMS`. Labels are resolved from the form's choices at render time, so old reviews relabel without migration.

**Tech Stack:** Django forms, pytest, gettext `.po` files.

**Spec:** `artifacts/specs/2026-11-25-jcap-recommendation-labels-design.md` (issue wjs/specs#3357)

## Global Constraints

- Choices, in order: `("", "---")`, `("publish", _("Accept"))`, `("revise_minor", _("Minor revision"))`, `("revise_major", _("Major revision"))`, `("reject", _("Not to be published"))`.
- Stored keys unchanged: `publish`, `revise_minor`, `revise_major`, `reject`. Never use `accept`.
- Field stays required, plain dropdown, label `_("Recommendation")`; no template change.
- `JCOMReportForm`, `JQuantReportForm` and the JCOM/JCOMAL/JQuant registry entries are not modified.
- Commit messages in English, Conventional Commits; `main: #3357`, no closing keywords in the MR.

## Review Focus

- A stored JCAP answer `publish` must render "Accept" (not blank): test resolves label from the form's choices.
- `revise_minor`/`revise_major` without Follow-up Action must still fail on the JCAP form.
- `get_report_form("JCOM")`, `"JCOMAL"`, `"JQuant"` and an unknown/`None` code must keep returning their previous forms and choices.
- JCAP form must keep every other JCOM field (evaluation dropdowns, follow-up, suggested reviewers).

---

### Task 1: JCAP report form and registration

**Files:**
- Modify: `wjs/plugins/wjs_review/forms.py` (add class after `JCOMReportForm`, ~line 2064)
- Modify: `wjs/defaults/settings.py:573-578`
- Test: `wjs/plugins/wjs_review/tests/test_report_forms.py` (new)

**Interfaces:**
- Produces: `plugins.wjs_review.forms.JCAPReportForm` (subclass of `JCOMReportForm`); `get_report_form("JCAP")` returns it.

- [ ] **Step 1: Write the failing tests** in `test_report_forms.py`
  - `test_get_report_form_jcap_choices`: `get_report_form("JCAP")` is `JCAPReportForm`; `JCAPReportForm.base_fields["recommendation"].choices` equals the five-tuple list from Global Constraints (compare labels as `str`); field `required` is True.
  - `test_get_report_form_other_journals_unchanged`: `get_report_form("JCOM")` and `"JCOMAL"` and `None` return `JCOMReportForm` with its original sentence labels (e.g. `str(...)` of the `publish` choice is "It can be published in this form."); `"JQuant"` returns `JQuantReportForm` whose first real key is `accept`.
  - `test_jcap_stored_keys_resolve_to_new_labels`: for each key in `publish`, `revise_minor`, `revise_major`, `reject`, `dict(JCAPReportForm.base_fields["recommendation"].choices)[key]` is "Accept", "Minor revision", "Major revision", "Not to be published".
  - `test_jcap_keeps_jcom_fields`: `set(JCAPReportForm.base_fields) == set(JCOMReportForm.base_fields)`.
  - `test_jcap_follow_up_required_on_revise` (DB): instantiate `JCAPReportForm` with valid data copied from the existing `jcom_report_form_data` fixture (find it with `grep -rn jcom_report_form_data wjs`), `recommendation="revise_minor"`, empty `follow_up_action`, plus `review_assignment`, `request`, `journal` fixtures as in `test_logic.py:3943`; assert `is_valid()` is False and `"follow_up_action"` in `form.errors`. Repeat for `revise_major`; with `follow_up_action="no_review"` assert no `follow_up_action` error.
- [ ] **Step 2: Run** `pytest wjs/plugins/wjs_review/tests/test_report_forms.py -v`. Expected: FAIL (`JCAPReportForm` import error / JCAP resolves to JCOM form).
- [ ] **Step 3: Implement** `class JCAPReportForm(JCOMReportForm)` in `forms.py` with `RECOMMENDATION_CHOICES` per Global Constraints and `recommendation = forms.ChoiceField(choices=RECOMMENDATION_CHOICES, label=_("Recommendation"), required=True)` (redeclared, since the parent's field is bound at class-definition time). Add docstring noting it exists for the IoP-style recommendations and keeps JCOM keys.
- [ ] **Step 4: Register** `"JCAP": "plugins.wjs_review.forms.JCAPReportForm"` in `WJS_REVIEW_CUSTOM_REPORT_FORMS`.
- [ ] **Step 5: Run** `pytest wjs/plugins/wjs_review/tests/test_report_forms.py -v` then `pytest wjs/plugins/wjs_review/tests/test_helpers.py -q`. Expected: PASS.
- [ ] **Step 6: Commit** (only if per-change commits were chosen in step 4 of the flow) `feat(wjs_review): add JCAP report form with IoP recommendation labels`.

### Task 2: Translations and regression pass

**Files:**
- Modify: `wjs/locale/*/LC_MESSAGES/django.po` (new msgid `"Not to be published"`; "Accept", "Minor revision", "Major revision" already exist)

- [ ] **Step 1:** Regenerate `.po` files with the project's usual makemessages invocation; confirm the diff only adds the `Not to be published` entry (and line-number references) — revert unrelated churn. Compile `.mo` only if the repo tracks them and they changed upstream convention.
- [ ] **Step 2:** Run `pytest wjs/plugins/wjs_review/tests -q -k "report or review"` and `pre-commit run --all-files`. Expected: pass; report any pre-existing failure separately.
- [ ] **Step 3:** If a browser environment is available, run issue T-1/T-3 steps (see Playwright mode chosen in the flow) and comment the result on the issue.
- [ ] **Step 4: Commit** (per-change mode) `chore(locale): add "Not to be published" msgid`.

## Notes

- The repo has no towncrier setup; no news fragment.
- Out of scope: JINST/JSTAT, other JCAP fields, JCOM form.
