# Evaluation — jcap-incomplete-affiliation-block

- **Date:** 2026-11-27
- **Branch:** bugfix/issue-3496-block-incomplete-affiliation (working tree, nothing committed, base wjs-develop)
- **Task:** wjs/specs#3496
- **Coverage:** full (15 files, 535+/105-); full wjs_review suite and wjs-submission side not run

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | Spec design points 1-5 implemented; guard in `logic__production.py::_check_affiliation_is_complete`; but the EO has no in-repo UI to set the affiliation (reviewer finding) |
| Testing | 4 | 15 | New tests watched RED then GREEN (mapper, check, Confirm, resend); 405 passed on the related selection; check/Confirm-level "own affiliation but empty article one" not pinned |
| Security | 4 | 15 | No new trust boundary, no secrets; the guard only restricts a send |
| Code quality | 3 | 15 | black/isort/flake8 pass; two local imports for circularity, new user-facing strings not wrapped in gettext |
| Maintainability | 4 | 15 | One predicate (`corresponding_author_affiliation_is_incomplete`) shared by check, Confirm and resend blocker |
| Error handling | 4 | 10 | `ValidationError` before any state change; view catches `(ValueError, ValidationError)`; message cause is generic when the cause is not the affiliation |
| Documentation | 3 | 10 | Docstrings updated; `docs/eo-incomplete-affiliation.md` has an unverified TTW step |

## Recommendations
- Code quality: wrap the new user-facing strings in `gettext_lazy` and align the "journal sends a zip" test with `.get(code) is None`.
- Documentation: verify where the EO can set the article affiliation, then replace the "to be verified" note.

## Total
**75%** — requirements met and tested; open points are outside the repo (EO UI, wjs-submission data) and minor polish.
