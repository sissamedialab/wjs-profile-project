# Automatic assignment audit pages: columns, filters, entry point

- **Issue:** wjs/specs#3266 (follow-up of wjs/specs#1325)
- **Project:** wjs-profile-project (`wjs/plugins/wjs_review`, `wjs/jcom_profile`)
- **Base:** branch `feature/issue-1325-select-editor-algorithm-audit` (MR !1671, not merged yet). The work builds on its manual audit rounds and must be rebased onto `wjs-develop` once !1671 is merged.
- **Date:** 2026-11-27
- **Status:** design agreed in conversation, pending written-spec review.

## Intent and why
Directors gave feedback on the audit pages: the audits list is hard to scan (title in the manuscript cell, abbreviations such as "KW", columns and filters nobody uses) and the list is not reachable without going through an article. #3266 improves the two audit pages and adds a menu entry. How the automatic assignment works does not change. Since #1325 the list also contains manual selection rounds, so the list has to tell them apart.

## Goals
- Audits list: add Rank; show the preprint ID instead of "ID - title"; rename the headers; drop the "KW match" column; add a "Selection" column (Automatic / Manual).
- Audits list filters: remove "Algorithm" and "Matched by kwd"; add a search by preprint ID.
- Per-article audit: the summary entries follow the same order as the list.
- A link to the audits list in the user dropdown menu (`user-menu`), for EO and directors (implemented in the wjs-themes repo, see "Entry point").
- Help text consistent with the new labels and with manual rounds.

## Non-goals / anti-goals
- No change to the automatic assignment, to the select-editor page (it keeps its own table markup, decision of #1325), or to what a round stores.
- The other list columns (Date, Editor, Max wt., Kwd score, Cap, Avail., Avail. 30d) stay: the open question with Licia can only remove columns, later.
- Anti-goal: the list must not issue one query per row (Rank), and the search must not show rows of other journals or, for directors, of papers they authored (existing scoping stays).

## Constraints
- Column order follows the #1325 table for the columns that exist in both: Rank, Editor, Matching keywords, Keyword score, Workload cap, Available workload, Available (30-day).
- Access stays EO or director (`has_eo_or_director_role`); the menu link uses the same condition as "Editor Management" in the theme.
- The preprint ID is `<journal code>_<article id>` (`ArticleWorkflow.preprint_id`).

## Approaches considered
### Search by preprint ID
- **A. Extract the existing matching logic into a shared helper** (chosen). `BaseArticleWorkflowFilter.filter_identifiers` becomes a call to a module-level function in `filters.py` that both filters use; the audit search behaves exactly like the other lists (`JCAP_8359`, `8359`, or part of an identifier). Pros: one set of rules; the workflow filter tests keep covering it. Cons: touches a filter used by other pages (covered by their tests).
- **B. Copy the logic into the audit filter.** Quicker, but two copies of the same rules can drift.

### Rank in the list
- **A. Subquery annotation in `get_queryset`** (chosen): the rank of the selected candidate, `None` when the round has no selected candidate or the candidate has no rank. One query for the page, no migration.
- **B. Store the rank on the audit row.** New field, migration and backfill of existing rows, only to display a number.

## Design

### Audits list (`audit_list.html`, `AutomaticAssignmentAuditList`, `AutomaticAssignmentAuditFilter`)
- Columns, in order: Date, Manuscript, (the existing visually hidden "Article page" column, unchanged), Rank, Editor, Selection, Matching Kwds, Max wt., Kwd score, Cap, Avail., Avail. 30d. "KW match" is removed. The `colspan` of the empty row follows the column count.
- Manuscript: the preprint ID (`audit.article.articleworkflow.preprint_id`, already loaded by `select_related`), linking to the per-article audit with the current filters, as today. The title is gone.
- Header abbreviations (full names stay as tooltip and visually hidden text): "Matching Kwds" (Matching keywords), "Kwd score" (Keyword score); "Article" becomes "Manuscript".
- Rank: `Subquery` over `AutomaticAssignmentCandidate` filtered on the audit and `selected=True`, annotated as `selected_rank`; "—" when `None`. In automatic default rounds it is 1; rounds with no stored candidates (JCOM, special issue, winner without keyword match) and manual rounds with an unranked pick show "—".
- Selection: "Manual" when the round is manual, "Automatic" otherwise; implemented as a `is_manual` property on `AutomaticAssignmentAudit` (no migration).
- Filters: `editor`, `preprint_id` (label "Preprint ID", text input), `from_date`, `to_date`; `algorithm` and `matched_by_keyword` are removed from the filter, `Meta.fields` and the template. The preprint filter uses the shared helper with the request's journal (`self.request.journal`; the builder confirms django-filter passes `request` from `FilterView`). An unknown ID shows the existing "No automatic assignments recorded." row.

### Per-article audit (`audit_article.html`)
- Summary entries in the list order: Editor, Matched by keyword, Matching keywords, Max keyword weight, Keyword score, Workload cap, Available workload, Available (30-day). Available (30-day) is already present in the summary and in the candidates table on this base; the issue asks the developer to confirm in a comment which block screenshot 3 showed (the screenshots could not be opened here). The candidates table already follows the #1325 order.

### Entry point (repo wjs-themes, not this repo)
- Decision 2026-11-27: the user dropdown (`user-menu`) that users see comes from the production theme `wjs-bootstrap` of the wjs-themes repo, whose `user_menu_dropdown_list.html` overrides the copy in `wjs/jcom_profile/templates/` of this repo, so the item lives only there (own branch `feature/issue-3266-audit-menu-link` and own MR in wjs-themes, to be released together with this one).
- A new item right after "Editor Management" (the theme's name for the editors list entry): `{% url 'wjs-automatic-assignment-audit' as ... %}`, label "Assignment audit", shown when `user_is_eo_or_director` and the URL exists. wjs-themes has no test suite: it is verified by rendering the theme template for EO, director, editor and anonymous users and in the browser.

### Help text (`elements/scores_help_body.html`)
- Rank: "Rank 1 is the editor picked" becomes true only for automatic selections; add that in a manual selection it is the rank the algorithm gave the chosen editor, when it has one.
- Add a "Selection" entry (Automatic: picked by the assignment algorithm; Manual: chosen by EO or director).
- Show the short form next to the renamed terms: "Matching keywords (Matching Kwds)", "Keyword score (Kwd score)".

## Tests (in `tests/test_automatic_assignment_audit.py` unless noted)
- Update the tests that assert the old columns, headers and the removed filters (matched-by-keyword filter, positional cells).
- New: Rank annotation (automatic row shows 1; manual row shows the pick's rank; manual with unranked pick and a round without candidates show "—"); constant number of queries whatever the number of rows; Selection column; column order; Manuscript shows the preprint ID and no title; preprint search by `JCAP_<id>`, by bare id, by identifier substring, unknown id, combined with editor and dates, clearing; filter fields no longer include algorithm and matched by keyword; per-article summary order; the workflow filter's identifier search unchanged after the extraction.

## Left to the builder
- Name and location of the shared helper, exact widths of the filter fields.
- Whether the issue comment about screenshot 3 is posted by the builder (the issue asks for it) after checking the screenshots with the user.
