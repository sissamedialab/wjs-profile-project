# JCAP incomplete-affiliation block Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A JCAP paper whose corresponding-author affiliation is incomplete is held in ACCEPTED (automatic path) and cannot be confirmed by the EO until it is fixed, instead of sending an empty-affiliation XML to IOP.

**Architecture:** The mapper takes the corresponding author's affiliation from `submission_data.affiliation` for every access mode. The existing predicate `corresponding_author_affiliation_is_incomplete` becomes a hold reason in the JCAP check function (with its own EO message) and a guard in `ConfirmProductionReadiness`. The post-transition warning in `SendProductionXMLToPublisher` is removed. Approach A of the spec; provisional until the EO confirms.

**Tech Stack:** Django 5.2, django-fsm, pytest (run from `janeway-5.2/src`, see `.claude/rules/tests.md`).

**Spec:** `artifacts/specs/2026-11-27-jcap-incomplete-affiliation-block-design.md`

## Global Constraints

- English for code, messages, docs, commits (documentation language confirmed).
- Double quotes, line length 119, docstrings in imperative mood (`.claude/rules/code-style-*.md`).
- No migration. No commits during implementation: changes stay in the working tree (commit cadence: step 11 of the flow).
- Only JCAP is affected by the check; JCOM/JCOMAL keep `always_pass`.
- `release_production_readiness_hold` (wjapp import replay) calls the transition directly and is deliberately **not** guarded.

## Review Focus

- Corresponding author with a complete primary affiliation of their own but empty `submission_data.affiliation` → held (decided: no fallback).
- Paper with no `submission_data` row at all → held, no exception.
- No `correspondence_author` set → held (predicate already returns True).
- EO presses Confirm while still incomplete → clear error message in the UI, no state change, no zip sent.
- Paper already held for TA/imported **and** incomplete → exactly one EO message, not two.

---

### Task 1: Mapper reads `submission_data.affiliation` for the corresponding author

**Files:**
- Modify: `wjs/plugins/wjs_review/metadata_export/mappers.py` (`map_affiliation`, docstring; `_is_ta_agreed` is no longer used there — remove it if unused elsewhere, grep first)
- Test: `wjs/plugins/wjs_review/tests/test_metadata_export.py`

**Interfaces:**
- Produces: `map_affiliation(frozen_author, article) -> AffiliationExportDTO` — for the corresponding author returns the DTO of `article.submission_data.affiliation` (empty `AffiliationExportDTO()` when `submission_data` is missing or its affiliation is None); other authors unchanged.

- [ ] **Step 1: Update/add tests.** Replace `test_map_affiliation_ignores_submission_data_affiliation_when_not_ta` with `test_map_affiliation_uses_submission_data_affiliation_for_corresponding_author_whatever_the_access_mode`: non-TA article, corresponding author with a different primary affiliation, `submission_data.affiliation` set → result is the `submission_data` one. Add `test_map_affiliation_corresponding_author_without_submission_data_affiliation_is_empty` (author has a complete primary affiliation, `submission_data.affiliation` None → `== AffiliationExportDTO()`) and `test_map_affiliation_corresponding_author_without_submission_data_is_empty` (no `submission_data` row → empty, no exception). Keep the existing non-corresponding-author test unchanged.
- [ ] **Step 2: Run** `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_metadata_export.py -k affiliation` → the three new/changed tests FAIL.
- [ ] **Step 3: Implement** in `map_affiliation`: if `_is_corresponding_author(...)`, return `_affiliation_dto_from_controlled_affiliation(getattr(getattr(article, "submission_data", None), "affiliation", None))` — check that helper accepts `None` and returns the empty DTO (it already does for authors without affiliations). Update the docstring (the TA wording is obsolete).
- [ ] **Step 4: Run** the whole `test_metadata_export.py` → PASS (fix any other test that relied on the per-author fallback for the corresponding author by giving it a `submission_data.affiliation`).

### Task 2: JCAP check holds on incomplete affiliation, with an actionable EO message

**Files:**
- Modify: `wjs/plugins/wjs_review/events/checks_after_acceptance.py` (`jcap_production_readiness_not_confirmed`), `wjs/plugins/wjs_review/plugin_settings.py` (new settings function, registered next to `jcap_ta_pending_notification()` in the CSV writer list)
- Test: `wjs/plugins/wjs_review/tests/test_checks_after_acceptance.py`, `tests/test_ready_for_typesetter_timeline.py`

**Interfaces:**
- Consumes: `corresponding_author_affiliation_is_incomplete(article) -> bool` from Task 1's mapper module (import at module level in `checks_after_acceptance.py` unless it causes a circular import; then local import with a comment, as the file already does).
- Produces: settings `affiliation_incomplete_subject` and `affiliation_incomplete_body` (same group/types as `jcap_ta_pending_*`), and `render_production_readiness_subject(article)` unchanged (the wjapp importer relies on it).

- [ ] **Step 1: Write failing tests** in `test_checks_after_acceptance.py`: `test_incomplete_affiliation_holds_native_non_ta_paper` (native non-TA, corresponding author, `submission_data.affiliation` unset → `jcap_production_readiness_not_confirmed(article) is False` and one EO message whose subject is the rendered `affiliation_incomplete_subject`); `test_complete_affiliation_lets_native_non_ta_paper_pass` (`submission_data.affiliation` with organization, city, country → `True`, no message); `test_ta_paper_with_incomplete_affiliation_sends_one_message` (TA + incomplete → `False`, exactly one EO message). Update `test_native_non_ta_paper_passes` and the "no submission data must pass" test so their papers get a complete `submission_data.affiliation` where "must pass" is meant, and add `test_paper_without_submission_data_is_held`.
- [ ] **Step 2: Run** `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_checks_after_acceptance.py` → new tests FAIL.
- [ ] **Step 3: Implement the settings** `affiliation_incomplete_subject` (default: `"[JCAP] Action required: incomplete corresponding author affiliation for article {{ article.pk }}"`) and `affiliation_incomplete_body` (HTML like the TA one: says institution, city or country of the corresponding author's affiliation is missing and IOP requires all three; asks the EO to set the affiliation of the article (`submission_data.affiliation`) and then use "Confirm production readiness" from the article page, linking `article.articleworkflow.url`). Mirror `jcap_ta_pending_notification()` and register it.
- [ ] **Step 4: Implement in the check function:** decide hold reason — TA/imported keeps its existing message; else if the predicate is true, use the new settings; else return `True`. One message in all cases (the existing TA/imported reason wins when both apply). Extend `_render_setting` use rather than duplicating `log_operation`.
- [ ] **Step 5: Run** `test_checks_after_acceptance.py`, `test_ready_for_typesetter_timeline.py`, `test_import_production_readiness_hold.py` → PASS. Settings reach the test DB the same way `jcap_ta_pending_*` do; if the new ones are missing, register them where those are.

### Task 3: Guard Confirm, drop the post-transition warning

**Files:**
- Modify: `wjs/plugins/wjs_review/logic__production.py` (`ConfirmProductionReadiness`, `SendProductionXMLToPublisher`), `wjs/plugins/wjs_review/views__production.py` (`EOConfirmsProductionReady.post`)
- Test: create `wjs/plugins/wjs_review/tests/test_confirm_production_readiness_affiliation.py`; adjust existing tests that assert the old warning (grep `Corresponding author affiliation incomplete` and `_log_incomplete_affiliation_warning` under `tests/`)

**Interfaces:**
- Consumes: `corresponding_author_affiliation_is_incomplete(article)`; `settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS` (a journal is guarded when its code is a key).
- Produces: `ConfirmProductionReadiness.run()` raises `django.core.exceptions.ValidationError` (message tells the EO to set the article's affiliation first) when the journal sends a zip and the predicate is true, before any transition; the view shows that message via `messages.error`.

- [ ] **Step 1: Write failing tests** in the new file: `test_confirm_refused_while_affiliation_incomplete` (held JCAP paper, incomplete → `ConfirmProductionReadiness(...).run()` raises `ValidationError`, state stays ACCEPTED, publisher send not called — monkeypatch `SendProductionXMLToPublisher.run` like `publisher_sends` in `test_import_production_readiness_hold.py`); `test_confirm_works_after_affiliation_is_fixed` (set `submission_data.affiliation` complete → state READY_FOR_TYPESETTER, send called once); `test_confirm_not_guarded_for_journal_without_zip_send_function` (settings override empties `WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS` → works with incomplete affiliation); `test_confirm_view_shows_error_and_does_not_transition` (POST to the `EOConfirmsProductionReady` URL as EO, follow redirect, assert the error text in messages and state unchanged).
- [ ] **Step 2: Run** the new file → FAIL.
- [ ] **Step 3: Implement** the guard in `ConfirmProductionReadiness.run`, inside the transaction, after `_check_conditions()` and before the transition (architecture rule: requirements checked first, `ValidationError` on failure). Make the view catch `ValidationError` too (message via `"; ".join(e.messages)`).
- [ ] **Step 4: Remove** `_log_incomplete_affiliation_warning`, both call sites and the now-unused `affiliation_incomplete` local in `SendProductionXMLToPublisher.run`; update its docstring (no more "regardless of whether the send succeeds" sentence). Keep `corresponding_author_affiliation_is_incomplete` imported where still used. Delete or rewrite the tests that asserted the warning.
- [ ] **Step 5: Run** `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests -k "production or checks_after or metadata_export or readiness or typesetter_timeline" -n4` → PASS.

### Task 4: EO how-to document

**Files:**
- Create: `docs/eo-incomplete-affiliation.md`

- [ ] **Step 1: Write** a short page: symptom (paper stays in ACCEPTED, EO message "Action required: incomplete corresponding author affiliation"), how to fix (set the article's affiliation TTW — to be verified, per the issue's "TBV!" — then "Confirm production readiness"), what happens next (zip is sent once), and that an already sent empty XML needs the existing resend/management command. Mark the TTW step as unverified until checked on a test instance.
- [ ] **Step 2: Verify** links/names against the code (setting names, button label) by grep.

### Final check

- [ ] Run `pytest --create-db -n4 ../../wjs-profile-project/wjs/plugins/wjs_review/tests -k "affiliation or production or checks_after"` and `pre-commit run --all-files`; report results as they are.
