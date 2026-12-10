# Make EO notes visible to typesetters — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Users with the typesetter role on a journal see EO notes (and can download their attachments) on every paper of that journal.

**Architecture:** In `get_messages_related_to_me`, after the existing EO/director/other branches compute `by_current_user`, OR in "EO notes" when the user has the typesetter role on the journal. In `MessageAttachmentDownloadView.test_func`, add a typesetter check that reuses `get_messages_related_to_me` (same pattern as `_message_can_be_read_by_director`).

**Tech Stack:** Django ORM (`Q`, `Exists`), pytest-django.

**Spec:** `artifacts/specs/2026-12-09-typesetter-eo-notes-visibility-design.md`

## Global Constraints

- "EO note" = `message_type == Message.MessageTypes.NOTE` and actor is a member of the `EO_GROUP` group.
- Typesetter role check is per journal: `user.check_role(journal, constants.TYPESETTER_ROLE, staff_override=False)`.
- Additive only: EO, director and generic branches unchanged; director authored-papers exclusion still applied last.
- Keep the existing no-fan-out style: `actor__in=<eo_users subquery>`, no `actor__groups__name` JOIN.
- Tests run from `janeway/src`: `pytest ../../wjs-profile-project/<path>::<test>` (see `.claude/rules/tests.md`).

## Review Focus

- Typesetter of journal A must not see EO notes on papers of journal B (journal-wide form) → pinned in Task 1 (`test_typesetter_sees_eo_notes_only_in_own_journal`).
- Non-EO users' personal notes stay hidden from typesetters → pinned in Task 1.
- Director + typesetter gets the union (non-note messages + EO notes) → pinned in Task 1.
- Typesetter must not download attachments of non-EO-note messages they are not party to → pinned in Task 2.
- Plain user without typesetter role still does not see EO notes (regression) → pinned in Task 1.

---

### Task 1: Typesetter role helper + EO-notes visibility

**Files:**
- Modify: `wjs/jcom_profile/permissions.py` (add helper next to `has_director_role`, ~line 230)
- Modify: `wjs/plugins/wjs_review/communication_utils.py:83-187` (`get_messages_related_to_me`)
- Test: `wjs/plugins/wjs_review/tests/test_communications.py` (append after `test_director_sees_only_his_journal_messages`)

**Interfaces:**
- Produces: `has_typesetter_role(journal: Journal, user: Account) -> bool` in `wjs.jcom_profile.permissions`.

- [ ] **Step 1: Write the failing tests** (fixtures: `article`, `article_factory`, `eo_user`, `typesetter`, `director`, `create_jcom_user`; build an EO note as `Message.objects.create(actor=eo_user, message_type=Message.MessageTypes.NOTE, content_type=<Article ct>, object_id=article.pk, ...)` with `recipients.add(eo_user)`; a non-EO note analogously with `actor=<plain user>`)

  - `test_typesetter_sees_eo_notes`: `typesetter` (role-based, not assigned to `article`); with one EO note and one non-EO user's note on `article`:
    `get_messages_related_to_me(typesetter, article)` contains the EO note and not the other note; same for `journal=article.journal`.
  - `test_typesetter_sees_eo_notes_only_in_own_journal`: EO note on `article_j2 = article_factory(...)` (other journal) → not in `get_messages_related_to_me(typesetter, journal=article_j2.journal)`.
  - `test_user_without_typesetter_role_does_not_see_eo_notes`: plain `create_jcom_user("Neelix")` → EO note not in `get_messages_related_to_me(neelix, article)`.
  - `test_director_typesetter_sees_director_view_and_eo_notes`: `director.add_account_role(constants.TYPESETTER_ROLE, article.journal)`; one non-note message between two other users + one EO note on `article` → both in `get_messages_related_to_me(director, article)`.

- [ ] **Step 2: Run tests to verify they fail**

  Run (from `janeway/src`): `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py -k "typesetter" -v`
  Expected: `test_typesetter_sees_eo_notes` and `test_director_typesetter_...` FAIL (EO note missing); the other two PASS (guards).

- [ ] **Step 3: Implement**
  - Add `has_typesetter_role(journal, user)` (docstring in the style of `has_director_role`).
  - In `get_messages_related_to_me`: hoist `eo_users = Account.objects.filter(groups__name=EO_GROUP)` above the branches; after the `if/elif/else`, add:
    `if has_typesetter_role(journal, user): by_current_user |= Q(message_type=Message.MessageTypes.NOTE) & Q(actor__in=eo_users)` with a short comment (role-based typesetters, wjs/specs#3491). Update the function docstring to list the typesetter rule.

- [ ] **Step 4: Run tests to verify they pass**

  Run: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_appeal_permissions.py -v`
  Expected: all PASS (new + existing visibility tests).

- [ ] **Step 5: Commit** (only if per-change commits are chosen at flow step 4)

  `feat(wjs_review): make EO notes visible to typesetters`

### Task 2: Typesetters can download EO-note attachments

**Files:**
- Modify: `wjs/plugins/wjs_review/views.py` (`MessageAttachmentDownloadView`, ~lines 2375-2404)
- Test: `wjs/plugins/wjs_review/tests/test_communications.py`

**Interfaces:**
- Consumes: `has_typesetter_role(journal, user)` and the extended `get_messages_related_to_me` from Task 1.

- [ ] **Step 1: Write the failing test** `test_typesetter_downloads_eo_note_attachment` (fixtures `article`, `eo_user`, `typesetter`, `create_jcom_user`, `client`; attach a file as in `test_director_sees_all_journal_messages_and_attachments` — promote its nested `_add_attachment` to a module-level helper and reuse it there):
  - EO note on `article` with attachment → `client.force_login(typesetter)`; GET `reverse("wjs_message_download_attachment", kwargs={"message_id": ..., "attachment_id": ...})` → `200`.
  - Non-EO message between two other users on `article`, with recipients, with attachment → `403`.

- [ ] **Step 2: Run to verify it fails**

  Run: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py::test_typesetter_downloads_eo_note_attachment -v`
  Expected: FAIL (`403 != 200` on the EO note).

- [ ] **Step 3: Implement** `_message_can_be_read_by_typesetter(self, user: Account, journal: Journal, message: Message) -> bool` on `MessageAttachmentDownloadView`: `False` unless `has_typesetter_role(journal, user)`; then `get_messages_related_to_me(user, journal=journal).filter(pk=message.pk).exists()`. Add it as a further `or` in `test_func`; update `test_func` docstring.

- [ ] **Step 4: Run to verify it passes**

  Run: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py -v`
  Expected: all PASS.

- [ ] **Step 5: Commit** (only if per-change commits are chosen)

  `feat(wjs_review): let typesetters download EO-note attachments`

### Final verification
- `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_appeal_permissions.py ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_views.py -n7`
- `pre-commit run --all-files` (from repo root)
