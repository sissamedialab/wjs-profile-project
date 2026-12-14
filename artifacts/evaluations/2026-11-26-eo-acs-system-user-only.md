# Evaluation — eo-acs-system-user-only

- **Date:** 2026-11-26
- **Branch:** feature/issue-207-eo-acs-system-user-only (working tree vs `wjs-develop` ea9b0b73, not yet committed)
- **Task:** wjs/wjs-help#207
- **Coverage:** full for the non-test code (ac_service, logic, forms, views, managers, models, migration 0027, command, panel template, CLAUDE.md). The tests were read through the per-task and final reviews, not line by line here.

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | Spec G1–G5 met. EO writes go only to the system user (`_get_users_for_role`); shared dismissal is in place, with `dismissed_by`; cleanup dry run on local data finds 190 rows; Playwright check passed. The cross-journal typesetter-listing gap is accepted as a known limitation. |
| Testing | 4 | 15 | Full `wjs_review` suite: 1825 passed, 0 failed (before the fix wave; afterwards only `test_attentionconditions.py` was re-run: 77 passed). All 5 Review Focus cases are pinned. Some tests were written alongside or after the code, so they have no RED run (Task 3, the cleanup normalisation tests). |
| Security | 4 | 15 | A single rule, `can_toggle_dismissal`, is used in the flag, the view's `test_func` and the logic. The toggle stays scoped to the article (`get_object_or_404(..., article=...)`). The state change happens under `select_for_update`. A non-EO user gets a 403 and an EO user cannot toggle another person's AC, both tested. Cross-journal toggling is intended (D2). |
| Code quality | 4 | 15 | `pre-commit` passes on the tracked files and, explicitly, on the new untracked ones. Follows the existing logic-class/form/view pattern. Minor: `forms.py` `clean()` pops the private `self._errors`. |
| Maintainability | 4 | 15 | One choke point (the EO branch of `_get_users_for_role`), so about 20 call sites needed no edits. EO codes are derived from `STATE_ROLE_AC_MAP`. The one static exception is `_EO_CODES_OUTSIDE_THE_MAP`, accepted because the command runs once. |
| Error handling | 4 | 10 | A stale dismiss/restore is a no-op instead of a flip. A missing `action` shows an "out of date: reload" message. A `ValidationError` from the logic is still shown as a non-field error. A listing with no journal no longer crashes (fix-wave test). |
| Documentation | 4 | 10 | `wjs_review/CLAUDE.md` AC sections are rewritten and stale names fixed. Docstrings on `can_toggle_dismissal`, `cleanup_personal_eo_acs`, the toggle logic and `visible_to` are updated. The doc-sync pass is still pending at this point. |

## Total
**80%** — The change is sound and well covered by tests, and it follows the approved spec. What remains is operational: run the cleanup right after deploy, then merge in order with !1646 and !1649.
