# Make EO notes visible to typesetters — design

Date: 2026-12-09
Issue: wjs/specs#3491

## Intent and why
Typesetters need to read the notes the Editorial Office (EO) writes on papers. Today a
typesetter only sees messages they sent or received (plus "generic" messages with no
recipients), so EO notes are invisible to them. "Typesetter" here is role-based: any
user with the typesetter role on the journal, not only the typesetter assigned to the
paper.

## Goals
- Users with the typesetter role on a journal see EO notes (messages of type `NOTE`
  whose actor is a member of the EO group) on **every paper of that journal**, in the
  per-paper timeline and in the journal-wide message list.
- They can download the attachments of those EO notes.

## Non-goals
- No change to the EO, director, or generic visibility branches (other than the EO-notes
  exception to the director authored-papers exclusion for director-typesetters).
- No change to the `last_eo_note` template tag (EO pages only).
- No restriction by workflow state (option "production papers only" was rejected).

## Anti-goals
- A user holding both director and typesetter roles must not lose any visibility:
  they get the union of both.
- Decided during review: the typesetter rule takes precedence over the director
  "authored papers" exclusion **for EO notes only** — a director-typesetter sees EO
  notes even on papers they authored; all other messages on those papers stay hidden.
- Decided during review (accepted risk): a typesetter who is an author of a paper sees
  the EO notes on it (typesetters are staff).
- Typesetters must not see personal notes written by non-EO users.

## Constraints
- `get_messages_related_to_me` in `wjs/plugins/wjs_review/communication_utils.py` is the
  single source of truth for message visibility; it uses `Exists` subqueries and an
  `eo_users` subquery to avoid JOIN fan-out — keep that style.
- The director "authored papers" exclusion is applied last and stays authoritative,
  except for EO notes when the director is also a typesetter (see Anti-goals).

## Approaches
1. **Additive OR on top of the existing branches (chosen).** After the
   EO/director/other branch computes `by_current_user`, if the user has the typesetter
   role on the journal, OR in `Q(message_type=NOTE) & Q(actor__in=eo_users)`. Every role
   keeps its own view; multi-role users get the union.
2. *Separate `elif` typesetter branch* — rejected: a director-typesetter would get only
   one of the two views depending on branch order.
3. *Restrict to production-state papers* — rejected by the user: the requirement is
   role-based on the whole journal, and a state list would need to be kept in sync.

## Design
- **Visibility** (`communication_utils.get_messages_related_to_me`): after the role
  branches, if `user.check_role(journal, TYPESETTER_ROLE, staff_override=False)`,
  extend `by_current_user` with EO notes. Applies to both the `article=` and `journal=`
  call forms. The director authored-papers exclusion still applies last, but does not
  remove EO notes when the director is also a typesetter.
- **Attachments** (`views.py`, attachment-download view `test_func`): additionally allow
  when the user has the typesetter role on the request journal and the message is an
  EO note. The note must be on a paper of the request journal; messages without
  recipients are not included (review finding).
- **Helper** (builder's call, recommended): add `has_typesetter_role(journal, user)` to
  `wjs/jcom_profile/permissions.py`, alongside `has_director_role`.

## Tests (TDD)
- A role-based typesetter not assigned to the paper sees EO notes, and does not see
  other (non-EO) users' notes.
- Same through the journal-wide form (`journal=`).
- A director who is also a typesetter sees the director view plus EO notes.
- A typesetter can download an EO note's attachment; a non-EO note's attachment is
  still refused (403).

## Left to the builder
- Exact placement/naming of the helper and test fixtures, following existing tests in
  `wjs/plugins/wjs_review/tests/test_communications.py`.
