# Advanced admin: editing editor and reviewer report files

- Issues: wjs/specs#3429 (call follow-up, internal), wjs/specs#3433 (client's detailed list)
- Repos: `wjs-themes` (generic File page), `wjs-profile-project` (report pages)
- Date: 2026-11-20

## Intent

The editorial office (EO) sometimes has to fix a report after it has been sent to the author: replace a PDF,
correct the title of an attachment, or change which reviewer attachments the author can see. The advanced admin
is the place for this, but today it fails at it:

- uploading a new file on the File page does not replace the file (reported on PP, JQuant_4355);
- the File page's `label` is never saved;
- the names shown in the advanced admin do not match the names the author sees on the site, so the EO cannot tell
  which file to change;
- there is no way to open a file from the admin to check its content;
- the editor report has no way to manage its "attachments", i.e. the reviewer attachments the editor chose to send
  to the author at decision time.

Success: the EO can open the report page, recognise each file by the name the author sees, open it, replace it,
rename it where the name is actually shown on the site, and toggle which reviewer attachments the author sees.

## How the site names files today (verified in code)

| File | Model field | Name shown on the site |
|---|---|---|
| Reviewer report PDF generated from LaTeX | `WorkflowReviewAssignment.tex_report_pdf` | fixed text "Read the review (PDF From LaTeX)" everywhere; the file label is not used |
| Reviewer attachment | `WorkflowReviewAssignment.review_file` | two names: `report_form_answers["author_file_title"]` on the review summary page (`review/<id>/end/`, the client's example) and the decision pages (`author_file_download.html`); `File.label`, falling back to `original_filename`, in the decision box of the article page shown to the author (`review_file_download.html`) |
| Editor report PDF | `EditorDecision.decision_editor_report_pdf` | `File.label`, falling back to `original_filename` (`review_decision.html`) |

"Editor report attachments" are not a separate file: at decision time the editor picks, for each reviewer attachment
of the round, "send to author: yes/no" (`HandleDecision._update_send_review_file`), which sets
`WorkflowReviewAssignment.shared_report` and a `PermissionAssignment` (correspondence author, `DENY` primary,
secondary `ALL`/`DENY`).

`File.description` is never shown on the site, but it is written by the wjapp import and used by the Yakunin log
files (`logic.py`, `logfile.description`), so it must stay.

## Goals

### 1. wjs-themes: generic File page (`FileProxyForm` / `FileAdmin`)

1. **Fix file replacement.** After uploading a new file and saving, downloading the file returns the new content.
   The root cause is not known yet: reproduce it locally first (systematic debugging), then fix and cover it with a
   regression test.
   - The uploaded file's name becomes the new "Filename" (`original_filename`), as `overwrite_file` already does;
     the EO expects it (the call reported that "Original File Name" was not updated). If the EO edited "Filename"
     in the same submit, the typed value wins over the uploaded name.
   - A different extension (e.g. `.docx` over `.pdf`) is allowed; the MIME type follows the new file.
   - The upload becomes optional, so label, filename and description can be changed without re-uploading.
2. **Fix label saving.** `label` is declared on the form but not in `Meta.fields`, so it is discarded. It must be
   saved, and the form must show the current label as initial value. The label is optional: a blank label is saved
   as `None` (never `""`), so the site falls back to the filename (templates use `default_if_none`).
3. **Rename** the "Original filename" field label to "Filename".
4. **Open link.** The page shows a link that opens the current file in a new tab. It is served by a new staff-only
   URL registered on `FileAdmin` (through `get_urls` and `admin_site.admin_view`), so it follows the advanced admin's
   own access rule (`is_staff`) and works for every file type. The report pages in wjs-profile link to the same URL.
5. **Help texts.** Description: "Not shown on the site." Label: a neutral note that the label is shown on the site
   only for some file types and that report files show their site name on the report page.

These changes apply to every file reachable from the File page (manuscripts, ESM, admin files), not only reports.

### 2. wjs-profile: Reviewer reports (`WorkflowReviewAssignmentAdmin`)

For each of the two files, the change page shows, next to the existing field:

- the name the author sees on the site;
- an "Open" link (the URL from goal 1.4);
- an "Edit file" link to the File page of that file (replace, rename).

Specifically:

- **PDF generated from LaTeX:** "Shown to author as: Read the review (PDF From LaTeX) (file label not used)".
- **Attachment:** a new editable form field "Attachment title", bound to `report_form_answers["author_file_title"]`,
  saved the same way the existing "Reviewer report" text field is saved into `report_form_answers["author_review"]`.
  Its help text says it is the name shown on the review and decision pages, while the article page's decision box
  shows the file label (edited on the File page). The two names are not synchronised automatically: syncing them
  would change data the site already shows (see anti-goals).

The current behaviour stays: an empty file field can be filled through autocomplete, a filled one is read-only on
this page (it is changed on the File page), and the subtitle about LaTeX sources stays.

Sketch:

```
PDF generated from LaTeX   report.pdf   [Open]  [Edit file]
   Shown to author as: "Read the review (PDF From LaTeX)" (file label not used)
Attachment                 notes.pdf    [Open]  [Edit file]
   Shown on the article page as: "<file label or filename>"
Attachment title           [ Additional comments              ]   <- shown on review and decision pages
Reviewer report            [ textarea                          ]
```

### 3. wjs-profile: Editor reports (`EditorDecisionAdmin`)

- **Editor report PDF:** show the name the author sees (label, falling back to the filename), an "Open" link and an
  "Edit file" link.
- **Reviewer attachments of this decision's round:** the same reviews the decision form offers — completed and not
  withdrawn (`submitted_reviews`) in `EditorDecision.review_round` — that have a `review_file`. Each row shows
  reviewer, file name as shown to the author, "Open" and "Edit file" links and a "Shown to author" yes/no control.
  - Initial value: "yes" only when the author can actually see the file, i.e. `shared_report` is true **and** the
    author's `PermissionAssignment` secondary permission allows it (the same check `review_file_download.html`
    makes). Imported wjapp articles have neither set, so they show "no", which matches what the author sees.
  - Saving applies exactly the change the decision form applies (`shared_report` + `PermissionAssignment`). The
    shared logic is extracted from `HandleDecision._update_send_review_file` so both callers use one code path.
  - The flag lives on the review, not on the decision: if a round has more than one decision, every decision page
    of that round shows and changes the same value. The control says "applies to the whole review round".
- The change is silent: no workflow log message, no notification, no attention-condition change (confirmed by the
  user).

### 4. Release order

`wjs-themes` is released first; `wjs-profile-project` then raises its `wjs-themes` requirement, as for wjs/specs#3329.
Two branches and two MRs, one per repo.

## Non-goals

- Replacing the LaTeX source of a report (the page already says it is not possible).
- A new "additional file" field on `EditorDecision`: editor attachments are the reviewer attachments sent to the
  author.
- Changes to the editor decision form or to the site pages.
- Logging or notifying the toggle of an attachment's visibility.

## Anti-goals

- Changing what the author sees as a side effect of fixing the File page (for example, a label fix that silently
  renames files on the site for other file types without the EO asking for it).
- A second, divergent implementation of "send review file to author" in the admin.

## Constraints

- `wjs-themes` must not import `wjs_review`: it only knows generic files.
- Advanced admin access is `is_staff` (default `AdminSite.has_permission`); the Open URL must not be weaker.
- Repo conventions: `.claude/rules/*` in each repo (line length 119, docstrings, Conventional Commits, tests from
  `janeway/src`).
- Tests first (TDD): regression tests for replacement and label saving in wjs-themes; admin tests for the report
  pages in wjs-profile.

## Approaches considered

- **A. Everything on the generic File page (wjs-themes).** Fixes all files at once, but the generic page cannot know
  a file is a report PDF or edit `author_file_title`, which is what the site shows. Rejected.
- **B. Everything on the report pages (wjs-profile only).** One repo and no wjs-themes release, but the File page
  bugs (label not saved, replacement) stay for every other file, and the client explicitly asked to fix that page.
  Rejected.
- **C. Hybrid (chosen by the user).** Generic bugs and the Open URL in wjs-themes; report-specific names, the
  attachment title and the "Shown to author" control in wjs-profile. Costs two MRs and a release-order dependency.

## Left to the builder

- The root cause and fix of the replacement bug (after reproducing it).
- How the round's reviewer attachments are rendered and posted in the editor report admin (dynamic form fields,
  custom fieldset template, etc.), as long as it reuses the extracted send-to-author logic.
- Where the extracted send-to-author logic lives (a small logic class or helper in `logic.py`), following the
  plugin's `@dataclass` + `run()` pattern.
- Exact wording of help texts within the meaning given above.
