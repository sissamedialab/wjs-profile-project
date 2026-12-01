## 2026-11-27 — Block ready-for-typesetter on an incomplete corresponding-author affiliation
**What:** A JCAP paper whose corresponding-author affiliation lacks institution, city or country is now held in ACCEPTED, and the EO confirmation refuses it too. Before, the IOP XML went out with an empty `<affiliation>` and the EO got a warning only afterwards.
**Why:** specs#3496 (JCAP_7776): the warning came after the transition, did not say what to do, and the empty XML was useless for IOP.
**Decisions:**
- Approach A (check function + guard in `ConfirmProductionReadiness`, one shared predicate). Provisional: the EO has not confirmed the behaviour yet, so it may be revised.
- The mapper takes the corresponding author's affiliation from `submission_data.affiliation` in every access mode, with no fallback to the author's own record: an unset one is "incomplete".
- The guard applies to every journal with a zip-send function, not only JCAP.
- The resend blocker (`conditions.production_zip_resend_blocker`) also refuses an incomplete affiliation, found by the whole-branch review: otherwise a resend could send an empty affiliation silently.
- The wjapp import replay still calls the transition directly and is not guarded (the replay must not stop).
- The old post-transition warning was removed, not kept as a second message.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | superpowers:brainstorming, writing-plans | ≈40k | ≈20m |
| Implementation | superpowers:executing-plans (inline) | ≈150k | ≈60m |
| Review | whole-branch reviewer subagent | ≈150k | ≈3m |

**Considered & dropped:** an FSM condition on the transition (changes its contract, no EO message); refusing inside `SendProductionXMLToPublisher` (too late, the paper is already in READY_FOR_TYPESETTER).
**Follow-ups:**
- Check in `wjs-submission-project` that `submission_data.affiliation` is filled for every JCAP access mode, and that the advanced admin still has the `affiliation` field (specs#3131): otherwise every native non-TA JCAP paper is held with no way to fix it.
- Install the two new settings (`affiliation_incomplete_subject/body`) with `run_customizations` before the first JCAP acceptance after deploy.
- Deferred minors: the "Access mode to check" label on affiliation holds; TA/imported papers that are also incomplete get only the TA message; new strings not wrapped in gettext; `diagnose_export_affiliations` still prints `is_ta_agreed`.
- Notify maite.leo after release (issue TODO).
**Refs:** specs#3496. Eval: 75% — artifacts/evaluations/2026-11-27-jcap-incomplete-affiliation-block.md
