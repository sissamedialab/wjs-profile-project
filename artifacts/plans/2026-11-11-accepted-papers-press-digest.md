# Accepted Papers Press Digest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Revised after MR review (2026-11-13):** the plan below is the record of the first implementation. After review,
> `AcceptedPapersDigest` (`wjs_review`, migration 0024) was replaced by the nullable field
> `accepted_papers_digest_last_sent` on the generic `jcom_profile.JournalExtension` (migration 0046),
> `get_accepted_workflows` became `ArticleWorkflow.objects.accepted_between`, and the state list is built from
> `states_when_article_is_considered_in_production`. See the spec's *Revision after MR review*.

**Goal:** On fixed weekdays per journal, email the press office one digest per journal listing papers accepted since the previous digest (wjs/specs#1099).

**Architecture:** A Django setting maps journal code → recipients + weekdays. A `AcceptedPapersDigest` model stores `last_sent` per journal. A service in `wjs_review/logic__press_digest.py` selects papers by `date_accepted` window + post-acceptance state, renders two journal settings and sends one email. A management command loops over configured journals and is scheduled daily by `install_wjs_cron`.

**Tech Stack:** Django, django-fsm states (`ArticleWorkflow.ReviewStates`), Janeway settings (`render_template_from_setting`), pytest / pytest-django.

**Spec:** `artifacts/specs/2026-11-11-accepted-papers-press-digest-design.md`

## Global Constraints

- Setting name: `WJS_ACCEPTED_PAPERS_PRESS_DIGEST`; no `None` key; JCOM weekdays `(4,)`, JCAP and JSTAT `(2, 4)`; recipients `("jnews@sissamedialab.it",)` for all three.
- Weekdays follow `datetime.date.weekday()` (Monday=0), evaluated on `timezone.localtime(now)`.
- Default subject: `[{{ journal.code }}] Manuscripts accepted for publication`.
- Sender: `get_setting("general", "from_address", journal).processed_value`.
- Author list: `ArticleWorkflow.article_authors_string`, unchanged.
- Cron: daily at hour `8`.
- Tests run from `janeway/src`: `pytest ../../wjs-profile-project/<path>` (see `.claude/rules/tests.md`). Migrations are skipped in tests.
- Docs and commit messages in English. Do not commit unless the commit strategy chosen at flow start says so.

## Review Focus

1. A paper accepted exactly at `last_sent` must not be listed twice: window is `last_sent < date_accepted <= now` (strict lower bound) — test `test_paper_accepted_at_last_sent_is_not_relisted` in Task 2.
2. A send failure (SMTP error) must leave `last_sent` unchanged so nothing is lost — test `test_send_failure_keeps_last_sent` in Task 3.
3. One journal failing must not stop the command for the others — test `test_command_continues_after_journal_error` in Task 4.
4. Rolled-back papers keep `date_accepted`; only the state filter excludes them — test `test_rolled_back_paper_is_excluded` in Task 2.
5. Weekday must be evaluated in local time, not UTC (a run at 00:30 local on Wednesday is still Wednesday) — test `test_weekday_uses_local_time` in Task 3.

## File Structure

- Modify `wjs/defaults/settings.py` — the setting.
- Modify `wjs/plugins/wjs_review/models.py` — `AcceptedPapersDigest`.
- Create `wjs/plugins/wjs_review/migrations/0024_acceptedpapersdigest.py` — generated (`makemigrations wjs_review`). **Several unmerged branches also add a `0024_*`: whoever merges second must renumber/regenerate.**
- Modify `wjs/plugins/wjs_review/admin.py` — register the model.
- Modify `wjs/plugins/wjs_review/logic.py` — `states_when_article_is_considered_accepted`.
- Create `wjs/plugins/wjs_review/logic__press_digest.py` — selection + service.
- Modify `wjs/plugins/wjs_review/plugin_settings.py` — subject/body settings + wiring in the `export_to_csv_manager` block.
- Create `wjs/plugins/wjs_review/management/commands/send_accepted_papers_digest.py`.
- Modify `wjs/jcom_profile/management/commands/install_wjs_cron.py` — new daily job.
- Create `wjs/plugins/wjs_review/tests/test_accepted_papers_digest.py` — all tests.

Test fixtures to reuse (`wjs/plugins/wjs_review/tests/conftest.py`, `wjs/jcom_profile/tests/conftest.py`): `review_settings` (declare first; creates the journal settings), `journal` (code `JCOM`), `accepted_article`, `fake_request`, `journal_factory`, `article_factory`, pytest-django `settings` and `mailoutbox`/`mail.outbox`. To place a paper in a period, set `article.date_accepted` via `Article.objects.filter(pk=...).update(...)`; to put it in a given state, set `articleworkflow.state` and save. Tests override `settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST` to point at the test journal code.

---

### Task 1: Setting, model, admin, state list

**Files:**
- Modify: `wjs/defaults/settings.py` (after `WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_ENABLED`)
- Modify: `wjs/plugins/wjs_review/models.py`, `wjs/plugins/wjs_review/admin.py`, `wjs/plugins/wjs_review/logic.py` (next to `states_when_article_is_considered_production_archived`)
- Create: migration `0024_acceptedpapersdigest.py`
- Test: `wjs/plugins/wjs_review/tests/test_accepted_papers_digest.py`

**Interfaces:**
- Produces: `settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST: dict[str, {"recipients": tuple[str, ...], "weekdays": tuple[int, ...]}]`
- Produces: `wjs_review.models.AcceptedPapersDigest(journal: OneToOneField(Journal, CASCADE, related_name="accepted_papers_digest"), last_sent: DateTimeField)`, `__str__` → `f"{journal.code} {last_sent}"`
- Produces: `wjs_review.logic.states_when_article_is_considered_accepted: list[ReviewStates]` = `ACCEPTED, READY_FOR_TYPESETTER, TYPESETTER_SELECTED, PROOFREADING, SEND_TO_EDITOR_FOR_CHECK, READY_FOR_PUBLICATION, PUBLICATION_IN_PROGRESS, PUBLISHED`

- [ ] **Step 1: Failing tests**

```python
def test_default_digest_setting():
    cfg = django_settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST
    assert set(cfg) == {"JCOM", "JCAP", "JSTAT"}, "Only JCOM, JCAP and JSTAT are configured"
    assert cfg["JCOM"] == {"recipients": ("jnews@sissamedialab.it",), "weekdays": (4,)}
    assert cfg["JCAP"]["weekdays"] == (2, 4) and cfg["JSTAT"]["weekdays"] == (2, 4)

def test_accepted_states_cover_post_acceptance_and_exclude_withdrawn():
    S = ArticleWorkflow.ReviewStates
    assert S.SEND_TO_EDITOR_FOR_CHECK in states_when_article_is_considered_accepted
    assert S.PUBLICATION_IN_PROGRESS in states_when_article_is_considered_accepted
    assert S.PUBLISHED in states_when_article_is_considered_accepted
    assert S.WITHDRAWN not in states_when_article_is_considered_accepted
    assert S.EDITOR_SELECTED not in states_when_article_is_considered_accepted

@pytest.mark.django_db
def test_digest_one_per_journal(journal):
    AcceptedPapersDigest.objects.create(journal=journal, last_sent=timezone.now())
    with pytest.raises(IntegrityError):
        AcceptedPapersDigest.objects.create(journal=journal, last_sent=timezone.now())
```

- [ ] **Step 2: Run** `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_accepted_papers_digest.py` — expected: ImportError / AttributeError.
- [ ] **Step 3: Implement** setting (with comment linking #1099 and the weekday convention), model, `@admin.register(AcceptedPapersDigest)` with `list_display = ("journal", "last_sent")`, state list. Run `python manage.py makemigrations wjs_review` from `janeway/src` and keep only the `AcceptedPapersDigest` operation (drop unrelated drift).
- [ ] **Step 4: Run** the same test file — expected: PASS. Also `python manage.py makemigrations wjs_review --check --dry-run` shows no change for `acceptedpapersdigest`.
- [ ] **Step 5: Commit** (only if per-change commits were chosen) — `feat(wjs_review): add accepted papers digest setting and model`

---

### Task 2: Paper selection

**Files:**
- Create: `wjs/plugins/wjs_review/logic__press_digest.py`
- Test: `wjs/plugins/wjs_review/tests/test_accepted_papers_digest.py`

**Interfaces:**
- Consumes: `states_when_article_is_considered_accepted` (Task 1)
- Produces: `get_accepted_workflows(journal: Journal, since: datetime, until: datetime) -> QuerySet[ArticleWorkflow]` — filter `article__journal=journal`, `article__date_accepted__gt=since`, `article__date_accepted__lte=until`, `state__in=states_when_article_is_considered_accepted`; `select_related("article", "article__section")`; ordered by `article__date_accepted`.

- [ ] **Step 1: Failing tests** (each builds papers with `accepted_article`/`article_factory` and sets `date_accepted` + state explicitly):
  - `test_paper_in_window_is_listed` — accepted at `since + 1h`, state `READY_FOR_TYPESETTER` → in result.
  - `test_paper_before_window_is_not_listed` — `since - 1h` → not in result.
  - `test_paper_accepted_at_last_sent_is_not_relisted` — `date_accepted == since` → not in result; `== until` → in result.
  - `test_every_accepted_state_is_listed` — parametrized over `states_when_article_is_considered_accepted` → in result.
  - `test_withdrawn_paper_is_excluded` — state `WITHDRAWN`, date in window → not in result.
  - `test_rolled_back_paper_is_excluded` — accept, then `rollback_accepted(article)` (from `wjs_review.management.commands.rollback_acceptance`), date still in window → not in result.
  - `test_other_journal_paper_is_excluded` — paper in a second journal (`journal_factory`) → not in result for `journal`.
  - `test_results_ordered_by_acceptance_date`.
- [ ] **Step 2: Run** — expected: ImportError.
- [ ] **Step 3: Implement** `get_accepted_workflows` as per Interfaces.
- [ ] **Step 4: Run** — expected: PASS.
- [ ] **Step 5: Commit** (if per-change) — `feat(wjs_review): select papers accepted in a digest period`

---

### Task 3: Journal settings and digest service

**Files:**
- Modify: `wjs/plugins/wjs_review/plugin_settings.py` — new inner function `accepted_papers_press_digest_settings() -> tuple[SettingValue, ...]` modelled on `add_social_notification_when_article_is_published_settings()`; add `csv_writer.write_settings(accepted_papers_press_digest_settings())` to the `export_to_csv_manager` block.
- Modify: `wjs/plugins/wjs_review/logic__press_digest.py`
- Test: `wjs/plugins/wjs_review/tests/test_accepted_papers_digest.py`

**Interfaces:**
- Consumes: `get_accepted_workflows` (Task 2), `AcceptedPapersDigest` and the setting (Task 1).
- Produces: journal settings `email_subject/accepted_papers_press_digest_subject` (text, translatable) and `email/accepted_papers_press_digest_body` (rich-text, translatable). Template context: `journal`, `workflows`.
- Produces:
  ```python
  class DigestOutcome(enum.Enum):  # str values for command output
      FIRST_RUN = "first_run"; NOT_CONFIGURED = "not_configured"; NOT_SCHEDULED = "not_scheduled"
      EMPTY = "empty"; SENT = "sent"

  @dataclasses.dataclass
  class AcceptedPapersDigestService:
      journal: Journal
      now: datetime
      force: bool = False
      def run(self) -> DigestOutcome: ...
  ```
  Order in `run()` (spec §5): not in setting → `NOT_CONFIGURED` (no DB record created); `get_or_create` record, created → set `last_sent=now`, `FIRST_RUN`; weekday of `timezone.localtime(now)` not in `weekdays` and not `force` → `NOT_SCHEDULED`; no workflows → set `last_sent=now`, `EMPTY`; else render (request from `create_rich_fake_request(journal=journal, settings=django_settings, user=None)`), `send_mail(subject, html2text(body), from_address, recipients, html_message=body)`, then `last_sent=now`, `SENT`. Exceptions from rendering/sending propagate (caller logs); `last_sent` untouched.

Default body (exact copy, spec §3; date filter `"Y-m-d"` as in other WJS templates):

```django
{% for workflow in workflows %}
<p>The {{ workflow.article.section.name }} <a href="{{ workflow.url }}">{{ workflow.preprint_id }}</a> was accepted in {{ journal.name }} on {{ workflow.article.date_accepted|date:"Y-m-d" }}:</p>
<p>Authors:<br/>{{ workflow.article_authors_string }}</p>
<p>Title:<br/>{{ workflow.article.title }}</p>
<p>Abstract:<br/>{{ workflow.article.abstract|safe }}</p>
{% endfor %}
```

- [ ] **Step 1: Failing tests** (use `review_settings` first, `settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST = {journal.code: {"recipients": ("press@example.org",), "weekdays": (2,)}}`, a fixed Wednesday `now`):
  - `test_first_run_records_and_sends_nothing` — old accepted paper exists; outcome `FIRST_RUN`, `last_sent == now`, `len(mail.outbox) == 0`.
  - `test_not_configured_journal_sends_nothing` — setting without the journal code → `NOT_CONFIGURED`, no record, no mail.
  - `test_non_scheduled_weekday_sends_nothing` — Thursday `now` → `NOT_SCHEDULED`, `last_sent` unchanged.
  - `test_weekday_uses_local_time` — `now` = Wednesday 00:30 Europe/Rome (Tuesday in UTC) → sends.
  - `test_force_sends_on_any_day_without_resetting_period` — Thursday + `force=True`; paper before `last_sent` not listed, paper after listed; `last_sent == now`.
  - `test_empty_period_sends_nothing_and_advances` — `EMPTY`, no mail, `last_sent == now`.
  - `test_missed_run_lists_whole_period_once` — `last_sent` moved back two weeks, two papers → one mail with both; second run → `EMPTY`.
  - `test_digest_email_content` — `SENT`; one mail; `to == ["press@example.org"]`; `from_email` equals the journal `from_address`; subject `f"[{journal.code}] Manuscripts accepted for publication"`; HTML body contains section name, `workflow.url`, `workflow.preprint_id`, `journal.name`, acceptance date `Y-m-d`, `workflow.article_authors_string`, title, abstract.
  - `test_edited_setting_is_used` — `save_setting("email_subject", "accepted_papers_press_digest_subject", journal, "Custom {{ journal.code }}")` → subject `f"Custom {journal.code}"`.
  - `test_send_failure_keeps_last_sent` — patch `wjs.plugins.wjs_review.logic__press_digest.send_mail` to raise `SMTPException`; `run()` raises; `last_sent` unchanged.
- [ ] **Step 2: Run** — expected: ImportError / missing setting.
- [ ] **Step 3: Implement** settings function + wiring, `DigestOutcome`, `AcceptedPapersDigestService`.
- [ ] **Step 4: Run** — expected: PASS.
- [ ] **Step 5: Commit** (if per-change) — `feat(wjs_review): send the accepted papers digest to the press`

---

### Task 4: Management command and cron

**Files:**
- Create: `wjs/plugins/wjs_review/management/commands/send_accepted_papers_digest.py`
- Modify: `wjs/jcom_profile/management/commands/install_wjs_cron.py` — append `{"name": f"{cwd}_send_accepted_papers_digest", "time": 8, "task": "send_accepted_papers_digest", "type": "daily"}`.
- Test: `wjs/plugins/wjs_review/tests/test_accepted_papers_digest.py`

**Interfaces:**
- Consumes: `AcceptedPapersDigestService`, `DigestOutcome` (Task 3).
- Produces: `manage.py send_accepted_papers_digest [--journal CODE] [--force]`. `now = timezone.now()` captured once. Without `--journal`: journals = `Journal.objects.filter(code__in=settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST)`. With `--journal CODE`: that journal (unknown code → `CommandError`; known but not configured → service returns `NOT_CONFIGURED`, printed). Each journal in its own `try/except Exception`: `logger.exception(...)`, continue. Writes `f"{journal.code}: {outcome.value}"` per journal. Help text explains that `--force` skips the weekday check but does not reset the period.

- [ ] **Step 1: Failing tests** (use `call_command`, `freezegun`/`time_machine` as already used in the repo, or patch `timezone.now`):
  - `test_command_sends_for_configured_journal_on_its_weekday`.
  - `test_command_journal_option_limits_to_that_journal` — two configured journals with papers; `--journal` one → one mail.
  - `test_command_force_option` — off-day + `--force` → mail.
  - `test_command_continues_after_journal_error` — patch service `run` to raise for the first journal → second journal still gets its mail.
  - `test_command_unknown_journal_code_raises` — `CommandError`.
  - `test_cron_job_is_registered` — the job list built by `install_wjs_cron` contains task `send_accepted_papers_digest`, type `daily`, time `8` (run with `--action test` or inspect the job list the command builds, whichever the existing command structure allows without touching the real crontab).
- [ ] **Step 2: Run** — expected: FAIL (unknown command).
- [ ] **Step 3: Implement** command + cron entry.
- [ ] **Step 4: Run** the whole new test file, plus `pytest ../../wjs-profile-project/wjs/plugins/wjs_review/tests/test_production.py -k "social or withdraw"` (regression of #1705/#2032) — expected: PASS.
- [ ] **Step 5: Lint** — `pre-commit run --files <changed files>` from repo root — expected: clean.
- [ ] **Step 6: Commit** (if per-change) — `feat(wjs_review): schedule the accepted papers digest command`

---

## Deploy notes (carry into the MR)

Run migrations; run the settings setup command (`create_custom_settings` / usual WJS settings install) so the two new journal settings exist; run `install_wjs_cron` once; the first command run only records the starting point.
