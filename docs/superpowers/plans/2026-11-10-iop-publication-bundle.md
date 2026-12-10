# IOP Publication Bundle — Implementation Plan

> Steps use checkbox (`- [ ]`) syntax for tracking. TDD: each task starts with failing tests.

**Goal:** At publication, for IOP journals (JCAP), WJS asks JA for the IOP publication bundle, saves PDF and XML as
galleys, stores the rest of the bundle as a "Publication bundle" file, sends the full bundle to IOP via SFTP, and
notifies the EO. A failed send fails the whole publication. The same happens on post-publication corrections via the
`/zip/` API. As a side fix, a JA zip response without its service log becomes a failure for every journal.

**Issues:** wjs/specs#3192 (spec: its description is the source of truth), wjs/wjs-profile-project#298 (EO
notification). One MR, `main: wjs/specs#3192`, also referencing wjs/wjs-profile-project#298. No closing keywords.

**Branch:** `feature/issue-3192-iop-publication-bundle` (from `wjs-develop` at `9074b31b1`).

**External dependency:** wjs/jcomassistant-project!79 (`/api/v2/iop_bundle`, `xml` galley format). Not needed for the
unit tests (JA is mocked); needed on the test environment. !79 also makes `/api/v2/texdata` require a `*.tex` file
sent as `text/plain`, which the TeX/DB sync (`synctex/logic.py`) did not send: fixed in this MR too.

## Decisions (defaults; change before Task 1 if you disagree)

- **D1. No subclassing of `AttachGalleys`; one way to save every galley.** All galley saving moves out of
  `AttachGalleys` into a new `JAGalleySaver` dataclass (`article`, `request`, `public_galley`, `unpack_dir`), which
  both `AttachGalleys` and the new `PublicationBundle` compose:
  - `save(fmt) -> Galley` dispatches to one method per format: `save_html`, `save_epub`, `save_pdf`, and the new
    `save_xml`; `can_save(fmt)` replaces `_check_conditions`' `hasattr(self, f"save_{fmt}")`;
  - PDF, EPUB and XML share one private `_save_simple_galley(suffix, mimetype)` (find the single file, decide the
    label, `save_galley()`); HTML keeps its extra steps (`process_body`, mimetype fix, `mangle_images` /
    `store_galleyimage`), which move into the saver as they are;
  - `_get_singlegalley_path` moves too. `AttachGalleys._save_all_galleys` becomes a loop over `saver.save(fmt)`.

  Unpacking a JA zip and checking the service log are module-level helpers (no state), used by both classes.
- **D2. Journal selection by setting.** New `WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS = {"JCAP":
  "plugins.wjs_review.metadata_export.publishers.send_publication_bundle_to_iop"}` in `wjs/defaults/settings.py`, same
  pattern and comment style as `WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS`. A journal in this dict takes the bundle
  path; all others are unchanged. No `None` key.
- **D3. SFTP.** `sftp._send_via_sftp()` gets an optional keyword `remote_name: str | None = None`; when given it
  replaces `f"{ms_no}.zip"` (and the `ms_no` requirement). The new publisher function sends to flow `final-files`
  under the name JA chose (`<iop_zip_name>.zip`). The acceptance flow is untouched.
- **D4. `/zip/` API on SFTP failure:** same rule as publication: full rollback (sources, galleys and bundle stay as
  they were) and a `ValidationError` without `INVALID_REQUEST_CODE`, so the API answers 502.
- **D5. Finding the stored bundle:** by label, no migration. `core.File` rows with `article_id=<article>` and
  `label="Publication bundle"`; at most one is kept. The lookup lives in **one** helper, the
  static method `PublicationBundle.get_stored_file(article)` in `logic__production.py`, used by both
  `FinishPublication` and the API logic; nothing else filters `File.objects` for it.

  *Note — deviation from the rules, pending a check by Iacopo.* `.claude/rules/architecture-django.md` (*Model
  architecture*) says all model filtering must go through a custom queryset attached to the model, never directly
  against `.objects` in business logic. `core.File` is Janeway's and uses Django's plain default manager, so WJS has
  no queryset to attach to (the `AccountManager` monkeypatching in `wjs_review/apps.py` works only because `Account`
  has its own manager classes; patching `models.Manager` would affect every model). Options considered:
  1. a proxy model `PublicationBundleFile(core.File)` with its own queryset: follows the rule literally, costs a
     model and a state-only migration;
  2. **(chosen)** a single helper function: keeps the lookup in one place and testable in isolation — the rule's
     stated purpose — but filters `File.objects` directly;
  3. an FK on `ArticleWorkflow`: sturdier, but a schema change.

  If the check says otherwise, switching to option 1 only touches the helper and its callers.
- **D6. Stored copy:** PDF, XML **and** the ESMs we sent are removed from the stored archive (the optional item in the
  spec; cheap, since we know the names we sent). The "rebuild the full bundle" action is **not** in this MR.
- **D7. Files on disk after a rollback.** Janeway's `save_galley()`/`save_file_to_article()` write to disk before the
  transaction commits. `PublicationBundle` records every path it writes; on failure the caller unlinks them after
  the rollback (same idea as `ReplaceSourceZipAndRegenerateGalleys.discard_galleys`, reversed).
- **D8. Tests mock JA and SFTP.** JA: a new `/iop_bundle` route in the dummy server (`tests/test_helpers.py`) plus a
  `create_mock_publication_bundle_zip()` helper shaped like `iop_bundle_build()` in JA's `service.py`. SFTP:
  `mock.patch` of the publisher function, as `test_metadata_export.py` already does.

## JA contract (from !79 `jcomassistant/service.py`)

- `POST {JCOMASSISTANT_URL}iop_bundle`, multipart: `file` (sources zip), optional `esms` (zip). Both need filename
  `*.zip` and content type `application/zip`.
- Response (HTTP 200 whenever JA runs): outer zip with `galleys-output.srvc_log`, optional
  `galley_<lang>.{json,pdf,xml,iop_zip}_log`, and the bundle `<iop_zip_name>.zip` (missing if the build failed).
- The bundle is nested (`generate_iop_zip_galley()` in `make_iop_zip.py`):
  - `<name>.zip` (sent to IOP as it is) holds the identification XML `<name>info.xml` and `<name>ej.zip`;
  - `<name>ej.zip` holds `<name>.pdf`, `<name>.xml`, `images/` (today only the CC-BY logo) and the ESMs, at its
    root, under the names they were sent with.
  (Found while writing Task 4; the plan first assumed a flat bundle.)

## Tasks

### Task 1 — A missing service log is a failure (all journals)

Files: `logic__production.py` (`AttachGalleys.reemit_info_and_up`), `tests/test_production.py`.

- [x] Tests: a JA zip with no `galley*.srvc_log` → `AttachGalleys.run()` sets `TEST_FAILED` and emails "Galleys
  generation error"; with two service logs → same. Existing mock zips already contain `galley-x.srvc_log`.
- [x] Move the log scan to a module-level helper `check_ja_service_log(unpack_dir) -> None` (D1): exactly one
  `galley*.srvc_log`, no `ERROR`/`CRITICAL` line, otherwise `ValueError` with the reason (it ends up in the email).
  `AttachGalleys._check_conditions` calls it; `AttachGalleys.reemit_info_and_up` is gone.

### Task 2 — `JAGalleySaver` refactoring, then the XML galley

Files: `logic__production.py` (`AttachGalleys`, new `JAGalleySaver`), `wjs/jcom_profile/import_utils.py`
(`decide_galley_label`), `tests/test_production.py`.

- [x] Pure refactoring first (D1), no behaviour change: move the galley-saving methods into `JAGalleySaver`; point
  the `mangle_images` test (`test_production.py:700-745`) at the saver; the existing galley tests must stay green
  unchanged. Separate commit. (Unpacking also moved, to the module-level `unpack_ja_zip()`.)
- [x] Tests: `expected_galleys=["pdf", "xml"]` with a mock zip containing `galley-x.pdf` and `galley-x.xml` → two
  galleys, labels `PDF` and `XML`; `decide_galley_label("x.xml", "application/xml") == ("XML", None)`.
- [x] Add `application/xml` → `"XML"` to `decide_galley_label`; add `JAGalleySaver.save_xml` (via
  `_save_simple_galley`). Add `tests/files/galley-x.xml`.
- [ ] Note for the deploy: set JCAP's `expected_galleys` to `["pdf", "xml"]` (journal setting, not code).

### Task 3 — SFTP send of the bundle

Files: `metadata_export/sftp.py`, `metadata_export/publishers.py`, `wjs/defaults/settings.py`, tests in
`test_metadata_export_sftp.py` / `test_metadata_export.py`.

- [x] Tests: `_send_via_sftp(..., flow="final-files", remote_name="jcap_2026_11_001.zip")` writes exactly that name
  under the `final-files` path and does not need `ms_no`; `send_publication_bundle_to_iop` delegates with JCAP,
  `final-files` and the given name. A `remote_name` that is not a plain file name (empty, `..`, with a `/`) is
  refused before connecting.
- [x] Implement D3 and add the setting from D2 (with its comment block).

### Task 4 — Ask JA for the bundle

Files: `logic__production.py` (`JcomAssistantClient`), `tests/test_helpers.py`, tests.

- [x] Tests: the client posts `file` and `esms` as `application/zip` to `.../iop_bundle`; with no ESMs, `esms` is not
  sent; a non-200 answer notifies the user and raises `ValueError` (as for galleys).
- [x] `build_esms_zip(article) -> bytes | None`: every `article.supplementary_files`, named by
  `file.original_filename`; `None` when there are none; `FileNotFoundError` if an ESM's file is not on disk.
- [x] `JcomAssistantClient.ask_jcomassistant_for_publication_bundle(esms_zip)` (shares `_archive_path()` and
  `_check_response()` with the galley request); dummy-server route `/iop_bundle` and
  `create_mock_publication_bundle_zip()` (nested like JA's real bundle).

### Task 5 — `PublicationBundle` helper (generate, attach, store, send)

Files: `logic__production.py`, `tests/test_production.py`.

A dataclass composed by both `FinishPublication` and the API logic (not a business-logic class with `run()`; it has
two steps because publication runs `update_state()` between them):

- `generate_and_attach() -> list[Galley]`: call JA (Task 4); unpack; `check_ja_service_log()`; exactly one
  `*.zip` in the answer (the bundle; its name is the remote name); in it, exactly one `*ej.zip`; unpack that and
  save PDF and XML galleys with a `JAGalleySaver` on it (`public_galley=True`); build the stripped copy (D6): the
  bundle with `<name>ej.zip` rewritten without PDF, XML and the ESMs we sent; replace any previous "Publication bundle" `File` (D5; old row deleted, old file unlinked on commit); set
  `production_flag_galleys_ok`. Raises `PublicationBundleError` (new, carries the JA log text) on any failure.
- `send_to_publisher()`: call the journal's function from D2 with the **full** bundle bytes and the remote name.
  Raises `SFTPSendError`.
- `log_delivery()`: the #298 timeline message (Task 7).
- `written_paths`: what to unlink if the caller rolls back (D7).

- [x] Tests: happy path (galleys, stored copy without PDF/XML/ESMs, one "Publication bundle"); a second run replaces
  the stored bundle; missing inner zip, missing service log, `ERROR` in the service log → `PublicationBundleError`.
  Written code-first by mistake; checked afterwards by breaking the code on purpose (ESMs not stripped, previous
  bundle kept, galleys taken from the `ej` root by extension): each breakage fails one test.
- [x] PDF and XML are extracted from `<name>ej.zip` **by exact name** (`<name>.pdf`, `<name>.xml`) into a folder of
  their own, because ESMs at the same level may be PDF/XML files too. `log_delivery()` comes with Task 7.

### Task 6 — `FinishPublication` uses the bundle path

Files: `logic__production.py` (`FinishPublication`), `tests/test_production.py`.

- [x] Tests (JCAP-configured journal, mocked JA and send):
  - success → published, PDF+XML galleys, stored bundle, send called once with the full bundle and JA's name
    (delivery message: Task 7);
  - send raises `SFTPSendError` → still `PUBLICATION_IN_PROGRESS`, galleys unchanged, no bundle `File`, written files
    removed, operator emailed with the error;
  - bundle generation fails → not published, flag `TEST_FAILED`, written files removed, operator emailed with the
    JA log, send not called;
  - a JCOM journal → covered by the existing publication tests, which do not set the bundle sender.
  Note: the article fixtures mock `requests.post` for the whole test (`mock_jcomassistant_post`), so these tests mock
  `ask_jcomassistant_for_publication_bundle` directly rather than going through the dummy server.
- [x] `__post_init__`: resolve the send function (D2); on the bundle path build a `PublicationBundle` and leave
  `expected_galleys` empty, otherwise read the setting as before.
- [x] `run()`: inside `transaction.atomic()`: `check_conditions()` → generate (bundle or galleys) → `update_state()`
  → `send_to_publisher()` → `_log_operation()` (last; `log_delivery()` goes before it in Task 7). Catch
  `PublicationBundleError` and `SFTPSendError` **outside** the atomic block, so the rollback has happened: discard
  the written files, refresh the in-memory workflow, set `TEST_FAILED` for a generation failure, email the operator.
  A bundle-generation failure is now rolled back too (the galley path still commits its failure, as before).

### Task 7 — EO delivery message (#298)

Files: `plugin_settings.py`, `logic__production.py`, tests.

- [x] Tests: on success one message to the EO, `read_by_eo=True`, subject different from the acceptance one, logged
  before the publication message; none on a failed send.
- [x] Settings `publication_bundle_sent_to_publisher_subject` / `..._body` (new function next to
  `xml_sent_to_publisher_notification`, registered in the `csv_writer` list); `log_delivery()` follows
  `SendProductionXMLToPublisher._log_operation` (`actor=None`, `verbosity=FULL`, `flag_as_read_by_eo=True`). The body
  also names the file sent (`{{ bundle_name }}`). `FinishPublication.run()` calls it right after the send.

### Task 8 — `/zip/` API correction for bundle journals

Files: `api/logic.py` (`ReplaceSourceZipAndRegenerateGalleys`), `tests/test_api.py`.

- [x] Tests (JCAP): new PDF/XML galleys, old ones discarded, exactly one "Publication bundle", send called, delivery
  message logged; SFTP failure → 502 (`GALLEY_GENERATION_FAILED`, message says the bundle was not delivered),
  sources/galleys/bundle unchanged, written files removed, no delivery message.
- [x] `generate_galleys()` uses `PublicationBundle.generate_and_attach()` for bundle journals (`check_conditions` no
  longer requires `expected_galleys` for them); `run()` sends and logs delivery inside its transaction, after
  `attach_galleys()`, maps `PublicationBundleError`/`SFTPSendError` to `ValidationError` (D4) and removes the files
  the bundle wrote after the rollback (on any exception).

### Task 9 — Wrap-up

- [x] Targeted tests: `test_production.py`, `test_api.py`, `test_metadata_export*.py` (not the full suite): 290 passed.
- [x] `pre-commit run --all-files`: all hooks pass, except pyupgrade crashing inside its own code (Python 3.14
  env) on files outside this branch; on this branch's files it passes.
- [x] Update `wjs/plugins/wjs_review/CLAUDE.md` (bundle path, new setting, JA mocks in tests) and the comment of the
  new setting.
- [ ] Re-read wjs/specs#3192 *Functional test steps* against the implementation; update them if needed.
- [ ] Propose the commit split and the MR description (template `.gitlab/merge_request_templates/base.md`; required
  action: set JCAP `expected_galleys` and run `run_customizations` for the new settings; no migration).

## Out of scope

- The "rebuild the full bundle" action; publication simulation (wjs/specs#3302); figure/ESM deduplication
  (wjs/specs#2202).
