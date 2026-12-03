## 2026-11-13 — Accepted papers digest: MR review changes (JournalExtension, queryset)
**What:** Addressed Iacopo Spalletti's review of MR !1633 (wjs/specs#1099). This corrects the model described in `2026-11-12-accepted-papers-press-digest.md`.
**Why:** The reviewer wants filtering methods on the querysets rather than scattered module functions, and a generic per-journal model in `jcom_profile` for future journal information instead of a single-purpose one in `wjs_review`.
**Decisions:**
- `wjs_review.AcceptedPapersDigest` + migration `wjs_review/0024` removed (never merged), replaced by `jcom_profile.JournalExtension` (reviewer's name, chosen over `JournalParameters`) with the nullable `accepted_papers_digest_last_sent`; migration `jcom_profile/0046`. `NULL` = no digest run yet, so the first-run rule survives a record created for other purposes (new test).
- Records created on demand by `get_or_create` in the service, not by a `post_save` signal + data migration as `IssueParameters` does: enough for the digest; can be added when another feature needs every journal to have one.
- `get_accepted_workflows` → `ArticleWorkflowQuerySet.accepted_between`; the state list is imported inside the method because `logic` imports `models`, which imports `managers`.
- `states_when_article_is_considered_accepted` = `states_when_article_is_considered_in_production` + the three later states.
- Side effect: the `wjs_review` 0024 numbering clash with other open branches is gone.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Review | MR review analysis (inline) | ≈25k | ≈5m |
| Implementation | review fixes (inline) | ≈40k | ≈20m |

**Considered & dropped:** a separate issue for the withdrawal press notification (#2032), which checks only `states_when_article_is_considered_in_production`. `SEND_TO_EDITOR_FOR_CHECK` is never reached (no caller of its transition), and `PUBLICATION_IN_PROGRESS` is transient, so the gap is close to unreachable.
**Follow-ups:** `makemigrations jcom_profile` run from `janeway/src` also writes a spurious `journal/0069_*` migration into the Janeway repo (local translation-field drift) and makes the new migration depend on it. Delete the file and depend on an existing `journal` migration.
**Refs:** MR !1633, wjs/specs#1099; previous entry `2026-11-12-accepted-papers-press-digest.md`.
