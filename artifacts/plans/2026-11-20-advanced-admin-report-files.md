# Advanced admin report files Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the EO replace, rename, open and share (with the author) editor and reviewer report files from the
advanced admin, with names matching what the site shows.

**Architecture:** Generic File page fixes and a staff-only "open file" URL live in `wjs-themes`
(`wjs/advanced_admin/admin.py`); report-specific display, the attachment title and the "Shown to author" control live
in `wjs-profile-project` (`wjs/plugins/wjs_review/advanced_admin/`), reusing a send-to-author logic class extracted
from `HandleDecision`.

**Tech Stack:** Django admin (Janeway 1.x host), pytest-django, wjs_review `@dataclass` + `run()` logic classes.

**Spec:** `wjs-profile-project/artifacts/specs/2026-11-20-advanced-admin-report-files-design.md`

## Global Constraints

- Branch `bugfix/issue-3433-advanced-admin-report-files` in both repos; Conventional Commits, English.
- `wjs-themes` must not import `wjs_review` (or anything from `plugins.*`).
- Advanced admin access stays `is_staff`; the open-file URL is wrapped in `advanced_admin_site.admin_view`.
- Toggling "Shown to author" is silent: no `log_operation`, no notification, no attention-condition call.
- Blank label is stored as `None`, never `""`.
- User-facing strings use `gettext_lazy` (`_`); line length 119; docstrings on every public method.
- `wjs-themes` has no test suite: its tests live in `wjs-profile-project` and run from `janeway/src` against the
  editable `wjs-themes` checkout (`pip install -e ../../wjs-themes` already in the venv). CI for wjs-profile only
  passes after the wjs-themes release and the requirement bump (Task 9).
- Test command (from `janeway/src`): `pytest --reuse-db <path>` with `DJANGO_SETTINGS_MODULE` from the repo's
  `pytest.ini`. Clean up created files with the `cleanup_test_files_from_folder_files` fixture and
  `TEST_FILES_EXTENSION` (`.santaveronica`) names.

## Review Focus

- File replaced with a different extension: MIME type follows the new file and Open serves the new content
  (Task 1 test `test_replace_with_other_extension`).
- File whose physical file is missing on disk: Open returns 404, not 500 (Task 3 test `test_open_missing_file_404`).
- Non-staff or anonymous user hits the Open URL: redirected to the admin login, file not served
  (Task 3 test `test_open_requires_staff`).
- Review without `review_file`, declined or withdrawn review in the round: not listed on the editor report page
  (Task 8 test `test_attachments_list_only_completed_with_file`).
- Imported review with `shared_report=False` and no `PermissionAssignment`: shown as "no"; saving the form untouched
  creates no `PermissionAssignment` rows (Task 8 test `test_untouched_toggle_writes_nothing`).

---

## Part A — wjs-themes (code) + tests in wjs-profile-project

Test file for Tasks 1–3: `wjs-profile-project/wjs/jcom_profile/tests/test_advanced_admin_files.py`.
Fixtures: `admin` (staff superuser), `article` / `submitted_article`; create a `core.models.File` on the article with
`core.files.save_file_to_article` and a `SimpleUploadedFile` named `*.santaveronica`.
Post to the change view with `client.force_login(admin)` and
`reverse("advanced_admin:advanced_admin_fileproxy_change", args=[file.pk])` (verify the app label with
`FileProxy._meta.app_label` in the first test and adjust the name if it differs).

### Task 1: Reproduce and fix file replacement

**Files:**
- Modify: `wjs-themes/wjs/advanced_admin/admin.py` (`FileSaveMixin`, `FileProxyForm`)
- Test: `wjs-profile-project/wjs/jcom_profile/tests/test_advanced_admin_files.py`

**Interfaces:**
- Produces: `FileProxyForm.save(commit=True) -> FileProxy` that replaces the file when `file_upload` is given.

- [ ] **Step 1: Write the failing test `test_replace_file_serves_new_content`**

POST the change form with `file_upload=SimpleUploadedFile("new.santaveronica", b"NEW")` and the current values of
the other fields. Assert: response is a redirect (302); `file.refresh_from_db()`; `uuid_filename` changed;
`original_filename == "new.santaveronica"`; `open(file.self_article_path(), "rb").read() == b"NEW"`;
`file.history.count() == 1`.

- [ ] **Step 2: Run it**

Run: `pytest ../../wjs-profile-project/wjs/jcom_profile/tests/test_advanced_admin_files.py -k replace -v`
Expected: FAIL. If it passes, the bug is not in the form path: follow superpowers:systematic-debugging against
the PP report (JQuant_4355) — check which page the EO actually used (the report page's readonly link target), the
download view, and the folder `FileSaveMixin.file_save` writes to vs. the one `self_article_path()` reads — and
write the test that reproduces it before fixing. Stop and report to the user if it cannot be reproduced.

- [ ] **Step 3: Fix the root cause** in `wjs-themes/wjs/advanced_admin/admin.py`, keeping `overwrite_file` as the
  replacement primitive.

- [ ] **Step 4: Add `test_replace_with_other_extension`** (upload `new.pdf` with PDF bytes over a `.santaveronica`
  file: `mime_type == "application/pdf"`, `uuid_filename.endswith(".pdf")`) and run both tests: PASS.

- [ ] **Step 5: Commit** both repos (`fix(advanced_admin): replace the file on upload` in wjs-themes,
  `test: cover advanced admin file replacement` in wjs-profile) — or leave in the working tree per the commit
  strategy chosen at flow step 4.

### Task 2: Label, filename and optional upload on the File page

**Files:**
- Modify: `wjs-themes/wjs/advanced_admin/admin.py` (`FileProxyForm`)
- Test: same test file

**Interfaces:**
- Consumes: Task 1 `FileProxyForm.save`.
- Produces: `FileProxyForm` with `label` in `Meta.fields`, `file_upload` optional.

- [ ] **Step 1: Write failing tests**
  - `test_label_is_saved`: POST without upload, `label="Referee notes"` → `file.label == "Referee notes"`.
  - `test_blank_label_saved_as_none`: POST `label=""` → `file.label is None`.
  - `test_change_without_upload_keeps_file`: POST only a new description → `uuid_filename` unchanged,
    `file.history.count() == 0`.
  - `test_typed_filename_wins_over_upload`: POST upload `new.santaveronica` and `original_filename="kept.pdf"`
    (different from the initial value) → `original_filename == "kept.pdf"`, content replaced.
  - `test_form_labels`: `FileProxyForm().fields["original_filename"].label == "Filename"`;
    `FileProxyForm(instance=file).fields["label"].initial == file.label` (or bound initial via `instance`);
    `"Not shown on the site" in str(FileProxyForm().fields["description"].help_text)`.

- [ ] **Step 2: Run them** — Expected: FAIL (label not saved, upload required, label "Original filename").

- [ ] **Step 3: Implement in `FileProxyForm`**
  - Drop the declared `label` field; add `"label"` to `Meta.fields`; `clean_label()` returns `None` for blank.
  - `file_upload = forms.FileField(label=_("Upload file"), required=False)`.
  - `Meta.labels = {"original_filename": _("Filename")}`; `Meta.help_texts` for `description`
    ("Not shown on the site.") and `label` (shown on the site only for some file types; report files show their
    site name on the report page).
  - In `save()`: if `"original_filename"` is in `self.changed_data`, restore the typed value after
    `overwrite_file` and save again.

- [ ] **Step 4: Run the whole test file** — Expected: PASS.

- [ ] **Step 5: Commit** (`fix(advanced_admin): save file label and make the upload optional`).

### Task 3: Staff-only "open file" URL and link

**Files:**
- Modify: `wjs-themes/wjs/advanced_admin/admin.py` (`FileAdmin`)
- Test: same test file

**Interfaces:**
- Produces:
  - URL name `advanced_admin:<app_label>_fileproxy_open`, args `[file_pk]`.
  - `FileAdmin.open_file(self, request: HttpRequest, object_id: str) -> FileResponse`.
  - Module function `file_open_url(file: File) -> str` in `wjs/advanced_admin/admin.py` (used by wjs-profile).
  - Readonly field `open_link` on the File change page.

- [ ] **Step 1: Write failing tests**
  - `test_open_serves_file_inline`: staff GET → 200, `b"".join(response.streaming_content) == <content>`,
    `Content-Disposition` starts with `inline` and contains the `original_filename`.
  - `test_open_requires_staff`: non-staff logged-in user and anonymous → 302 to the advanced admin login.
  - `test_open_missing_file_404`: delete the file on disk → 404.
  - `test_change_page_has_open_link`: change page HTML contains `file_open_url(file)`.

- [ ] **Step 2: Run them** — Expected: FAIL (`NoReverseMatch`).

- [ ] **Step 3: Implement**: `FileAdmin.get_urls()` prepends
  `path("<path:object_id>/open/", self.admin_site.admin_view(self.open_file), name=f"{app_label}_{model_name}_open")`;
  `open_file` gets the object through `self.get_object` (404 if missing or path not on disk) and returns
  `FileResponse(open(path, "rb"), content_type=file.mime_type, as_attachment=False, filename=file.original_filename)`.
  `open_link` is a `@admin.display(description=_("Current file"))` readonly field rendering
  `format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', url, _("Open"))`.

- [ ] **Step 4: Run the test file** — Expected: PASS.

- [ ] **Step 5: Commit** (`feat(advanced_admin): open the current file from the File page`).

---

## Part B — wjs-profile-project

Test file for Tasks 5–8: `wjs-profile-project/wjs/plugins/wjs_review/tests/test_advanced_admin_reports.py`.
Fixtures: `submitted_review_assignment` (completed review), `review_assignment`, `eo_user`, `admin`,
`accepted_article`-style chain from `conftest.py`. Give a review a file with `save_file_to_article`.

### Task 4: Extract the send-to-author logic

**Files:**
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/logic.py` (`HandleDecision._update_send_review_file`)
- Test: `wjs-profile-project/wjs/plugins/wjs_review/tests/test_logic.py`

**Interfaces:**
- Produces:
  ```python
  @dataclasses.dataclass
  class SetReviewFileSharedWithAuthor:
      assignment: WorkflowReviewAssignment
      shared: bool
      def run(self) -> WorkflowReviewAssignment: ...
  ```
  `run()` performs, inside `transaction.atomic()`, exactly the current `_update_send_review_file` writes
  (`PermissionAssignment.update_or_create` for the correspondence author with `permission=DENY` and
  `permission_secondary` `ALL`/`DENY`, then `shared_report`). No logging, no notifications.

- [ ] **Step 1: Write failing tests** `test_set_review_file_shared_with_author_yes` / `_no`: after `run()`,
  `assignment.shared_report` matches and the author's `PermissionAssignment.permission_secondary` is `ALL` / `DENY`;
  running twice leaves one `PermissionAssignment` row.
- [ ] **Step 2: Run** — Expected: FAIL (`ImportError`).
- [ ] **Step 3: Implement** the class and make `HandleDecision._update_send_review_file` call it.
- [ ] **Step 4: Run** the new tests and the existing decision tests
  (`pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_logic.py -k "decision or shared" -v`) — PASS.
- [ ] **Step 5: Commit** (`refactor(wjs_review): extract SetReviewFileSharedWithAuthor`).

### Task 5: Queryset and visibility helpers

**Files:**
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/managers.py` (`WorkflowReviewAssignmentQuerySet`)
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/models.py` (`WorkflowReviewAssignment`)
- Test: `test_advanced_admin_reports.py`

**Interfaces:**
- Produces:
  - `WorkflowReviewAssignmentQuerySet.shareable_files(article: Article, review_round: ReviewRound)` →
    `by_current_round(article, review_round).not_withdrawn().completed().filter(review_file__isnull=False)`.
  - `WorkflowReviewAssignment.is_file_shared_with_author(self) -> bool`: `shared_report` **and**
    `PermissionChecker()(workflow, correspondence_author, self, permission_type=BinaryPermissionType.ALL,
    review_round=self.review_round.round_number, secondary_permission=True)` — the check
    `review_file_download.html` makes.

- [ ] **Step 1: Write failing tests** `test_shareable_files_only_completed_with_file` (declined, withdrawn,
  file-less and other-round reviews excluded) and `test_is_file_shared_with_author` (false by default, true after
  `SetReviewFileSharedWithAuthor(shared=True).run()`, false when only `shared_report=True` is set by hand).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** (`feat(wjs_review): add review file sharing helpers`).

### Task 6: Shared file row rendering

**Files:**
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/advanced_admin/admin.py`
- Test: `test_advanced_admin_reports.py`

**Interfaces:**
- Consumes: Task 3 `file_open_url(file)`, the File change URL.
- Produces: `render_file_row(file: File | None, shown_as: str) -> SafeString` — empty dash for `None`; otherwise
  filename, "Open" link (`file_open_url`), "Edit file" link
  (`reverse("advanced_admin:<app_label>_fileproxy_change", args=[file.pk])`) and a line "Shown on the site as: …".
  All values escaped via `format_html`.

- [ ] **Step 1: Failing test** `test_render_file_row_escapes_and_links` (label with `<b>` is escaped; both URLs
  present). **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS. **Step 5: Commit.**

### Task 7: Reviewer report page

**Files:**
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/advanced_admin/admin.py` (`WorkflowReviewAssignmentAdmin`)
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/advanced_admin/forms.py` (`WorkflowReviewAssignmentForm`)
- Test: `test_advanced_admin_reports.py`

**Interfaces:**
- Consumes: Task 6 `render_file_row`.
- Produces: readonly fields `tex_report_pdf_on_site` (shown as "Read the review (PDF From LaTeX)" plus
  "(file label not used)") and `review_file_on_site` (shown as `label` falling back to `original_filename`,
  "article page"); form field `author_file_title`.

- [ ] **Step 1: Failing tests**
  - `test_attachment_title_saved`: POST the change form with `author_file_title="Extra tables"` →
    `report_form_answers["author_file_title"] == "Extra tables"` and `author_review` unchanged.
  - `test_attachment_title_initial`: form initial equals the stored `author_file_title`.
  - `test_reviewer_report_page_shows_site_names`: GET change page contains "Read the review (PDF From LaTeX)" and
    the attachment's label, and both open URLs.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**: `author_file_title = forms.CharField(required=False, label=_("Attachment title"),
  help_text=…)` mirroring `reviewer_report`; `fields` order: `tex_report_pdf`, `tex_report_pdf_on_site`,
  `review_file`, `review_file_on_site`, `author_file_title`, `reviewer_report`; keep the existing readonly/autocomplete
  behaviour and the LaTeX subtitle.
- [ ] **Step 4: Run** — PASS. **Step 5: Commit** (`feat(wjs_review): show report files as on the site in the advanced admin`).

### Task 8: Editor report page

**Files:**
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/advanced_admin/forms.py` (add `EditorDecisionForm`)
- Modify: `wjs-profile-project/wjs/plugins/wjs_review/advanced_admin/admin.py` (`EditorDecisionAdmin`)
- Test: `test_advanced_admin_reports.py`

**Interfaces:**
- Consumes: Task 4 `SetReviewFileSharedWithAuthor`, Task 5 `shareable_files` / `is_file_shared_with_author`,
  Task 6 `render_file_row`.
- Produces: `EditorDecisionForm(ModelForm)` adding one `forms.TypedChoiceField` per shareable review, named
  `shared_with_author_<assignment pk>`, choices yes/no, initial from `is_file_shared_with_author()`, label
  "<reviewer> — <file label or filename>", help text "Applies to the whole review round."; `save()` runs
  `SetReviewFileSharedWithAuthor` only for fields in `changed_data`. Readonly `decision_editor_report_pdf_on_site`
  (shown as label falling back to filename). `EditorDecisionAdmin.get_fieldsets` adds a "Reviewer attachments"
  fieldset with the dynamic field names.

- [ ] **Step 1: Failing tests**
  - `test_attachments_list_only_completed_with_file`: the form has fields only for completed, non-withdrawn
    reviews of the decision's round with a file.
  - `test_toggle_shares_file`: POST `yes` → `is_file_shared_with_author()` is true; POST `no` → false.
  - `test_untouched_toggle_writes_nothing`: POST with initial values → `PermissionAssignment` count unchanged.
  - `test_toggle_is_silent`: `Message` count for the article unchanged after a toggle.
  - `test_editor_report_page_shows_pdf_site_name`: GET contains the PDF label and its open URL.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** (`EditorDecisionAdmin.form = EditorDecisionForm`; the form takes the decision from
  `instance`, no request needed).
- [ ] **Step 4: Run the full new test file and `test_advanced_admin_article_workflow.py`** — PASS.
- [ ] **Step 5: Commit** (`feat(wjs_review): manage reviewer attachments shared with the author from the editor report`).

---

## Part C — Release order

### Task 9: Dependency bump (user-gated)

- [ ] **Step 1:** `pre-commit run --all-files` in both repos; run the touched test files once more.
- [ ] **Step 2:** Stop and ask the user: the wjs-themes MR must be merged and a version released (dev or final)
  before wjs-profile can require it. Do not push or release anything without the user.
- [ ] **Step 3:** After the release, set `wjs-themes >= <released version>` in `wjs-profile-project/setup.cfg`
  (`install_requires`) and commit (`build: require wjs-themes <version>`).
