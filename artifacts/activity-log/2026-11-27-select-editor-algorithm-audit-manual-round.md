## 2026-11-27 — Select new editor shows the algorithm calculation and records a manual audit round
**What:** "Select new editor" now runs the default algorithm without assigning, shows all the journal's section editors as an audit-style table (rank, keyword and workload figures, Special Issue, Completed/Pending, Select), and on confirm stores that exact calculation as an `AutomaticAssignmentAudit` round with the new algorithm `manual`.
**Why:** EO and directors could not see how the algorithm would rank editors, and a manual choice left no audit trace (wjs/specs#1325; #3266, the UI work on the audit pages, follows and builds on it).
**Decisions:**
- Table markup is duplicated on the select-editor page (option C) instead of sharing the figure cells (A) or a mode-switch partial (B): lowest coupling and risk for a production-critical issue, at the price of a drift risk. Switching to A later is small. Pros/cons are in the design.
- Snapshot of the calculation is taken only on the full-page GET, kept in the session (cap 10 articles), validated against on POST, never recomputed; assignment and audit are written in one transaction.
- The dry run reuses `rank_default_candidates` and `_loser_reason` behind a keyword-only flag `include_all_section_editors`, so the automatic assignment records exactly what it did before. Available editors with no keyword match keep a rank (last); unavailable, monthly-limit and workload-less editors are listed unranked ("—").
- Issue #1325 was amended on GitLab for the unranked-editor semantics, the manual audit-row summary fields, the snapshot rule and the dropped Algorithm-filter line (original archived in note 84151).
- A POST without a usable snapshot (expired session, more than 10 articles opened) assigns nothing: it recomputes, stores the new snapshot and shows the page again with the typed messages and the chosen editor kept and one info line, so the EO confirms what is on the screen. A silent recompute-and-assign was dropped: the audit could record a ranking the EO never saw. The whole view is `never_cache`, so Back or a revisit always recalculates. The issue text and the design were updated to match (issue note 84155 archives the previous text).
- `WJS_SHOW_EDITOR_KEYWORDS` and the `show_editor_keywords` filter are removed; keyword columns always show.
- Ranks are the algorithm's: the current editor is removed after the dry run, so visible ranks can skip a number (seen on real data: the list started at rank 2).
- The current editor is listed (marked "current editor", radio disabled, form rejects it as a choice) and stored in the round with the Outcome "current editor" (decision 2026-11-27, replaces "the current editor is excluded" of the issue): every round used to lack the editor chosen in the previous one, so the audit could not show where the outgoing editor ranked and ranks had gaps. Their own assignment counts in their workload, so they may rank lower or show "monthly limit reached".
- Outcome column of manual rounds: only the editor actually chosen reads "selected" (decision 2026-11-27). The stored reason of the algorithm's rank 1, when another editor was chosen, becomes "highest ranked, not selected" (`REASON_NOT_SELECTED`), and the Outcome help text says so; the wording still needs OH/MT approval. First version had left the algorithm's own reasons, which made the rank-1 row read "selected" next to the highlighted real choice.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | builder-check subagent (sonnet) | ≈65k | ≈15s |
| Implementation | Task 1 dry run flag (sonnet) | ≈118k | ≈9m |
| Implementation | Task 2 manual algorithm + migration (sonnet) | ≈76k | ≈3m |
| Implementation | Task 3 session snapshot (sonnet) | ≈71k | ≈2m |
| Implementation | Task 4 view and form, incl. 2 fix rounds (opus) | ≈229k | ≈25m |
| Implementation | Task 4 follow-ups: never_cache, refresh on POST, Outcome wording, current editor listed, final heading (opus) | ≈94k | ≈40m |
| Implementation | Task 5 templates (sonnet) | ≈112k | ≈6m |
| Implementation | Task 6 audit heading, setting removal (sonnet) | ≈100k | ≈12m |
| Implementation | Task 7 verification and hand-over (sonnet) | ≈80k | ≈14m |
| Review | per-task reviewers T1-T3, T5, T6 (sonnet) | ≈365k | ≈5m |
| Review | per-task reviewer T4 (opus) | ≈109k | ≈2m |
| Review | scoped re-reviews: T4 fix round, final fix wave (sonnet) | ≈155k | ≈1m |
| Review | final whole-branch review (opus) | ≈174k | ≈4m |
| Review | scoped re-reviews of the refresh change and its fix round (sonnet) | ≈155k | ≈2m |

**Considered & dropped:** sharing the figure cells (A) and one table partial with mode switch (B), see Decisions; keeping the algorithm's own reasons in manual rounds (first version: it made the rank-1 row read "selected" next to the highlighted real choice); renumbering ranks after dropping the current editor (the spec says ranks are the algorithm's); stock `review-package` script, because the work stays uncommitted: working-tree snapshot diffs (`git write-tree` on a temporary index) were used instead.
**Follow-ups:**
- OH/MT to approve the wording of the new texts before release: candidates heading of manual rounds ("Journal editors ranked by the assignment algorithm", proposed and applied 2026-11-27), "current editor", "highest ranked, not selected" and the Outcome help sentence.
- #3266: the "Automatic assignment audit" link label for manual picks; positional `cells[5:]` in a test will need updating with its column changes.
- Remove any server-local `WJS_SHOW_EDITOR_KEYWORDS` override on production, `wjs-dev` and the per-feature environments (dead configuration now).
- Hand-over comment for the issue is drafted (not posted); two browser tabs on the same article overwrite each other's snapshot (accepted); a failing assignment service inside confirm still gives a 500 and a bogus `selected_editor` id on the htmx GET too (both pre-existing).
- The external wiki page "Editor-Selection-logic" may deserve a paragraph on manual selection recording.
- Local dev DB `janeway_jcap` was modified by the browser check: user `claude-e2e-eo@example.org` (EO group), article 8549 (workflow 9508) editor changed from Arthur Kosowsky to Paolo de Bernardis, manual audit row 84.
- Gotcha: concurrent pytest runs share one test DB and produce spurious setup ERRORs that pass in isolation.
**Eval:** Eval: 80% — artifacts/evaluations/2026-11-27-select-editor-algorithm-audit.md
**Refs:** wjs/specs#1325, #3266; design artifacts/specs/2026-11-26-select-editor-algorithm-audit-design.md; plan artifacts/plans/2026-11-26-select-editor-algorithm-audit.md.
