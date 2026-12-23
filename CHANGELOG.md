# Changelog

## [2.1.27] - 2026-12-23

- [specs#3531: As a typ i want the preprint number in the gally generation confirmation email](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3531) — feat(review): add preprint ID to the galley generation emails (!1706)

## [2.1.26] - 2026-12-22

- [specs#3577: Silence send_accepted_papers_digest](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3577) — fix(wjs_review): silence send_accepted_papers_digest when nothing happens (!1700)
- [specs#1099: As EO I want a notification to be sent to a specific user upon acceptance of papers](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1099) — fix(wjs_review): silence send_accepted_papers_digest when nothing happens (!1700)
- [specs#3491: Make EO notes visible to typesetters](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3491) — fix(wjs_review): show the latest EO note in the typesetter lists (!1696)
- [specs#3493: improvement and fixes of import procedure for next journals](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3493) — fix wjapp import: avoid NULL-email Correspondence false matches (!1705)

## [2.1.25] - 2026-12-21

- [specs#1962: New (2027) Production workflow for IoP journals](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1962) — feat(wjs_stats): add list of accepted TA papers with per-row copy button (!1701)
- [specs#3578: As EO I want a list of TA papers and their metadata for easy copy-paste into a shared spreadsheet](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3578) — feat(wjs_stats): add list of accepted TA papers with per-row copy button (!1701)

## [2.1.24] - 2026-12-21

- [specs#3537: As a typ manager i need to have payment stats for each month](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3537) — feat(wjs_stats): add typesetter payments page (specs#3537) (!1699)
- [specs#3584: wjs-stats: reorganize the stats pages by workflow phase (replacing Metabase queries)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3584) — feat(wjs_stats): add typesetter payments page (specs#3537) (!1699)
- [wjs-help#244: JCAP production - stima paper da pubblicare in dicembre](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/244) — wjs_stats: papers in production page with JCAP publisher confirmation (!1703)
- [specs#3578: As EO I want a list of TA papers and their metadata for easy copy-paste into a shared spreadsheet](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3578) — wjs_stats: papers in production page with JCAP publisher confirmation (!1703)
- [specs#3584: wjs-stats: reorganize the stats pages by workflow phase (replacing Metabase queries)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3584) — wjs_stats: papers in production page with JCAP publisher confirmation (!1703)
- [specs#3536: Allow for uniform filename upload during typesetting](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3536) — feat(wjs_review): use the uppercase journal code in typesetting filenames (!1692)

## [2.1.23] - 2026-12-16

- [specs#3562: Article page buttons open in a new tab instead of the same one (ArticleButton target "self")](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3562) — fix(wjs_review): open the article page buttons in the same tab (!1694)
- [specs#3519: evaluate use wjs stats page + AI for journals reporting in place of Metabase](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3519) — wjs_stats: add yearly general statistics page (submitted, published, rejected,... (!1677)
- [specs#3542: Reword "Select a reviewer" -> "Select/confirm reviewer"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3542) — Reword select reviewer link text and title (!1689)
- [specs#2973: Block new submission of Not Suitable manuscripts](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2973) — fix(unique-check): block resubmission of Not Suitable papers (!1666)

## [2.1.22] - 2026-12-14

- [specs#3389: As EO I need to ask the author to resubmit a held IoP submission ("Requires resubmission" flow)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3389) — feat(wjs_review): hold new IoP submissions for the EO check (!1646)
- [specs#3186: As EO I need to check and sometimes act on all newly submitted papers (IoP journals only)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3186) — feat(wjs_review): hold new IoP submissions for the EO check (!1646)
- [wjs-help#207: Create ACs for EO only for the EO user, not for all people with the EO role](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/207) — feat(wjs_review): hold new IoP submissions for the EO check (!1646)
- [specs#3413: Authors should not be able to write to editor and vv. for papers in status "rejected", "Not suitable" and "Appeal open"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3413) — feat(wjs_review): block author/editor-in-charge messages on closed papers (!1685)
- [specs#3272: Implement AC dismissal](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3272) — feat(wjs_review): own EO attention conditions by the EO system user (!1670)
- [wjs-help#207: Create ACs for EO only for the EO user, not for all people with the EO role](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/207) — feat(wjs_review): own EO attention conditions by the EO system user (!1670)
- [specs#3447: Alex cannot dismiss ACs](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3447) — feat(wjs_review): own EO attention conditions by the EO system user (!1670)
- [specs#3491: Make EO notes visible to typesetters](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3491) — feat(wjs_review): make EO notes visible to typesetters (!1686)

## [2.1.21] - 2026-12-10

- Bump themes and submission dependencies

## [2.1.20] - 2026-12-10

- [specs#3433: Advanced admin: improve tools to change editor and reviewer reports](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3433) — feat(wjs_review): show report files and author attachment toggles in advanced admin (!1665)
- [specs#3429: Debug of the advanced admin for editor report / reviwer report](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3429) — feat(wjs_review): show report files and author attachment toggles in advanced admin (!1665)
- [wjs-profile-project#298: As EO I want to be notified on IOP XML ZIP transmission](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/298) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3192: Let WJS process IOP-bundle](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3192) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3190: Let WJS store the new "xml"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3190) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3302: Evaluate consequences of having a LaTeX compilation path that runs only during publication](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3302) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#2202: Reduce disk space requirement: INTER-version deduplication](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2202) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3395: As EO / Typesetter I want a button that simulate a compilation in publication mode](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3395) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3484: As EO I want an "action" that regnerates the IOP bundle and lets me download it](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3484) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3450: Allow for manual sending of production/acceptance zip to IOP in case of failure](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3450) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3400: Refactor the jcomassistant calls duplicated by the translation-galleys API](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3400) — feat(wjs_review): send the IOP publication bundle at publication (!1625)
- [specs#3266: As director I want to improve UI of editor automatic selection audit](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3266) — feat(wjs_review): improve the automatic assignment audit list and add a preprint ID search (!1672)
- [specs#1325: As EO/director I want a more refined tool to select a new editor](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1325) — feat(wjs_review): improve the automatic assignment audit list and add a preprint ID search (!1672)
- [specs#3266: As director I want to improve UI of editor automatic selection audit](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3266) — feat(wjs_review): show the algorithm calculation when selecting a new editor and record it as a manual audit round (!1671)
- [specs#1325: As EO/director I want a more refined tool to select a new editor](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1325) — feat(wjs_review): show the algorithm calculation when selecting a new editor and record it as a manual audit round (!1671)
- [specs#3516: Add a guard to AssignToEditor so that the business logic prevents assigning a paper to one of its authors as editor](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3516) — feat(wjs_review): show the algorithm calculation when selecting a new editor and record it as a manual audit round (!1671)
- [specs#3357: Change "recommendation" list in JCAP structured report](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3357) — feat(wjs_review): add JCAP report form with IoP recommendation labels (!1663)
- [specs#3523: Allow deployment to T envs even if tests fail](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3523) — ci: allow deploy to T1-T5 even if tests fail (!1679)
- [specs#1705: When papers are published, a notification should be sent to j-social@medialab.sissa.it](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1705) — feat(wjs_review): weekly digest of accepted papers for the press office (!1633)
- [specs#2032: As EO I want to be notified by email when a paper is withdrawn](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2032) — feat(wjs_review): weekly digest of accepted papers for the press office (!1633)
- [specs#1099: As EO I want a notification to be sent to a specific user upon acceptance of papers](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1099) — feat(wjs_review): weekly digest of accepted papers for the press office (!1633)

## [2.1.19] - 2026-12-07

- [specs#3535 Upgrade filelock to 4.3.0](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3535) —  Upgrade filelock (!1682)

## [2.1.18] - 2026-12-03

- [specs#3512: Let import command have a different behavior when importing to a live system vs a dormant one](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3512) — feat(import): block re-import of an already-existing preprintid unless forced (!1676)

## [2.1.17] - 2026-12-01

- [specs#3496: Investigate why affiliation is incomplete and what to do](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3496) — fix(wjs_review): hold JCAP papers with an incomplete corresponding-author affiliation (!1673)
- [specs#3375: FAQ Troubleshooting problemi JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3375) — fix(import): resolve stale appeal attention conditions on JCAP backfill import (specs#3375) (!1675)
- [specs#3507: resolve jcap stale appeal ac for old papers](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3507) — fix(import): resolve stale appeal attention conditions on JCAP backfill import (specs#3375) (!1675)
- [specs#3512: Let import command have a different behavior when importing to a live system vs a dormant one](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3512) — fix(import): resolve stale appeal attention conditions on JCAP backfill import (specs#3375) (!1675)
- [specs#3493: improvement and fixes of import procedure for next journals](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3493) — fix(import): resolve stale appeal attention conditions on JCAP backfill import (specs#3375) (!1675)
- No linked issue — docs(version-control): require rebase-merge and a green pipeline before merging (!1674)

## [2.1.16] - 2026-11-30

- [specs#3487: As a TYP i need to have the acceptance date (and order accordingly) in the lists](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3487) — feat(wjs_review): show acceptance date in typesetter lists and order by it (!1669)
- [specs#3128: As a typesetter i want a "Copy" button at the top of the proofs message](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3128) — feat(wjs_review): add Copy button to the author notes modal (!1655)
- [wjs-profile-project#306: Legacy-newline detection in "Copy report" buttons](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/306) — feat(wjs_review): add Copy button to the author notes modal (!1655)
- [specs#3482: Change "View only with Action Required" in wjs-review lists to a django-filter backend filter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3482) — feat(wjs_review): filter the paper lists on the server by "Action Required" (!1662)
- [specs#3035: Improve EO pending default display and filtering logic](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3035) — feat(wjs_review): filter the paper lists on the server by "Action Required" (!1662)
- [specs#3392: Review eligibility of correspondence-author wrt to additional informations](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3392) — fix(profile): count only the link fields each journal shows for correspondence-author eligibility (!1656)
- [specs#2728: As a user i want to know exactly which fields must be populated to pass validation](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2728) — fix(profile): count only the link fields each journal shows for correspondence-author eligibility (!1656)
- [specs#3393: JQuant user profile: add field "LinkedIn profile" to additional information tab (as in JCOM)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3393) — feat: add linkedin to jquant profile fields (!1653)
- [specs#3475: Active editors CSV](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3475) — feat(wjs_stats): download journal editors as CSV for mail-merge (!1659)
- [specs#3497: check consistency of data for editors without staff workload parameters for the journal](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3497) — feat(wjs_stats): download journal editors as CSV for mail-merge (!1659)
- [specs#3480: Increase the synctex timeout for JA (jcomassistant) connections](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3480) — fix(synctex): increase jcomassistant texdata timeout to 60s (!1668)

## [2.1.15] - 2026-11-27

- [specs#3482: Change "View only with Action Required" in wjs-review lists to a django-filter backend filter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3482) — docs: prefer queryset methods for queryset filter helpers (!1667)
- [specs#3477: Fix 9 imported keywords not available in wjapp](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3477) — fix(import): consolidate keyword creation (dedup, visibility, group) across all wjapp import paths (!1648)
- [specs#3449: verify and handle import editor associations and keyword when wjapp data duplicated](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3449) — fix(import): consolidate keyword creation (dedup, visibility, group) across all wjapp import paths (!1648)
- [specs#3493: improvement and fixes of import procedure for next journals](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3493) — fix(import): consolidate keyword creation (dedup, visibility, group) across all wjapp import paths (!1648)
- [specs#3474: recommendations for the 2002-2024 JCAP import](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3474) — fix(import): consolidate keyword creation (dedup, visibility, group) across all wjapp import paths (!1648)
- [specs#2728: As a user i want to know exactly which fields must be populated to pass validation](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2728) — fix: fix missing back to submission link for affiliation (!1639)
- [specs#3462: Fix import: article.stage/articleworkflow.state not finalized for some "awaiting editor" (TO_BE_ASS_TO_ED) papers](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3462) — fix(import): finalize stage/state for TO_BE_ASS_TO_ED and WITHDRAWN papers (specs#3462) (!1652)
- [wjs-help#225: JCAP_8482 - status is incorrect + wrong submission steps](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/225) — fix(import): finalize stage/state for TO_BE_ASS_TO_ED and WITHDRAWN papers (specs#3462) (!1652)
- [specs#3493: improvement and fixes of import procedure for next journals](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3493) — fix(import): finalize stage/state for TO_BE_ASS_TO_ED and WITHDRAWN papers (specs#3462) (!1652)
- [specs#3298: Non-latex complaiant titles can break editor/revier reports](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3298) — fix(wjs_review): add latex_safe filter for titles in LaTeX templates (!1664)
- [specs#990: As typesetter, I want test-galley-generation, to produce PDF and EPUB of translations](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/990) — feat(wjs_review): API entry point for the galleys of translations (!1631)
- [specs#3398: Typesetter uploads: enforce the TeX naming convention for papers with translations](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3398) — feat(wjs_review): API entry point for the galleys of translations (!1631)
- [specs#3399: Evaluate helper .tex files in the typesetter's archive](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3399) — feat(wjs_review): API entry point for the galleys of translations (!1631)
- [specs#3400: Refactor the jcomassistant calls duplicated by the translation-galleys API](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3400) — feat(wjs_review): API entry point for the galleys of translations (!1631)
- [specs#3408: Add Action on article page to simulate the generation of the galleys of translations using the existing API](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3408) — feat(wjs_review): API entry point for the galleys of translations (!1631)
- No linked issue — docs(rules): always use State: QA label and propose a main: issue (!1658)
- [specs#3293: Reminder tests fail between 22:00 and 24:00 UTC: dates computed on the UTC date instead of the local one](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3293) — test(wjs_review): compare the local date in the strip_report_preambles test (!1657)

## [2.1.14] - 2026-11-24

- [specs#3459: Reminders email messages include the "sender" name](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3459) — fix(wjs_review): hide the editor's name from the From header of reminders to authors (!1647)
- [wjs-profile-project#305: Improve testing matrix for reminders](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/305) — fix(wjs_review): hide the editor's name from the From header of reminders to authors (!1647)
- [specs#3476: Fix flaky test because of no Keyword order](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3476) — test(jcom_profile): compare grouped keywords regardless of order (!1660)

## [2.1.13] - 2026-11-23

- [specs#3411: Check DOI format/position in XML sent to IoP at acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3411) — chore: remove extra field from export (!1654)
- [specs#3293: Reminder tests fail between 22:00 and 24:00 UTC: dates computed on the UTC date instead of the local one](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3293) — chore: remove extra field from export (!1654)
- [specs#3131: As EO I want imported papers to have affiliation](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3131) — feat(import): release ACCEPTED JCAP papers to READY_FOR_TYPESETTER (!1650)
- [specs#3443: Fix import: do not send IOP zip at acceptance/publication](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3443) — feat(import): release ACCEPTED JCAP papers to READY_FOR_TYPESETTER (!1650)
- [specs#3445: Fix import: fix status around acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3445) — feat(import): release ACCEPTED JCAP papers to READY_FOR_TYPESETTER (!1650)
- [specs#3432: Harden TestChildrenExclusion::test_search](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3432) — test(jcom_profile): use made-up article titles in the children-exclusion tests (!1651)
- [specs#3434: qcluster: stopping or restarting the unit loses in-flight django-q tasks](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3434) — fix(ansible): stop qcluster gracefully so in-flight tasks are not lost (!1640)
- [specs#3444: Fix import: (some?) imported reminders do not have the sent-date](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3444) — fix(import): backdate still-enabled, unsent, overdue reminders on non-final-state papers (!1645)
- [specs#3449: verify and handle import editor associations and keyword when wjapp data duplicated](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3449) — fix(import): backdate still-enabled, unsent, overdue reminders on non-final-state papers (!1645)
- [specs#3436: Verify if we can/should harden editor-keyword association with unique-together](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3436) — feat(jcom_profile): make StaffKeyword unique per parameters and keyword (!1642)
- [specs#2316: Import JCAP into production](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2316) — feat(jcom_profile): make StaffKeyword unique per parameters and keyword (!1642)
- [specs#3449: verify and handle import editor associations and keyword when wjapp data duplicated](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3449) — feat(jcom_profile): make StaffKeyword unique per parameters and keyword (!1642)

## [2.1.12] - 2026-11-20

- [specs#3443: Fix import: do not send IOP zip at acceptance/publication](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3443) — Bugfix/issue 3443  jcap import no real iop send (!1641)
- [specs#3450: Allow for manual sending of production/acceptance zip to IOP in case of failure](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3450) — feat(wjs_review): let the EO resend a failed production zip to the publisher (!1643)
- [specs#2972: Send to IOP the zip generated at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2972) — feat(wjs_review): let the EO resend a failed production zip to the publisher (!1643)
- [specs#3456: Several JCAP reports cannot compile](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3456) — fix(wjs_review): add command to strip the LaTeX preamble from imported TeX reports (!1644)

## [2.1.11] - 2026-11-18

- [specs#3411: Check DOI format/position in XML sent to IoP at acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3411) — fix: render DOI in JCAP metadata export XML (!1638)

## [2.1.10] - 2026-11-17

- [specs#3329: Share filters between articlesubmission, article and articleworkflow](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3329) — feat(wjs_review): add Article workflows page to the advanced admin (!1626)
- [specs#3414: Same list columns on Articles, Article submissions and Article workflows advanced admin pages](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3414) — feat(wjs_review): add Article workflows page to the advanced admin (!1626)
- No linked issue — chore(wjs_review): log the number of main directors in get_director_user warning (!1634)
- [specs#3159: Ensure ssh on wjs-test is configured to accept SFTP requests](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3159) — fix(ansible): make the fake IOP SFTP playbook work in --check mode (!1630)
- [specs#3255: Upgrade paramiko](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3255) — Upgrade paramiko to 5.0 (!1627)
- [specs#3120: As a typesetter i need to distinguish between "taken in charge" and "proofs received" status](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3120) — feat(wjs_review): distinguish "Taken in charge" and "Back to typesetter" (!1614)
- [specs#3233: Internal Server Error: /plugins/wjs-submission/submission/4351/8/](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3233) — feat(wjs_review): add report_double_submissions command for specs#3233 (!1611)
- [specs#3279: Deactivated keywords in public keywords list page](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3279) — fix(jcom_profile): hide deactivated keywords from keyword lists and selection pages (!1613)
- [specs#3185: As EO I want to be alerted and be able to take action if paper's affiliation is changed in revision (only IoP journals)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3185) — feat(wjs_review): notify EO when an IoP paper's affiliation changes in revision (!1603)
- [specs#3186: As EO I need to check and sometimes act on all newly submitted papers (IoP journals only)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3186) — feat(wjs_review): notify EO when an IoP paper's affiliation changes in revision (!1603)
- [specs#3387: missing matomo parameters in newsletter links](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3387) — add missing newsletter matomo params (!1624)

## [2.1.9] - 2026-11-16

- [specs#3367: Find a UI solution when all AC have been dismissed](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3367) — feat(wjs_review): let users dismiss and restore attention conditions (!1620)
- [specs#3272: Implement AC dismissal](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3272) — feat(wjs_review): let users dismiss and restore attention conditions (!1620)
- [specs#2728: As a user i want to know exactly which fields must be populated to pass validation](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2728) — Profile: highlight fields required for submission, back to submission link, per-journal required-fields dict (!1587)
- [wjs-profile-project#304: Follow-up from "Profile: highlight fields required for submission, back to submission link, per-journal required-fields dict"](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/304) — Profile: highlight fields required for submission, back to submission link, per-journal required-fields dict (!1587)
- [specs#3392: Review eligibility of correspondence-author wrt to additional informations](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3392) — Profile: highlight fields required for submission, back to submission link, per-journal required-fields dict (!1587)
- [specs#2956: Test import jcap 2025](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2956) — fix(import): copy coauthor name into FrozenAuthor on import (!1636)
- [specs#3274: Profile search performance on some payloads](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3274) — fix(search): use per-article full-text search on the search page (!1632)
- [janeway#38: Investigare sul comportamento di SearchVectorField](https://gitlab.sissamedialab.it/wjs/janeway/-/work_items/38) — fix(search): use per-article full-text search on the search page (!1632)
- [janeway#45: Fix core.model_utils.SearchVector for Django 5.2 (slow, inexact full-text search in the fork)](https://gitlab.sissamedialab.it/wjs/janeway/-/work_items/45) — fix(search): use per-article full-text search on the search page (!1632)
- [specs#3406: Search page: compute relevance once per request](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3406) — fix(search): use per-article full-text search on the search page (!1632)
- [wjs-profile-project#302: Flaky `test_staff_disable_notification`: hijacked request leaked between tests breaks `get_hijacker()`](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/302) — fix(jcom_profile): isolate the global request between tests and harden get_hijacker (!1635)
- [specs#3295: CAS/DAS should accept "other" as valid keyword](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3295) — Feature/issue 3295 cas das other (!1615)
- [specs#3332: Change textf for DAS/CAS?](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3332) — Feature/issue 3295 cas das other (!1615)
- [specs#3093: Enable new Section Editors to receive submissions by default](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3093) — fix(jcom_profile): keep editor's enabled flag when directors update parameters (!1606)
- [specs#3306: Rename entry in Editor's "Decline assignment" modal](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3306) — feat(wjs_review): replace JCOM-specific editor decline reason with a generic one (!1621)
- [specs#2215: Alerts not triggered for delayed paper (EO disabled automatic reminder)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2215) — fix(wjs_review): fire late attention conditions when the last reminder is disabled (!1618)
- [specs#2823: When looking reminders, check the sent date, but also the due date for disabled reminders](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2823) — fix(wjs_review): fire late attention conditions when the last reminder is disabled (!1618)
- [specs#3187: Setting ignores value in signature](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3187) — fix(wjs_review): same sender signature in "write a message" and "select new editor" (!1629)
- [specs#3271: Remove "salutation" from published article pages (all journals)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3271) — fix(jcom_profile): remove salutation from registration and author names (!1599)
- [specs#3133: Ensure that all "searches" of article authors use the FrozenAuthors and not A.article_authors](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3133) — fix(wjs_review): hide editorial data of their own papers from director-authors (!1604)
- [specs#3266: As director I want to improve UI of editor automatic selection audit](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3266) — fix(wjs_review): hide editorial data of their own papers from director-authors (!1604)
- [specs#2765: Ea EO i want to be alerted if any author/co-author is a journal's Director/editor](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2765) — fix(wjs_review): hide editorial data of their own papers from director-authors (!1604)
- [specs#3013: Director sees her own paper on paper list](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3013) — fix(wjs_review): hide editorial data of their own papers from director-authors (!1604)
- [specs#3371: Internal Server Error: /search/ -  ValueError: year 0 is out of range](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3371) — fix search year filter crash on out-of-range year (e.g. year=0) (!1612)
- [specs#2956: Test import jcap 2025](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2956) — fix(import): use Reminder.disabled instead of nonexistent .disable attribute (!1617)
- [specs#3187: Setting ignores value in signature](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3187) — fix(wjs_review): show the sender's role in the manual editor assignment signature (!1610)
- [specs#3235: Check if messages/templates contains placeholders](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3235) — fix(wjs_review): hide the [...] split marker in messages shown on the site (!1609)
- No linked issue — fix: fix test checking markup (!1616)

## [2.1.8] - 2026-11-05

- [specs#2914: Allow for a green light from IOP before publication](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2914) — feat(wjs_review): require publisher confirmation before publishing (!1580)
- [specs#2678: Make requirements for IoP's role in JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2678) — feat(wjs_review): require publisher confirmation before publishing (!1580)
- [specs#3256: Race condition: async test-galley generation can revert the state of a paper (e.g. RFP → TypesetterSelected)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3256) — fix(wjs_review): prevent async galley test from reverting the paper state (!1595)
- [specs#3257: Fix size of invite reviewer modal](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3257) — feat(wjs_review): improve UI for select / invite reviewer modals (!1574)
- [specs#3333: Reword "Permanently self disabled"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3333) — fix(wjs_review): show "Permanently disabled" for self- and EO-disabled users (!1605)
- [specs#3288: Funders invisible after update](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3288) — fix(synctex): save synced fundings as SubmissionArticleFunding (!1585)
- [specs#3289: Prefer ROR ids to Crossref funder DOIs for funders](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3289) — fix(synctex): save synced fundings as SubmissionArticleFunding (!1585)
- [specs#3050: wjs-test and wjs-prod debian upgrade](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3050) — harden YakuninClient tar.gz extraction with filter="data" (!1608)
- [specs#3362: Use system python in wjs-test and wjs-prod venvs](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3362) — feat(ansible): build instance virtualenvs on the system python (!1607)
- [specs#3228: Attention condition banner overlaps badly with rounded box below](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3228) — fix: adjust border radius to ac accordion button (!1577)
- [specs#3141: Verify that editor pasting reviewer report in editor report loosing HTML is ok](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3141) — fix: copyReviewerReport html (!1576)

## [2.1.7] - 2026-10-30

- [specs#2096: Create an experimental instance of Jaeger](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2096) — feat: add support for OpenTelemetry + Jaeger tracing (!1404)
- [specs#3052: Deploy Jaeger / OTel on "dev" instance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3052) — feat: add support for OpenTelemetry + Jaeger tracing (!1404)
- [specs#3328: Ensure traces survive Jaeger restart](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3328) — feat: add support for OpenTelemetry + Jaeger tracing (!1404)
- [specs#2293: Verify monitoring of JCOM / JCOMAL](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2293) — feat: add support for OpenTelemetry + Jaeger tracing (!1404)
- [specs#3351: upgrade autobahn to 26.10.1](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3351) — upgrade autobahn to 26.10 (!1602)
- [specs#3313: Cannot download files from Janeway's document management page](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3313) — fix(jcom_profile): stop article_figure url from shadowing Janeway's article file urls (!1601)

## [2.1.6] - 2026-10-29

- [specs#3044: In "profile / affiliations", pagination of the list of affiliations does not bring along the query](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3044) — fix(jcom_profile): keep the search query in the affiliation search pagination (!1600)
- [specs#3140: As a typesetter when a new file is uploaded it should appear in the timeline](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3140) — Add log to timeline when typesetter upload file (!1559)
- [specs#3093: Enable new Section Editors to receive submissions by default](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3093) — fix(jcom_profile): create StaffWorkloadParameters when a staff role is granted (!1594)
- [specs#2196: Import JCAP data into TEST system for System Stress test with real files](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2196) — Feature/import development branch (!1263)
- [specs#2956: Test import jcap 2025](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2956) — Feature/import development branch (!1263)
- [specs#2886: Populate Article.rights with default value for imported article](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2886) — Feature/import development branch (!1263)
- [specs#3277: Update labels on Editor's decision page](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3277) — feat(wjs_review): new intro on the decision page without referee reports (!1598)
- [wjs-profile-project#298: As EO I want to be notified on IOP XML ZIP transmission](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/298) — fix(wjs_review): flag the "XML sent to publisher" EO message as read (!1597)
- [specs#3136: Test automatic editor assignment](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3136) — feat(wjs_review): automatic assignment audit trail and historical replay (!1534)
- [specs#3136: Test automatic editor assignment](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3136) — Design automatic-assignment audit trail and historical replay (!1513)
- [specs#1245: As Editor I want to be assigned new submissions automatically (aka, paper kwds vs. editor kwds)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1245) — Port keyword-based editor matching into automatic assignment (!1512)
- [specs#3184: As EO I want to disable editors silently](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3184) — Port keyword-based editor matching into automatic assignment (!1512)
- [specs#3204: Add support for free to read access mode](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3204) — feat(settings): set Access Mode JCAP/JSTAT/JINST errata as free to read (!1554)
- [specs#3293: Reminder tests fail between 22:00 and 24:00 UTC: dates computed on the UTC date instead of the local one](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3293) — Compute dates on the local date and run reminder tests at critical times (!1588)
- [specs#3264: Attention Condition shown for typ even when not late](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3264) — fix(wjs_review): start typesetter/proofing late ACs the day after the due date (!1582)
- [specs#3326: upgrade filelock to 4.2.1](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3326) — upgrade filelock to 4.2.1 (!1596)
- [specs#3173: ERROR 2026-09-18 14:44:11, File matching query does not exist](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3173) — fix(wjs_review): skip Yakunin conversion race when manuscript file was superseded (!1590)
- [specs#3085: error  File matching query does not exist](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3085) — fix(wjs_review): skip Yakunin conversion race when manuscript file was superseded (!1590)

## [2.1.5] - 2026-10-21

- No linked issue — Allow parens in pubid pattern for images download (!1593)
- [specs#3213: Verify JQuant pubid and how-to-cite](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3213) — fix(how-to-cite): use volume and publication year for non-APA journals (!1592)
- [specs#2631: Write how-to-cite for JQuant](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2631) — fix(how-to-cite): use volume and publication year for non-APA journals (!1592)
- [specs#3270: Math is not rendered in abstract](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3270) — fix(wjs_review): render mathjax on the article workflow abstract (!1586)
- [specs#3297: Allow debugging failed publications](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3297) — fix: refuse to begin publication if the paper's section has no PUBID code (!1591)
- [specs#2626: respect orcid id sign.in guidelines](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2626) — fix: gate the ORCID connect button in profile settings on ENABLE_ORCID (!1584)
- [specs#3131: As EO I want imported papers to have affiliation](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3131) — feat: hold imported JCAP papers in Accepted until the EO confirms (!1556)
- [specs#2591: As EO I want to block to ready for typesetter only article with specici Access Mode](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2591) — feat: hold imported JCAP papers in Accepted until the EO confirms (!1556)
- [specs#2472: Add WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS for IOP Journals](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2472) — feat: hold imported JCAP papers in Accepted until the EO confirms (!1556)
- [specs#3174: Wrong AC on paper acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3174) — feat: hold imported JCAP papers in Accepted until the EO confirms (!1556)
- [specs#2912: Generate IOP zip with XML + PDF at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2912) — feat: hold imported JCAP papers in Accepted until the EO confirms (!1556)
- [specs#3176: Double notification on Acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3176) — fix(wjs_review): drop the duplicate "Issues after acceptance" EO notification (!1571)
- [specs#3162: 17.9: 2nd Feedback JCAP & other journals' whole flow with Django 5.2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3162) — fix(wjs_review): drop the duplicate "Issues after acceptance" EO notification (!1571)
- [specs#3131: As EO I want imported papers to have affiliation](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3131) — fix(wjs_review): drop the duplicate "Issues after acceptance" EO notification (!1571)
- [specs#3251: Refactor synctex expected shape for cas/das exposed by JA](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3251) — fix(synctex): show the frozen authors that the sync would change and fix the rights (!1581)
- [specs#3284: Correct "rights" value](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3284) — fix(synctex): show the frozen authors that the sync would change and fix the rights (!1581)
- [specs#3285: Clarify sync authors](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3285) — fix(synctex): show the frozen authors that the sync would change and fix the rights (!1581)
- [specs#3213: Verify JQuant pubid and how-to-cite](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3213) — feat(wjs_review): JQuant-style pubid for JQuant, JCAP, JINST and JSTAT (!1564)
- [specs#3214: Verify JCAP pubid and how-to-cite for 2026](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3214) — feat(wjs_review): JQuant-style pubid for JQuant, JCAP, JINST and JSTAT (!1564)
- [specs#3215: Modify JCAP pubid and how-to-cite for 2027](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3215) — feat(wjs_review): JQuant-style pubid for JQuant, JCAP, JINST and JSTAT (!1564)
- [specs#3269: Verify that jcomassistant correctly deals with WJS new format of "injection data"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3269) — feat(wjs_review): JQuant-style pubid for JQuant, JCAP, JINST and JSTAT (!1564)
- [specs#3265: ERROR 2026-10-10 04:29:26,462 log Internal Server Error: /archive/03/02/jcom0302(2004)AA01.pdf  - Http404](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3265) — fix: redirect very old JCOM archive URLs whose pubid differs from the filename (!1570)
- [specs#2278: Impossibile aprire Admin e Manager da article page](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2278) — fix: use raw_id_fields for publication_galleys_source_file to stop... (!1572)
- [specs#3198: Problems in advanced admin](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3198) — feat: add article__id and article__title in advanced_admin searches (!1561)
- [specs#3205: 25.9 feedback general tests JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3205) — feat(wjs_review): improve the editor management pages (!1552)
- [specs#3239: WJS Home blocks issues - changes to JCAP PROD blocks are neither displayed nor saved](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3239) — fix: fix size of content fields and improve plugin form error message (!1565)
- [specs#3251: Refactor synctex expected shape for cas/das exposed by JA](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3251) — fix(synctex): adapt the sync forms to the JA/jmeta schema v3 metadata (!1558)
- [specs#3252: Sync TeX/DB: handle authors' biography and socials handle](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3252) — fix(synctex): adapt the sync forms to the JA/jmeta schema v3 metadata (!1558)
- [specs#3205: 25.9 feedback general tests JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3205) — fix: remove duplicated message on reviewer due date change (!1567)
- [specs#3261: Internal Server Error: /plugins/wjs-stats/dois-count/](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3261) — fix: DOIsCount 500s when the journal has no published articles yet (!1568)
- [specs#3259: Investigate why the dev instance complains about multiple main directors](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3259) — fix(wjs_review): filter main director by journal in get_director_user (!1566)
- [specs#3016: Review settings for "social" email notifications](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3016) — fix(wjs_review): send social notification only for journals with social settings (!1562)
- [specs#3254: As developer I want to see async tasks queued in redis](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3254) — feat(wjs_stats): add page showing the django-q Redis task queue (!1563)
- [specs#2949: Implement SGP - JP Bridge](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2949) — add per-journal Jp SGP service prefix, replacing a single fixed getSGPcodfpf.jsp path (!1548)
- [specs#3159: Ensure ssh on wjs-test is configured to accept SFTP requests](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3159) — Fake IOP SFTP server on wjs-test (!1555)
- [specs#2949: Implement SGP - JP Bridge](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2949) — fix(jpbridge): cheaper spedizioni check, tolerate DB errors (!1549)
- [specs#3188: Pass proton id to JA via latex preamble](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3188) — feat(wjs_review): add identifier filter to wjs_tex template tags (!1560)
- [specs#3077: Minor internal page changes](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3077) — feat: improve rendering of multiple affiliations (!1557)

## [2.1.4] - 2026-10-08

- [specs#2949: Implement SGP - JP Bridge](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2949) — refactor: authenticate Jp-SGP bridge via forwarded session cookie (!1533)
- [specs#3098: Live test JP integration test](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3098) — refactor: authenticate Jp-SGP bridge via forwarded session cookie (!1533)
- [specs#3205: 25.9 feedback general tests JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3205) — feat(wjs_review): notify the editor when the reviewer changes the due date (!1553)
- [specs#3013: Director sees her own paper on paper list](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3013) — Replace some author filtering/exclusion to use FrozenAuthor instead of deprecated Article.authors (!1516)
- [specs#3133: Ensure that all "searches" of article authors use the FrozenAuthors and not A.article_authors](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3133) — Replace some author filtering/exclusion to use FrozenAuthor instead of deprecated Article.authors (!1516)
- [specs#3178: Add timeline message for confirm production readiness](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3178) — feat(wjs_review): log timeline message when paper is ready for typesetter (#3178) (!1551)
- [specs#3162: 17.9: 2nd Feedback JCAP & other journals' whole flow with Django 5.2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3162) — feat(wjs_review): log timeline message when paper is ready for typesetter (#3178) (!1551)
- [specs#3169: missing access mode added by import after upgrade to 2.1](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3169) — pre-seed all JCAP historic access modes, drop --clear-all from configure_submission (!1515)
- pre-seed all JCAP historic access modes, drop --clear-all from configure_submission
- [specs#3018: G1 - PUT published zip and regen all galleys](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3018) — Add API endpoint to replace a published paper's sources and galleys (!1523)
- [wjs-profile-project#299: Replace magic labels with constants](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/299) — Add API endpoint to replace a published paper's sources and galleys (!1523)
- [wjs-profile-project#292: Refactor check conditions to allow more detailed errors on logic validation failure](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/292) — Add API endpoint to replace a published paper's sources and galleys (!1523)
- [wjs-profile-project#300: Decide and document the shape of api error response](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/300) — Add API endpoint to replace a published paper's sources and galleys (!1523)
- [specs#3207: incident: 75 ERRORS Internal Server Error](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3207) — feat(ansible): add gunicorn max-requests/jitter and install-systemd-units playbook (!1550)
- [specs#2903: Update editor view permissions on appeal](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2903) — feat(review): editor view permissions on appeal (!1536)
- [specs#2972: Send to IOP the zip generated at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2972) — Send production export zip to IOP over SFTP (wjs/specs#2972) (!1524)
- [specs#2912: Generate IOP zip with XML + PDF at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2912) — Send production export zip to IOP over SFTP (wjs/specs#2972) (!1524)
- [specs#2912: Generate IOP zip with XML + PDF at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2912) — Match production export zip structure to IOP's reference package (wjs/specs#2912) (!1525)
- [specs#2912: Generate IOP zip with XML + PDF at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2912) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [wjs-profile-project#298: As EO I want to be notified on IOP XML ZIP transmission](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/298) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [wjs-profile-project#296: install `poppler-utils` to have `pdfinfo` in wjs-prod](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/296) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [specs#3142: install `poppler-utils` to have `pdfinfo` in wjs-prod](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3142) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [specs#2972: Send to IOP the zip generated at ready-for-typesetter](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2972) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [wjs-profile-project#2: Enable GDPR enforcing behavior if PrivacyAcknowledgedMiddleware is in MIDDLEWARE_CLASSES](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/2) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [wjs-profile-project#3: Add path to be excluded by gdpr middleware](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/3) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [wjs-profile-project#5: Improve flash message visibility](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/5) — feat(wjs_review): JCAP/IOP metadata XML export and production zip delivery to publisher (!1487)
- [specs#2900: IT signals that the database size is increasing fast](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2900) — feat(metrics): add archive_counter_reports command (!1542)
- [specs#2808: Drop JCOM-theme](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2808) — fix(newsletter): redirect anonymous users to a valid URL after updating preferences (!1547)
- [specs#2808: Drop JCOM-theme](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2808) — fix(newsletter): point newsletter CSS at wjs-bootstrap, drop JCOM-theme references (!1518)
- [specs#2471: As EO I want to see and work on access  mode information](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2471) — fix(wjs_review): clear stale "Appeal to submit" and add "Access mode to check" AC (#3174) (!1543)
- [specs#3174: Wrong AC on paper acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3174) — fix(wjs_review): clear stale "Appeal to submit" and add "Access mode to check" AC (#3174) (!1543)
- [specs#3162: 17.9: 2nd Feedback JCAP & other journals' whole flow with Django 5.2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3162) — fix(wjs_review): clear stale "Appeal to submit" and add "Access mode to check" AC (#3174) (!1543)
- [specs#3176: Double notification on Acceptance](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3176) — fix(wjs_review): clear stale "Appeal to submit" and add "Access mode to check" AC (#3174) (!1543)
- [specs#3220: Cleanup: move materialized AC updates in AuthorHandleRevision into dedicated methods / transition side effects](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3220) — fix(wjs_review): clear stale "Appeal to submit" and add "Access mode to check" AC (#3174) (!1543)
- [specs#3205: 25.9 feedback general tests JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3205) — fix(wjs_review): clear stale "Appeal to submit" and add "Access mode to check" AC (#3174) (!1543)
- [specs#3142: install `poppler-utils` to have `pdfinfo` in wjs-prod](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3142) — Add poppler-utils to setup list (!1544)
- [specs#3209: Clean formatting of stack traces in error email](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3209) — Refresh log message to drop colors on tracebacks (!1537)
- [specs#3077: Minor internal page changes](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3077) — feat: fix author affiliation to show all affiliations in article page (!1541)
- [specs#2966: Postponements of due dates should have immediate effect on AC](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2966) — feat: clear ACs on due date postpone (!1467)
- [specs#3130: Prepare anonyumised test website for JCOM Demo to editorial board](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3130) — feat(anonymize_data): add --abstracts option (!1539)
- [specs#3222: Report the galley upload's errors in the API's own error envelope (GalleyUploadSerializer)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3222) — Add OpenAPI support via drf-spectacular to the wjs_review API (!1521)

## [2.1.3] - 2026-09-29

- [specs#3136: Test automatic editor assignment](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3136) — fix(wjs_review): check managing editors exist before using the special-issue pool in JCOM assignment (!1535)
- [specs#3130: Prepare anonyumised test website for JCOM Demo to editorial board](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3130) — Strengthen pg-restore when creating a test instance (!1538)
- [specs#2873: Submit erratum / addendum](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2873) — feat: erratum and addendum submission workflow (!1540)
- [specs#3056: Integrate hydra in erratum / addenda submission](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3056) — feat: erratum and addendum submission workflow (!1540)
- [specs#2875: Disable automatic editor assignment for Erratum / Addendum](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2875) — feat: erratum and addendum submission workflow (!1540)
- [specs#2874: Assign erratum / addendum to the same EO in charge](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2874) — feat: erratum and addendum submission workflow (!1540)
- [specs#3171: 18.9: feedback errata/addenda](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3171) — feat: erratum and addendum submission workflow (!1540)
- [specs#3077: Minor internal page changes](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3077) — feat: minor internal page changes (!1501)
- [specs#3082: Labels should have a cohoerent colour across pages](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3082) — feature: remove position absolute to label and fix text-wrap for first column (!1531)
- [specs#3123: Labels for read-by-user messages and read-by-EO have different colours](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3123) — feature: align message read button color (!1530)
- [specs#3108: rename link "Not suitable for JCOM"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3108) — feature: rename link as - not suitable for this journal (!1529)
- [specs#3194: System error trying to add bulk blacklist](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3194) — fix: redirect to advanced admin changelist after blacklist bulk add (!1527)

## [2.1.2] - 2026-09-23

- [specs#3097: Test Django 5.2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3097) — Re-generate WJS venvs (!1507)
- [specs#3165: Regen venvs of all Ts](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3165) — Re-generate WJS venvs (!1507)
- [specs#2595: Migrate to Django 5.2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2595) — Re-generate WJS venvs (!1507)
- [specs#3155: Deploy to production](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3155) — Re-generate WJS venvs (!1507)
- [specs#2288: Failed connection to DB - connection already closed](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2288) — Do not upgrade postgresql "unattended" (!1470)
- [specs#2910: Hold postres upgrades (was "link postgrest to wjs")](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2910) — Do not upgrade postgresql "unattended" (!1470)
- [specs#3168: Upgrade "auditor" on wjs-test](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3168) — Do not upgrade postgresql "unattended" (!1470)
- [specs#3024: G7 GET list of production papers (all journals)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3024) — feat: Add JournalProductionListView for G7 (!1509)
- [specs#3137: error saving changes to Update editor parameters](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3137) — Fix: 500 error saving editor parameters — missing hidden pk field in keyword formset (!1511)
- [specs#2983: Quality of life admin improvementrs](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2983) — Feat: advanced admin (!1500)
- [specs#2984: As EO I want to create new files](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2984) — Feat: advanced admin (!1500)
- [specs#2964: Fix search in "search preprints"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2964) — fix: fix author filter in StaffArticleWorkflowFilter (!1505)

## [2.1.1] - 2026-09-23

- [specs#3196: Upgrade autobahn to 26.7](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3196) — Upgrade autobahn to 26.7 (!1526)
- [specs#3082: Labels should have a cohoerent colour across pages](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3082) — feat: add typesetter exception for badge waiting for flow refactoring (!1504)
- [specs#3098: Live test JP integration test](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3098) — add components of jp sgp bridge (!1444)
- [wjs-profile-project#297: JP bridge cookie should have the same domain of the journal in production](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/297) — add components of jp sgp bridge (!1444)
- [specs#2949: Implement SGP - JP Bridge](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2949) — add components of jp sgp bridge (!1444)
- [specs#3025: G8 GET typesetters stats (for monitoring)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3025) — feat: G8 - add typesetters papers monitoring endpoint (!1503)
- [specs#3120: As a typesetter i need to distinguish between "taken in charge" and "proofs received" status](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3120) — feat: G8 - add typesetters papers monitoring endpoint (!1503)
- [specs#3048: Problems filtering by author in Vetrinetta](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3048) — fix(views): filter author landing page on frozen authors (!1510)
- [specs#2961: Adapt HTML post-processing to JQuant](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2961) — feature: use custom body processing function for JQuant (!1483)
- [specs#883: As sysadmin I want the import command not to depend on wjs_review plugin, because the latter is not yet installed in production](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/883) — feature: use custom body processing function for JQuant (!1483)
- [specs#3149: Adapt "dummy generator" to JQuant and JCAP](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3149) — feature: use custom body processing function for JQuant (!1483)
- [specs#2881: Sync authors text<->DB](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2881) — Sync authors (!1497)
- [specs#1804: As EO I want to update authors' data (name, email, etc.) if data from TeX is more complete](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/1804) — Sync authors (!1497)
- [specs#2924: Review check by Giorgia in #2771](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2924) — Sync authors (!1497)
- [specs#3133: Ensure that all "searches" of article authors use the FrozenAuthors and not A.article_authors](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3133) — Sync authors (!1497)
- [specs#3134: Tidy-up twitter handle](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3134) — Sync authors (!1497)
- [specs#3116: Review message sent to newly associated co-authors](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3116) — Sync authors (!1497)
- [specs#2997: As EO I want a UI to handle multiple attention conditions](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2997) — feature: add attention condition template and update review listing template (!1514)
- [specs#3061: Improvements to JCAP home page](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3061) — style(login): add exception to handle login btn style for jcap (!1494)
- [specs#3091: Add --dry-run option to release.sh script](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3091) — Add the option --dry-run to the release script (!1498)

## [2.1.0] - 2026-09-16

- No linked issue — fix: minor fixes preventing installation from scratch (!1508)
- [specs#2595: Migrate to Django 5.2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2595) — Django 5.2 migration + pre-existing bug fix (!1478)
- [specs#3147: Internal Server Error: /plugins/wjs-review-articles/eo/workon/  FieldError: Unsupported lookup 'country' for ForeignKey](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3147) — Bugfix/issue 3147  fix author country filter lookup (!1506)
- [specs#3083: 28.8 feedback - JCAP (and other journals) entire flow](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3083) — fix(review): re-run step 8 checks and validation when authors submit a revision (!1492)
- [specs#3072: Set autocomplete=off on current password field in profile](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3072) — feat: add autocomplete attribute to current password field (!1502)
- [specs#107: As a manager I want to preserve the article metadata](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/107) — Restrict anonymous access to IMU, experimental, and article-list views (!1479)
- [wjs-help#29: 1603: reminders for "editor to be selected" should be included in reminder schedule](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/29) — fix: add missing content type to ArticleReminders.ArticleReminders (!1480)
- [wjs-profile-project#294: Improve custom admin view form template](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/294) — feat: AC for blacklisted authors (!1466)
- [specs#2980: As EO I want an attention condition when a submission includes at least one blacklisted author](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2980) — feat: AC for blacklisted authors (!1466)
- [wjs-help#190: revision submission errror (dev - 4220)](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/190) — fix(review): populate affiliation on revision and run step 7 for metadata revisions too (!1493)
- [specs#2884: Sync collaboration tex<->db](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2884) — Sync collaborations (!1472)
- [jcomassistant-project#42: Expose more metadata](https://gitlab.sissamedialab.it/wjs/jcomassistant-project/-/work_items/42) — Sync collaborations (!1472)
- [specs#2971: Analyse how to sync collaboration between tex and db](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2971) — API entry point for typ to download tabellone (!1465)
- [specs#3027: G10 GET collaborations list](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3027) — API entry point for typ to download tabellone (!1465)
- [wjs-profile-project#295: Refactor API authorisation layer to use DRF permission classes](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/295) — API entry point for typ to download tabellone (!1465)
- [specs#2851: Block failed API requests with fail2ban](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2851) — API entry point for typ to download tabellone (!1465)
- [specs#2804: Add security reuirementes to Django REST framework endpoints to allow upload](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2804) — API entry point for typ to download tabellone (!1465)
- [specs#3104: Internal Server Error: /plugins/wjs-review-articles/annotated_files/1628/](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3104) — annotated files: cannot delete files (!1496)
- [wjs-help#209: "Change due date" for revisions should update reminder texts](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/209) — Re-render reminder text when a revision due date is postponed (!1495)

## [2.0.28] - 2026-09-09

- [specs#3099: Test erratum / addendum](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3099) — Manually link wjs_review plugin (!1491)
- [specs#2977: 31 Jul feedback: JCAP settings and reminders for go-live](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2977) — Add Reminder body for JQuant (!1363)
- [specs#2605: Update reminder text for JQuant](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2605) — Add Reminder body for JQuant (!1363)
- [specs#2789: Change mail address from medialab.sissa.it to sissamedialab.it](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2789) — Replace @medialab.sissa with @sissamedialab (!1385)
- [specs#2871: Update referernces to https://medialab.sissa.it/ to new domain](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2871) — Replace @medialab.sissa with @sissamedialab (!1385)
- [specs#2805: Verify activity page performance with jhep / jcap database](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2805) — feat: improve activity page performance (!1463)
- [specs#3006: Improve UX for selecting unavailable reviewers](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3006) — feature: show detailed information about reviewer availability in select reviewer page (!1475)
- [specs#3088: Improve reviewer selection safety](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3088) — feature: show detailed information about reviewer availability in select reviewer page (!1475)
- [specs#3089: Improve sorting of editors in editors list](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3089) — feature: show detailed information about reviewer availability in select reviewer page (!1475)
- [specs#2918: JCAP corresponding author's required information](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2918) — refactor(account_validation): move jcom/jcap validators to wjs.jcom_profile (!1477)
- [specs#3083: 28.8 feedback - JCAP (and other journals) entire flow](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3083) — refactor(account_validation): move jcom/jcap validators to wjs.jcom_profile (!1477)
- [wjs-submission-project#30: Verify that wjs-submission does not depend from wjs-profile](https://gitlab.sissamedialab.it/wjs/wjs-submission-project/-/work_items/30) — refactor(account_validation): move jcom/jcap validators to wjs.jcom_profile (!1477)
- [specs#3012: JCOMAL editor had workload 1 and was automatically selected](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3012) — fix: fix missing assignment setting for jcomal (!1481)
- [wjs-help#156: JCOMAL: missing data on "extra" field in the "pending issue" section](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/156) — fix jcomal missing extra data in pending issue (develop) (!1485)
- [specs#3040: "Career stage" field is required regardless of the selected "Profession"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3040) — fix: fix profession / career stage always required (!1482)
- chore: ignore .worktrees/ directory

## [2.0.27] - 2026-08-27

- [wjs-help#204: problems with new AC](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/204) — Fixes for ACs for unread messages (!1473)
- [specs#3069: Check if it's possible to have HAS_UNREAD_MESSAGE AC with high priority for EO and low priority for others](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3069) — Fixes for ACs for unread messages (!1473)

## [2.0.26] - 2026-08-24

- [specs#2969: Delete old deploy script](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2969) — Fix name of deploy script (!1468)
- [specs#2889: Revise workflow](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2889) — Test instances default wjs-develop (!1469)
- [specs#2879: Integrate hydra in wjs](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2879) — Integrate hydra (!1461)
- [specs#3045: Review latex preamble wrt errata](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3045) — Integrate hydra (!1461)
- [specs#3032: Simplify wjs_customization.article.wjs_filter_children_articles()](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3032) — Integrate hydra (!1461)
- [specs#3060: Check CI jobs that build Janeway image used for tests](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3060) — Integrate hydra (!1461)
- [specs#2782: Check Open Access Mode behaviour](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2782) — Use key "affiliation_pk" from revision storage data (!1464)
- [wjs-help#190: revision submission errror (dev - 4220)](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/190) — Use key "affiliation_pk" from revision storage data (!1464)
- [specs#2954: Fundings delete does not work](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2954) — fix: fix JCAP settings (!1443)
- [specs#2042: JCAP / JHEP Submissions tests](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2042) — fix: fix JCAP settings (!1443)
- [specs#2931: Create skill to manage releases and changelog](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2931) — feat: add release.sh automation, Claude Code project rules, and CI test job (!1441)
- [wjs-profile-project#293: Align templates with djlint rules](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/293) — feat: add release.sh automation, Claude Code project rules, and CI test job (!1441)
- [specs#123: Access to copy of JCOM Drupal (belwe)](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/123) — feat: add release.sh automation, Claude Code project rules, and CI test job (!1441)
- [specs#2952: Verify yakunin connection in t2](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2952) — Fix redis overlap on wjs-test instances (!1459)
- [specs#3003: When a paper is published, cache is cleared and roles cache is cleared also](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3003) — Fix redis overlap on wjs-test instances (!1459)

## [2.0.25] - 2026-08-12

- [specs#3005: Handle warning when changing profile URL](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/3005) — fix(js): fix warning altert js to work properly with TinyMCE (!1462)
- [wjs-profile-project#285: When looking reminders, check the sent date, but also the due date for disabled reminders](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/285) — feat: materialized attention condition (!1341)
- [wjs-profile-project#287: Verify that ACs for AUTHOR_PROOFING_LATE for authors are resolved (if they exist)](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/287) — feat: materialized attention condition (!1341)
- [specs#2621: Ensure that JQuant authors don't see the link "send short description and image for social media"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2621) — feat: materialized attention condition (!1341)
- [specs#2764: test attention conditions performance with import stress test database](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2764) — feat: materialized attention condition (!1341)
- [specs#2823: When looking reminders, check the sent date, but also the due date for disabled reminders](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2823) — feat: materialized attention condition (!1341)
- [specs#2824: Verify if we can move the local imports of ac_service (& co.) at the top of the modules](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2824) — feat: materialized attention condition (!1341)
- [wjs-profile-project#284: Drop article_requires_attention() methods from states module and adapt tests](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/284) — feat: materialized attention condition (!1341)
- [specs#2822: Drop article_requires_attention() methods from states module and adapt tests](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2822) — feat: materialized attention condition (!1341)
- [wjs-profile-project#286: Verify if we can move the local imports of ac_service (& co.) at the top of the modules](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/286) — feat: materialized attention condition (!1341)
- [specs#2825: Remove creation of ACs for AUTHOR_PROOFING_LATE for **authors**](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2825) — feat: materialized attention condition (!1341)
- [wjs-profile-project#288: Verify that AC MISSING_SOCIAL_MEDIA & co. are created early on for the author to act on them](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/288) — feat: materialized attention condition (!1341)
- [specs#2826: Verify that AC MISSING_SOCIAL_MEDIA & co. are created early on for the author to act on them](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2826) — feat: materialized attention condition (!1341)
- No linked issue — feat(a11y): add a11y review fixes (!1375)
- [specs#2877: Generate custom pubid for erratum / addendum](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2877) — Pubid and EID for JQuant and JCAP (!1460)
- [specs#2304: Compute pubid for JQUANT](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2304) — Pubid and EID for JQuant and JCAP (!1460)
- [specs#2756: Ensure that "section code" for JQuant is correctly used/ignored in eid, pubid, how-to-cite](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2756) — Pubid and EID for JQuant and JCAP (!1460)

## [2.0.24] - 2026-08-06

- [wjs-profile-project#204: As developer I want to investigate why pytest 8.4 breaks our tests setup](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/204) — fix: port test suite to pytest 9 and latest pytest-django (!1458)
- [specs#2908: As EO I want to update the reviewer report text and PDF](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2908) — Feature: fix advanced_admin search and labels (!1457)
- [specs#2936: Problem with warning message in user profile](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2936) — fix: fix detecting initial value of tinynce widgets (!1442)
- [wjs-help#195: Most reviewers cannot be manually selected](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/195) — fix: regressions for !1435 (!1452)
- [wjs-profile-project#290: Use activity page / log_message to notify editore disabling themselves](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/290) — fix: regressions for !1435 (!1452)
- [specs#737: As a Editor and reviewer I want to disable myself from receiving new assignments](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/737) — fix: regressions for !1435 (!1452)
- [specs#2917: Update JCAP and other journals'  User profile](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2917) — feature(profile): add career_stage and handle JCAP exceptions (!1446)
- [specs#2932: Refactor article status page metadata section](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2932) — Article status metadata update (!1449)
- [specs#2936: Problem with warning message in user profile](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2936) — fix(js): add exception to toggle btn to prevent warning (!1453)
- [specs#2929: Modify intro text on page "Send corrections/reply to queries"](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2929) — feat: add template tag to hide sentence in all journals but JCOM and JCOMAL (!1448)
- Reapply "Release 2.0.20"
- Reapply "Merge branch 'wjs-develop' into 'wjs-production'"
- [wjs-help#179: 4196 - data submission missing](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/179) — fix: do not fail on not-existing article.date_submitted (!1440)
- [wjs-help#181: JCOM_4205 - Auth cannot link ORCID to their profile](https://gitlab.sissamedialab.it/wjs/wjs-help/-/work_items/181) — fix: remove orcid from WjsPersonalInfoForm (!1445)
- [jcomassistant-project#42: Expose more metadata](https://gitlab.sissamedialab.it/wjs/jcomassistant-project/-/work_items/42) — Sync license, rights, arxiv, etc. (!1432)
- [specs#2880: Sync metadata tex<->DB](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2880) — Sync license, rights, arxiv, etc. (!1432)

## [2.0.20] - 2026-07-30

- [specs#2957: Server error trying to arrange JCAP home page](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2957) — fix: fix home page error when plugin configuration is missing (!1438)
- [specs#2907: Create deployment environment 1-5 and enable deployment from CI](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2907) — Keywords monthly usage (!1429)
- [specs#2908: As EO I want to update the reviewer report text and PDF](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2908) — feat: add new advanced admin for WorkflowReviewAssignmentAdmin and EditorDecisionAdmin (!1436)
- [specs#2909: As EO I want to update the editor report text and PDF](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2909) — feat: add new advanced admin for WorkflowReviewAssignmentAdmin and EditorDecisionAdmin (!1436)
- [specs#737: As a Editor and reviewer I want to disable myself from receiving new assignments](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/737) — feat: block manual editor assignment if not enabled (!1435)
- [wjs-profile-project#290: Use activity page / log_message to notify editore disabling themselves](https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/work_items/290) — feat: block manual editor assignment if not enabled (!1435)
- [specs#2890: Improve and complete `anonymize_data.py` script](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2890) — Add fields to anonymize_data (!1426)
- [specs#2791: Correct texts for email change](https://gitlab.sissamedialab.it/wjs/specs/-/work_items/2791) — Update email change messages and save alternative email (!1409)
- Bump - Release 2.0.20.dev1
