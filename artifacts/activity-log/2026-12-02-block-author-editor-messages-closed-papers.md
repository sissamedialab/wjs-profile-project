## 2026-12-02 — Block author ↔ editor-in-charge messages on closed papers
**What:** While a paper is Rejected, Not suitable or Under appeal, the corresponding author and the
editor-in-charge (appeal editor during an appeal) can no longer write to each other, and "Reply" is hidden on the
counterpart's messages; EO is unaffected. All journals except JCOM/JCOMAL. Work started 2026-12-02, restarted from
scratch and completed 2026-12-09.
**Why:** wjs/specs#3413 — once a paper is closed negatively or under appeal, all communication must go through the
Editorial Office.
**Decisions:**
- One helper, `HandleMessage.blocked_recipients_for_actor`, subtracted at the end of
  `allowed_recipients_for_actor`: every recipient path (dropdown, `MessageForm`, reply defaults, `can_write_to`,
  `run`) inherits the rule, including the editor-in-charge who is also a director.
- Journal scope via the settings dict `WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS`
  (`{None: True, "JCOM": False, "JCOMAL": False}`) rather than a `wjs_review` journal setting: no data migration,
  nobody asked for it to be editable.
- Reply visibility computed once per page (`blocked_reply_actors`), not via `can_write_to` per message.
- The editor's "send message" envelope next to the author stays: the issue only asks that the author is no longer
  among the recipients, which is what the write form now shows (user's reading of the issue).
- Gotcha: the test journal code is `"JCOM"`, exempt by default, so tests enable the block with
  `override_settings(...={None: True})`.

e2e: no client-side interactivity in the diff, Playwright not needed. Web quality audit: skipped.

**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Review | superpowers:requesting-code-review (Opus reviewer) | ≈106k | ≈3m |

**Considered & dropped:** state checks inside each role branch (misses the director/editor overlap); a template
filter calling `can_write_to` per message (N+1); hiding or disabling the author envelope.
**Follow-ups:**
- Deferred minors from review: no client POST test through `WriteMessage` (declined); template guard if
  `blocked_reply_actors` is missing from context; docstring could say EO is never blocked even if also author/editor.
- Local env: full suite has 10 failures + 1 error in `test_tracing*.py` (`opentelemetry` not installed), unrelated.

Eval: 78% — artifacts/evaluations/2026-12-02-block-author-editor-messages-closed-papers.md

**Refs:** wjs/specs#3413; spec `artifacts/specs/2026-12-02-block-author-editor-messages-closed-papers-design.md`;
plan `artifacts/plans/2026-12-02-block-author-editor-messages-closed-papers.md`.
