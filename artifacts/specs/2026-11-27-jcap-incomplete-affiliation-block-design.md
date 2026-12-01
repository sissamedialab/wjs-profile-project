# JCAP: block ready-for-typesetter on incomplete corresponding-author affiliation — design

- Issue: wjs/specs#3496 (`main: #3496`)
- Date: 2026-11-27
- Size: small change
- Language: English (confirmed)
- Status: **provisional** — the EO has not yet confirmed the behaviour; the approach was picked as the safest one and may be revised.

## Intent and why

When a JCAP paper moves from ACCEPTED to READY_FOR_TYPESETTER, `SendProductionXMLToPublisher` builds the IOP zip and sends it.
If the corresponding author's affiliation is missing institution, city or country, the XML goes out with an empty
`<affiliation>` (useless for IOP) and the EO only gets a warning *after* the transition (specs#3496, JCAP_7776). The
warning also does not say what to do, and re-sending the zip needs a management command.

The paper must instead be held in ACCEPTED until the affiliation is complete, and the EO must be told how to fix it.

## Goals

- An incomplete corresponding-author affiliation holds a JCAP paper in ACCEPTED (automatic path).
- The EO message sent when the paper is held explains the fix (set `submission_data.affiliation`, then "Confirm
  production readiness"). The unread message acts as the attention condition (AC): nothing new to build.
- "Confirm production readiness" (`ConfirmProductionReadiness`) refuses to move the paper while the affiliation is
  still incomplete, so the manual path cannot send the empty XML either.
- The mapper takes the corresponding author's affiliation from `submission_data.affiliation` for every access mode.
- A short how-to document describes what the EO does.

## Non-goals / anti-goals

- No change for journals other than JCAP (JCOM, JCOMAL keep `always_pass`).
- No automatic re-run of the check when the affiliation is later fixed: the EO uses "Confirm production readiness".
- Failing silently: the paper must never reach READY_FOR_TYPESETTER with an empty corresponding-author affiliation.
- Not a data-model change: no migration.

## Constraints

- `WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS` check functions must notify the EO themselves (`_perform_checks` docstring).
- `ConfirmProductionReadiness` calls the same transition as the automatic path; the transition's side effect sends the
  zip, and it does not re-run the checks.
- Rules: business logic in dataclasses with `run`, queryset/helper functions private, `gettext_lazy` for user-facing
  strings in forms/models (`.claude/rules/architecture-django.md`, `code-style-django.md`).

## Approaches

- **A. Check function + guard in Confirm (chosen).** Extend the JCAP check so an incomplete affiliation holds the
  paper; add the same shared predicate to `ConfirmProductionReadiness`, which raises while incomplete. Trade-off: the
  predicate is called from two places, everything else is reused.
- B. FSM condition on `system_verifies_production_requirements`. Covers every caller but changes the transition's
  contract and does not produce the EO message.
- C. Refuse inside `SendProductionXMLToPublisher`. Too late: the paper is already READY_FOR_TYPESETTER, which violates
  "do not allow the state passage".

Decided together: **A**; a non-TA paper with an empty `submission_data.affiliation` is **incomplete** (no fallback to
the author's own primary affiliation).

## Design

1. `metadata_export/mappers.py`: `map_affiliation` uses `article.submission_data.affiliation` for the corresponding
   author regardless of access mode; if it is unset the DTO is empty (hence incomplete). Other authors unchanged.
   `corresponding_author_affiliation_is_incomplete` stays the single predicate.
2. `events/checks_after_acceptance.py`: `jcap_production_readiness_not_confirmed` also holds (and notifies the EO)
   when the predicate is true. Message text is chosen per hold reason (TA/imported vs incomplete affiliation), the
   incomplete-affiliation one saying what to do.
3. `logic__production.py`: `ConfirmProductionReadiness._check_conditions`/`run` raise `ValidationError` while the
   predicate is true for journals using it. Remove `_log_incomplete_affiliation_warning` and its calls in
   `SendProductionXMLToPublisher.run`, now unreachable for held papers (keep the silent/management-command path
   working).
4. Settings: new EO message setting(s) in `plugin_settings.py`, following `jcap_ta_pending_*`.
5. Docs: short how-to for the EO under `docs/`.

## Left to the builder / my calls (check these)

- Exact message wording and setting names (my call).
- Whether the guard in Confirm applies only to journals that ship the predicate or to all (my call: all journals that
  send a zip, i.e. have a `WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS` entry).
- Non-code items from the issue (notify @maite.leo after release, JCAP_7776 data fixes) are out of scope here.
