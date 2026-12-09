## 2026-11-23 — Advanced admin: report files and file replacement
**What:** In the advanced admin, the reviewer and editor report pages now show each file as the site shows it, with
Open and Edit links. The editor page adds "Shown to author" toggles for the reviewer attachments of the decision's
round. On the File pages (wjs-themes), uploading a new file now replaces the stored one, and "Original filename" is
renamed "Filename".
**Why:** From the 18 Nov call with SISSA (wjs/specs#3429) and Maria Teresa Leo's list (wjs/specs#3433). Replacing a
report PDF in the advanced admin did nothing: the report pages link to the `core.File` admin, whose `save_model`
wrote the file only on add.
**Decisions:**
- One shared `BaseFileForm` for both File admins. Janeway history keeps the old file and its metadata.
- On replacement the uploaded name is used, unless a filename is typed in the same submit. A different extension is
  allowed.
- The toggle is a silent edit (no message, no notification). It goes through `SetReviewFileSharedWithAuthor`, which
  was extracted from `HandleDecision` so there is one path. It applies to the whole review round.
- The toggle list follows `shareable_files` (completed reviews with a file in the decision's round). It starts as
  "yes" only when both `shared_report` and the author's secondary permission allow it.
- "Open" needs the view/change permission. It serves only files under `files/articles/<id>/`, and only allowlisted
  types inline; anything else (e.g. HTML) is a download. This came from the final review: stored XSS and path
  traversal on read.
- `uuid_filename` (editable on the FileProxy page before this change) is now read-only: together with an upload it
  let staff write outside the article folder. Decided with the user on 2026-11-25.
- Each report file has a single row on the report pages: the site name with Open and Edit file, and the filename when
  different; the select is shown only when no file is attached. Changed after the user's review on 2026-11-25.

**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | general-purpose (builder check of spec) | ≈93k | ≈1.7m |
| Review | general-purpose, opus (final whole-branch review) | ≈134k | ≈3.2m |

**Considered & dropped:**
- Fixing only `FileProxy`'s page: the report pages link to the `core.File` page.
- Notifying the author on toggle: the user chose a silent edit.

**Follow-ups:**
- Release wjs-themes, then bump `wjs-themes` in `setup.cfg`.
- Deferred minors: the forms write during `save(commit=False)`; `SetReviewFileSharedWithAuthor` does a full `save()`;
  there is no declined-review test; the `_open` URL on FileProxy is unused.
- Locally, 17 `test_views.py` failures (404s) were already there before this change.
- Eval: 75% — artifacts/evaluations/2026-11-23-advanced-admin-report-files.md
- e2e: admin-only change, no frontend-interactive surface; Playwright skipped. Web quality audit skipped (mode b).

**Refs:** wjs/specs#3433, wjs/specs#3429. Spec: `artifacts/specs/2026-11-20-advanced-admin-report-files-design.md`.
Plan: `artifacts/plans/2026-11-20-advanced-admin-report-files.md`.
