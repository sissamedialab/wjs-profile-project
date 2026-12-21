# Evaluation — uppercase-typesetting-filenames

- **Date:** 2026-12-15
- **Branch:** feature/issue-3536-uppercase-typesetting-filenames (working tree on 4baee82e)
- **Task:** wjs/specs#3536
- **Coverage:** full (10 files, +240/−31; all touched files read in full around the hunks)

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 5 | 20 | Every spec change implemented (`utils.py:74-87`, `logic__production.py`, `synctex/logic.py:49,90`, `api/logic.py:155`, `views__production.py:219`); non-goals untouched (`preprint_id`, preamble) |
| Testing | 5 | 15 | 9 new/parametrized JQuant tests, each RED first; dropping `.upper()` fails all new upload tests; `wjs_review` suite 2235 passed, 71 skipped, 4 xfailed |
| Security | 4 | 15 | No new input surface: names derived from DB fields; archive lookup stays exact-match, so no case-insensitive ambiguity |
| Code quality & best practices | 4 | 15 | Five inline f-strings replaced by one helper; pre-commit clean; one stale TODO left on the preamble name (`logic__production.py:880`) |
| Maintainability & flexibility | 5 | 15 | One single-purpose helper (`typesetting_file_stem`) is the only place that knows the naming rule |
| Error handling | 3 | 10 | Refusal names the expected file, but the upload message embeds an `InMemoryUploadedFile` repr and no casing hint (pre-existing, `utils.py:66`) |
| Documentation | 4 | 10 | Docstrings on the new/changed helpers and download name; tests document wjs/specs#3536; prose docs are checked by doc-sync next |

## Recommendations
- Error handling: catch `FileNotFoundError` in `TypesettedFilesUpload._look_for_queries_in_archive` and raise a translatable "the archive must contain {expected} at its root" message (deferred minor, pre-existing).

## Total
**88%** — Complete, well-tested and minimal; the only weak spot is the pre-existing, unfriendly upload refusal message.
