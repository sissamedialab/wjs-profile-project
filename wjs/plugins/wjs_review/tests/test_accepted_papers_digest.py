"""Tests for the weekly digest of accepted papers sent to the press office (refs wjs/specs#1099)."""

import datetime
import io
import smtplib
from typing import Callable, Optional
from unittest import mock

import freezegun
import pytest
from django.conf import settings as django_settings
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.http import HttpRequest
from django.utils import timezone
from journal.models import Journal
from submission.models import Article
from utils import setting_handler

from wjs.jcom_profile.models import JournalExtension

from ..logic import states_when_article_is_considered_accepted
from ..logic__press_digest import AcceptedPapersDigestService, DigestOutcome
from ..management.commands.rollback_acceptance import rollback_accepted
from ..models import ArticleWorkflow

ACCEPTED = ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
SINCE = datetime.datetime(2026, 11, 4, 8, 0, tzinfo=datetime.timezone.utc)
UNTIL = datetime.datetime(2026, 11, 11, 8, 0, tzinfo=datetime.timezone.utc)  # a Wednesday
THURSDAY = UNTIL + datetime.timedelta(days=1)
PRESS = "press@example.org"


def _paper(
    article_factory: Callable,
    journal: Journal,
    accepted_at: Optional[datetime.datetime],
    state: str = ACCEPTED,
) -> Article:
    """Create a paper of `journal` in workflow `state`, accepted at `accepted_at`."""
    article = article_factory(journal=journal)
    workflow = article.articleworkflow
    workflow.state = state
    workflow.save()
    Article.objects.filter(pk=article.pk).update(date_accepted=accepted_at)
    article.refresh_from_db()
    return article


def test_default_digest_setting():
    """JCOM, JCAP and JSTAT are configured with the weekdays required by the issue."""
    cfg = django_settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST
    assert set(cfg) == {"JCOM", "JCAP", "JSTAT"}, "Only JCOM, JCAP and JSTAT must be configured"
    assert cfg["JCOM"] == {"recipients": ("jnews@sissamedialab.it",), "weekdays": (4,)}, "JCOM: Fridays to jnews@"
    assert cfg["JCAP"] == {
        "recipients": ("jnews@sissamedialab.it", "liciaverde@gmail.com"),
        "weekdays": (2, 4),
    }, "JCAP: Wed and Fri, also to Licia Verde (note_84855)"
    assert cfg["JSTAT"] == {"recipients": ("jnews@sissamedialab.it",), "weekdays": (2, 4)}, "JSTAT: Wed and Fri"


def test_accepted_states_cover_post_acceptance_and_exclude_withdrawn():
    """Every post-acceptance state is considered "accepted"; withdrawn and rolled-back states are not."""
    states = ArticleWorkflow.ReviewStates
    for state in (
        states.ACCEPTED,
        states.READY_FOR_TYPESETTER,
        states.TYPESETTER_SELECTED,
        states.PROOFREADING,
        states.SEND_TO_EDITOR_FOR_CHECK,
        states.READY_FOR_PUBLICATION,
        states.PUBLICATION_IN_PROGRESS,
        states.PUBLISHED,
    ):
        assert state in states_when_article_is_considered_accepted, f"{state} must be considered accepted"
    assert states.WITHDRAWN not in states_when_article_is_considered_accepted, "Withdrawn papers are not accepted"
    assert states.EDITOR_SELECTED not in states_when_article_is_considered_accepted, "Rolled-back state excluded"


@pytest.mark.django_db
def test_digest_one_per_journal(journal: Journal):
    """There is at most one digest record per journal."""
    JournalExtension.objects.create(journal=journal, accepted_papers_digest_last_sent=timezone.now())
    with pytest.raises(IntegrityError):
        JournalExtension.objects.create(journal=journal)


@pytest.mark.django_db
def test_paper_in_window_is_listed(journal: Journal, article_factory: Callable):
    """A paper accepted after `since` and in an accepted state is listed."""
    article = _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    workflows = ArticleWorkflow.objects.accepted_between(journal, SINCE, UNTIL)
    assert list(workflows) == [article.articleworkflow], "The paper accepted in the period must be listed"


@pytest.mark.django_db
def test_paper_before_window_is_not_listed(journal: Journal, article_factory: Callable):
    """A paper accepted before `since` belongs to a previous digest."""
    _paper(article_factory, journal, SINCE - datetime.timedelta(hours=1))
    _paper(article_factory, journal, UNTIL + datetime.timedelta(hours=1))
    assert not ArticleWorkflow.objects.accepted_between(
        journal, SINCE, UNTIL
    ).exists(), "Papers outside the period must not be listed"


@pytest.mark.django_db
def test_paper_accepted_at_last_sent_is_not_relisted(journal: Journal, article_factory: Callable):
    """The period excludes its lower bound and includes its upper bound, so no paper is listed twice."""
    at_since = _paper(article_factory, journal, SINCE)
    at_until = _paper(article_factory, journal, UNTIL)
    workflows = list(ArticleWorkflow.objects.accepted_between(journal, SINCE, UNTIL))
    assert at_since.articleworkflow not in workflows, "A paper accepted exactly at `since` was in the previous digest"
    assert at_until.articleworkflow in workflows, "A paper accepted exactly at `until` belongs to this digest"


@pytest.mark.django_db
@pytest.mark.parametrize("state", states_when_article_is_considered_accepted)
def test_every_accepted_state_is_listed(journal: Journal, article_factory: Callable, state: str):
    """Papers are listed in every post-acceptance state, published included."""
    article = _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1), state=state)
    assert article.articleworkflow in ArticleWorkflow.objects.accepted_between(
        journal, SINCE, UNTIL
    ), f"{state} must be listed"


@pytest.mark.django_db
def test_withdrawn_paper_is_excluded(journal: Journal, article_factory: Callable):
    """A paper withdrawn after acceptance keeps `date_accepted` but is not listed."""
    _paper(
        article_factory,
        journal,
        SINCE + datetime.timedelta(hours=1),
        state=ArticleWorkflow.ReviewStates.WITHDRAWN,
    )
    assert not ArticleWorkflow.objects.accepted_between(
        journal, SINCE, UNTIL
    ).exists(), "Withdrawn papers must not be listed"


@pytest.mark.django_db
def test_rolled_back_paper_is_excluded(fake_request: HttpRequest, accepted_article: Article):
    """A paper whose acceptance was rolled back keeps `date_accepted` but is not listed."""
    journal = accepted_article.journal
    since = accepted_article.date_accepted - datetime.timedelta(hours=1)
    until = timezone.now()
    assert accepted_article.articleworkflow in ArticleWorkflow.objects.accepted_between(
        journal, since, until
    ), "Listed before rollback"
    rollback_accepted(accepted_article)
    accepted_article.refresh_from_db()
    assert accepted_article.date_accepted is not None, "Rollback keeps date_accepted: the state filter must exclude it"
    assert not ArticleWorkflow.objects.accepted_between(
        journal, since, until
    ).exists(), "Rolled-back papers must not be listed"


@pytest.mark.django_db
def test_other_journal_paper_is_excluded(journal: Journal, journal_factory: Callable, article_factory: Callable):
    """Each journal's digest lists only its own papers."""
    other = journal_factory("JCAP")
    _paper(article_factory, other, SINCE + datetime.timedelta(hours=1))
    assert not ArticleWorkflow.objects.accepted_between(
        journal, SINCE, UNTIL
    ).exists(), "Other journals' papers must not be listed"


@pytest.mark.django_db
def test_results_ordered_by_acceptance_date(journal: Journal, article_factory: Callable):
    """Papers are listed oldest acceptance first."""
    later = _paper(article_factory, journal, SINCE + datetime.timedelta(days=2))
    earlier = _paper(article_factory, journal, SINCE + datetime.timedelta(days=1))
    workflows = list(ArticleWorkflow.objects.accepted_between(journal, SINCE, UNTIL))
    assert workflows == [earlier.articleworkflow, later.articleworkflow], "Papers must be ordered by acceptance date"


@pytest.fixture
def digest_config(settings, journal: Journal) -> dict:
    """Configure the digest for the test journal: Wednesdays, to PRESS."""
    settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST = {journal.code: {"recipients": (PRESS,), "weekdays": (2,)}}
    return settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST


def _digest(journal: Journal, last_sent: Optional[datetime.datetime] = SINCE) -> JournalExtension:
    return JournalExtension.objects.create(journal=journal, accepted_papers_digest_last_sent=last_sent)


def _last_sent(journal: Journal) -> Optional[datetime.datetime]:
    return JournalExtension.objects.get(journal=journal).accepted_papers_digest_last_sent


@pytest.mark.django_db
def test_first_run_records_and_sends_nothing(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """The first run only records the starting point, even if papers were accepted before."""
    _paper(article_factory, journal, SINCE)
    mail.outbox = []
    outcome = AcceptedPapersDigestService(journal=journal, now=UNTIL).run()
    assert outcome == DigestOutcome.FIRST_RUN, "The first run must not send"
    assert _last_sent(journal) == UNTIL, "The first run records `now`"
    assert len(mail.outbox) == 0, "The first run must not send any email"


@pytest.mark.django_db
def test_first_run_with_existing_journal_extension(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """A journal extension created for other purposes, with no digest sent yet, is a first run too."""
    _digest(journal, last_sent=None)
    _paper(article_factory, journal, SINCE)
    mail.outbox = []
    outcome = AcceptedPapersDigestService(journal=journal, now=UNTIL).run()
    assert outcome == DigestOutcome.FIRST_RUN, "No digest sent yet: the first run must not send"
    assert _last_sent(journal) == UNTIL, "The first run records `now`"
    assert len(mail.outbox) == 0, "The first run must not send any email"


@pytest.mark.django_db
def test_not_configured_journal_sends_nothing(review_settings, settings, journal: Journal, article_factory: Callable):
    """A journal missing from the setting gets no digest and no digest record."""
    settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST = {"OTHER": {"recipients": (PRESS,), "weekdays": (2,)}}
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    outcome = AcceptedPapersDigestService(journal=journal, now=UNTIL).run()
    assert outcome == DigestOutcome.NOT_CONFIGURED, "A journal missing from the setting is not configured"
    assert not JournalExtension.objects.filter(journal=journal).exists(), "No record for unconfigured journals"
    assert len(mail.outbox) == 0, "Unconfigured journals get no email"


@pytest.mark.django_db
def test_non_scheduled_weekday_sends_nothing(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """On a weekday that is not configured nothing is sent and the period is kept."""
    _digest(journal)
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    outcome = AcceptedPapersDigestService(journal=journal, now=THURSDAY).run()
    assert outcome == DigestOutcome.NOT_SCHEDULED, "Thursday is not configured"
    assert _last_sent(journal) == SINCE, "The period must be kept"
    assert len(mail.outbox) == 0, "No email on a non-configured weekday"


@pytest.mark.django_db
def test_weekday_uses_local_time(review_settings, digest_config: dict, journal: Journal, article_factory: Callable):
    """The weekday is evaluated in local time: Wednesday 00:30 in Rome is still Tuesday in UTC."""
    _digest(journal)
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    wednesday_early = datetime.datetime(2026, 11, 10, 23, 30, tzinfo=datetime.timezone.utc)
    outcome = AcceptedPapersDigestService(journal=journal, now=wednesday_early).run()
    assert outcome == DigestOutcome.SENT, "Wednesday 00:30 Europe/Rome is a configured weekday"


@pytest.mark.django_db
def test_force_sends_on_any_day_without_resetting_period(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """`force` skips the weekday check, but still lists only papers accepted since the previous digest."""
    _digest(journal)
    before = _paper(article_factory, journal, SINCE - datetime.timedelta(hours=1))
    after = _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    outcome = AcceptedPapersDigestService(journal=journal, now=THURSDAY, force=True).run()
    assert outcome == DigestOutcome.SENT, "`force` must send on a non-configured weekday"
    assert len(mail.outbox) == 1, "Exactly one email"
    body = mail.outbox[0].alternatives[0][0]
    assert after.articleworkflow.preprint_id in body, "Papers accepted since the previous digest are listed"
    assert before.articleworkflow.preprint_id not in body, "`force` must not reset the period"
    assert _last_sent(journal) == THURSDAY, "`force` advances the period"


@pytest.mark.django_db
def test_empty_period_sends_nothing_and_advances(review_settings, digest_config: dict, journal: Journal):
    """No paper accepted in the period: no email, but the period moves forward."""
    _digest(journal)
    mail.outbox = []
    outcome = AcceptedPapersDigestService(journal=journal, now=UNTIL).run()
    assert outcome == DigestOutcome.EMPTY, "An empty period is reported as such"
    assert len(mail.outbox) == 0, "No email for an empty period"
    assert _last_sent(journal) == UNTIL, "The empty period is closed"


@pytest.mark.django_db
def test_missed_run_lists_whole_period_once(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """After missed runs, the next digest covers the whole period since the last one sent, and only once."""
    _digest(journal, last_sent=SINCE - datetime.timedelta(days=14))
    first = _paper(article_factory, journal, SINCE - datetime.timedelta(days=10))
    second = _paper(article_factory, journal, SINCE + datetime.timedelta(days=1))
    mail.outbox = []
    assert AcceptedPapersDigestService(journal=journal, now=UNTIL).run() == DigestOutcome.SENT, "Must send"
    assert len(mail.outbox) == 1, "One email for the whole period"
    body = mail.outbox[0].alternatives[0][0]
    assert first.articleworkflow.preprint_id in body, "Papers from the missed runs are listed"
    assert second.articleworkflow.preprint_id in body, "Papers from the current week are listed"
    next_week = UNTIL + datetime.timedelta(days=7)
    assert AcceptedPapersDigestService(journal=journal, now=next_week).run() == DigestOutcome.EMPTY, "Not twice"


@pytest.mark.django_db
def test_digest_email_content(review_settings, digest_config: dict, journal: Journal, article_factory: Callable):
    """Subject, sender, recipients and the per-paper block follow the issue."""
    _digest(journal)
    article = _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    workflow = article.articleworkflow
    mail.outbox = []
    assert AcceptedPapersDigestService(journal=journal, now=UNTIL).run() == DigestOutcome.SENT, "Must send"
    assert len(mail.outbox) == 1, "Exactly one email per journal"
    email = mail.outbox[0]
    assert email.to == [PRESS], "Sent to the configured recipients"
    from_address = setting_handler.get_setting("general", "from_address", journal).processed_value
    assert email.from_email == from_address, "Sent from the journal from_address"
    assert email.subject == f"[{journal.code}] Manuscripts accepted for publication", "Default subject"
    body = email.alternatives[0][0]
    for expected in (
        article.section.name,
        f'<a href="{workflow.url}">{workflow.preprint_id}</a>',
        journal.name,
        article.date_accepted.strftime("%Y-%m-%d"),
        workflow.article_authors_string,
        article.title,
        article.abstract,
    ):
        assert expected in body, f"The body must contain {expected!r}"
    assert workflow.preprint_id in email.body, "The plain-text alternative lists the paper too"


@pytest.mark.django_db
def test_edited_setting_is_used(review_settings, digest_config: dict, journal: Journal, article_factory: Callable):
    """The subject comes from the journal setting, so the EO can edit it."""
    _digest(journal)
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    setting_handler.save_setting(
        "email_subject", "accepted_papers_press_digest_subject", journal, "Custom {{ journal.code }}"
    )
    mail.outbox = []
    AcceptedPapersDigestService(journal=journal, now=UNTIL).run()
    assert mail.outbox[0].subject == f"Custom {journal.code}", "The edited subject must be used"


@pytest.mark.django_db
def test_send_failure_keeps_last_sent(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """If sending fails the period is kept, so the next run lists the same papers again."""
    _digest(journal)
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    with mock.patch("plugins.wjs_review.logic__press_digest.send_mail", side_effect=smtplib.SMTPException("down")):
        with pytest.raises(smtplib.SMTPException):
            AcceptedPapersDigestService(journal=journal, now=UNTIL).run()
    assert _last_sent(journal) == SINCE, "A failed send must keep the period"


@pytest.fixture
def two_journals_config(settings, journal: Journal, journal_factory: Callable) -> tuple[Journal, Journal]:
    """Configure the digest for the test journal and a second one, both on Wednesdays, each with a recent paper."""
    other = journal_factory("JCAP")
    settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST = {
        journal.code: {"recipients": (PRESS,), "weekdays": (2,)},
        other.code: {"recipients": (PRESS,), "weekdays": (2,)},
    }
    for each in (journal, other):
        _digest(each)
    return journal, other


@pytest.mark.django_db
def test_command_sends_for_configured_journal_on_its_weekday(
    review_settings, two_journals_config: tuple, article_factory: Callable
):
    """Without options, every configured journal with papers gets its own email on its weekday."""
    journal, other = two_journals_config
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    _paper(article_factory, other, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    with freezegun.freeze_time(UNTIL):
        call_command("send_accepted_papers_digest")
    subjects = sorted(email.subject for email in mail.outbox)
    assert subjects == sorted(f"[{code}] Manuscripts accepted for publication" for code in ("JCAP", journal.code))


@pytest.mark.django_db
def test_command_journal_option_limits_to_that_journal(
    review_settings, two_journals_config: tuple, article_factory: Callable
):
    """`--journal` runs the digest for that journal only."""
    journal, other = two_journals_config
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    _paper(article_factory, other, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    with freezegun.freeze_time(UNTIL):
        call_command("send_accepted_papers_digest", journal=other.code)
    assert [email.subject for email in mail.outbox] == ["[JCAP] Manuscripts accepted for publication"]


@pytest.mark.django_db
def test_command_force_option(review_settings, two_journals_config: tuple, article_factory: Callable):
    """`--force` sends on a weekday that is not configured."""
    journal, __ = two_journals_config
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    mail.outbox = []
    with freezegun.freeze_time(THURSDAY):
        call_command("send_accepted_papers_digest", journal=journal.code)
        assert len(mail.outbox) == 0, "Thursday is not configured"
        call_command("send_accepted_papers_digest", journal=journal.code, force=True)
    assert len(mail.outbox) == 1, "`--force` must send on a non-configured weekday"


@pytest.mark.django_db
def test_command_continues_after_journal_error(review_settings, two_journals_config: tuple, article_factory: Callable):
    """A failure in one journal does not stop the digest of the others."""
    journal, other = two_journals_config
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    _paper(article_factory, other, SINCE + datetime.timedelta(hours=1))
    original_send = AcceptedPapersDigestService._send

    def failing_send(service, *args, **kwargs):
        if service.journal == journal:
            raise smtplib.SMTPException("down")
        return original_send(service, *args, **kwargs)

    mail.outbox = []
    with freezegun.freeze_time(UNTIL), mock.patch.object(AcceptedPapersDigestService, "_send", failing_send):
        call_command("send_accepted_papers_digest")
    assert [email.subject for email in mail.outbox] == ["[JCAP] Manuscripts accepted for publication"]
    assert _last_sent(journal) == SINCE, "The failed journal keeps its period"


@pytest.mark.django_db
def test_command_unknown_journal_code_raises(review_settings, digest_config: dict):
    """An unknown journal code is an error."""
    with pytest.raises(CommandError):
        call_command("send_accepted_papers_digest", journal="NOPE")


def test_cron_job_is_registered():
    """`install_wjs_cron` schedules the digest command daily at 8."""
    tab = mock.MagicMock()
    tab.__iter__.return_value = iter([])
    with mock.patch("wjs.jcom_profile.management.commands.install_wjs_cron.CronTab", return_value=tab):
        call_command("install_wjs_cron", action="dry-run")
    digest_jobs = [
        new_call
        for new_call in tab.new.call_args_list
        if new_call.kwargs["comment"].endswith("_send_accepted_papers_digest")
    ]
    assert len(digest_jobs) == 1, "The digest job must be installed"
    assert "manage.py send_accepted_papers_digest" in digest_jobs[0].args[0], "The job runs the digest command"
    tab.new.return_value.setall.assert_any_call("0 8 * * *")


@pytest.mark.django_db
def test_command_leaves_recent_acceptances_to_the_next_digest(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """The period ends a few minutes before the run, so an acceptance still being committed is not lost.

    A paper accepted just before the run is listed in the next digest instead of being skipped forever.
    """
    _digest(journal)
    recent = _paper(article_factory, journal, UNTIL - datetime.timedelta(minutes=1))
    mail.outbox = []
    with freezegun.freeze_time(UNTIL):
        call_command("send_accepted_papers_digest")
    assert len(mail.outbox) == 0, "A paper accepted one minute before the run must wait for the next digest"
    with freezegun.freeze_time(UNTIL + datetime.timedelta(days=7)):
        call_command("send_accepted_papers_digest")
    assert len(mail.outbox) == 1, "The next digest lists it"
    assert recent.articleworkflow.preprint_id in mail.outbox[0].alternatives[0][0], "The recent paper is listed"


def _command_output(**options) -> tuple[str, str]:
    """Run the digest command with `options` and return what it wrote to stdout and stderr."""
    stdout, stderr = io.StringIO(), io.StringIO()
    call_command("send_accepted_papers_digest", stdout=stdout, stderr=stderr, **options)
    return stdout.getvalue(), stderr.getvalue()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "verbosity,expected",
    (
        (0, ""),
        (1, ""),
        (2, "not_scheduled"),
    ),
)
def test_command_not_scheduled_is_reported_only_when_verbose(
    review_settings, digest_config: dict, journal: Journal, verbosity: int, expected: str
):
    """On a day the journal is not scheduled, the command is silent unless run with `-v2` (refs wjs/specs#3577)."""
    _digest(journal)
    with freezegun.freeze_time(THURSDAY):
        stdout, stderr = _command_output(verbosity=verbosity)
    expected_stdout = f"{journal.code}: {expected}\n" if expected else ""
    assert stdout == expected_stdout, f"Unexpected stdout with verbosity {verbosity}"
    assert stderr == "", "Nothing went wrong, so nothing must be written to stderr"


@pytest.mark.django_db
@pytest.mark.parametrize("verbosity,reported", ((0, False), (1, True), (2, True)))
def test_command_sent_is_reported_unless_silenced(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable, verbosity: int, reported: bool
):
    """A sent digest is reported with the default verbosity, and silenced with `-v0`."""
    _digest(journal)
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    with freezegun.freeze_time(UNTIL):
        stdout, __ = _command_output(verbosity=verbosity)
    expected_stdout = f"{journal.code}: sent\n" if reported else ""
    assert stdout == expected_stdout, f"Unexpected stdout with verbosity {verbosity}"


@pytest.mark.django_db
def test_command_error_is_reported_even_with_verbosity_0(
    review_settings, digest_config: dict, journal: Journal, article_factory: Callable
):
    """A failure is written to stderr even with `-v0`, so that cron still mails it."""
    _digest(journal)
    _paper(article_factory, journal, SINCE + datetime.timedelta(hours=1))
    with (
        freezegun.freeze_time(UNTIL),
        mock.patch.object(AcceptedPapersDigestService, "_send", side_effect=smtplib.SMTPException("down")),
    ):
        stdout, stderr = _command_output(verbosity=0)
    assert stdout == "", "Nothing must be written to stdout with `-v0`"
    assert stderr == f"{journal.code}: error\n", "The failure must be written to stderr"
