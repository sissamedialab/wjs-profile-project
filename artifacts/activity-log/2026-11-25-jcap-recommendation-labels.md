## 2026-11-25 — JCAP gets its own reviewer report form (IoP recommendation labels)
**What:** Added `JCAPReportForm(JCOMReportForm)` with the four short recommendations (Accept, Minor revision, Major revision, Not to be published) and registered it for `"JCAP"` in `WJS_REVIEW_CUSTOM_REPORT_FORMS`. New msgid `Not to be published` added to the en/es/pt catalogues.
**Why:** The EO asked for the standard IoP recommendations; JCAP had no form and fell back to the long JCOM sentences (wjs/specs#3357).
**Decisions:** Kept the stored keys (`publish`, `revise_minor`, `revise_major`, `reject`) so existing JCAP reviews relabel at render time with no migration and the follow-up-action rule keeps working; the field is redeclared in the subclass because the parent builds it at class-definition time. `.po` files edited in place (repo precedent: a full `makemessages` churns stale references); es/pt wording is my own.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Review | general-purpose reviewer (opus) | ≈91k | ≈1m |

Design and implementation ran inline in the main session, with no dispatched agents.
**Playwright:** skipped by choice at flow start; the diff has no frontend-interactive surface anyway.
**Eval:** 83% — artifacts/evaluations/2026-11-25-jcap-recommendation-labels.md
**Considered & dropped:** Editing `JCOMReportForm` (would change JCOM/JCOMAL); copying `JQuantReportForm` (uses `accept` key, stored JCAP `publish` answers would render blank).
**Gotchas:** Tests for a worktree cannot run the documented way: the editable installs and `janeway/src/plugins/wjs_review` symlink point at the main checkout. Worked around with a scratch overlay (`plugins/wjs_review` symlink to the worktree, `PYTHONPATH=overlay:worktree:janeway/src`, `-o django_find_project=false`), leaving the shared environment untouched.
**Follow-ups:** Run issue steps T-1..T-3 on a test environment. Existing es/pt `msgid "Accept"` is `#, fuzzy` ("Aceptar/Aceitar el GDPR"), so non-English users see "Accept" untranslated. Minor test hardening deferred: render test of `report_form_summary.html`, field-order assertion.
**Refs:** wjs/specs#3357; spec `artifacts/specs/2026-11-25-jcap-recommendation-labels-design.md`, plan `artifacts/plans/2026-11-25-jcap-recommendation-labels.md`.
