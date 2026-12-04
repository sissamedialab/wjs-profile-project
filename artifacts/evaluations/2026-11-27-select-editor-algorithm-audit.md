# Evaluation — select-editor-algorithm-audit

- **Date:** 2026-11-27
- **Branch:** feature/issue-1325-select-editor-algorithm-audit (working tree, uncommitted, base wjs-develop 41ae1a9e)
- **Task:** wjs/specs#1325
- **Coverage:** full (11 modified + 3 new files read via the diff and the touched units; locale catalogs and migration graph checked by Task 7 only)

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | All design points met and run in a real browser on a local JCAP instance (page, htmx search, radio form + tinyMCE, confirm → one `manual` audit with 74 candidates, chosen row `selected`); rough edges listed: the ranking of the current editor includes their own assignment in its workload; new texts awaiting OH/MT approval |
| Testing | 4 | 15 | `test_select_editor_audit.py` 86 passed with `test_automatic_assignment_audit.py` 42 (128 passed, run alone in this session, 212 s); RED→GREEN recorded per task (task-N reports); view-level tests for snapshot lifecycle, tampered pk, rollback; snapshot-cap tests written after the code (no RED), a few weak asserts deferred |
| Security | 4 | 15 | Choice validated against the server-side snapshot (`forms.py:~1495`), no client-held data, autoescaped templates, `is_article_supervisor` unchanged; pre-existing `mark_safe` flagged by the hook in `views.py` not touched |
| Code quality | 4 | 15 | pre-commit clean (Task 7); reuses `rank_default_candidates`/`_loser_reason` instead of restating rules; table markup and shared-keywords format intentionally duplicated (decision C) |
| Maintainability | 4 | 15 | Snapshot isolated in `selection_snapshot.py` (`store/load/clear_snapshot`, cap `MAX_SNAPSHOTS = 10`); dry run behind a keyword-only flag, default path unchanged and regression-tested; positional `cells[5:]` test will need updating with #3266 |
| Error handling | 4 | 10 | `ValueError("editor not among candidates")` (`events/assignment.py:613`), expired-snapshot message once, assignment + audit in one `transaction.atomic()` (`forms.py:1597`) with a rollback test; service `ValidationError` in `save()` still a 500 (pre-existing) |
| Documentation | 4 | 10 | Docstrings on all new units, stale docstrings refreshed in the fix wave; issue #1325 amended and hand-over comment drafted; locale catalogs untouched by repo convention |

## Total
**80%** — Requirements met and verified end to end; remaining points are the accepted gaps (new texts awaiting OH/MT approval) and minor test polish.
