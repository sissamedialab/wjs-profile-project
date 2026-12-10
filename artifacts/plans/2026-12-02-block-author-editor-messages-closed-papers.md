# Block author ↔ editor-in-charge messages on closed papers — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While a paper is Rejected, Not suitable or Under appeal (all journals except JCOM/JCOMAL), the corresponding author and the editor-in-charge cannot write to each other, and "Reply" is hidden on the counterpart's messages.

**Architecture:** A new `HandleMessage.blocked_recipients_for_actor(actor, article)` returns the pks to remove; `allowed_recipients_for_actor` subtracts them from its final set, so the dropdown, `MessageForm`, reply defaults, `can_write_to()` and `HandleMessage.run` all inherit the rule. `ArticleMessages` computes the same set once per request to hide "Reply".

**Tech Stack:** Django, django-fsm, pytest (run inside Janeway).

**Spec:** `artifacts/specs/2026-12-02-block-author-editor-messages-closed-papers-design.md`

## Global Constraints

- Setting name and default, verbatim: `WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS = {None: True, "JCOM": False, "JCOMAL": False}` in `wjs/defaults/settings.py`; lookup by `article.journal.code`, falling back to the `None` key.
- Blocked states: `ArticleWorkflow.ReviewStates.REJECTED`, `NOT_SUITABLE`, `UNDER_APPEAL`.
- No inline branching on journal code (plugin `CLAUDE.md`).
- No per-message queries for the Reply link.
- **The test journal's code is `"JCOM"`** (`wjs/jcom_profile/tests/conftest.py:82`): tests that expect the block must use `@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS={None: True})`; the JCOM-exemption test uses the default value.
- Docs/comments in English.
- Tests run from `janeway/src`: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/<file>::<test> -v`.

## Review Focus

1. Article with no current editor (`WjsEditorAssignment.DoesNotExist`) in a blocked state — helper must return an empty set, not raise. → Task 1, `test_blocked_recipients_no_current_editor`.
2. Main director who is editor-in-charge, with `author_can_contact_director=True` — the author must not reach them via the director setting. → Task 1, `test_author_cannot_reach_main_director_editor_on_closed_paper`.
3. Journal code missing from the setting dict — falls back to `None`. → covered by every Task 1 test using `{None: True}` on the `"JCOM"` test journal.
4. Direct POST to a blocked recipient bypassing the UI — `HandleMessage.run` raises `ValidationError`. → Task 1, `test_run_rejects_blocked_recipient`.
5. Reply on a message by a third party (EO) still shown to the author on a closed paper. → Task 2 assertions.

---

### Task 1: Setting, blocking helper, and recipient subtraction

**Files:**
- Modify: `wjs/defaults/settings.py` (next to `WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_ENABLED`, with a comment linking wjs/specs#3413)
- Modify: `wjs/plugins/wjs_review/logic.py` — `HandleMessage` (around lines 3400–3600)
- Test: `wjs/plugins/wjs_review/tests/test_communications.py`

**Interfaces:**
- Produces: `HandleMessage.blocked_recipients_for_actor(actor: Account, article: Article) -> set[int]` (staticmethod). Returns `set()` unless the journal setting is true **and** the state is blocked; then `{current_editor.pk}` if `actor.pk == article.correspondence_author.pk`, `{article.correspondence_author.pk}` if `actor` is the current editor (`WjsEditorAssignment.objects.get_current(article).editor`), else `set()`. Returns `set()` when the actor has the EO role (`permissions.has_eo_role_by_article`) and when there is no current editor.
- Produces: module-level constant `BLOCKED_MESSAGING_STATES` (tuple of the three states) in `logic.py`.

- [ ] **Step 1: Write the failing tests** (all `@pytest.mark.django_db`; block-expecting ones also carry the `override_settings` from Global Constraints)

Put a closed state in place on `assigned_article` with
`ArticleWorkflow.objects.filter(pk=wf.pk).update(state=state)` for the parametrized logic test; use the real `rejected_article` / `under_appeal_article_new_editor` fixtures for the realistic tests.

```python
@pytest.mark.parametrize("state", BLOCKED_MESSAGING_STATES)
def test_author_and_editor_blocked_on_closed_paper(assigned_article, eo_user, state):
    # update state; author = correspondence_author; editor = current editor
    assert editor not in HandleMessage.allowed_recipients_for_actor(author, assigned_article)
    assert author not in HandleMessage.allowed_recipients_for_actor(editor, assigned_article)
    assert get_eo_user(assigned_article) in HandleMessage.allowed_recipients_for_actor(author, assigned_article)
    assert get_eo_user(assigned_article) in HandleMessage.allowed_recipients_for_actor(editor, assigned_article)
    assert not HandleMessage.can_write_to(author, assigned_article, editor)

def test_appeal_editor_blocked(under_appeal_article_new_editor, appeal_editor):
    # author cannot reach appeal_editor.janeway_account, and vice versa

def test_eo_unaffected_on_closed_paper(rejected_article, eo_user):
    # EO recipients include both author and current editor

def test_open_paper_unaffected(assigned_article):
    # state untouched: author <-> editor allowed both ways

def test_block_lifts_when_state_leaves(assigned_article):
    # set REJECTED -> blocked; set back to EDITOR_SELECTED -> allowed again

def test_jcom_exempt_by_default(rejected_article):
    # NO override_settings: author <-> editor allowed

def test_editor_director_cannot_reach_author_on_closed_paper(...):
    # reuse setup of test_allowed_recipients_director_editor (director_editor assigned as editor), then reject;
    # assert author not in allowed_recipients_for_actor(main_director, article)

def test_author_cannot_reach_main_director_editor_on_closed_paper(...):
    # same setup, author_can_contact_director=True, rejected:
    # assert main_director not in allowed_recipients_for_actor(author, article)

def test_blocked_recipients_no_current_editor(assigned_article):
    # REJECTED + delete current WjsEditorAssignment -> blocked_recipients_for_actor(author, article) == set()

def test_run_rejects_blocked_recipient(rejected_article):
    # HandleMessage(message=Message(actor=author, target=article, ...), form_data={"recipient": editor.pk, "attachment": None}).run()
    # -> pytest.raises(ValidationError)
```

- [ ] **Step 2: Run them, expect failures** (block assertions fail; import of `BLOCKED_MESSAGING_STATES` fails)

Run: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py -k "closed_paper or appeal_editor_blocked or block_lifts or jcom_exempt or no_current_editor or rejects_blocked or open_paper_unaffected" -v`

- [ ] **Step 3: Implement** the setting, `BLOCKED_MESSAGING_STATES`, and `blocked_recipients_for_actor`; in `allowed_recipients_for_actor` replace `users_pk = set(users_pk) - {actor.pk}` with a subtraction of `{actor.pk} | HandleMessage.blocked_recipients_for_actor(actor, article)`. Setting lookup: `conf.get(article.journal.code, conf[None])`. Docstring states the rule and links wjs/specs#3413.

- [ ] **Step 4: Run the Step 2 command, then the existing messaging tests** — all PASS

Run: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py -v`

- [ ] **Step 5: Commit** (only if per-change commits were chosen) — `feat(wjs_review): block author/editor messages on closed papers`

---

### Task 2: Hide "Reply" on the blocked counterpart's messages

**Files:**
- Modify: `wjs/plugins/wjs_review/views.py` — `ArticleMessages.get_context_data` (~line 2215)
- Modify: `wjs/plugins/wjs_review/templates/wjs_review/article_messages/elements/message.html` (Reply block, ~line 29)
- Test: `wjs/plugins/wjs_review/tests/test_communications.py`

**Interfaces:**
- Consumes: `HandleMessage.blocked_recipients_for_actor(actor, article) -> set[int]` (Task 1).
- Produces: context variable `blocked_reply_actors: set[int]`.

- [ ] **Step 1: Write the failing test** (with the Task 1 `override_settings`)

```python
def test_reply_hidden_on_blocked_counterpart_messages(rejected_article, eo_user, client):
    # log_operation(..., message_type=Message.MessageTypes.USER) messages on rejected_article:
    #   m_editor: actor=editor, recipients=[author]
    #   m_eo:     actor=EO user (eo_user), recipients=[author]
    # GET f"/{journal.code}/plugins/wjs-review-articles/messages/{workflow.pk}/" as author
    reply = lambda m: reverse("wjs_message_reply", kwargs={"pk": wf.pk, "original_message_pk": m.pk})
    assert reply(m_editor) not in content
    assert reply(m_eo) in content
    # GET as editor, with m_author: actor=author, recipients=[editor]
    assert reply(m_author) not in content

def test_reply_shown_on_open_paper(assigned_article, client):
    # same setup on an open paper: reply(m_editor) in content for author
```

- [ ] **Step 2: Run, expect FAIL** on the `not in` assertions

Run: `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_communications.py -k reply_ -v`

- [ ] **Step 3: Implement**: `context["blocked_reply_actors"] = HandleMessage.blocked_recipients_for_actor(self.request.user, self.article)`; in the template wrap the Reply `<a>` in `{% if message.actor_id not in blocked_reply_actors %}` (keep the note branch unchanged).

- [ ] **Step 4: Run Step 2 command plus `tests/test_views_base.py -k article_messages`** — all PASS

- [ ] **Step 5: Commit** (only if per-change commits were chosen) — `feat(wjs_review): hide reply to blocked counterpart on closed papers`
