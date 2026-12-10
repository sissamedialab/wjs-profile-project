# Block author ↔ editor-in-charge messages on closed papers

- **Issue:** wjs/specs#3413
- **Project:** wjs-profile-project, `wjs/plugins/wjs_review`
- **Date:** 2026-12-02
- **Status:** approved

## Intent

Once a paper is closed with a negative decision (Rejected, Not suitable) or is under appeal, the
corresponding author and the editor-in-charge must stop writing to each other directly: any
communication goes through the Editorial Office. Today nothing prevents it.

## Goals

- On all journals except JCOM and JCOMAL, while `ArticleWorkflow.state` is `REJECTED`,
  `NOT_SUITABLE` or `UNDER_APPEAL`:
  - the corresponding author cannot write to the current editor (the appeal editor during an appeal);
  - the current editor cannot write to the corresponding author, even when also a director;
  - the "Reply" link is hidden on messages sent by the blocked counterpart.
- The block lifts automatically when the paper leaves those states.

## Non-goals

- EO behaviour (writing, forwarding, notes) is unchanged.
- Directors who are not the editor-in-charge are unchanged (still governed by
  `author_can_contact_director`).
- Co-authors are unchanged (they can already write only to EO).
- No explanatory hint on the message page: the blocked recipient is simply not listed.
- Existing messages stay visible.

## Constraints

- Do not branch on the journal code inline (plugin `CLAUDE.md`).
- Avoid N+1 queries on long message timelines.

## Approaches

1. **Single subtraction in `allowed_recipients_for_actor` (chosen).** A new
   `HandleMessage.blocked_recipients_for_actor(actor, article)` returns the set of user pks to
   remove; `allowed_recipients_for_actor` subtracts it from the final set. Because that function
   feeds the recipient dropdown, `MessageForm`, reply default recipients, `can_write_to()` and
   `HandleMessage.run`, one change covers every path, including direct
   `wjs_message_write/<recipient_id>` URLs. It also covers recipients added through the director
   branch (editor-in-charge who is a director, main director who is editor-in-charge reached via
   `author_can_contact_director`).
2. **State checks inside each role branch.** Rejected: duplicated, and misses the
   director/editor overlap unless repeated in the director branch too.
3. **Reply via `can_write_to()` per message (template filter).** Rejected: one query per message.

Journal scope: a settings dict (chosen by the user) rather than a `wjs_review` journal setting —
follows the existing `WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_ENABLED` pattern, no data
migration, testable with `override_settings`.

## Design

- **Setting** in `wjs/defaults/settings.py`:
  `WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS = {None: True, "JCOM": False, "JCOMAL": False}`,
  looked up by journal code with fallback to the `None` key.
- **Helper** `HandleMessage.blocked_recipients_for_actor(actor, article) -> set[int]`:
  - empty if the setting is false for the journal or the state is not one of the three;
  - if `actor` is the corresponding author → `{current editor pk}` (if any);
  - if `actor` is the current editor → `{corresponding author pk}`;
  - EO actors are never blocked (EO branch untouched; helper returns empty for EO).
- **`allowed_recipients_for_actor`**: subtract the helper's result together with `{actor.pk}`.
- **Reply link**: `ArticleMessages.get_context_data` computes the helper once per request and
  passes it as `blocked_reply_actors`; `article_messages/elements/message.html` hides "Reply"
  when `message.actor.pk` is in it. (`messages_overview/elements/message.html` has no Reply link.)

## Tests (`tests/test_communications.py`)

- Author → editor and editor → author blocked in each of the three states.
- Editor-in-charge who is also a director cannot reach the author.
- EO can still reach both.
- JCOM exempt (via `override_settings`).
- Control paper in review: unaffected.
- Block lifts when the paper leaves the blocked states.
- `can_write_to` / `HandleMessage.run` reject a blocked recipient.
- Reply hidden only on the blocked counterpart's messages.

## Left to the builder

- Whether a Not suitable fixture exists in `conftest.py` or must be built
  (`rejected_article` and `under_appeal_article` exist).
