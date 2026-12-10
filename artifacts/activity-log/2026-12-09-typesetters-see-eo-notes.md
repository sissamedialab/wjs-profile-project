## 2026-12-09 — Typesetters see EO notes (wjs/specs#3491)
**What:** Users with the typesetter role on a journal (not only the assigned typesetter) now see the notes written by
EO members on every paper of that journal, and can download their attachments.
**Why:** Production-critical request: typesetters need the EO's internal notes on papers; before, they saw only
messages they wrote/received plus generic ones.
**Decisions:**
- Additive rule in `get_messages_related_to_me`: EO notes are OR-ed on top of whatever role branch applies, so a
  director-typesetter gets the union (an `elif` typesetter branch would have dropped the director view).
- Scope is the whole journal, not only production-state papers (user's choice: role-based, no state list to sync).
- For a director-typesetter, the typesetter rule wins over the director "authored papers" exclusion, for EO notes
  only (user decision during review); other messages on authored papers stay hidden.
- Accepted risk: a typesetter who is an author of a paper sees the EO notes on it (typesetters are staff).
- Attachment download for typesetters is restricted to EO notes on papers of the request journal (review finding:
  reusing the visibility queryset also exposed generic-message attachments on any paper).
- New helper `jcom_profile.permissions.has_typesetter_role(journal, user)`; role query skipped for EO/staff.
- Eval: 78% — artifacts/evaluations/2026-12-09-typesetter-eo-notes-visibility.md (scored before doc-sync added the
  "Who sees which messages" bullet to `wjs/plugins/wjs_review/CLAUDE.md`).
- Playwright: backend-only diff, skipped (mode: skip). Web quality audit: skipped (mode b).
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | superpowers:brainstorming (inline) | ≈60k | ≈20m |
| Design | superpowers:writing-plans (inline) | ≈25k | ≈8m |
| Implementation | superpowers:executing-plans (inline) | ≈60k | ≈25m |
| Review | code-reviewer subagent (opus) | ≈78k | ≈1m |
| Review | code-eval + doc-sync (inline) | ≈15k | ≈5m |

**Considered & dropped:** separate `elif` typesetter branch (loses director view); production-state-only scope;
hiding EO notes from typesetter-authors.
**Follow-ups:** a plain typesetter can't open the journal-wide `MessagesOverview` (admins/directors only) — only the
queryset side is done there; revisit if typesetters need that page.
**Refs:** wjs/specs#3491; spec `artifacts/specs/2026-12-09-typesetter-eo-notes-visibility-design.md`; plan
`artifacts/plans/2026-12-09-typesetter-eo-notes-visibility.md`.
