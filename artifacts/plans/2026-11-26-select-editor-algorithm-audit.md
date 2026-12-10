# Select new editor: algorithm calculation and manual audit round — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The "Select new editor" page shows the default algorithm's calculation for all the journal's section editors, and confirming stores that calculation as a `manual` audit round.

**Architecture:** Extend the existing dry run (`explain_default_assignment_candidates`) to cover every section editor; take a JSON-serialisable snapshot of it on the full-page GET (session, keyed by article); render the page from the snapshot with a duplicated audit-style table; on confirm, record one `AutomaticAssignmentAudit` (algorithm `manual`) from the snapshot in the same transaction as the assignment.

**Tech Stack:** Django, Janeway plugin `wjs_review`, htmx, pytest (+ pytest-django).

**Spec:** `artifacts/specs/2026-11-26-select-editor-algorithm-audit-design.md` (functional source: wjs/specs#1325, amended 2026-11-26). All paths below are under `wjs/plugins/wjs_review/` unless stated.

## Global Constraints

- Editors are never excluded by availability on the manual list; the article's authors and the current editor are excluded.
- No change to what the automatic assignment records: `explain_default_assignment_candidates` default behaviour stays identical (the replay code in `replay/logic.py` also calls it).
- Opening the page never writes to the database; the snapshot is never recomputed on POST.
- The dry run is used for every journal, whatever `WJS_ARTICLE_ASSIGNMENT_FUNCTIONS` maps and whatever `is_special_issue(article)` says.
- Special-issue reordering (managing editors first) is display-only and only when `article.primary_issue` is a special issue (`issue_type.code == "collection"`); ranks and stored order are unchanged.
- Table markup is duplicated from `audit_article.html` (decision C); no shared partial. The page may reuse `automatic_assignment_audit/elements/scores_help.html`.
- Texts: algorithm label `"Manual selection"`; missing snapshot message `"The editor list has expired, please reload the page."`; the audit candidates heading for manual rounds is the placeholder `[PLACEHOLDER: candidates heading]`.
- `SupervisorAssignEditorForm` keeps accepting `selectable_editors` (a queryset): `test_logic.py`, `test_communications.py` and `test_editor_assignment_signature.py` build it directly.
- Tests run from `janeway/src`: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/<file>::<test>` (see `.claude/rules/tests.md`). Never commit migrations generated in the docker env.

## Review Focus

- Article with no available editor: the page still renders, every row shows "—" as rank and stays selectable (Task 4/5).
- Article with no keywords: scores are empty, order falls back to availability, the page shows "—" in the keyword columns (Task 1).
- First assignment through this page (no current editor): nothing to exclude, `AssignToEditor` path still records the audit (Task 4).
- Two articles opened in the same session: each keeps its own snapshot (Task 3).
- POST with an editor pk that is not in the snapshot (tampered or stale): form invalid, nothing assigned, no audit (Task 4).

---

### Task 1: Dry run covers all section editors

**Files:**
- Modify: `events/assignment.py` (`explain_default_assignment_candidates`, `ReplayCandidate`)
- Test: `tests/test_select_editor_audit.py` (create)

**Interfaces:**
- Produces: `explain_default_assignment_candidates(article: Article, *, include_all_section_editors: bool = False) -> list[ReplayCandidate]`; `ReplayCandidate.shared_keywords_display -> str` (same format as `AutomaticAssignmentCandidate.shared_keywords_display`).

- [ ] **Step 1: Write failing tests** in `tests/test_select_editor_audit.py` (fixtures as in `tests/test_automatic_article_assignment.py`: article with two keywords, section editors with `StaffWorkloadParameters`):
  - `test_dry_run_default_keeps_only_editors_sharing_a_keyword`: without the flag, an editor with no shared keyword is not in the result (regression).
  - `test_dry_run_with_flag_lists_every_section_editor_except_authors`: with the flag, all section editors are returned, the article's author is not.
  - `test_dry_run_ranks_available_editor_without_keyword_last`: that editor has `rank` set, after every matching editor, `matching_keywords_count == 0`, `keyword_score is None`.
  - `test_dry_run_unranked_reasons`: a disabled editor → `rank is None`, `reason == REASON_NOT_AVAILABLE`; an editor at the monthly cap → `rank is None`, `reason == REASON_MONTHLY_LIMIT`.
  - `test_dry_run_order_is_ranked_then_unranked`: ranked by rank, then the unranked ones.
  - `test_replay_candidate_shared_keywords_display`: equals `"<word> (article <w>, editor <w>)"` joined by `"; "`, with `—` for a missing article weight.
- [ ] **Step 2: Run them** — Expected: FAIL (`unexpected keyword argument` / missing property).
- [ ] **Step 3: Implement** the flag (pool = all section editors minus authors, no `matching_keywords_count__gt=0` filter when set; ranking and reasons exactly as already written, one `_loser_reason` path for ranked editors) and the `shared_keywords_display` property on `ReplayCandidate`.
- [ ] **Step 4: Run** the new tests plus `replay/tests/test_replay_automatic_assignment.py` and `tests/test_automatic_article_assignment.py` — Expected: PASS.

### Task 2: `manual` algorithm and the manual audit recorder

**Files:**
- Modify: `models.py` (`AutomaticAssignmentAudit.Algorithms`), `events/assignment.py`
- Create: migration via `makemigrations wjs_review` (alter field choices), check it is not docker-generated noise
- Test: `tests/test_select_editor_audit.py`

**Interfaces:**
- Consumes: `ReplayCandidate` (Task 1).
- Produces: `AutomaticAssignmentAudit.Algorithms.MANUAL = "manual", _("Manual selection")`; `record_manual_selection_audit(*, article: Article, editor: Account, candidates: list[ReplayCandidate]) -> AutomaticAssignmentAudit` in `events/assignment.py`.

- [ ] **Step 1: Write failing tests**:
  - `test_manual_audit_stores_candidates_in_given_order_and_marks_the_chosen_one`: rows keep order via `position`, `rank` as given, only the chosen editor `selected`.
  - `test_manual_audit_copies_summary_fields_from_the_chosen_candidate`: `matching_keywords_count`, `keyword_score`, `workload_available` (= `monthly_workload`), `workload_cap`, `workload_available_30d`, `matched_by_keyword == (matching_keywords_count > 0)`; `max_matching_keyword_weight is None`.
  - `test_manual_audit_with_unranked_chosen_editor`: chosen candidate has `rank=None`; audit is created, `selected=True`, summary figures taken from it.
  - `test_manual_algorithm_display_is_manual_selection`: `get_algorithm_display() == "Manual selection"`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** `MANUAL`, the migration, and `record_manual_selection_audit` on top of `record_automatic_assignment_audit` (it only derives the summary fields from the chosen candidate). `max_matching_keyword_weight` stays empty (not in the snapshot): say so in the issue comment at hand-over.
- [ ] **Step 4: Run** the new tests and `tests/test_migrations_graph.py`, `tests/test_automatic_assignment_audit.py` — Expected: PASS.

### Task 3: Selection snapshot (session)

**Files:**
- Create: `selection_snapshot.py`
- Test: `tests/test_select_editor_audit.py`

**Interfaces:**
- Consumes: `ReplayCandidate`, `SharedKeyword`.
- Produces: `store_snapshot(session, article: Article, candidates: list[ReplayCandidate]) -> None`; `load_snapshot(session, article: Article) -> list[ReplayCandidate] | None` (None when absent; candidates whose account no longer exists are dropped). Session key per article pk; payload is JSON-serialisable (editor pk, reason, rank, score, counts, shared keywords as dicts, workloads, cap).

- [ ] **Step 1: Write failing tests**:
  - `test_snapshot_round_trip_preserves_order_and_values`.
  - `test_snapshot_is_per_article`: store for article A and B, load each, values differ.
  - `test_load_snapshot_missing_returns_none`.
  - `test_snapshot_drops_deleted_editor`.
  - `test_snapshot_is_json_serialisable`: `json.dumps(session[key])` works.
- [ ] **Step 2: Run** — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** both functions.
- [ ] **Step 4: Run** — Expected: PASS.

### Task 4: View and form: compute on GET, store on confirm

**Files:**
- Modify: `views.py` (`SupervisorAssignEditor`), `forms.py` (`SupervisorAssignEditorForm`)
- Test: `tests/test_select_editor_audit.py`; adapt `tests/test_views.py` selection tests if they break

**Interfaces:**
- Consumes: `explain_default_assignment_candidates(..., include_all_section_editors=True)`, `store_snapshot` / `load_snapshot`, `record_manual_selection_audit`.
- Produces: view context `candidates` (list[ReplayCandidate], display order: special-issue managing editors first when applicable, else snapshot order) and `managing_editor_ids: set[int]`; form kwarg `snapshot: list[ReplayCandidate] | None = None`; when given, `save()` calls `record_manual_selection_audit` inside the same `transaction.atomic()` as `service.run()`.

- [ ] **Step 1: Write failing tests** (client-driven, EO user, assigned article with several editors):
  - `test_get_page_stores_snapshot_and_writes_nothing`: GET → snapshot in session; `AutomaticAssignmentAudit.objects.count()` unchanged; assignment unchanged.
  - `test_htmx_search_filters_rows_without_recomputing`: htmx GET with `Hx-Trigger-Name: search-editor-form` and `search=<name>` returns only the matching row; snapshot in session unchanged (patch the dry run and assert it is not called).
  - `test_confirm_assigns_and_records_a_manual_round`: POST a non-rank-1 editor → assigned; one new audit, `algorithm == "manual"`, candidates in the order and with the ranks shown on GET, only the chosen editor `selected`.
  - `test_confirm_does_not_recompute`: change a workload between GET and POST; stored `workload_30d` / `monthly_workload` are the GET values.
  - `test_confirm_without_snapshot_fails_with_reload_message`: POST with no snapshot → form error `"The editor list has expired, please reload the page."`, no assignment, no audit.
  - `test_confirm_editor_not_in_snapshot_is_rejected`: POST a pk absent from the snapshot → invalid, no audit.
  - `test_first_assignment_records_the_audit`: article with no current editor, confirm → `AssignToEditor` path, one manual audit.
  - `test_current_editor_and_authors_are_not_listed`.
  - `test_special_issue_managing_editors_listed_first_keeping_their_rank`: article in a special issue; managing editors first, each with its algorithm rank; stored order is the algorithm order.
  - `test_non_special_issue_order_is_plain_rank_order`.
  - `test_jcom_journal_uses_the_default_algorithm_ranking` (journal mapped to `jcom_assign_editors_to_articles` in `WJS_ARTICLE_ASSIGNMENT_FUNCTIONS`): same list as default.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**:
  - full-page GET (non-htmx) computes the dry run, drops the current editor, calls `store_snapshot`;
  - htmx GETs read the snapshot; if missing they render the table with the expired message and compute nothing;
  - `get_form_kwargs`: `selectable_editors` = `Account` queryset of the snapshot's editor pks (so the choice field validates against what was shown), `snapshot` = loaded snapshot; POST with no snapshot adds the expired message as a form error;
  - context: `candidates` with the special-issue reorder (stable, managing editors of `article.primary_issue` first) and `managing_editor_ids`;
  - `SupervisorAssignEditorForm.save()` wraps service + audit in one transaction when `snapshot` is not None.
- [ ] **Step 4: Run** the new tests, `tests/test_views.py -k "select or assign_editor"`, `tests/test_logic.py -k SupervisorAssignEditorForm`, `tests/test_communications.py -k editor`, `tests/test_editor_assignment_signature.py` — Expected: PASS.

### Task 5: Templates for the select-editor page

**Files:**
- Modify: `templates/wjs_review/assign_editor/select_editor.html`, `elements/editor_table.html`, `elements/editor_list.html`
- Test: `tests/test_select_editor_audit.py`

**Interfaces:**
- Consumes: context `candidates`, `managing_editor_ids` (Task 4); `primary_issue` title from the workflow article.

- [ ] **Step 1: Write failing tests** (client GET as EO, then as director):
  - `test_page_has_audit_layout`: article header with link to the article page (`wjs_article_details`), scores help button, exactly one candidates table, no summary `<dl>`.
  - `test_page_columns`: header cells are exactly Rank, Editor, Matching keywords, Keyword score, Workload cap, Available workload, Available (30-day), Special Issue, Completed (last 365 days), Pending, Select; no "Outcome".
  - `test_page_rank_dash_for_unranked_and_markers_kept`: unavailable / permanently disabled / past editor markers present, rank cell "—", radio still rendered.
  - `test_page_shows_keywords_without_the_setting`: keyword columns present with `WJS_SHOW_EDITOR_KEYWORDS` untouched.
  - `test_special_issue_column`: shows the issue title for managing editors, empty otherwise, empty everywhere for a non-special-issue article.
  - `test_page_for_director_matches_eo`.
  - `test_page_no_available_editor_renders_all_dashes_and_selectable` (Review Focus).
  - `test_page_article_without_keywords_shows_dashes` (Review Focus).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** the templates from `audit_article.html` (duplicated table, adapted: no Outcome, plus Special Issue / Completed / Pending / Select columns, the existing `editor_list.html` cells for Completed/Pending via `get_final_reviews_in_timeframe` / `get_pending_reviews_in_timeframe`, htmx attributes and `#select-editor-table` wrapper kept). Include `automatic_assignment_audit/elements/scores_help.html`.
- [ ] **Step 4: Run** the new tests and `tests/test_views.py -k "editor"` — Expected: PASS (update the existing assertions that expect the old columns).

### Task 6: Audit pages render manual rounds; remove `WJS_SHOW_EDITOR_KEYWORDS`

**Files:**
- Modify: `templates/wjs_review/automatic_assignment_audit/audit_article.html`, `wjs/defaults/settings.py`, `templatetags/wjs_review.py`, `tests/test_views.py` (drop `override_settings(WJS_SHOW_EDITOR_KEYWORDS=...)`)
- Test: `tests/test_select_editor_audit.py`

- [ ] **Step 1: Write failing tests**:
  - `test_article_audit_page_shows_manual_round`: header contains "Manual selection"; candidates in stored order; only the chosen editor row has `table-success`.
  - `test_article_audit_page_manual_round_uses_placeholder_heading`: the heading is the placeholder, and automatic rounds keep "Editors sharing at least 1 keyword with the manuscript".
  - `test_audit_list_shows_manual_row_figures`: the row shows the chosen editor's keyword count, score and workload (not "—").
  - `test_show_editor_keywords_setting_and_filter_are_gone`: `not hasattr(settings, "WJS_SHOW_EDITOR_KEYWORDS")` and the filter is not registered in the `wjs_review` template library.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**: heading branch on `audit.algorithm == "manual"`; remove the setting, the `show_editor_keywords` filter and every remaining reference (`grep -rn "show_editor_keywords\|WJS_SHOW_EDITOR_KEYWORDS" wjs/`).
- [ ] **Step 4: Run** the new tests plus `tests/test_automatic_assignment_audit.py` and `tests/test_views.py` — Expected: PASS.

### Task 7: Final verification and hand-over notes

- [ ] **Step 1:** Check locale catalogs for the new strings ("Manual selection", the expired message, the placeholder heading) following the repo's convention for translated strings (look at `locale/` and how neighbouring audit strings are handled); add them the same way.
- [ ] **Step 2:** Run `pre-commit run --all-files` from the repo root — Expected: all hooks pass.
- [ ] **Step 3:** Run the touched suites together: `tests/test_select_editor_audit.py`, `tests/test_automatic_assignment_audit.py`, `tests/test_automatic_article_assignment.py`, `tests/test_views.py`, `tests/test_logic.py -k editor`, `replay/tests` — Expected: PASS.
- [ ] **Step 4:** Write the hand-over note for the issue (posted only with your approval): `max_matching_keyword_weight` left empty in manual rows; DB check that the audit row is created only on confirm (the Task 4 tests assert it); the server-local `WJS_SHOW_EDITOR_KEYWORDS` overrides on production, `wjs-dev` and per-feature environments still have to be checked and removed outside this repo.
