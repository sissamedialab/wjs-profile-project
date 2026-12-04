# Automatic assignment audit pages: columns, filters, entry point — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The audits list and the per-article audit follow the directors' feedback of wjs/specs#3266 (Rank, preprint ID, Selection column, renamed headers, new filters, same column order as #1325) and the list is reachable from the user menu.

**Architecture:** Template and queryset changes on the existing audit views: a `Subquery` annotation for the rank of the selected candidate, an `is_manual` property for the Selection column, a shared identifier-matching helper extracted from `BaseArticleWorkflowFilter`, and one new item in the user dropdown template. No migration.

**Tech Stack:** Django, django-filter, Janeway plugin `wjs_review`, pytest (+ pytest-django).

**Spec:** `artifacts/specs/2026-11-27-automatic-assignment-audit-ui-design.md` (functional source: wjs/specs#3266). Paths below are under `wjs/plugins/wjs_review/` unless stated. The branch is based on the #1325 branch (manual rounds, "current editor", `AutomaticAssignmentAudit.Algorithms.MANUAL`).

## Global Constraints

- Column order follows the #1325 table for the columns that exist in both: Rank, Editor, Matching keywords, Keyword score, Workload cap, Available workload, Available (30-day).
- Audits list columns, in order: Date, Manuscript, (the existing visually hidden "Article page" column, unchanged), Rank, Editor, Selection, Matching Kwds, Max wt., Kwd score, Cap, Avail., Avail. 30d. No "KW match" column.
- Header abbreviations keep the full name as tooltip and visually hidden text (`elements/abbr_header.html`): "Matching Kwds" (Matching keywords), "Kwd score" (Keyword score); "Article" becomes "Manuscript".
- The preprint ID is `<journal code>_<article id>` (`ArticleWorkflow.preprint_id`); the Manuscript cell shows only it, linking to the per-article audit with the current filters as today.
- Selection reads "Manual" for a manual round and "Automatic" otherwise.
- Rank is "—" when the round has no selected candidate or the candidate has no rank.
- Filters: `editor`, `preprint_id` (label "Preprint ID"), `from_date`, `to_date`; no `algorithm`, no `matched_by_keyword`.
- Access stays EO or director (`has_eo_or_director_role`); director-authored papers stay hidden from directors; rows of other journals never show. The menu link (in wjs-themes) uses the same condition as "Editor Management" (`user_is_eo_or_director`), label "Assignment audit".
- No change to the automatic assignment, to the select-editor page templates, or to what a round stores. No migration.
- Tests run from `janeway/src`: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/<file>::<test>` (`.claude/rules/tests.md`); never two pytest runs at once (shared test DB); never the full suite.

## Review Focus

- A round with no stored candidates (JCOM, special issue, old rows) shows Rank "—" and Selection "Automatic" (Task 2).
- A manual round whose chosen editor is unranked shows Rank "—" and Selection "Manual" (Task 2).
- Preprint search with another journal's code (`JOTHER_<id>`), with a non-numeric value, with surrounding spaces or lowercase code: no rows of other journals, no crash (Task 1).
- A director who is an author of a paper searches its preprint ID: still no row (Task 1).
- The menu link (wjs-themes) is absent for editor and anonymous users and does not break pages without the audit URL (Task 4, verified by rendering).

---

### Task 1: Preprint ID search, filters

**Files:**
- Modify: `filters.py` (`BaseArticleWorkflowFilter.filter_identifiers`, `AutomaticAssignmentAuditFilter`), `templates/wjs_review/automatic_assignment_audit/audit_list.html` (filter fields only)
- Test: `tests/test_automatic_assignment_audit.py`

**Interfaces:**
- Produces: module-level `filter_by_article_identifiers(queryset: QuerySet, journal: Journal, field_name: str, value: str) -> QuerySet` in `filters.py` (same rules as today's `filter_identifiers`: identifier substring, plus exact article id after stripping `<journal.code>_`); `AutomaticAssignmentAuditFilter.preprint_id` (CharFilter, label "Preprint ID", method uses the helper with `self.request.journal`).

- [ ] **Step 1: Write failing tests** (fixtures as the existing audit tests: `article`, `editors`, `eo_user`, `director`, `journal_factory`):
  - `test_audit_page_filters_by_preprint_id`: audits on two articles; GET `preprint_id=<journal.code>_<article.pk>` → only that article's rows; the same with the bare `<article.pk>`.
  - `test_audit_page_preprint_id_unknown_shows_the_empty_row`: unknown id → no rows, response contains "No automatic assignments recorded.".
  - `test_audit_page_preprint_id_combines_with_editor_and_dates`: preprint id + editor + `from_date`/`to_date` narrow consistently; dropping them returns the full list.
  - `test_audit_page_preprint_id_does_not_match_another_journal`: an article of `journal_factory("JOTHER")` with audits; searching `JOTHER_<its id>` and its bare id in the current journal → no rows.
  - `test_audit_page_preprint_id_non_numeric_does_not_crash`: `preprint_id=abc` and `preprint_id=JCAP_` → 200 and no rows.
  - `test_audit_filter_form_has_no_algorithm_or_matched_by_keyword`: `response.context["filter"].form.fields` keys are exactly `editor`, `preprint_id`, `from_date`, `to_date`.
  - Extend `test_audit_list_hides_director_authored_papers` (or add `test_audit_list_preprint_search_hides_director_authored_papers`): a director author searching the preprint ID of their own paper gets no row.
  - Delete `test_audit_page_filters_by_matched_by_keyword`.
- [ ] **Step 2: Run them** — Expected: FAIL (`preprint_id` unknown, algorithm fields still present).
- [ ] **Step 3: Implement** the helper in `filters.py`, make `BaseArticleWorkflowFilter.filter_identifiers` delegate to it (behaviour unchanged), add the `preprint_id` filter to `AutomaticAssignmentAuditFilter`, remove `algorithm` and `matched_by_keyword` (field, `Meta.fields`), and update the filter block of `audit_list.html` (fields `editor`, `preprint_id`, `from_date`, `to_date`, widths adding up to a row with the Filter button). Confirm django-filter passes `request` from `FilterView` (the filter reads `self.request.journal`).
- [ ] **Step 4: Run** `tests/test_automatic_assignment_audit.py`, `tests/test_director_author_visibility.py -k identifiers` (the workflow identifier search through the helper) and `tests/test_filterset.py` — Expected: PASS.

### Task 2: Audits list columns

**Files:**
- Modify: `models.py` (`AutomaticAssignmentAudit.is_manual`), `views.py` (`AutomaticAssignmentAuditList.get_queryset`), `templates/wjs_review/automatic_assignment_audit/audit_list.html` (table)
- Test: `tests/test_automatic_assignment_audit.py`

**Interfaces:**
- Consumes: the filter fields from Task 1 (template filter block already updated).
- Produces: `AutomaticAssignmentAudit.is_manual -> bool` (property, `algorithm == Algorithms.MANUAL`); annotation `selected_rank` (int | None) on the list queryset.

- [ ] **Step 1: Write failing tests**:
  - `test_audit_list_rank_is_the_rank_of_the_selected_candidate`: automatic default round whose selected candidate has rank 1 → the row's Rank cell is "1"; a manual round with the pick at rank 6 → "6".
  - `test_audit_list_rank_is_a_dash_without_a_selected_candidate_or_rank`: a round with no candidates, and a manual round whose selected candidate has `rank=None` → "—" for both.
  - `test_audit_list_selection_column`: automatic row reads "Automatic", manual row reads "Manual".
  - `test_audit_list_manuscript_shows_the_preprint_id_and_no_title`: the cell text is `<code>_<pk>`, the link points to the per-article audit keeping the GET parameters, the article title does not appear in the row.
  - `test_audit_list_columns_follow_the_1325_order`: `_header_names` equals `["Date", "Manuscript", "Article page", "Rank", "Editor", "Selection", "Matching keywords", "Max keyword weight", "Keyword score", "Workload cap", "Available workload", "Available (30-day)"]`; the visible abbreviations include `Matching Kwds` and `Kwd score`; no "Matched by keyword" header; one cell per column; the empty-row `colspan` equals the number of columns.
  - `test_audit_list_queries_do_not_grow_with_the_rows`: the number of queries rendering 1 row equals the one for 5 rows (`CaptureQueriesContext`).
  - Update the existing tests that assert the old headers, cells and title link (`test_audit_list_headers_are_abbreviated_with_the_full_name_for_assistive_technology`, `test_audit_list_has_one_cell_per_column_and_no_article_page_button`, `test_audit_list_title_links_to_the_article_audit`, `test_audit_page_shows_keyword_score`) keeping their intent.
- [ ] **Step 2: Run them** — Expected: FAIL (no Rank/Selection columns, old headers).
- [ ] **Step 3: Implement** `is_manual`; annotate `selected_rank` in `get_queryset` with a `Subquery` over `AutomaticAssignmentCandidate` (`audit=OuterRef("pk")`, `selected=True`, `.values("rank")[:1]`); rewrite the table: headers/cells in the Global Constraints order, `abbr_header.html` for "Matching Kwds" and "Kwd score", remove the "KW match" column, Manuscript cell with `audit.article.articleworkflow.preprint_id`, Rank cell `audit.selected_rank|default_if_none:"—"`, Selection cell from `audit.is_manual`, `colspan` updated.
- [ ] **Step 4: Run** `tests/test_automatic_assignment_audit.py` — Expected: PASS.

### Task 3: Per-article summary order and help text

**Files:**
- Modify: `templates/wjs_review/automatic_assignment_audit/audit_article.html` (summary `<dl>`), `templates/wjs_review/automatic_assignment_audit/elements/scores_help_body.html`
- Test: `tests/test_automatic_assignment_audit.py`

- [ ] **Step 1: Write failing tests**:
  - `test_article_audit_summary_follows_the_list_order`: the `<dt>` labels of a round's summary are, in order, Editor, Matched by keyword, Matching keywords, Max keyword weight, Keyword score, Workload cap, Available workload, Available (30-day).
  - `test_scores_help_explains_the_selection_and_the_manual_rank`: the help contains a "Selection" entry (Automatic / Manual) and says that in a manual selection the rank is the one the algorithm gave the chosen editor, when it has one.
  - `test_scores_help_shows_the_short_column_names`: the help contains "Matching keywords (Matching Kwds)" and "Keyword score (Kwd score)".
- [ ] **Step 2: Run them** — Expected: FAIL.
- [ ] **Step 3: Implement** the summary reorder (Cap before Available) and the help changes: Rank entry no longer says that rank 1 is always the editor picked, new "Selection" entry, short forms next to the renamed terms. Every new string translated.
- [ ] **Step 4: Run** `tests/test_automatic_assignment_audit.py` and `tests/test_select_editor_audit.py -k "help or audit_page or round"` (the select-editor tests that read the shared help text and audit page) — Expected: PASS.

### Task 4 (moved to wjs-themes): User menu link

Decision 2026-11-27: the dropdown users see is the production theme's copy of `user_menu_dropdown_list.html` (repo wjs-themes, `wjs/themes/wjs-bootstrap/templates/wjs/base/elements/user_menu_dropdown_list.html`), which overrides the one in this repo, so nothing is changed in wjs-profile-project for the menu (the first attempt there was reverted) and wjs-themes has no test suite.

- [x] In wjs-themes, branch `feature/issue-3266-audit-menu-link`: add `{% url 'wjs-automatic-assignment-audit' as wjs_automatic_assignment_audit %}` with the other url lines and an item "Assignment audit" right after "Editor Management", shown `{% if user_is_eo_or_director and wjs_automatic_assignment_audit %}`.
- [x] Verified by rendering the theme template (with the request set, as the theme loader does) for an EO and a director (item present, href equal to `reverse("wjs-automatic-assignment-audit")`, right after "Editor Management") and for a section editor and an anonymous user (no item, no error); `pre-commit` passes there.

### Task 5: Final verification and hand-over notes

- [ ] **Step 1:** Run `pre-commit run --all-files` from the repo root — Expected: all hooks pass.
- [ ] **Step 2:** One command at a time from `janeway/src`: `tests/test_automatic_assignment_audit.py`, `tests/test_select_editor_audit.py`, `tests/test_director_author_visibility.py`, `tests/test_filterset.py`, `tests/test_views.py -k "select or assign_editor"` — Expected: PASS.
- [ ] **Step 3:** Draft (do not post) the hand-over comment for #3266: what changed per section A to D; that Rank is "—" for rounds without a stored candidate (JCOM, special issue, old rows) and 1 for default automatic rounds; the open question to confirm with the user about screenshot 3 (both blocks already show Available (30-day) on this base); the menu label "Assignment audit"; that the branch is based on the #1325 branch and must be rebased onto `wjs-develop` once !1671 merges.
