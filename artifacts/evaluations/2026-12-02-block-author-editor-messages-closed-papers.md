# Evaluation — block-author-editor-messages-closed-papers

- **Date:** 2026-12-09
- **Branch:** feature/issue-3413-block-author-editor-messages-closed-papers (working tree vs e0989464)
- **Task:** wjs/specs#3413
- **Coverage:** full (5 files: settings.py, logic.py, views.py, message.html, test_communications.py)

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | Single subtraction in `allowed_recipients_for_actor` covers dropdown, form, reply defaults, `can_write_to`, `run` (reviewer-confirmed); editor "send message" envelope still opens an empty-recipient form (accepted by user as matching the issue text). |
| Testing | 4 | 15 | 15 new tests, RED→GREEN observed (10 behavioural failures, then 74 passed in test_communications.py); no client POST test through `WriteMessage` (declined by user). |
| Security | 4 | 15 | Block enforced server-side in the recipient queryset used for validation, not only hidden in UI; no new inputs. |
| Code quality | 4 | 15 | Follows `WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_ENABLED` pattern; pre-commit (black, flake8, djLint) clean after one E501 fix. |
| Maintainability | 4 | 15 | One helper `blocked_recipients_for_actor` + `BLOCKED_MESSAGING_STATES` constant; journal scope in settings, no inline journal-code branching. |
| Error handling | 4 | 10 | `WjsEditorAssignment.DoesNotExist` → empty set (tested); `run` raises `ValidationError` on blocked recipient (tested). Template would hide Reply if context var missing (single render site today). |
| Documentation | 3 | 10 | Docstring on the helper, comments on setting and constant linking the issue; prose docs not yet checked (doc-sync pending). |

## Recommendations
- Documentation: run doc-sync on the plugin `CLAUDE.md` / messaging docs that describe recipient rules.

## Total
**78%** — Solid, narrowly scoped change; enforcement is centralized and tested, remaining gaps are minor and user-accepted.
