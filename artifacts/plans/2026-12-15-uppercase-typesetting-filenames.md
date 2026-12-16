# Uppercase journal code in typesetting filenames — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Typesetting filenames (main TeX, final-sources zip, typesetter download) always use the uppercase journal
code, e.g. `JQUANT_123.tex`.

**Architecture:** One helper in `wjs_review/utils.py` owns the `<CODE.upper()>_<id>` stem; every place that builds a
typesetting filename by hand uses it. Matching stays exact (no case-insensitive lookup, no `spawn.ini` reading).

**Tech Stack:** Django, pytest (`pytest-django`), `zipfile`.

**Spec:** `artifacts/specs/2026-12-15-uppercase-typesetting-filenames-design.md`

## Global Constraints

- Canonical TeX name: `f"{article.journal.code.upper()}_{article.id}.tex"`; matched exactly.
- `ArticleWorkflow.preprint_id` is NOT changed (stays `f"{journal.code}_{id}"`).
- The lowercase preamble name (`logic__production.py:881`) is NOT changed.
- No transition fallback for archives already uploaded with the old name.
- Documentation (docstrings, comments, docs) and commit messages in English.
- Test journal fixture code is `"JCOM"` (already uppercase): every new test must use a mixed-case code (`"JQuant"`),
  otherwise it cannot fail. Fixture `jquant_code` in `wjs/plugins/wjs_review/tests/conftest.py` returns a callable
  `rename(article: Article) -> Journal` that sets `article.journal.code = "JQuant"`, saves it and returns the
  journal; each test calls `jquant_code(article)` first.
- Run tests with `pytest` from the repo root (project settings already configured); lint per
  `.claude/rules/linting.md` / pre-commit.

## Review Focus

- A JQuant upload with the **old** `JQuant_<id>.tex` name must be refused with a message naming the expected
  `JQUANT_<id>.tex` (Task 1 test).
- `_store_prepared_source` must replace the existing `JQUANT_<id>.tex` in the zip, not add a second TeX file
  (Task 2 test asserts exactly one `.tex` entry with that name after the call).
- Rebuild-galleys API error messages must name the uppercase file (`api/logic.py:check_archive_belongs_to_article`);
  existing test `test_api.py:1148` asserts `f"{workflow.preprint_id}.tex"` and must be switched to the helper
  (Task 2).
- Translation API: the expected main name and the derived translation stem (`find_language`, output zip name)
  must follow the uppercase stem (Task 4 test with `"JQuant"`).
- Journals already uppercase (JCOM, JCAP, …) must behave exactly as before: existing tests stay green untouched,
  except where they hard-code `journal.code` for a typesetting filename (switch those to the helper).

---

### Task 1: Canonical stem helper + typesetter upload

**Files:**
- Modify: `wjs/plugins/wjs_review/utils.py:74-76`
- Modify: `wjs/plugins/wjs_review/tests/conftest.py` (add `jquant_code` fixture)
- Test: `wjs/plugins/wjs_review/tests/test_production.py`

**Interfaces:**
- Produces: `typesetting_file_stem(article: Article) -> str` → `f"{article.journal.code.upper()}_{article.id}"`;
  `guess_typesetted_texfile_name(article: Article) -> str` → `f"{typesetting_file_stem(article)}.tex"`
  (signature unchanged).

- [ ] **Step 1: Write the failing tests** (in `test_production.py`)
  - `test_typesetting_file_names_use_uppercase_journal_code(article, jquant_code)`:
    `typesetting_file_stem(article) == f"JQUANT_{article.id}"` and
    `guess_typesetted_texfile_name(article) == f"JQUANT_{article.id}.tex"`.
  - `test_upload_accepts_uppercase_tex_name(assigned_to_typesetter_article, fake_request, jquant_code)`:
    zip containing `JQUANT_<id>.tex` (no queries) → `_upload_sources_without_galleys(...)` succeeds and
    `production_flag_no_queries` is True.
  - `test_upload_refuses_journal_code_casing(assigned_to_typesetter_article, fake_request, jquant_code)`:
    zip containing `JQuant_<id>.tex` → `pytest.raises(ValidationError)` whose message contains
    `f"JQUANT_{article.id}.tex"`.
- [ ] **Step 2: Run** `pytest wjs/plugins/wjs_review/tests/test_production.py -k "uppercase or casing" -v` —
  expected FAIL (`typesetting_file_stem` not defined / name mismatch).
- [ ] **Step 3: Implement** `typesetting_file_stem` and rewrite `guess_typesetted_texfile_name` on it, docstrings
  stating the uppercase rule and citing wjs/specs#3536.
- [ ] **Step 4: Run** the same command — expected PASS; then `pytest wjs/plugins/wjs_review/tests/test_production.py`
  — all green.
- [ ] **Step 5: Commit** (only if per-change commits were chosen): `feat(wjs_review): uppercase journal code in typesetting TeX name`.

### Task 2: Publication and rebuild-galleys API use the helper

**Files:**
- Modify: `wjs/plugins/wjs_review/logic__production.py:2512-2514` (`_store_prepared_source` default name; drop the
  `TODO: refactor with utils.guess_tex_filename()` comments that this resolves), `:2600`
  (`_jcom_assistant_injection`), `:2617-2618` (`_get_source_file`)
- Modify: `wjs/plugins/wjs_review/api/logic.py:155` (`store_source_zip`: `f"{typesetting_file_stem(article)}.zip"`)
- Test: `wjs/plugins/wjs_review/tests/test_production.py`, `wjs/plugins/wjs_review/tests/test_api.py`

**Interfaces:**
- Consumes: `typesetting_file_stem`, `guess_typesetted_texfile_name` (Task 1).

- [ ] **Step 1: Write the failing tests**
  - `test_jcom_assistant_injection_uses_uppercase_name(rfp_article, eo_user, fake_request, jquant_code)`: as
    `test_jcom_assistant_injection_happy_path` (`test_production.py:2843`), assert
    `files["file"][0] == f"JQUANT_{rfp_article.id}.tex"`.
  - `test_begin_publication_reads_and_replaces_uppercase_source(rfp_article, eo_user, fake_request, jquant_code)`:
    set `service.source_files` to a zip with `JQUANT_<id>.tex` (content `b"A"`) and `other.bib`;
    `_get_source_file().read() == b"A"`; `_store_prepared_source(BytesIO(b"B"))` → the stored
    `publication_galleys_source_file` zip has exactly one `.tex` entry, `JQUANT_<id>.tex`, with content `b"B"`,
    and the `core.File.original_filename == f"JQUANT_{rfp_article.id}.zip"`.
  - In `test_api.py`: a rebuild-galleys test with `jquant_code` asserting the stored source zip's
    `original_filename == f"JQUANT_{article.pk}.zip"` and that an archive with `JQuant_<id>.tex` is refused with a
    message naming `JQUANT_<id>.tex`. Switch `_sources_zip` default (`test_api.py:902`) and the assertion at
    `test_api.py:1148`/`1152` to `guess_typesetted_texfile_name(article)`.
- [ ] **Step 2: Run** `pytest wjs/plugins/wjs_review/tests/test_production.py wjs/plugins/wjs_review/tests/test_api.py -k "uppercase or JQUANT or rebuild" -v`
  — expected FAIL on the new tests.
- [ ] **Step 3: Implement**: replace the three inline f-strings with `guess_typesetted_texfile_name(self.workflow.article)`;
  in `_store_prepared_source` keep the `file_name.replace(".tex", ".zip")` derivation; `store_source_zip` uses the stem.
- [ ] **Step 4: Run** both test modules in full — all green.
- [ ] **Step 5: Commit** (if per-change): `feat(wjs_review): use the uppercase TeX name in publication and galley rebuild`.

### Task 3: Synctex metadata sync

**Files:**
- Modify: `wjs/plugins/wjs_review/synctex/logic.py:49`, `:90`
- Test: `wjs/plugins/wjs_review/tests/test_logic.py`

**Interfaces:**
- Consumes: `guess_typesetted_texfile_name` (Task 1).

- [ ] **Step 1: Write the failing tests**
  - `test_texdata_sends_uppercase_tex_name(article, jquant_code)`: as the test at `test_logic.py:4675-4693`,
    assert `files["file"][0] == f"JQUANT_{article.pk}.tex"`.
  - `test_texdata_reads_uppercase_tex_from_latest_round(...)`: as the test around `test_logic.py:6167`, with
    `jquant_code` and the zip entry `JQUANT_<id>.tex`; `_get_source_file().read()` returns the latest content.
    Switch the existing `tex_file_name` at `test_logic.py:6167` and the expected name at `:4690` to the helper.
- [ ] **Step 2: Run** `pytest wjs/plugins/wjs_review/tests/test_logic.py -k "texdata or tex_from_latest" -v` — FAIL.
- [ ] **Step 3: Implement**: both inline f-strings → `guess_typesetted_texfile_name(self.workflow.article)`.
- [ ] **Step 4: Run** `pytest wjs/plugins/wjs_review/tests/test_logic.py` — all green.
- [ ] **Step 5: Commit** (if per-change): `feat(wjs_review): use the uppercase TeX name in the TeX metadata sync`.

### Task 4: Typesetter download name and translation API

**Files:**
- Modify: `wjs/plugins/wjs_review/views__production.py:214-218` (`f"{typesetting_file_stem(self.object.article)}_v{n}.zip"`)
- Modify: `wjs/plugins/wjs_review/api/logic__translation.py` only if anything still builds the name from
  `journal.code` (it already uses `guess_typesetted_texfile_name`; expected: no code change)
- Test: `wjs/plugins/wjs_review/tests/test_production.py`, `wjs/plugins/wjs_review/tests/test_api_translation.py`

**Interfaces:**
- Consumes: `typesetting_file_stem`, `guess_typesetted_texfile_name` (Task 1).

- [ ] **Step 1: Write the failing tests**
  - `test_revision_archive_filename_uses_uppercase_code(assigned_to_typesetter_article, jquant_code)`:
    `DownloadRevisionFiles` with `object = article.articleworkflow` →
    `_get_revision_archive_filename() == f"JQUANT_{article.pk}_v1.zip"`.
  - In `test_api_translation.py`: make `_stem(article)` return `typesetting_file_stem(article)`, and add
    `test_translation_galleys_with_uppercase_code(..., jquant_code)` mirroring the happy-path test: archive with
    `JQUANT_<id>.tex`, `JQUANT_<id>_eng.tex`, `spawn.ini` `main=JQUANT_<id>.tex` → 200 and
    `f'filename="JQUANT_{article.pk}_eng_galleys.zip"'` in `Content-Disposition`.
- [ ] **Step 2: Run** `pytest wjs/plugins/wjs_review/tests/test_production.py wjs/plugins/wjs_review/tests/test_api_translation.py -k "uppercase" -v`
  — expected FAIL only for the download filename (translation may already pass: then it is a regression guard).
- [ ] **Step 3: Implement** the download filename change.
- [ ] **Step 4: Run** both modules in full, then the whole plugin: `pytest wjs/plugins/wjs_review` — all green.
- [ ] **Step 5: Commit** (if per-change): `feat(wjs_review): uppercase journal code in the typesetter download name`.
