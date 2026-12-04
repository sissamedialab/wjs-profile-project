## 2026-11-27 — Automatic assignment audit pages: columns, filters, entry point
**What:** The audits list now shows Rank, the preprint ID instead of "ID - title", a Selection column (Automatic / Manual), renamed headers ("Matching Kwds", "Kwd score") in the same order as the select-editor table of #1325, without the "KW match" column; the Algorithm and "Matched by kwd" filters are replaced by a search by preprint ID; the per-article summary follows the list order; the help text explains Rank and Selection; an "Assignment audit" entry for EO and directors was added to the user dropdown (in the wjs-themes repo).
**Why:** Directors' feedback of wjs/specs#3266 (follow-up of #1325, whose MR !1671 it builds on): the list was hard to scan and not reachable without opening an article. Since #1325 the list also holds manual rounds, which the removed Algorithm filter could no longer separate.
**Decisions:**
- A "Selection" column (Automatic / Manual) replaces what the Algorithm filter gave (user's call); it comes from an `is_manual` property, no migration.
- Manuscript shows the preprint ID (`JCAP_8359`), the same ID the search accepts.
- Rank is a subquery annotation on the selected candidate. It is 1 for default automatic rounds and "—" for rounds with no stored candidate (JCOM, special issue, winner without keyword match, old rows); it only carries information for manual rounds. The help text says so.
- The preprint search reuses the workflow filter's matching rules through a shared helper. The first version joined the identifiers table and the final review caught that an article with several identifiers appeared once per identifier; the helper now uses an `Identifier` subquery, which fixes both filters.
- The user dropdown users see is the production theme's copy (wjs-themes, `wjs-bootstrap`), which overrides the one in wjs-profile-project; the first attempt in this repo was reverted and the link was added only in wjs-themes (own branch and MR; the user authorised that repo for this task).
- The branch is based on the #1325 branch and must be rebased onto `wjs-develop` once !1671 is merged.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Implementation | Task 1 preprint search and filters (sonnet) | ≈95k | ≈8m |
| Implementation | Task 2 list columns (sonnet) | ≈87k | ≈7m |
| Implementation | Task 3 summary order and help (sonnet) | ≈79k | ≈4m |
| Implementation | Task 4 menu link in this repo, then its revert (sonnet) | ≈178k | ≈6m |
| Implementation | Task 4b menu link in wjs-themes (sonnet) | ≈85k | ≈2m |
| Implementation | Task 5 final verification and hand-over (sonnet) | ≈73k | ≈12m |
| Implementation | final fix wave (sonnet, resumed Task 1 agent) | ≈122k | ≈12m |
| Review | per-task reviewers T1-T3 (sonnet) | ≈225k | ≈2m |
| Review | whole-branch review (opus) and its re-review (sonnet) | ≈200k | ≈3m |

**Considered & dropped:** a menu entry in the sub-header nav (first reading; the user meant the user dropdown); editing the profile-project dropdown template (never rendered in production); copying the identifier matching into the audit filter; storing the rank on the audit row (migration and backfill for a display value); a join-based identifier search (duplicate rows).
**Follow-ups:**
- Open the wjs-themes MR (branch `feature/issue-3266-audit-menu-link`) and release it together with this one; rebase this branch when !1671 merges.
- The tester or OH to confirm which block screenshot 3 of the issue showed (Available (30-day) is already present in both blocks).
- OH/MT to approve the new texts: "Assignment audit", the "Selection" help entry and the changed Rank help.
- The hidden empty "Article page" column of the list was kept as specified (screen readers read an empty column): candidate for a follow-up.
- The workflow list's title filter (`filter_article`) still ORs a join on identifiers, so it can repeat rows for multi-identifier articles unless the view applies `.distinct()`: out of scope, worth a check.
- Dev DB `janeway_jcap` was modified by the browser check: users `claude-e2e-eo@example.org` (EO group) and `claude-e2e-director@example.org` (director role in JCAP) were created, and article 8508 got a manual round (editor changed from Nicole Bell to Alexander Vikman).
- The Task 4 implementer read wjs-themes before the authorisation (read-only); noted, no effect.
**Eval:** Eval: 80% — artifacts/evaluations/2026-11-27-automatic-assignment-audit-ui.md
**Refs:** wjs/specs#3266, #1325; MR wjs-profile-project!1671 (base); design artifacts/specs/2026-11-27-automatic-assignment-audit-ui-design.md; plan artifacts/plans/2026-11-27-automatic-assignment-audit-ui.md.
