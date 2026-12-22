# Weekly digest of accepted papers for the press office

- **Issue:** wjs/specs#1099 ("As EO I want a notification to be sent to a specific user upon acceptance of papers")
- **Project:** wjs-profile-project, `wjs/plugins/wjs_review` (+ `wjs/defaults/settings.py`, `install_wjs_cron`)
- **Date:** 2026-11-11
- **Status:** approved (2026-11-12); revised after MR review (2026-11-13, see *Revision after MR review*)

## Intent

The press office plans news coverage around recently accepted manuscripts. WJS emails the press when a paper is
published (#1705) or withdrawn after acceptance (#2032), but sends nothing at acceptance. This feature sends,
on fixed weekdays per journal, one email per journal to the press office that lists the papers accepted in that
journal since the previous email.

## Goals

- One email per configured journal, on that journal's configured weekdays, to the configured recipients.
- The email lists papers accepted in that journal since the last email that was actually sent. A missed run
  loses nothing: the next one covers the whole period.
- Papers withdrawn after acceptance, and papers whose acceptance was rolled back, are not listed.
- Empty period: no email.
- First run after deploy: send nothing, only record the starting point.
- Subject and body are journal settings, editable like the other WJS email templates.

## Non-goals

- Editing schedule or recipients from the admin (Django setting; a change needs a deploy).
- Real-time per-acceptance notifications; the old `notification_acceptance` / notification-manager mechanism.
- Changing the author-list format of the existing publication/withdrawal emails.

## Anti-goals

- A paper listed twice across two emails in normal operation, or a paper silently skipped because a run failed.
- Flooding the press with every historical acceptance on the first run.
- Any change in behaviour of the #1705 and #2032 notifications.

## Design

### 1. Django setting

In `wjs/defaults/settings.py`, next to `WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_EMAILS`:

```python
# Weekly digest of accepted papers sent to the press office.
# Weekdays use Python's date.weekday(): Monday=0 ... Sunday=6.
# https://gitlab.sissamedialab.it/wjs/specs/-/issues/1099
WJS_ACCEPTED_PAPERS_PRESS_DIGEST = {
    "JCOM": {"recipients": ("jnews@sissamedialab.it",), "weekdays": (4,)},
    "JCAP": {"recipients": ("jnews@sissamedialab.it",), "weekdays": (2, 4)},
    "JSTAT": {"recipients": ("jnews@sissamedialab.it",), "weekdays": (2, 4)},
}
```

No `None` default key: a journal that is not listed gets nothing.

### 2. Model

`JournalExtension` in `wjs/jcom_profile/models.py`, plus a `jcom_profile` migration: a generic one-per-journal
record for additional WJS information about a journal, created on demand with `get_or_create`.

- `journal`: `OneToOneField(Journal, on_delete=CASCADE, related_name="wjs_extension")`
- `accepted_papers_digest_last_sent`: nullable `DateTimeField` — upper bound of the period covered by the last
  email (or the first-run timestamp). `NULL` means no digest run yet.

Registered in the `jcom_profile` admin, so a developer can move the date back to test a "missed run".

### 3. Journal settings

Two settings in `wjs_review/plugin_settings.py`, same pattern as
`add_social_notification_when_article_is_published_settings()` (`create_customization_setting`), wired into the
plugin's settings setup like the existing ones:

- `email_subject` / `accepted_papers_press_digest_subject`, text, default
  `[{{ journal.code }}] Manuscripts accepted for publication`
- `email` / `accepted_papers_press_digest_body`, rich-text, default: a loop over `workflows`, one block per paper:

  ```
  {% for workflow in workflows %}
  <p>The {{ workflow.article.section.name }} <a href="{{ workflow.url }}">{{ workflow.preprint_id }}</a>
  was accepted in {{ journal.name }} on {{ workflow.article.date_accepted|date:"..." }}:</p>
  <p>Authors:<br/>{{ workflow.article_authors_string }}</p>
  <p>Title:<br/>{{ workflow.article.title }}</p>
  <p>Abstract:<br/>{{ workflow.article.abstract|safe }}</p>
  {% endfor %}
  ```

  Template context: `journal`, `workflows` (list of `ArticleWorkflow`, ordered by `article.date_accepted`).
  Date format: follow what the other WJS email templates use.

The author list reuses `ArticleWorkflow.article_authors_string` unchanged (commas only, corresponding author
followed by `(email)`). This is the issue's default for open question 1.

### 4. Paper selection

A paper is listed for journal J and period `(last_sent, now]` when:

- `article.journal == J`
- `last_sent < article.date_accepted <= now`
- `articleworkflow.state` is in a new list `states_when_article_is_considered_accepted` in `wjs_review/logic.py`:
  `states_when_article_is_considered_in_production` (`ACCEPTED`, `READY_FOR_TYPESETTER`, `TYPESETTER_SELECTED`,
  `PROOFREADING`, `READY_FOR_PUBLICATION`) plus `SEND_TO_EDITOR_FOR_CHECK`, `PUBLICATION_IN_PROGRESS`, `PUBLISHED`.

The filter is the queryset method `ArticleWorkflow.objects.accepted_between(journal, since, until)`
(`wjs_review/managers.py`, importing the state list inside the method to avoid a circular import).

Why a new list: the issue suggested `states_when_article_is_considered_in_production` + `PUBLISHED`,
but that list misses `SEND_TO_EDITOR_FOR_CHECK` and `PUBLICATION_IN_PROGRESS`, which are post-acceptance states;
papers in them would be silently skipped. `WITHDRAWN` is not in the list. Rolled-back papers
(`rollback_acceptance`) go back to `EDITOR_SELECTED` while keeping `date_accepted`, so the state filter excludes
them. Verified: Janeway `Article.accept_article()` always sets a fresh `date_accepted`, so a re-accepted paper
falls in the period of its new acceptance.

The upper bound `now` is captured once at the start of the run and becomes the new `last_sent`, so a paper
accepted while the email is being built is picked up by the next run, not lost.

### 5. Service and management command

A small service in a new module `wjs_review/logic__press_digest.py` (following the `logic__production.py`
naming), with the logic testable without the command:

- `AcceptedPapersDigestService(journal, now, force=False)`:
  - If the journal is not in the setting: stop.
  - `get_or_create` the `JournalExtension`; if `accepted_papers_digest_last_sent` is `NULL`, set it to `now` and stop
    (first run).
  - If `now`'s weekday (local time, `timezone.localtime`) is not configured and not `force`: stop.
  - Select papers; if none: set `last_sent = now`, stop (empty period, no email).
  - Build a request with `create_rich_fake_request(journal=..., settings=..., user=None)`, render subject and
    body via `render_template_from_setting`, send with `send_mail` (HTML + `html2text` plain version), from
    `get_setting("general", "from_address", journal)`, to the configured recipients.
  - Set `last_sent = now` only after `send_mail` returns without raising. If sending fails, the exception is
    logged and `last_sent` is unchanged, so the next run retries the whole period.

Management command `send_accepted_papers_digest` in `wjs_review/management/commands/`:

- No args: loops over every journal in `WJS_ACCEPTED_PAPERS_PRESS_DIGEST`.
- `--journal CODE`: only that journal (a code not in the setting: message, no email).
- `--force`: ignore the weekday check. It does **not** reset the period: it still lists only papers accepted
  since `last_sent`, and it still updates `last_sent`. Documented in the command help.
- One journal failing does not stop the others.
- Output follows `--verbosity` (wjs/specs#3577), so the daily cron job does not mail on days with nothing to
  report: `-v0` writes nothing to stdout; `-v1` (default) writes `CODE: outcome` for every journal except
  `not_scheduled` ones; `-v2` writes them all. Failures (`CODE: error`) always go to stderr, whatever the verbosity.

### 6. Cron

New daily job in `install_wjs_cron`: `send_accepted_papers_digest` at hour `8` (the issue's default for open
question 2: early morning). The job runs daily; the weekday filtering is in the command.

### 7. Deploy notes (for the MR)

- Run the migration.
- Run the settings setup command so the two new journal settings exist.
- Run `install_wjs_cron` once (it only adds missing jobs).
- The first run of the command records the starting point and sends nothing.

## Tests

In `wjs_review/tests/`, pytest, existing fixtures:

- First run: creates the record, sends nothing, even with papers accepted before.
- Period: papers accepted after `last_sent` are listed; papers accepted before are not.
- Missed run: `last_sent` moved back → all acceptances since then listed, once.
- Weekday: configured weekday sends, other weekday doesn't; `--force` sends on any day without resetting the
  period.
- Journal isolation: each journal's email lists only its own papers; unconfigured journal gets nothing.
- Empty period: no email, `last_sent` still advances.
- Exclusions: withdrawn-after-acceptance and rolled-back papers are not listed; papers in each post-acceptance
  state are listed.
- Send failure: `last_sent` unchanged.
- Content: subject, recipients, from address, per-paper block (section, preprint ID link, date, authors with
  corresponding email, title, abstract); edited journal setting is used.
- Cron: the new job is in `install_wjs_cron`'s list.

## Decisions taken by the builder (my calls)

- Explicit new state list instead of production list + `PUBLISHED` (see §4).
- Template iterates over `workflows` in a single body setting (rather than one setting per paper block).
- Service in `logic__press_digest.py`; admin registration for `JournalExtension`.
- Cron at 08:00 server time; author list with commas only (issue defaults for the open questions).
- `last_sent` advances on empty periods too, so the next email doesn't re-scan an ever-growing window.
- Send failure leaves `last_sent` unchanged (retry whole period next run).

## Left to the implementer

- Exact date format in the template (match existing WJS templates).
- Exact wiring point of the new settings function in the settings setup command.

## Revision after MR review (2026-11-13)

Review by Iacopo Spalletti on MR !1633, decisions by Andrea Bravetti:

- The per-journal state moved from `wjs_review.AcceptedPapersDigest` to a generic `jcom_profile.JournalExtension`
  (reviewer's name), meant to hold more journal information later; the digest field is nullable, created on demand
  with `get_or_create` (no signal or data migration).
- The paper filter moved from a module-level function to `ArticleWorkflowQuerySet.accepted_between`.
- `states_when_article_is_considered_accepted` is built by concatenating `states_when_article_is_considered_in_production`.
- The JCAP digest also goes to `liciaverde@gmail.com` (maite.leo, wjs/specs#1099 note_84855, 2026-12-03).
- The migration is `jcom_profile/0047_journalextension`: `0046` was taken by `0046_staffkeyword_unique_parameters_keyword`
  (#3436), merged into `wjs-develop` while this MR was open.
