# Evaluation — iop-new-submission-eo-hold

- **Date:** 2026-11-19
- **Branch:** feature/issue-3186-iop-new-submission-eo-hold (working tree on origin/wjs-develop 138e7dc7)
- **Task:** wjs/specs#3186
- **Coverage:** full (18 files; spec `artifacts/specs/2026-11-18-iop-new-submission-eo-hold-design.md`, plan `artifacts/plans/2026-11-18-iop-new-submission-eo-hold.md`)

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | All spec goals covered by `tests/test_iop_eo_hold.py` (40 passed); known gaps: DecisionForm still lists "Requires resubmission" in PMHI (server rejects it), staff-not-EO sees "Mark as not suitable" but gets 403 |
| Testing | 4 | 15 | RED→GREEN per task incl. reviewer's Critical (`TestNotSuitableViewWithLatexReports`); 36 h boundary via freezegun + real `rebuild_attention_conditions`; weak `"Submitted" in content` assertion |
| Security | 4 | 15 | Release POST-only (`views.py` `http_method_names=["post"]`, 405 test), `has_transition_perm` + `select_for_update` in `ReleaseHeldSubmission.run`; author-director excluded (test) |
| Code quality & best practices | 4 | 15 | Follows `ConfirmProductionReadiness` pattern; dead `AdminActions`/dispatch view/URL removed; pre-commit clean; mode literals duplicated in `states.py` |
| Maintainability & flexibility | 4 | 15 | Single rule `permissions.hides_state_from_user` feeds label + CSS; `SUBMISSION_CHECK_OVERDUE_HOURS` constant; no-review-round branch in `HandleDecision.run` not scoped to PMHI |
| Error handling | 3 | 10 | DoesNotExist paths handled (`_tex_report_allowed`, preview 403); same "cannot be released in its current state" message for permission vs state; no confirm on release buttons |
| Documentation | 3 | 10 | Docstrings on every new unit (check, condition, evaluator, logic, view, permission helpers); prose docs not yet checked (doc-sync pending) |

## Recommendations
- Error handling: split the permission-denied and wrong-state messages in `ReleaseHeldSubmission.run` and add `confirm=` to both release actions.
- Documentation: run doc-sync for AC code lists / workflow docs mentioning `submission_to_check` or "Queue for review".

## Total
**76%** — Solid, well-tested implementation of the spec; remaining gaps are UX polish (messages, confirm) and the deferred minors from the final review.
