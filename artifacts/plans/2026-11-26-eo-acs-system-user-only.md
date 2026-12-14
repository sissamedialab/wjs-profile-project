# EO attention conditions owned by the EO system user only — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store every "eo" attention condition (AC) once, on the journal's EO system user. Make its dismissal shared by all EO people, record who dismissed it, and clean up the existing per-person EO rows.

**Architecture:** The EO branch of `ac_service._get_users_for_role` returns only `get_eo_user(article)`, so every EO call site follows without edits. A single rule, `ac_service.can_toggle_dismissal`, decides who may dismiss or restore an AC (its owner, or any EO person for a system-user AC). The toggle request carries the intended action, so stale panels cannot undo each other. A new `AttentionCondition.dismissed_by` field feeds a "Dismissed by" label. A one-shot management command resolves the old per-person rows.

**Tech Stack:** Django (Janeway plugin `wjs_review`), pytest + pytest-django, HTMX templates.

**Spec:** `artifacts/specs/2026-11-26-eo-acs-system-user-only-design.md`

## Global Constraints

- Documentation, docstrings and comments in **English**. Commit messages in English (Conventional Commits).
- Base branch `wjs-develop`; working branch `feature/issue-207-eo-acs-system-user-only`.
- EO is cross-journal: no journal check on the right to toggle; `has_eo_role(user)` is the EO test.
- `HAS_UNREAD_MESSAGE` stays never dismissible and its write path (`unread_message_ac_owner`, `sync_unread_message_ac*`) is untouched.
- `STATE_ROLE_AC_MAP`, AC conditions, messages and priorities are untouched.
- ACs of non-EO roles stay per person with personal dismissal.
- The only schema change is `dismissed_by`; the migration is `wjs/plugins/wjs_review/migrations/0029_attentioncondition_dismissed_by.py`. No data migration.
- Tests run from `/home/andrea/Devel/sissa/janeway/src`. Use `--create-db` on the first run after Task 2, and never run the full suite per step. Below, `T=../../wjs-profile-project/wjs/plugins/wjs_review/tests`.
- Pre-commit (isort, black, flake8) must pass: `pre-commit run --all-files` from the repo root.

## Review Focus

1. **An EO person who is also the journal's director** (or the paper's editor or typesetter) and gets a code shared with EO (e.g. `EDITOR_NOT_SELECTED`) must see it **once**: their personal row, never also the shared copy. Pinned in Task 4.
2. **Double click / stale panel:** "Dismiss" sent for a row a colleague already dismissed must leave it dismissed (no-op, no error), not restore it. Pinned in Task 3.
3. **A non-EO user** (editor, author) who posts the toggle for a system-user AC of a paper they can see must get 403 from the view, and a `ValidationError` from the logic. Pinned in Task 3.
4. **A resolved shared AC raised again** must come back ACTIVE for everyone, with `dismissed_by` cleared, not "Dismissed by <old person>". Pinned in Task 2.
5. **The dismisser's account is deleted**: `dismissed_by` becomes NULL, and the panel renders the dismissed AC without a "Dismissed by" label and without crashing. Pinned in Task 4.

---

### Task 1: EO ACs written only for the EO system user

**Files:**
- Modify: `wjs/plugins/wjs_review/ac_service.py` (`_get_users_for_role`, EO branch, ~392–404; module/function docstrings that describe "system user + humans")
- Test: `wjs/plugins/wjs_review/tests/test_attentionconditions.py`
- Modify (test fixes): any of `test_attentionconditions*.py`, `test_blacklisted_author.py`, `test_production.py`, `test_resend_production_zip.py` (~195), `test_attentionconditions_accepted.py` (~162), `test_checks_after_acceptance.py`, `test_late_acs_disabled_reminders.py`, `test_ready_for_typesetter_timeline.py` that assert EO rows on a human EO user or create them with `upsert_ac`

**Interfaces:**
- Produces: `_get_users_for_role(article, "eo") -> list[Account]` returns exactly `[get_eo_user(article)]`.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.django_db
def test_eo_ac_is_written_only_for_the_eo_system_user(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """An AC for the "eo" role is stored once, on the EO system user, not for each EO person."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    eo_without_role = create_jcom_user("eo_without_role")
    eo_without_role.groups.add(eo_group)

    ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")

    owners = set(AttentionCondition.objects.filter(article=article, code=ac_service.EDITOR_IS_LATE).values_list("user_id", flat=True))
    assert owners == {get_eo_user(article).pk}, "Only the EO system user should own the EO AC"
    assert eo_human.janeway_account.pk not in owners
```

- [ ] **Step 2: Run it and check it fails**

Run: `pytest $T/test_attentionconditions.py::test_eo_ac_is_written_only_for_the_eo_system_user`
Expected: FAIL (owners also contain the human EO user).

- [ ] **Step 3: Make the EO branch of `_get_users_for_role` return `[get_eo_user(article)]`**

Drop the `eo_humans` query. Rewrite the branch comment and any docstring sentence that says EO ACs go to "the system user plus human EO users", referencing wjs-help#207.

- [ ] **Step 4: Run the AC-related test files and fix the tests that relied on per-person EO rows**

Run: `pytest -n7 $T/test_attentionconditions.py $T/test_attentionconditions_typesetter.py $T/test_attentionconditions_accepted.py $T/test_attentionconditions_proofing.py $T/test_blacklisted_author.py $T/test_production.py $T/test_resend_production_zip.py $T/test_checks_after_acceptance.py $T/test_late_acs_disabled_reminders.py $T/test_ready_for_typesetter_timeline.py`

Point each failing EO assertion at `get_eo_user(article)` instead of the human EO user. Change only the expected owner, never the expected code, status or message. Delete `test_eo_member_sees_each_normal_ac_once` (its premise is gone; Task 4 adds the replacement). Leave `test_eo_dismissal_is_personal`, `test_eo_without_personal_row_sees_system_row_read_only` and `test_article_attention_marks_fallback_rows_not_dismissible` failing if they fail: Task 3 rewrites them.
Expected: all PASS except those three.

- [ ] **Step 5: Commit** (only if per-change commits were chosen in flow step 4)

```bash
git commit -am "refactor(wjs_review): write EO attention conditions only for the EO system user"
```

---

### Task 2: `dismissed_by` field and its lifecycle in `upsert_ac`

**Files:**
- Modify: `wjs/plugins/wjs_review/models.py` (`AttentionCondition`, ~2687)
- Create: `wjs/plugins/wjs_review/migrations/0029_attentioncondition_dismissed_by.py` (via `makemigrations wjs_review`)
- Modify: `wjs/plugins/wjs_review/ac_service.py` (`upsert_ac`, ~240–291)
- Test: `wjs/plugins/wjs_review/tests/test_attentionconditions.py`

**Interfaces:**
- Produces: `AttentionCondition.dismissed_by: ForeignKey(Account, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", help_text=_("Who dismissed the attention condition, while it is dismissed."))`.
- Produces: `upsert_ac(...)` clears `dismissed_by` whenever it turns a row ACTIVE. It keeps the value when the row stays DISMISSED.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.django_db
def test_upsert_keeps_dismissed_by_while_dismissed(assigned_article: Article, eo_user: JCOMProfile):
    article = assigned_article
    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late")
    AttentionCondition.objects.filter(pk=ac.pk).update(status=AttentionCondition.Status.DISMISSED, dismissed_by=eo_user.janeway_account)

    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late by 2 days")

    assert ac.status == AttentionCondition.Status.DISMISSED
    assert ac.dismissed_by_id == eo_user.janeway_account.pk, "A dismissal still in force keeps its author"


@pytest.mark.django_db
def test_reraised_ac_clears_dismissed_by(assigned_article: Article, eo_user: JCOMProfile):
    """Review Focus 4: a resolved AC raised again is a fresh, active AC with nobody as dismisser."""
    article = assigned_article
    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late")
    AttentionCondition.objects.filter(pk=ac.pk).update(status=AttentionCondition.Status.DISMISSED, dismissed_by=eo_user.janeway_account)
    ac_service.resolve_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE)

    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late again")
    ac.refresh_from_db()

    assert ac.status == AttentionCondition.Status.ACTIVE
    assert ac.dismissed_by is None, "A re-raised AC must not carry the old dismisser"
```

- [ ] **Step 2: Run them and check they fail**

Run: `pytest --create-db $T/test_attentionconditions.py -k "dismissed_by"`
Expected: FAIL / ERROR (no `dismissed_by` field).

- [ ] **Step 3: Add the field, generate the migration, and clear `dismissed_by` in `upsert_ac` when it reactivates a row**

From `janeway/src`: `python manage.py makemigrations wjs_review -n attentioncondition_dismissed_by`. Check that the migration only adds the field. In `upsert_ac`, the branch that sets ACTIVE also sets `dismissed_by = None` and adds it to `update_fields`. Update the docstring.

- [ ] **Step 4: Run the tests and check they pass**

Run: `pytest --create-db $T/test_attentionconditions.py -k "dismissed_by or upsert"`
Expected: PASS.

- [ ] **Step 5: Commit** (only if per-change commits)

```bash
git add wjs/plugins/wjs_review/models.py wjs/plugins/wjs_review/migrations/0029_attentioncondition_dismissed_by.py wjs/plugins/wjs_review/ac_service.py wjs/plugins/wjs_review/tests/test_attentionconditions.py
git commit -m "feat(wjs_review): record who dismissed an attention condition"
```

---

### Task 3: Shared dismissal — who may toggle, explicit action, `dismissed_by`

**Files:**
- Modify: `wjs/plugins/wjs_review/ac_service.py` (new `can_toggle_dismissal`; `_attention_conditions_by_article`, `get_articles_attention_conditions`, `get_article_attention_conditions`, ~881–935)
- Modify: `wjs/plugins/wjs_review/logic.py` (`ToggleAttentionConditionDismissal`, ~5381–5412)
- Modify: `wjs/plugins/wjs_review/forms.py` (`ToggleAttentionConditionDismissalForm`, ~1231–1254)
- Modify: `wjs/plugins/wjs_review/views.py` (`ToggleAttentionConditionDismissalView.test_func`, ~2875)
- Modify: `wjs/plugins/wjs_review/templates/wjs_review/details/sections/attention_panel.html` (both buttons' `hx-vals`)
- Test: `wjs/plugins/wjs_review/tests/test_attentionconditions.py`

**Interfaces:**
- Consumes: `AttentionCondition.dismissed_by` (Task 2); EO ACs owned by `get_eo_user(article)` (Task 1).
- Produces: `ac_service.can_toggle_dismissal(attention_condition: AttentionCondition, user: Account) -> bool`. It is True if `attention_condition.user_id == user.pk`, or if `has_eo_role(user)` and `attention_condition.user_id == get_eo_user(attention_condition.article).pk`. It ignores code and status; the logic checks those.
- Produces: `_attention_conditions_by_article(attention_conditions, user, article_ids, *, shared_owner_id: int | None = None)`. It sets `ac.dismissible = ac.user_id in {user.pk, shared_owner_id}`. Both public getters pass `shared_owner_id=get_eo_user(obj).pk if has_eo_role(user) else None`, where `obj` is the journal or the article they already receive.
- Produces: `ToggleAttentionConditionDismissal(attention_condition, user, dismiss: bool)`. The new required field is the target state. `run() -> AttentionCondition` sets DISMISSED with `dismissed_by=user` when `dismiss` is true, and ACTIVE with `dismissed_by=None` otherwise. If the row is already in the target state, it writes nothing and returns the row.
- Produces: form field `action = forms.ChoiceField(choices=(("dismiss", ...), ("restore", ...)))`, required. The form passes `dismiss=cleaned_data["action"] == "dismiss"`.
- Produces: template buttons post `action` (`"dismiss"` for the Dismiss button, `"restore"` for Restore), alongside the existing `show_all`.

- [ ] **Step 1: Write the failing tests** (rewrite the three tests left failing by Task 1, add the new ones, and update `_dismiss`, `test_toggle_dismissal_flips_active_and_dismissed`, `test_toggle_dismissal_rejects`, `test_toggle_view_dismisses_and_restores` and every other `ToggleAttentionConditionDismissal(...)` or `client.post(_toggle_url(...))` call to pass the explicit action)

```python
@pytest.mark.django_db
def test_eo_dismissal_is_shared(assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal):
    """One EO person dismisses the shared AC; another EO person sees it dismissed, by the first one."""
    article = assigned_article
    eo_1 = _create_eo_human(create_jcom_user, eo_group, journal)
    eo_2 = create_jcom_user("eo_human_2")
    eo_2.groups.add(eo_group)
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]

    ToggleAttentionConditionDismissal(attention_condition=ac, user=eo_1.janeway_account, dismiss=True).run()

    rows_2 = _visible_rows(article, eo_2, ac_service.EDITOR_IS_LATE)
    assert [(r.user_id, r.status, r.dismissed_by_id) for r in rows_2] == [
        (get_eo_user(article).pk, AttentionCondition.Status.DISMISSED, eo_1.janeway_account.pk)
    ]


@pytest.mark.django_db
def test_any_eo_person_can_restore_a_shared_ac(...):  # eo_1 dismisses, eo_2 restores -> ACTIVE, dismissed_by None


@pytest.mark.django_db
def test_stale_dismiss_is_a_no_op(assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal):
    """Review Focus 2: a second "dismiss" on an already dismissed AC keeps it dismissed, by the first person."""
    # eo_1 dismiss=True, then eo_2 dismiss=True -> status DISMISSED, dismissed_by == eo_1, no ValidationError


@pytest.mark.django_db
def test_eo_system_user_ac_is_dismissible_for_every_eo_person(...):
    """Replaces the old fallback test: an EO person with a role and one without both see dismissible=True."""


@pytest.mark.django_db
def test_non_eo_user_cannot_toggle_a_shared_ac(assigned_article: Article):
    """Review Focus 3: the editor of the paper cannot dismiss the EO system user's AC."""
    # editor = current editor; ac = upsert_for_role(... "eo" ...)[0]
    # can_toggle_dismissal(ac, editor) is False; logic raises ValidationError; status unchanged


@pytest.mark.django_db
def test_toggle_view_forbids_non_eo_on_shared_ac(assigned_article: Article, client: Client):
    # client.force_login(editor); client.post(_toggle_url(article, ac), {"action": "dismiss"}).status_code == 403


@pytest.mark.django_db
def test_toggle_view_lets_eo_person_dismiss_shared_ac(...):
    # EO person without journal role: POST {"action": "dismiss"} -> 200, row DISMISSED, dismissed_by == that person


@pytest.mark.django_db
def test_toggle_form_requires_action(assigned_article: Article):
    # form with data={} is not valid; "action" in form.errors
```

The `...` bodies follow the shape of the first test. The comments give the exact assertions.

- [ ] **Step 2: Run them and check they fail**

Run: `pytest $T/test_attentionconditions.py -k "dismiss or toggle or shared"`
Expected: FAIL (no `dismiss` argument, no `can_toggle_dismissal`, view returns 403 for the EO person).

- [ ] **Step 3: Implement `can_toggle_dismissal` and the `shared_owner_id` parameter in `ac_service.py`**

- [ ] **Step 4: Change `ToggleAttentionConditionDismissal`**

Add `dismiss: bool`. `_check_conditions` uses `ac_service.can_toggle_dismissal` with the message `_("You cannot dismiss or restore this attention condition.")`, and keeps the unread and status checks. `run()` sets the target state and `dismissed_by` with `update_fields=["status", "dismissed_by", "updated_at"]`, and does nothing when the row is already in the target state. Update the class docstring: shared EO ACs, explicit target, no blind flip.

- [ ] **Step 5: Add the required `action` field to the form, `test_func` → `ac_service.can_toggle_dismissal(self.object, self.request.user)`, and the `action` value in both template buttons' `hx-vals`**

The Dismiss button uses a `js:` `hx-vals` today, so add `action: "dismiss"` to that object. The Restore button's JSON becomes `{"show_all": "1", "action": "restore"}`.

- [ ] **Step 6: Run the tests and check they pass**

Run: `pytest $T/test_attentionconditions.py`
Expected: PASS.

- [ ] **Step 7: Commit** (only if per-change commits)

```bash
git commit -am "feat(wjs_review): let every EO person dismiss the shared EO attention conditions"
```

---

### Task 4: Read path — visibility rule, `select_related`, "Dismissed by" label

**Files:**
- Modify: `wjs/plugins/wjs_review/managers.py` (`AttentionConditionQuerySet.visible_to` docstring only, ~376–410)
- Modify: `wjs/plugins/wjs_review/ac_service.py` (`get_articles_attention_conditions`, `get_article_attention_conditions`: add `.select_related("dismissed_by")`)
- Modify: `wjs/plugins/wjs_review/templates/wjs_review/details/sections/attention_panel.html` (dismissed list)
- Test: `wjs/plugins/wjs_review/tests/test_attentionconditions.py`

**Interfaces:**
- Consumes: `dismissed_by` (Task 2), the shared toggle (Task 3).
- Produces: in the dismissed list, when `ac.dismissed_by` is set and `ac.dismissed_by_id != request.user.pk`, a small secondary text `{% blocktranslate with name=ac.dismissed_by.full_name %}Dismissed by {{ name }}{% endblocktranslate %}` under the message. Use whatever full-name method `Account` already provides.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.django_db
def test_eo_director_sees_shared_code_once(assigned_article: Article, eo_group: Group, director: JCOMProfile):
    """Review Focus 1: an EO person who is also director sees EDITOR_NOT_SELECTED once, as their own row."""
    article = assigned_article
    director.groups.add(eo_group)
    ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_NOT_SELECTED, "Editor has not been selected")
    ac_service.upsert_for_role(article, "director", ac_service.EDITOR_NOT_SELECTED, "Editor has not been selected")

    rows = _visible_rows(article, director, ac_service.EDITOR_NOT_SELECTED)
    assert [r.user_id for r in rows] == [director.janeway_account.pk]
    attention = ac_service.get_article_attention_conditions(article, director.janeway_account)
    assert [ac.code for ac in attention.active] == [ac_service.EDITOR_NOT_SELECTED], "Shown once in the panel"


@pytest.mark.django_db
def test_panel_shows_who_dismissed_a_shared_ac(assigned_article: Article, client: Client, create_jcom_user, eo_group, journal):
    # eo_1 dismisses the shared EDITOR_IS_LATE via the view; eo_2 GETs the article status page
    # -> response contains "Dismissed by" and eo_1's full name; eo_1's own page does not contain "Dismissed by"


@pytest.mark.django_db
def test_panel_renders_when_dismisser_was_deleted(...):
    """Review Focus 5: dismissed_by NULL after the account is deleted, no label and no error."""
    # dismiss as eo_1, delete eo_1's account, eo_2 GETs the status page -> 200, message listed, no "Dismissed by"
```

If `director` does not resolve to the director role on `assigned_article` in the role cache, set up the role the way the existing director AC tests in this file do.

- [ ] **Step 2: Run them and check they fail**

Run: `pytest $T/test_attentionconditions.py -k "director_sees_shared or who_dismissed or dismisser_was_deleted"`
Expected: the "Dismissed by" tests FAIL. `test_eo_director_sees_shared_code_once` may already pass, since the `visible_to` rule is kept. It stays as the guard for that behaviour.

- [ ] **Step 3: Add `select_related("dismissed_by")` to both getters and the label to the panel**

- [ ] **Step 4: Rewrite the `visible_to` docstring**

EO ACs are stored only on the EO system user (wjs-help#207). Every EO person sees them, across journals. The "no displayable own row" subquery now prevents a duplicate when an EO person also holds a role (director, editor, typesetter) that shares the code, and that personal row wins. EO people may now dismiss the system user's rows (see `ac_service.can_toggle_dismissal`). Leave the query unchanged.

- [ ] **Step 5: Run the tests and check they pass**

Run: `pytest $T/test_attentionconditions.py`
Expected: PASS.

- [ ] **Step 6: Commit** (only if per-change commits)

```bash
git commit -am "feat(wjs_review): show who dismissed a shared attention condition"
```

---

### Task 5: One-shot cleanup of the per-person EO rows

**Files:**
- Modify: `wjs/plugins/wjs_review/ac_service.py` (new functions after the role-based bulk operations)
- Create: `wjs/plugins/wjs_review/management/commands/cleanup_eo_attention_conditions.py`
- Test: `wjs/plugins/wjs_review/tests/test_cleanup_eo_attention_conditions.py`

**Interfaces:**
- Produces: `ac_service.codes_for_role(role: str) -> set[str]`, the union of `STATE_ROLE_AC_MAP[(state, role)]` over all states. Codes raised for "eo" outside the map are added for `"eo"`: `PRODUCTION_EXPORT_SEND_FAILED`, `BLACKLISTED_AUTHOR` if missing. Check every `upsert_for_role(..., "eo", ...)` call site for others.
- Produces: `ac_service.cleanup_personal_eo_acs(*, dry_run: bool = False) -> int` returns the number of rows resolved (or that would be resolved). It covers ACTIVE/DISMISSED rows with `code in codes_for_role("eo")` whose `user` is not `get_eo_user(article.journal)` (cache per journal). For each row, the role is `get_or_refresh_role_cache_entry(article=..., user=...)`, normalised `"current-reviewer" → constants.REVIEWER_ROLE`, `constants.COAUTHOR_ROLE → constants.AUTHOR_ROLE`, anything not a key role of the map (e.g. `"past editor"`, `""`) → None. The row is kept if `role and row.code in codes_for_role(role)`. Otherwise it is resolved (bulk update by pk), unless `dry_run`.
- Produces: command `cleanup_eo_attention_conditions [--dry-run]`. It prints `"Resolved N personal EO attention conditions."` (or `"Would resolve N ..."` under `--dry-run`) and honours `-v 0`. The module docstring says it is one-shot after the wjs-help#207 deploy and idempotent.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.django_db
def test_cleanup_resolves_personal_eo_rows_and_keeps_the_system_row(assigned_article, create_jcom_user, eo_group, journal):
    # create rows directly with upsert_ac: EDITOR_IS_LATE for eo_human (ACTIVE) and for eo_without_role (DISMISSED),
    # and for get_eo_user(article)
    # cleanup_personal_eo_acs() == 2; both human rows RESOLVED; system row ACTIVE


@pytest.mark.django_db
def test_cleanup_keeps_a_row_that_another_role_produces(assigned_article, eo_group, director):
    # director in EO group; upsert_ac(article, director, EDITOR_NOT_SELECTED) -> cleanup == 0, row still ACTIVE


@pytest.mark.django_db
def test_cleanup_covers_former_eo_members(assigned_article, create_jcom_user, journal):
    # user not in EO group, no role on the paper, with an ACTIVE TYPESETTER_LATE row -> resolved


@pytest.mark.django_db
def test_cleanup_ignores_non_eo_codes(assigned_article):
    # editor's REVIEWER_LATE row (not an EO code) -> untouched


@pytest.mark.django_db
def test_cleanup_dry_run_and_idempotence(assigned_article, create_jcom_user, eo_group, journal):
    # dry_run=True returns 1 and changes nothing; real run returns 1; second real run returns 0


@pytest.mark.django_db
def test_cleanup_command_output(assigned_article, create_jcom_user, eo_group, journal):
    # call_command("cleanup_eo_attention_conditions", "--dry-run", stdout=out) -> "Would resolve 1" in out.getvalue()
```

- [ ] **Step 2: Run them and check they fail**

Run: `pytest $T/test_cleanup_eo_attention_conditions.py`
Expected: FAIL / ERROR (functions and command missing).

- [ ] **Step 3: Implement `codes_for_role`, `cleanup_personal_eo_acs` and the command** (the command is a thin wrapper)

- [ ] **Step 4: Run the tests and check they pass**

Run: `pytest $T/test_cleanup_eo_attention_conditions.py`
Expected: PASS.

- [ ] **Step 5: Commit** (only if per-change commits)

```bash
git add wjs/plugins/wjs_review/ac_service.py wjs/plugins/wjs_review/management/commands/cleanup_eo_attention_conditions.py wjs/plugins/wjs_review/tests/test_cleanup_eo_attention_conditions.py
git commit -m "feat(wjs_review): add a command to clean up personal EO attention conditions"
```

---

### Task 6: Docs and final verification

**Files:**
- Modify: `wjs/plugins/wjs_review/CLAUDE.md` (AC sections, ~105–150)

- [ ] **Step 1: Update `CLAUDE.md`**

EO ACs are owned only by the EO system user. Dismissal is shared for them and personal for everyone else. Document `dismissed_by`, the explicit toggle action, `can_toggle_dismissal`, and the cleanup command. Fix the stale names: `ArticleAttention` → `ArticleAttentionConditions`, `get_article_attention()` → `get_article_attention_conditions()`, `article_attention` → `article_attention_conditions`, `_prefetched_attention` → `_prefetched_attention_conditions`.

- [ ] **Step 2: Run the whole `wjs_review` test package**

Run: `pytest -n7 ../../wjs-profile-project/wjs/plugins/wjs_review`
Expected: PASS. Failures that also happen on a clean `origin/wjs-develop` are reported, not fixed.

- [ ] **Step 3: Run pre-commit and the migration check**

Run from the repo root: `pre-commit run --all-files`. Then from `janeway/src`: `python manage.py makemigrations wjs_review --check --dry-run`.
Expected: pre-commit passes, and the check reports "No changes detected".

- [ ] **Step 4: Commit** (only if per-change commits)

```bash
git commit -am "docs(wjs_review): document shared EO attention conditions"
```
