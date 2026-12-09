# Evaluation — advanced-admin-report-files

- **Date:** 2026-11-23
- **Branch:** bugfix/issue-3433-advanced-admin-report-files in wjs-themes and wjs-profile-project (working tree vs origin/wjs-develop)
- **Task:** wjs/specs#3433 (wjs/specs#3429)
- **Coverage:** full — wjs-themes `wjs/advanced_admin/admin.py`; wjs_review `logic.py`, `managers.py`, `models.py`, `advanced_admin/admin.py`, `advanced_admin/forms.py`, `tests/conftest.py`, two new test files

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | Replacement root cause fixed on the core.File page the report pages link to (`test_replace_file_serves_new_content[report-file-page]` RED→GREEN); every spec goal has a test; release of wjs-themes still pending |
| Testing | 4 | 15 | 37 new tests, 111 passed with `-n4`; RED seen for each fix; xdist-safe `cleanup_own_article_files`; no declined-review case, decision-path test written after the extraction |
| Security | 3 | 15 | Open: allowlisted inline types, `has_view_or_change_permission`, realpath kept under `files/articles/<id>/` (tests); but editable `uuid_filename` (pre-existing) still lets staff write outside the article folder on upload |
| Code quality | 4 | 15 | pre-commit (ruff / black, isort, flake8) clean in both repos; one shared `BaseFileForm`; forms write during `save(commit=False)`, unused `_open` URL on FileProxy |
| Maintainability | 4 | 15 | One send-to-author path (`SetReviewFileSharedWithAuthor`, used by `HandleDecision` and the admin); filtering in `shareable_files` queryset |
| Error handling | 4 | 10 | Open returns 404 (missing / outside folder) and 403 (no permission); untouched toggles write nothing (`test_untouched_toggle_writes_nothing`) |
| Documentation | 3 | 10 | Docstrings on all new units; `wjs_review/CLAUDE.md` and wjs-themes `CLAUDE.md` not yet updated (doc-sync pending) |

## Recommendations
- Security: make `uuid_filename` read-only on the File page (or validate it stays a bare filename) — needs a user decision, it changes existing UI.
- Documentation: describe the report-file tools and `SetReviewFileSharedWithAuthor` in `wjs_review/CLAUDE.md` and the File admin changes in wjs-themes `CLAUDE.md`.

## Total
**75%** — complete and well tested; one pre-existing write-path traversal left open and docs to sync.
