"""Tests for the EO check hold of new IoP submissions (wjs/specs#3186)."""

import datetime

import freezegun
import pytest
from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone
from plugins.wjs_submission import settings as wjs_submission_settings
from plugins.wjs_submission.correction.logic import ERRATUM, SetupCorrectionStorage
from plugins.wjs_submission.step8.logic import CompleteSubmission

from .. import ac_service
from ..ac_service import BLACKLISTED_AUTHOR
from ..logic import HandleDecision, ReleaseHeldSubmission, WithdrawPreprint
from ..models import (
    ArticleWorkflow,
    AttentionCondition,
    BlacklistedAuthorEmail,
    EditorDecision,
    Message,
    Reminder,
    WjsEditorAssignment,
)
from ..templatetags.wjs_review import get_final_decision_or_withdrawn_date

HOLD_CHECK = "plugins.wjs_review.events.checks.hold_iop_submission_for_eo_check"
BLACKLIST_CHECK = "plugins.wjs_review.events.checks.check_blacklisted_authors"


def _process_submission(article, fake_request):
    """Run the post-submission processing (checks + assignment) on a freshly submitted article."""
    from plugins.wjs_review.events.handlers import process_submission

    fake_request.user = article.owner
    workflow = article.articleworkflow
    workflow.state = ArticleWorkflow.ReviewStates.SUBMITTED
    workflow.save()
    process_submission(request=fake_request, workflow=workflow)
    article.refresh_from_db()
    return article.articleworkflow


@pytest.fixture
def iop_journal(article, monkeypatch):
    """Make the article's journal an IoP journal."""
    monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [article.journal.code])
    return article.journal


@pytest.fixture
def held_article(review_settings, fake_request, article, eo_user, iop_journal):
    """A new submission to an IoP journal, held in PAPER_MIGHT_HAVE_ISSUES, submitted now."""
    article.date_submitted = timezone.now()
    article.save()
    workflow = _process_submission(article, fake_request)
    assert workflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES, "fixture: article must be held"
    return article


@pytest.mark.django_db
class TestHold:
    def test_iop_v1_is_held_with_eo_in_charge(self, review_settings, fake_request, article, eo_user, iop_journal):
        workflow = _process_submission(article, fake_request)

        assert workflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES, "IoP v1 must be held"
        assert workflow.eo_in_charge.pk == eo_user.pk, "held paper must have an EO in charge"
        assert not WjsEditorAssignment.objects.filter(article=article).exists(), "no editor while held"

    def test_non_iop_journal_not_held(self, review_settings, fake_request, article, eo_user, monkeypatch):
        monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [])

        workflow = _process_submission(article, fake_request)

        assert workflow.state != ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES, "non-IoP journals are not held"

    def test_iop_correction_not_held(
        self,
        review_settings,
        fake_request,
        published_article_with_standard_galleys,
        correction_sections,
        eo_user,
        monkeypatch,
    ):
        from events import registration  # noqa: F401 Forces events to load into memory

        original = published_article_with_standard_galleys
        monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [original.journal.code])
        fake_request.user = original.correspondence_author
        original.articleworkflow.eo_in_charge = eo_user
        original.articleworkflow.save()
        correction = SetupCorrectionStorage(article_id=original.pk, relationship=ERRATUM, request=fake_request).run()

        CompleteSubmission(article=correction, request=fake_request, first_submission=True).run()

        correction.refresh_from_db()
        assert (
            correction.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
        ), "corrections are not held"

    def test_hold_check_runs_after_blacklist_check(self):
        checks = list(django_settings.WJS_REVIEW_CHECK_FUNCTIONS[None])

        assert HOLD_CHECK in checks, "hold check must be registered for all journals"
        assert checks.index(HOLD_CHECK) > checks.index(BLACKLIST_CHECK), "blacklist AC must still be evaluated"

    def test_blacklist_ac_on_held_paper(self, review_settings, fake_request, article, eo_user, iop_journal):
        BlacklistedAuthorEmail.objects.create(email="bad.author@example.com", note="test")
        author = article.correspondence_author
        author.email = "bad.author@example.com"
        author.save()

        workflow = _process_submission(article, fake_request)

        assert workflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES, "IoP v1 must be held"
        assert AttentionCondition.objects.filter(
            article=article, user=eo_user, code=BLACKLISTED_AUTHOR, status=AttentionCondition.Status.ACTIVE
        ).exists(), "blacklisted-author AC must still fire on held papers"


OVERDUE = "submission_check_overdue"


def _nightly_run_at(article, hours_after_submission):
    """Run the nightly AC rebuild as if it ran ``hours_after_submission`` hours after the submission."""
    with freezegun.freeze_time(article.date_submitted + datetime.timedelta(hours=hours_after_submission)):
        call_command("rebuild_attention_conditions")


def _active(article, code, user=None):
    qs = AttentionCondition.objects.filter(article=article, code=code, status=AttentionCondition.Status.ACTIVE)
    if user is not None:
        qs = qs.filter(user=user)
    return qs


@pytest.fixture
def second_eo(create_jcom_user, roles, journal, eo_group):
    """Another (human) EO user of the journal, not in charge of the held paper."""
    user = create_jcom_user("Second EO")
    user.groups.add(eo_group)
    user.add_account_role("author", journal)
    return user


@pytest.mark.django_db
class TestOverdueAC:
    def test_overdue_code_is_time_based_and_mapped_to_pmhi_eo(self):
        assert ac_service.SUBMISSION_CHECK_OVERDUE == OVERDUE, "AC code value"
        assert OVERDUE in ac_service.TIME_BASED_AC_CODES, "overdue AC must be re-evaluated nightly"
        assert ac_service.STATE_ROLE_AC_MAP[("PaperMightHaveIssues", "eo")] == [
            OVERDUE,
            BLACKLISTED_AUTHOR,
        ], "PMHI EO ACs: overdue and blacklist only"
        assert ("PaperMightHaveIssues", "director") not in ac_service.STATE_ROLE_AC_MAP, "no director AC in PMHI"

    def test_no_submission_to_check_ac_on_held_paper(self, held_article):
        _nightly_run_at(held_article, 1)

        assert not _active(held_article, "submission_to_check").exists(), "no 'Submission to be checked' AC"

    def test_overdue_absent_before_36h(self, held_article, eo_user):
        _nightly_run_at(held_article, 35)

        assert not _active(held_article, OVERDUE).exists(), "no overdue AC before 36h"

    def test_overdue_present_at_36h_on_eo_system_user_only(self, held_article, eo_user, second_eo, director):
        _nightly_run_at(held_article, 36)

        assert _active(held_article, OVERDUE, eo_user).exists(), "the EO system user gets the overdue AC"
        assert _active(held_article, OVERDUE).count() == 1, "one shared overdue AC for the whole office (wjs-help#207)"
        assert not _active(held_article, OVERDUE, second_eo).exists(), "no per-person copy for other EO people"
        assert not _active(held_article, OVERDUE, director).exists(), "the Director does not get it"

    def test_overdue_kept_after_switch_off(self, held_article, eo_user, monkeypatch):
        monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [])

        _nightly_run_at(held_article, 40)

        assert _active(held_article, OVERDUE, eo_user).exists(), "held papers keep the rules after a switch-off"

    def test_overdue_resolved_on_withdraw(self, held_article, eo_user, fake_request):
        _nightly_run_at(held_article, 40)
        assert _active(held_article, OVERDUE).exists(), "precondition: overdue AC active"
        fake_request.user = held_article.correspondence_author

        WithdrawPreprint(
            workflow=held_article.articleworkflow,
            request=fake_request,
            form_data={"notification_subject": "Test subject", "notification_body": "Test body"},
        ).run()

        assert not _active(held_article, OVERDUE).exists(), "withdrawal resolves the overdue AC"


def _admin_decision(article, user, fake_request, decision):
    fake_request.user = user
    return HandleDecision(
        workflow=article.articleworkflow,
        form_data={"decision": decision, "decision_editor_report": "Not in scope"},
        user=user,
        request=fake_request,
        admin_form=True,
    ).run()


@pytest.mark.django_db
class TestDecisionsOnHeldPapers:
    def test_eo_marks_held_paper_not_suitable(self, held_article, eo_user, fake_request):
        Message.objects.all().delete()

        _admin_decision(held_article, eo_user, fake_request, ArticleWorkflow.Decisions.NOT_SUITABLE)

        workflow = held_article.articleworkflow
        workflow.refresh_from_db()
        assert workflow.state == ArticleWorkflow.ReviewStates.NOT_SUITABLE, "held paper can be marked not suitable"
        assert not EditorDecision.objects.filter(workflow=workflow).exists(), "no review round: no EditorDecision"
        assert Message.objects.filter(object_id=held_article.pk).exists(), "the decision is logged in the timeline"

    def test_not_suitable_resolves_overdue_ac(self, held_article, eo_user, fake_request):
        _nightly_run_at(held_article, 40)
        assert _active(held_article, OVERDUE).exists(), "precondition: overdue AC active"

        _admin_decision(held_article, eo_user, fake_request, ArticleWorkflow.Decisions.NOT_SUITABLE)

        assert not _active(held_article, OVERDUE).exists(), "marking not suitable resolves the overdue AC"

    def test_archived_date_for_held_not_suitable(self, held_article, eo_user, fake_request):
        _admin_decision(held_article, eo_user, fake_request, ArticleWorkflow.Decisions.NOT_SUITABLE)

        workflow = held_article.articleworkflow
        workflow.refresh_from_db()
        assert get_final_decision_or_withdrawn_date(workflow) == workflow.latest_state_change.strftime(
            "%d-%b"
        ), "archived lists show the date of the not-suitable decision"

    def test_requires_resubmission_rejected_on_held_paper(self, held_article, eo_user, fake_request):
        with pytest.raises(ValidationError):
            _admin_decision(held_article, eo_user, fake_request, ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION)

        held_article.articleworkflow.refresh_from_db()
        assert (
            held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES
        ), "state unchanged"


DIRECTOR_REMINDERS = (
    Reminder.ReminderCodes.DIRECTOR_SHOULD_ASSIGN_EDITOR_1,
    Reminder.ReminderCodes.DIRECTOR_SHOULD_ASSIGN_EDITOR_2,
)


def _release(article, user, fake_request, mode):
    fake_request.user = user
    return ReleaseHeldSubmission(workflow=article.articleworkflow, user=user, request=fake_request, mode=mode).run()


def _release_url(article, mode):
    return (
        f"/{article.journal.code}/plugins/wjs-review-articles/"
        f"release_held_submission/{article.articleworkflow.pk}/{mode}/"
    )


@pytest.mark.django_db
class TestRelease:
    @pytest.mark.parametrize("releaser", ["eo_user", "director"])
    def test_auto_release_with_editor(self, held_article, main_director, fake_request, releaser, request):
        user = request.getfixturevalue(releaser)
        Message.objects.all().delete()

        workflow = _release(held_article, user, fake_request, ReleaseHeldSubmission.AUTO)

        assert workflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED, "editor found: Editor selected"
        assignment = WjsEditorAssignment.objects.get(article=held_article)
        assert assignment.editor.pk == main_director.pk, "the journal's assignment rule picked the editor"
        assert Message.objects.filter(
            object_id=held_article.pk, recipients=main_director.janeway_account
        ).exists(), "the editor is notified as for a normal submission"
        release_log = Message.objects.filter(object_id=held_article.pk, actor=user.janeway_account)
        assert release_log.filter(subject="No blocking issues found").exists(), "release logged with its actor"

    def test_auto_release_without_editor(self, held_article, eo_user, fake_request):
        workflow = _release(held_article, eo_user, fake_request, ReleaseHeldSubmission.AUTO)

        assert workflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, "no editor: Editor to be selected"
        assert Reminder.objects.filter(
            object_id=held_article.pk, code__in=DIRECTOR_REMINDERS
        ).exists(), "director reminders created"

    def test_manual_release(self, held_article, main_director, eo_user, fake_request):
        workflow = _release(held_article, eo_user, fake_request, ReleaseHeldSubmission.MANUAL)

        assert workflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, "manual: Editor to be selected"
        assert not WjsEditorAssignment.objects.filter(article=held_article).exists(), "manual: no editor assigned"
        assert Reminder.objects.filter(
            object_id=held_article.pk, code__in=DIRECTOR_REMINDERS
        ).exists(), "director reminders created"
        assert Message.objects.filter(
            object_id=held_article.pk, actor=eo_user.janeway_account, subject="No blocking issues found"
        ).exists(), "release logged with its actor"

    @pytest.mark.parametrize("mode", [ReleaseHeldSubmission.AUTO, ReleaseHeldSubmission.MANUAL])
    def test_release_resolves_overdue_ac(self, held_article, eo_user, fake_request, mode):
        _nightly_run_at(held_article, 40)
        assert _active(held_article, OVERDUE).exists(), "precondition: overdue AC active"

        _release(held_article, eo_user, fake_request, mode)

        assert not _active(held_article, OVERDUE).exists(), "release resolves the overdue AC"

    def test_release_refused_for_author(self, held_article, fake_request):
        with pytest.raises(ValueError):
            _release(held_article, held_article.correspondence_author, fake_request, ReleaseHeldSubmission.AUTO)

        held_article.articleworkflow.refresh_from_db()
        assert held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES, "unchanged"

    def test_release_refused_for_director_who_is_author(self, held_article, director, fake_request):
        held_article.authors.add(director.janeway_account)

        with pytest.raises(ValueError):
            _release(held_article, director, fake_request, ReleaseHeldSubmission.MANUAL)

    def test_release_refused_in_wrong_state(self, held_article, eo_user, fake_request):
        held_article.articleworkflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
        held_article.articleworkflow.save()

        with pytest.raises(ValueError):
            _release(held_article, eo_user, fake_request, ReleaseHeldSubmission.AUTO)

    def test_second_release_fails(self, held_article, main_director, eo_user, fake_request):
        _release(held_article, eo_user, fake_request, ReleaseHeldSubmission.AUTO)

        with pytest.raises(ValueError):
            _release(held_article, eo_user, fake_request, ReleaseHeldSubmission.AUTO)
        assert WjsEditorAssignment.objects.filter(article=held_article).count() == 1, "assigned only once"

    def test_release_refused_for_unknown_mode(self, held_article, eo_user, fake_request):
        with pytest.raises(ValueError):
            _release(held_article, eo_user, fake_request, "bogus")

    def test_release_view_get_not_allowed(self, client, held_article, eo_user):
        client.force_login(eo_user)

        response = client.get(_release_url(held_article, ReleaseHeldSubmission.AUTO))

        assert response.status_code == 405, "release is POST-only"

    def test_release_view_post_redirects(self, client, held_article, eo_user):
        client.force_login(eo_user)

        response = client.post(_release_url(held_article, ReleaseHeldSubmission.MANUAL))

        assert response.status_code == 302, "redirect to the article page"
        held_article.articleworkflow.refresh_from_db()
        assert (
            held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
        ), "released through the view"

    @pytest.mark.parametrize("who", ["author", "section_editor"])
    def test_release_view_forbidden_for_other_users(self, client, held_article, section_editor, who):
        user = held_article.correspondence_author if who == "author" else section_editor
        client.force_login(user)

        response = client.post(_release_url(held_article, ReleaseHeldSubmission.AUTO))

        assert response.status_code == 403, "only EO/staff and directors can release"
        held_article.articleworkflow.refresh_from_db()
        assert (
            held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES
        ), "the paper stays held"


RELEASE_AUTO_LABEL = "Release – assign editor automatically"
RELEASE_MANUAL_LABEL = "Release – select editor manually"
NOT_SUITABLE_LABEL = "Mark as not suitable"
RESUBMISSION_LABEL = "Requires resubmission"
PMHI_LABEL = str(ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES.label)


def _base(article):
    return f"/{article.journal.code}/plugins/wjs-review-articles/"


def _article_page(client, article, user):
    client.force_login(user)
    response = client.get(f"{_base(article)}status/{article.articleworkflow.pk}/")
    assert response.status_code == 200, "article page renders for a held paper"
    return response.content.decode()


@pytest.mark.django_db
class TestArticlePageAndLists:
    @pytest.mark.parametrize("who", ["eo_user", "director"])
    def test_article_page_renders_for_staff(self, client, held_article, who, request, install_wjs_submission_settings):
        _article_page(client, held_article, request.getfixturevalue(who))

    def test_actions_for_eo(self, client, held_article, eo_user, install_wjs_submission_settings):
        content = _article_page(client, held_article, eo_user)

        assert RELEASE_AUTO_LABEL in content, "EO can release with automatic editor selection"
        assert RELEASE_MANUAL_LABEL in content, "EO can release with manual editor selection"
        assert NOT_SUITABLE_LABEL in content, "EO can mark the held paper not suitable"
        assert RESUBMISSION_LABEL not in content, "'Requires resubmission' is not offered on held papers"
        assert "Queue for review" not in content, "the old action is gone"

    def test_actions_for_director(self, client, held_article, director, install_wjs_submission_settings):
        content = _article_page(client, held_article, director)

        assert RELEASE_AUTO_LABEL in content, "Director can release with automatic editor selection"
        assert RELEASE_MANUAL_LABEL in content, "Director can release with manual editor selection"
        assert NOT_SUITABLE_LABEL not in content, "'Mark as not suitable' is for the EO only"

    def test_author_sees_submitted_and_no_actions(self, client, held_article, install_wjs_submission_settings):
        content = _article_page(client, held_article, held_article.correspondence_author)

        assert PMHI_LABEL not in content, "the author must not see 'Paper might have issues'"
        assert "Submitted" in content, "the author sees a neutral 'Submitted' status"
        for label in (RELEASE_AUTO_LABEL, RELEASE_MANUAL_LABEL, NOT_SUITABLE_LABEL):
            assert label not in content, f"no '{label}' for the author"

    def test_author_list_shows_submitted(self, client, held_article, install_wjs_submission_settings):
        client.force_login(held_article.correspondence_author)

        content = client.get(f"{_base(held_article)}author/pending/").content.decode()

        assert PMHI_LABEL not in content, "the author list must not show 'Paper might have issues'"

    def test_eo_sees_paper_might_have_issues(self, client, held_article, eo_user, install_wjs_submission_settings):
        content = _article_page(client, held_article, eo_user)

        assert PMHI_LABEL in content, "EO sees the real state"

    def test_resubmission_hidden_after_switch_off(
        self, client, held_article, eo_user, monkeypatch, install_wjs_submission_settings
    ):
        monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [])

        content = _article_page(client, held_article, eo_user)

        assert RESUBMISSION_LABEL not in content, "held papers keep the rules after a switch-off"

    def test_status_filter_lists_held_paper(self, client, held_article, eo_user, install_wjs_submission_settings):
        client.force_login(eo_user)

        response = client.get(
            f"{_base(held_article)}eo/pending/",
            {"search": 1, "eo_in_charge": "", "status": ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES},
        )

        status_choices = [value for value, _label in response.context["filter"].form.fields["status"].choices]
        assert ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES in status_choices, "PMHI in the Status filter"
        assert held_article.articleworkflow in list(response.context["workflows"]), "held paper listed"


@pytest.mark.django_db
class TestNotSuitableViewWithLatexReports:
    """The EO marks a held paper not suitable from the decision page, in a journal with LaTeX reports."""

    @pytest.fixture
    def latex_reports(self, held_article):
        from utils.setting_handler import save_setting

        save_setting("wjs_review", "reviewer_report_type", held_article.journal, "tex")

    def test_decision_page_hides_latex_preview(
        self, client, held_article, eo_user, latex_reports, install_wjs_submission_settings
    ):
        client.force_login(eo_user)

        response = client.get(
            f"{_base(held_article)}admin_decision/{held_article.articleworkflow.pk}/",
            {"decision": ArticleWorkflow.Decisions.NOT_SUITABLE},
        )

        assert response.status_code == 200, "decision page renders for a held paper"
        assert not response.context["tex_review_allowed"], "no LaTeX preview without an editor assignment"

    def test_post_not_suitable_with_report(
        self, client, held_article, eo_user, latex_reports, install_wjs_submission_settings
    ):
        client.force_login(eo_user)

        response = client.post(
            f"{_base(held_article)}admin_decision/{held_article.articleworkflow.pk}/"
            f"?decision={ArticleWorkflow.Decisions.NOT_SUITABLE}",
            {"decision": ArticleWorkflow.Decisions.NOT_SUITABLE, "decision_editor_report": "Out of scope"},
        )

        assert response.status_code == 302, "the decision is accepted"
        held_article.articleworkflow.refresh_from_db()
        assert held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.NOT_SUITABLE, "marked not suitable"

    def test_latex_preview_refused_without_editor_assignment(
        self, client, held_article, eo_user, latex_reports, install_wjs_submission_settings
    ):
        client.force_login(eo_user)
        url = f"{_base(held_article)}elaborate_editor_latex_report/{held_article.articleworkflow.pk}"

        response = client.post(url, {"decision_editor_report": "x"}, HTTP_HX_REQUEST="true")

        assert response.status_code == 403, "no LaTeX conversion for a paper without an editor assignment"
