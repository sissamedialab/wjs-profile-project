# Select new editor: show the algorithm calculation and record it as a manual audit round

- **Issue:** wjs/specs#1325 (first of two; wjs/specs#3266 follows and builds on it)
- **Project:** wjs-profile-project (`wjs/plugins/wjs_review`)
- **Base:** `wjs-develop`
- **Date:** 2026-11-26
- **Status:** design agreed in conversation, pending written-spec review.

## Intent and why
EO and directors choose a new editor on the "Select new editor" page from a flat list with a few figures. They
cannot see how the default assignment algorithm would rank the editors for the manuscript, and a manual choice
leaves no audit trace, so the audit pages cannot tell an automatic from a manual assignment. #1325 makes the page
show the algorithm's calculation and stores that calculation, with the choice made, as an audit round when the
selection is confirmed. The issue text (amended 2026-11-26) is the functional source of truth; this document records
the build decisions.

## Goals
- "Select new editor" shows the journal's section editors in default-algorithm rank order with the audit figures, on
  every journal (including JCOM and JCOMAL, whose automatic assignment uses a different algorithm).
- Confirming stores one `AutomaticAssignmentAudit` round (algorithm `manual`) holding the calculation exactly as shown.
- The audit pages and list render manual rounds without special handling beyond the issue's notes.
- #3266 can then apply its UI changes to the audit pages without touching this page.

## Non-goals / anti-goals
- No change to the automatic assignment (default, special issue, JCOM/JCOMAL), including what it records.
- No change to the audit pages' columns, filters or labels: that is #3266.
- Anti-goal: opening the page must never assign or store anything; recomputing the calculation on POST would store
  something the user did not see.

## Constraints
- Editors are never excluded by availability on the manual list; only the article's authors are excluded. The current
  editor is listed (marked, not selectable), see "The page".
- The dry run must agree with the algorithm: same ranking function, no restated rules.
- `SupervisorAssignEditor` serves the full page and two htmx fragments from the same GET handler.
- The `WJS_SHOW_EDITOR_KEYWORDS` setting may be overridden in server-local settings (production, `wjs-dev`,
  per-feature environments): check before removing.

## Approaches considered (shared table)
### A. Share only the figure cells through a small partial
A partial renders five cells: Matching keywords (with the shared keywords), Keyword score, Workload cap, Available
workload, Available (30-day); about 15 lines in `audit_article.html` today. Each page keeps its own table, headers and
row wrapper.
- Pros:
  - The figure logic (the "—" handling, the `widthratio` percentage, the shared-keywords line) lives in one place, so
    the calculation shown before confirming and the audit shown later stay consistent.
  - A later change to a figure is made once.
  - Structural differences stay separate: htmx-swapped `#select-editor-table`, radio Select, badges,
    Completed/Pending on the select page; Outcome and the highlight on the audit page.
  - The #3266 header renames do not touch the cells.
- Cons:
  - One more partial and template hop.
  - Both candidate types must expose the same attribute names (nearly true today; `ReplayCandidate` needs
    `shared_keywords_display`).
  - The partial's column order must match both pages' headers; a new column means editing the partial and two
    header rows.
  - The two table skeletons still have to be kept aligned by hand.

### B. One table partial with a mode switch
One partial renders the whole table for both pages, with `if mode == "select"` style conditionals.
- Pros:
  - The strongest consistency: a single table definition.
  - Adding a column is one edit in one place.
- Cons:
  - About ten conditionals: Outcome vs Select, Editor-cell badges, Completed/Pending, Special Issue, header labels,
    row highlight, caption, empty state, `colspan`.
  - The select page has behaviour the audit page does not (the htmx-swapped wrapper that includes the search box, the
    `hx-get` on each radio, the DataTables assets), which the partial would have to know about.
  - #3266 renames labels on the audit pages only, so every label would become a parameter.
  - Hardest to read and to test; each page's tests also exercise the other page's branches.
  - It would likely be split again later, so the saving may not last.

### C. Duplicate the table markup on the select-editor page
The select-editor page gets its own copy of the table, adapted from `audit_article.html`.
- Pros:
  - Least coupling: the pages evolve independently, and #3266's renames and column changes cannot affect the
    select-editor page.
  - Smallest change surface and lowest review risk for #1325, which is production critical.
  - No new partial, no shared contract between candidate types, no conditionals; each template reads top to bottom.
- Cons:
  - The five figure cells and the headers exist in two places.
  - A fix to how a figure is displayed has to be made twice (e.g. the shared-keywords format, the "—" for a missing
    value).
  - The pages can drift apart, so a figure may be formatted differently on the select page than in the audit of the
    same assignment.
  - Reviewers must check by eye that the copy matches.
  - #3266 has to remember that it does not reach the select-editor page.

Switching from C to A later is small: move the five cells into a partial.

**Chosen: C** (the user's decision). Consequence to carry into #3266: its label renames and column changes are made in
the audit templates only (`audit_list.html`, `audit_article.html`, `scores_help_body.html`) and do not reach the
select-editor page, which keeps its own headers. The select-editor page may still reuse `elements/scores_help.html`
(the help modal), since the issue asks for the scores help on the page.

## Design

### Dry run (`events/assignment.py`)
- Extend `explain_default_assignment_candidates(article)` with a keyword-only flag (builder's choice of name, e.g.
  `include_all_section_editors=False`). With the flag, the pool is every section editor of the journal minus the
  article's authors, with no `matching_keywords_count__gt=0` filter.
- Ranking stays `rank_default_candidates`: available editors under their monthly cap are ranked, including those with
  no keyword match (ranked last). Reasons: ranked losers use `_loser_reason`; the rest get `REASON_AUTHOR`,
  `REASON_NOT_AVAILABLE` or `REASON_MONTHLY_LIMIT`. Unranked editors have `rank=None`.
- Default (flag off) behaviour is unchanged: `default_assign_editors_to_articles` records the same candidates as today.
- Used for every journal, whatever `WJS_ARTICLE_ASSIGNMENT_FUNCTIONS` maps and whatever `is_special_issue(article)` says.
- The current editor is NOT removed (decision 2026-11-27, replaces the first design): the list and the stored round
  keep the algorithm's ranks without gaps and show where the editor being replaced ranked. Authors are already out.
- `ReplayCandidate` gains `shared_keywords_display` (same format as `AutomaticAssignmentCandidate.shared_keywords_display`)
  so templates read both types the same way.

### The page (`SupervisorAssignEditor` and templates under `assign_editor/`)
- Layout follows `audit_article.html`: article header with link to the article page, scores help, one card with the
  table, no summary block. The message to the current editor, the name search and the submit flow stay.
- Columns: Rank, Editor (with the current badges), Matching keywords (count and shared keywords), Keyword score,
  Workload cap, Available workload, Available (30-day), Special Issue, Completed (last 365 days), Pending, Select.
  Rank is "—" when `rank` is `None`. Keyword columns always shown.
- The current editor is listed at the position the algorithm gives them, marked "current editor" (like "past editor"
  for earlier editors; current wins), and its Select radio is disabled. The form validates the chosen editor against the
  snapshot minus the current editor, so a tampered POST of the current editor is rejected as an invalid choice.
- The table markup is duplicated from the audit page, adapted (decision C).
- Special Issue column fixed: when `article.primary_issue` is a special issue (`issue_type.code == "collection"`), show
  its title for editors in `article.primary_issue.managing_editors`, empty otherwise.
- Special-issue reordering: only for special-issue articles, a stable sort putting managing editors first, just before
  rendering. Ranks and stored order are unchanged.
- Remove `WJS_SHOW_EDITOR_KEYWORDS`: the setting in `wjs/defaults/settings.py`, the `show_editor_keywords` filter in
  `templatetags/wjs_review.py` and the `override_settings` in `tests/test_views.py`; check the server-local settings
  first (see Constraints) and drop any override there.

### Snapshot
- Computed only on the full-page GET (not on the htmx name-search or selected-editor GETs), stored server-side for the
  article (session keyed by article, or a signed hidden field; builder's choice). It must be JSON-serialisable
  (editor pks, not objects).
- The htmx name search filters the displayed rows from the snapshot; it never recomputes or alters it.
- On POST the snapshot is read and what it holds is what gets stored: the calculation shown to the EO is never
  replaced behind their back. If there is no usable snapshot (expired session, more than 10 articles opened, malformed
  payload), nothing is assigned and no audit is written; the calculation is recomputed and stored as on a full-page GET,
  and the page is shown again from the new snapshot (HTTP 200) keeping what the EO typed (message bodies, visibility
  switch, search text) and the chosen editor if still listed, with one info line: "The editor list has been refreshed,
  please review it and confirm again." The EO then confirms what is on the screen. (Decision 2026-11-27: this replaces
  the earlier "form fails with the expired message" rule.)
- An htmx GET (name search, editor selection) that finds no snapshot never recomputes: it shows the table empty with
  "The editor list has expired, please reload the page."
- A POST whose editor is not in a stored snapshot is rejected as an invalid choice and keeps the snapshot.
- The whole view is `never_cache`: the browser re-requests the page on Back or revisit, so the full-page GET always
  recomputes the snapshot instead of showing a stale copy.
- The session keeps at most 10 snapshots (oldest evicted; reopening an article refreshes it; a successful confirm
  removes it).
- Opening the page stores nothing in the database.

### Persist on confirm
- New `AutomaticAssignmentAudit.Algorithms.MANUAL = "manual", _("Manual selection")` and a migration.
- In the submit path (`SupervisorAssignEditorForm.get_logic_instance` → `AssignToEditor` /
  `SupervisorChangeEditorAssignment`), call `record_automatic_assignment_audit` inside the same transaction as the
  assignment, with the snapshot candidates in algorithm order (display reordering is not stored) and the chosen editor
  marked `selected`. The chosen editor may be unranked; it is then still `selected`.
- Audit-row summary fields (`matched_by_keyword`, `matching_keywords_count`, `workload_available`, `workload_cap`,
  `workload_available_30d`, `keyword_score`) are copied from the chosen editor's snapshot candidate, so the #3266 audit
  list shows real figures. `matched_by_keyword` is `matching_keywords_count > 0`. `max_matching_keyword_weight` is not
  in the candidate snapshot: the builder decides to add it or leave it empty, and says so in a comment on the issue.
- Outcome column of manual rounds (decision 2026-11-27): only the editor actually chosen reads "selected". When
  storing a manual round the chosen editor's reason is set to `REASON_SELECTED` whatever its rank, and the algorithm's
  rank 1, when another editor was chosen, is stored as the new `REASON_NOT_SELECTED` ("highest ranked, not selected");
  the other reasons stay as computed and the snapshot is not modified. The Outcome help text explains this. The wording
  still needs OH/MT approval.
- The editor in charge when the list was calculated (the one being replaced; none on a first assignment) is stored
  with the reason `REASON_CURRENT_EDITOR` ("current editor"), whatever the algorithm said for them, including the
  rank-1 wording above. `record_manual_selection_audit` takes it as a keyword parameter and the form passes it. The
  Outcome help text names the three cases (selected, current editor, highest ranked not selected).
- The audit pages need no other change for manual rounds (`table-success` highlight and `get_algorithm_display` already
  work), except the candidates heading, which reads "Journal editors ranked by the assignment algorithm" for manual rounds (automatic rounds keep theirs); OH/MT may still amend the wording.

## Left to the builder
- Name of the flag, snapshot storage (session vs signed field), how the form still validates the chosen editor
  (`selectable_editors` stays a queryset for the choice field, or becomes the snapshot's editor ids).
- Test layout: red/green per piece (dry run with all editors, snapshot lifecycle, persistence only on confirm,
  special-issue ordering, JCOM/JCOMAL, setting removal).
- Whether `max_matching_keyword_weight` is snapshotted.

## Hand-off to #3266
- The audit list's Rank column takes the rank of the selected candidate; manual rounds may have none and show "—".
- #3266 removes the Algorithm filter, so nothing about it is needed here.
- Renames and column changes touch only the audit templates and `scores_help_body.html`.
