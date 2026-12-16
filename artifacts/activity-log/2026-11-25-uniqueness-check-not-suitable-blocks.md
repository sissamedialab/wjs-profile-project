## 2026-11-25 — Uniqueness check: Not Suitable papers block resubmission
**What:** The same-journal check in `wjs_review/unique_check.py` no longer excludes Not Suitable papers, and the dead section logic is gone. The synctex arXiv sync (`synctex/forms.py::clean_arxiv`) now calls the cross-journal check, so only papers in progress or published block it. This is the wjs-profile half of wjs/specs#2973. The matching half (version-free arXiv ids, normalised title/abstract) is in wjs-submission.

**Why:**
- The "different article type" exception of #1809 was dropped, and it never worked anyway: `sections` held every section of the journal, and the new submission's section is unknown when the check runs.
- Articles already in progress must not be blocked by older NS/rejected papers they resubmit (local 3797, 4134).

**Decisions:** The function names with `and_section` are kept because `SUBMISSION_UNIQUENESS_CHECK` references them by dotted path.

**Follow-ups:**
- Before merging, raise `wjs-submission >=` in `setup.cfg` to the wjs-submission release that contains the matching fix. The new markup and arXiv-version tests depend on it.

**Refs:**
- Full entry, spec and plan in wjs-submission-project: `artifacts/activity-log/2026-11-25-uniqueness-check-ns-arxiv-version-normalised-text.md`, `artifacts/specs/2026-11-19-unique-check-not-suitable-design.md`.
- Eval: 78% — wjs-submission-project/artifacts/evaluations/2026-11-19-unique-check-not-suitable.md
