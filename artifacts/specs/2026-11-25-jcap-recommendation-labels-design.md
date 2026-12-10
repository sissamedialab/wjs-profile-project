# JCAP reviewer recommendation labels — design

- Issue: wjs/specs#3357 (`main: #3357`, no closing keywords)
- Date: 2026-11-25
- Size: small change

## Intent and why

JCAP has no report form of its own and falls back to the JCOM one, so reviewers see the long JCOM
sentences in the "Recommendation" dropdown. The EO asked for the four standard IoP recommendations
instead. Only JCAP changes.

## Goals

- On JCAP, "Submit review" → "Recommendation" offers, in order: `---`, **Accept**, **Minor revision**,
  **Major revision**, **Not to be published**. The field stays a required plain dropdown.
- Every page that shows a JCAP recommendation uses the new labels: the reviewer's "Review Submitted"
  summary and the editor's "Reviewers' feedback" table. Reviews submitted before the change are
  relabelled too.
- Everything else in the JCAP report form is unchanged (evaluation dropdowns, Follow-up Action
  required on minor/major revision, suggested reviewers, cover letter, review text/LaTeX, files).

## Non-goals / anti-goals

- No change to JCOM, JCOMAL or JQuant forms.
- No change to the other JCAP fields; no JINST/JSTAT (can be added later by registering the same
  form for their journal code).
- Anti-goal: any data migration, or stored JCAP answers rendering blank.

## Constraints

- Stored answer keys stay `publish`, `revise_minor`, `revise_major`, `reject`. Labels are resolved
  from the current form's choices at render time, so old reviews relabel with no migration, and
  `BaseReportForm.clean()` keeps requiring `follow_up_action` for `revise_minor`/`revise_major`.
- `recommendation` is built from the class attribute at class-definition time, so the subclass must
  redeclare the field, not only override `RECOMMENDATION_CHOICES`.
- Labels wrapped in `_()`; `.po` files regenerated as usual.

## Approaches

1. **Subclass `JCOMReportForm` as `JCAPReportForm`, register for `"JCAP"` (chosen).** Smallest
   change; inherits every other field; keys preserved.
2. Edit `JCOMReportForm` — rejected: would change JCOM and JCOMAL.
3. Copy `JQuantReportForm` — rejected: its first key is `accept`, so stored JCAP `publish` answers
   would render blank; also brings JQuant's evaluation fields.

## Design

- `wjs/plugins/wjs_review/forms.py`: add `JCAPReportForm(JCOMReportForm)` overriding
  `RECOMMENDATION_CHOICES` and redeclaring `recommendation`
  (`forms.ChoiceField(choices=RECOMMENDATION_CHOICES, label=_("Recommendation"), required=True)`).
- `wjs/defaults/settings.py`: add `"JCAP": "plugins.wjs_review.forms.JCAPReportForm"` to
  `WJS_REVIEW_CUSTOM_REPORT_FORMS`.
- No template change: the field is rendered by `bootstrap_form` as a default select.
- Tests:
  - `get_report_form("JCAP")` returns the JCAP form with the four choices in order; JCOM still
    returns its JCOM choices.
  - A stored `publish` answer renders as "Accept" via the summary/decision-table label resolution.
  - `follow_up_action` is still required for `revise_minor`/`revise_major` on the JCAP form.
- `.po` regeneration per project convention. The repo has no towncrier setup, so no news fragment.

## Left to the builder

Exact test placement and fixtures (follow existing tests around `get_report_form` in
`wjs/plugins/wjs_review/tests/`), and the `.po` regeneration command.
