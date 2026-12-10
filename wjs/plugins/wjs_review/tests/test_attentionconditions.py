"""Test (some) attention conditions."""

import datetime
import importlib
from datetime import timedelta
from typing import Callable

import freezegun
import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.http import HttpRequest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localtime, now
from journal.models import Journal
from plugins.wjs_review import ac_service, communication_utils, conditions, states
from plugins.wjs_review.ac_service import ACStateEvaluator
from plugins.wjs_review.forms import (
    ToggleAttentionConditionDismissalForm,
    ToggleMessageReadByEOForm,
    ToggleMessageReadForm,
)
from plugins.wjs_review.logic import (
    AssignToReviewer,
    AuthorHandleRevision,
    AuthorHandleRevisionObsolete,
    EvaluateReview,
    HandleDecision,
    HandleEditorDeclinesAssignment,
    PostponeReviewerDueDate,
    PostponeRevisionRequestDueDate,
    ToggleAttentionConditionDismissal,
)
from plugins.wjs_review.models import (
    ArticleWorkflow,
    AttentionCondition,
    EditorRevisionRequest,
    Message,
    MessageRecipients,
    Reminder,
    WjsEditorAssignment,
    WorkflowReviewAssignment,
)
from plugins.wjs_review.states import EditorSelected, EditorToBeSelected
from plugins.wjs_submission.models import RevisionStorage
from plugins.wjs_submission.revision import RevisionStartConfirmView
from review import models as review_models
from review.models import ReviewForm
from submission.models import Article
from typesetting.models import GalleyProofing, TypesettingAssignment

from wjs.jcom_profile import constants
from wjs.jcom_profile.models import JCOMProfile
from wjs.jcom_profile.utils import get_eo_user

from .test_helpers import (
    attention_condition_ignoring_unread,
    attention_conditions_rebuild,
)


@pytest.mark.skipif("not config.getoption('--run-academic')")
@pytest.mark.django_db
def test_multiple_updates(assigned_article):
    """Test that multiple updates on a queryset work as expected."""
    article = assigned_article  # alias
    original_title = article.title
    assert original_title != "AAA"
    assert original_title != "BBB"

    aqs = Article.objects.filter(id=article.pk)

    aqs.update(title="AAA")
    article.refresh_from_db()
    assert article.title == "AAA"

    aqs.update(title="BBB")
    article.refresh_from_db()
    assert article.title == "BBB"

    # But check that your queryset is not built upon something that you are going to change!
    # E.g.:
    aqs = Article.objects.filter(id=article.pk, title="BBB")

    aqs.update(title="CCC")
    article.refresh_from_db()
    assert article.title == "CCC"

    # now you have changed the title, so they _query_ of the queryset won't return anything
    updated = aqs.update(title="DDD")
    assert updated == 0
    article.refresh_from_db()
    assert article.title == "CCC"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "decision",
    (
        (ArticleWorkflow.Decisions.MINOR_REVISION),
        (ArticleWorkflow.Decisions.MAJOR_REVISION),
    ),
)
def test_author_revision_is_late(
    assigned_article: Article,
    fake_request: HttpRequest,
    decision: ArticleWorkflow.Decisions,
):
    """Test attention conditions when author revision is late.

    Author: revision request is past due date
    Editor: revision request is past due date _and_ last reminder has been sent yesterday
    EO: revision request is past due date _and_ last reminder has been sent two days ago
    """
    # just some alias
    article = assigned_article
    workflow = article.articleworkflow

    # sanity check: starting clean (no revision requests)
    assert not EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_completed__isnull=True,
        type=decision,
    ).exists()

    author = article.correspondence_author
    section_editor = WjsEditorAssignment.objects.get_current(article).editor
    eo = get_eo_user(article)

    days_past = 5
    expected = localtime(now() + timezone.timedelta(days=-days_past))  # note the "-": the author is late!
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": expected,
    }
    editor_decision = HandleDecision(
        workflow=workflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    ).run()
    revision_request = editor_decision.revision_request
    article.refresh_from_db()
    workflow.refresh_from_db()

    assert workflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED

    # sanity check: we have unsent reminders
    all_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(revision_request),
        object_id=revision_request.id,
        disabled=False,
    )
    reminders = all_reminders.filter(
        date_sent__isnull=True,
    )
    assert reminders.exists()
    assert all_reminders.count() == reminders.count()
    reminders_count = reminders.count()

    expected = localtime(expected).date()

    # author has a.c., but editor and eo don't, because reminders are not yet sent
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == f"The revision request is {days_past} days late (was expected by {expected})"
    )
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent today, same a before
    updated = reminders.update(date_sent=now())
    assert updated == reminders_count
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == f"The revision request is {days_past} days late (was expected by {expected})"
    )
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent yesterday, same as before
    # NB: using `all_reminders` because we set the date_sent above
    updated = all_reminders.update(date_sent=now() - timezone.timedelta(1))
    assert updated == reminders_count
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == f"The revision request is {days_past} days late (was expected by {expected})"
    )
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent more than 1 day ago, also editor has a.c.
    updated = all_reminders.update(date_sent=now() - timezone.timedelta(2))
    assert updated == reminders_count
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == f"The revision request is {days_past} days late (was expected by {expected})"
    )
    assert (
        attention_condition_ignoring_unread(article=article, user=section_editor)
        == f"Revision is {days_past} days late. Pls consider reminding author"
    )
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent more than two days ago, even EO has a.c.
    updated = all_reminders.update(date_sent=now() - timezone.timedelta(3))
    assert updated == reminders_count
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == f"The revision request is {days_past} days late (was expected by {expected})"
    )
    assert (
        attention_condition_ignoring_unread(article=article, user=section_editor)
        == f"Revision is {days_past} days late. Pls consider reminding author"
    )
    assert (
        attention_condition_ignoring_unread(article=article, user=eo)
        == f"Revision is {days_past} days late. Pls consider reminding author"
    )


@pytest.mark.django_db
def test_author_technicalrevision_is_late(
    assigned_article: Article,
    fake_request: HttpRequest,
):
    """Test attention conditions when author _technical_ revision is late.

    Author: revision request is past due date
    Editor: revision request is past due date _and_ last reminder has been sent yesterday
    EO: revision request is past due date _and_ last reminder has been sent two days ago
    """
    decision = ArticleWorkflow.Decisions.TECHNICAL_REVISION

    # just some alias
    article = assigned_article
    workflow = article.articleworkflow

    # sanity check: starting clean (no revision requests)
    assert not EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_completed__isnull=True,
        type=decision,
    ).exists()

    author = article.correspondence_author
    section_editor = WjsEditorAssignment.objects.get_current(article).editor
    eo = get_eo_user(article)

    days_past = 5
    expected = localtime(now() + timezone.timedelta(days=-days_past))  # note the "-": the author is late!
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": expected,
    }
    editor_decision = HandleDecision(
        workflow=workflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    ).run()
    revision_request = editor_decision.revision_request
    article.refresh_from_db()
    workflow.refresh_from_db()

    assert workflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED

    # sanity check: we have unsent reminders
    all_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(revision_request),
        object_id=revision_request.id,
        disabled=False,
    )
    reminders = all_reminders.filter(
        date_sent__isnull=True,
    )
    assert reminders.exists()
    assert all_reminders.count() == reminders.count()

    expected = expected.date()

    # author has a.c., but editor and eo don't, because reminders are not yet sent
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == "Editor allowed metadata update. Please take action"
    )
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent today, same a before
    reminders.update(date_sent=now())
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == "Editor allowed metadata update. Please take action"
    )
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent yesterday, same as before
    all_reminders.update(date_sent=now() - timezone.timedelta(1))
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == "Editor allowed metadata update. Please take action"
    )
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent more than 1 day ago, also editor has a.c.
    all_reminders.update(date_sent=now() - timezone.timedelta(2))
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == "Editor allowed metadata update. Please take action"
    )
    assert (
        attention_condition_ignoring_unread(article=article, user=section_editor) == "Author has not updated metadata"
    )
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    # all reminders sent more than two days ago, even EO has a.c.
    all_reminders.update(date_sent=now() - timezone.timedelta(3))
    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=author)
        == "Editor allowed metadata update. Please take action"
    )
    assert (
        attention_condition_ignoring_unread(article=article, user=section_editor) == "Author has not updated metadata"
    )
    assert attention_condition_ignoring_unread(article=article, user=eo) == "Author has not updated metadata"


@pytest.mark.django_db
def test_author_technicalrevision_is_late_with_revision(
    editor_revision: EditorRevisionRequest,
    fake_request: HttpRequest,
):
    """
    Test attention conditions when author _technical_ revision is late after a major revision.

    See specs#1466.
    """
    # just some alias
    article = editor_revision.article
    workflow = article.articleworkflow
    author = article.correspondence_author
    section_editor = WjsEditorAssignment.objects.get_current(article).editor

    AuthorHandleRevisionObsolete(
        revision=editor_revision,
        form_data={"author_noe": "any"},
        user=author,
        request=fake_request,
    ).run()

    days_past = 5
    expected = localtime(now() + timezone.timedelta(days=-days_past))  # note the "-": the author is late!
    form_data = {
        "decision": ArticleWorkflow.Decisions.TECHNICAL_REVISION,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": expected,
    }
    HandleDecision(
        workflow=workflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    ).run()

    # This is the pesky condition that we are testing
    conditions.author_revision_is_late_all_reminders_sent(
        article,
        late_after_days=1,
    )
    # This is here as reminder/documentation
    conditions.author_technicalrevision_is_late_all_reminders_sent(
        article,
        late_after_days=1,
    )


@pytest.mark.django_db
def test_author_appeal_is_late(
    under_appeal_article: Article,
    fake_request: HttpRequest,
):
    """Test attention conditions when author is late in submitting an appeal."""
    # just some alias
    article = under_appeal_article
    workflow = article.articleworkflow

    assert workflow.state == ArticleWorkflow.ReviewStates.UNDER_APPEAL

    # get the open-appeal revision request
    openappeal_err = EditorRevisionRequest.objects.get(
        article_id=article.id,
        date_completed__isnull=True,
        type=ArticleWorkflow.Decisions.OPEN_APPEAL,
    )

    author = article.correspondence_author
    eo = get_eo_user(article)
    section_editor = openappeal_err.editor
    assert section_editor == eo

    days_past = 5
    expected = now() + timezone.timedelta(days=-days_past)  # note the "-": the author is late!
    openappeal_err.date_due = expected
    openappeal_err.save()
    attention_conditions_rebuild(article)

    state_cls = getattr(states, workflow.state)
    expected = expected.date()

    # author's attention condition is always active in this state and reports a simple message
    assert state_cls.article_requires_attention(article=article, user=author) == "Appeal to submit"
    # if EO visits "my editor pages" he sees the paper under appeal with an attention condition
    assert (
        state_cls.article_requires_attention(article=article, user=section_editor)
        == f"Appeal is {days_past} days late. Withdraw?"
    )
    assert (
        state_cls.article_requires_attention(article=article, user=eo) == f"Appeal is {days_past} days late. Withdraw?"
    )


@pytest.mark.django_db
def test_author_proofing_is_late(
    stage_proofing_article: Article,
    fake_request: HttpRequest,
):
    """Test attention conditions when author is late in submitting proofs (during production)."""
    # just some alias
    article = stage_proofing_article
    workflow = article.articleworkflow

    assert workflow.state == ArticleWorkflow.ReviewStates.PROOFREADING

    # get the proofing request (easy because the fixture generates only one)
    assignment = GalleyProofing.objects.get(
        round__article=article,
        proofreader=article.correspondence_author,
    )

    author = article.correspondence_author
    eo = get_eo_user(article)
    typesetter = assignment.round.typesettingassignment.typesetter

    days_past = 5
    expected = now() + timezone.timedelta(days=-days_past)  # note the "-": the author is late!
    assignment.due = expected
    assignment.save()
    attention_conditions_rebuild(article)

    state_cls = getattr(states, workflow.state)

    assert state_cls.article_requires_attention(article=article, user=author) == ""
    assert state_cls.article_requires_attention(article=article, user=typesetter) == ""
    due = timezone.localtime(assignment.due).date()
    assert (
        state_cls.article_requires_attention(article=article, user=eo)
        == f"Proofing is late by {(timezone.localdate() - due).days} days."
        f" Was expected by {due.strftime('%F')}."
        " Please contact the author."
    )


@pytest.mark.django_db
def test_needs_assignment(assigned_article: Article, director: JCOMProfile):
    """Test that the editor and director have an a.c. for papers that need review assignments."""
    # just some alias
    article = assigned_article
    workflow = article.articleworkflow

    author = article.correspondence_author
    eo = get_eo_user(article)
    editor_assignment = WjsEditorAssignment.objects.get_current(article)
    section_editor = editor_assignment.editor

    # sanity check: state, no review assignments and reminders
    assert workflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert not WorkflowReviewAssignment.objects.filter(article=article).exists()
    all_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(editor_assignment),
        object_id=editor_assignment.id,
        disabled=False,
    )
    reminders = all_reminders.filter(
        date_sent__isnull=True,
    )
    assert reminders.exists()
    assert all_reminders.count() == reminders.count()

    state_cls = getattr(states, workflow.state)

    # editor has a.c. but director doesn't, because reminders are not yet sent
    attention_conditions_rebuild(article)
    assert state_cls.article_requires_attention(article=article, user=author) == ""
    assert (
        state_cls.article_requires_attention(article=article, user=section_editor)
        == "Review process should start/restart"
    )
    assert state_cls.article_requires_attention(article=article, user=eo) == ""
    assert state_cls.article_requires_attention(article=article, user=director) == ""

    # all reminders sent today, a.c. for editor
    reminders_list = list(reminders)
    for reminder in reminders_list:
        reminder.date_sent = timezone.now()
        reminder.save()
    attention_conditions_rebuild(article)

    assert state_cls.article_requires_attention(article=article, user=author) == ""
    assert (
        state_cls.article_requires_attention(article=article, user=section_editor)
        == "Review process should start/restart"
    )

    # all reminders sent 5 days ago, a.c. for director and EO
    for reminder in reminders_list:
        reminder.date_sent = timezone.now() - datetime.timedelta(days=5)
        reminder.save()
    attention_conditions_rebuild(article)

    assert state_cls.article_requires_attention(article=article, user=eo) == "Review process not yet started/restarted"
    assert (
        state_cls.article_requires_attention(article=article, user=director)
        == "Review process not yet started/restarted"
    )


@pytest.mark.django_db
def test_reviewer_is_late(
    assigned_article: Article,
    reviewer: JCOMProfile,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
):
    """Test a.c. for reviewer wrt accept/decline and report."""
    # just some alias
    article = assigned_article
    workflow = article.articleworkflow
    eo = get_eo_user(article)

    editor_assignment = WjsEditorAssignment.objects.get_current(article)
    section_editor = editor_assignment.editor

    assert not WorkflowReviewAssignment.objects.filter(article=article, reviewer=reviewer).exists()

    fake_request.user = section_editor
    assignment = AssignToReviewer(
        workflow=workflow,
        reviewer=reviewer.janeway_account,
        editor=section_editor,
        form_data={
            "acceptance_due_date": (localtime(timezone.now() + timezone.timedelta(1))).strftime("%Y-%m-%d"),
            "message": "random message",
            "author_note_visible": False,
        },
        request=fake_request,
    ).run()

    assert assignment.date_accepted is None
    assert assignment.date_due > timezone.localtime(timezone.now()).date()

    attention_conditions_rebuild(article)
    assert attention_condition_ignoring_unread(article=article, user=reviewer) == ""

    # accept/decline overdue
    assignment.date_due = localtime(timezone.now()).date() - timezone.timedelta(days=1)
    assignment.save()
    attention_conditions_rebuild(article)
    assert attention_condition_ignoring_unread(article=article, user=reviewer) == "Invite to be accepted/declined"

    all_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
        disabled=False,
    )
    reminders = all_reminders.filter(
        date_sent__isnull=True,
    )
    assert reminders.exists()
    assert all_reminders.count() == reminders.count()

    reminders_list = list(reminders)
    for reminder in reminders_list:
        reminder.date_sent = localtime(timezone.now()).date() - timezone.timedelta(days=3)
        reminder.save()

    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=section_editor)
        == "Reviewer has not yet answered the invitation"
    )
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""

    for reminder in reminders_list:
        reminder.date_sent = timezone.now() - datetime.timedelta(days=10)
        reminder.save()

    attention_conditions_rebuild(article)
    assert (
        attention_condition_ignoring_unread(article=article, user=eo) == "Reviewer has not yet answered the invitation"
    )
    # report overdue
    EvaluateReview(
        assignment=assignment,
        reviewer=reviewer.janeway_account,
        editor=section_editor,
        form_data={
            "reviewer_decision": "1",  # "1" means "accept"
            "additional_comments": "Additional comments",
            "date_due": localtime(timezone.now()).date() - timezone.timedelta(days=1),
        },
        request=fake_request,
        token="",
    ).run()
    attention_conditions_rebuild(article)
    assert attention_condition_ignoring_unread(article=article, user=reviewer) == "Review is overdue"

    reminders = all_reminders.filter(
        date_sent__isnull=True,
    )
    assert reminders.exists()
    assert all_reminders.count() == reminders.count()

    reminders_list = list(reminders)
    for reminder in reminders_list:
        reminder.date_sent = localtime(timezone.now()).date() - timezone.timedelta(days=3)
        reminder.save()

    attention_conditions_rebuild(article)
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == "Reviewer is late"
    # EO has no reviewer-related a.c. yet, but they do have unread messages, because the message
    # "reviewer accepted invite" from reviewer to editor is not marked "read-by-eo"
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""
    assert conditions.has_unread_message(article, recipient=eo) == "You have unread messages"

    for reminder in reminders_list:
        reminder.date_sent = timezone.now() - datetime.timedelta(days=10)
        reminder.save()

    attention_conditions_rebuild(article)
    assert attention_condition_ignoring_unread(article=article, user=eo) == "Reviewer is late"

    form_data = {
        "date_due": assignment.date_due + datetime.timedelta(days=3),
    }
    service = PostponeReviewerDueDate(
        assignment=assignment,
        editor=assignment.editor,
        user=assignment.editor,
        form_data=form_data,
        request=fake_request,
        original_due_date=assignment.date_due,
    )
    service.run()
    Message.objects.update(read_by_eo=True)
    MessageRecipients.objects.update(read=True)
    attention_conditions_rebuild(article)
    assert attention_condition_ignoring_unread(article=article, user=eo) == ""
    assert attention_condition_ignoring_unread(article=article, user=section_editor) == ""


@pytest.mark.django_db
def test_editor_assignment_after_deassignment_is_late(
    assigned_article: Article,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
):
    """
    Attention condition message when a past editor exists starts from the end of the previous editor assignment.
    """
    assigned_article.date_submitted = now() - timedelta(days=10)
    assigned_article.save()
    editor_assignment = WjsEditorAssignment.objects.get_current(assigned_article)
    section_editor = editor_assignment.editor

    with freezegun.freeze_time(now() - timedelta(days=5)):
        form_data = {"decline_reason": "something"}
        service = HandleEditorDeclinesAssignment(
            assignment=editor_assignment,
            editor=section_editor,
            form_data=form_data,
            request=fake_request,
        )
        service.run()

    attention_conditions_rebuild(assigned_article)
    message = EditorToBeSelected.article_requires_eo_attention(assigned_article)
    assert "5 days" in message


@pytest.mark.django_db
def test_editor_is_late(
    assigned_article: Article,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
    eo_user: JCOMProfile,
):
    """
    Attention condition message when editor has not selected a reviewer.
    """
    assigned_article.date_submitted = now() - timedelta(days=20)
    assigned_article.save()
    assignment = WjsEditorAssignment.objects.get_current(assigned_article)

    all_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
        disabled=False,
    )
    for reminder in all_reminders:
        reminder.date_sent = timezone.now() - datetime.timedelta(days=5)
        reminder.save()

    attention_conditions_rebuild(assigned_article)
    message = EditorSelected.article_requires_eo_attention(assigned_article, eo_user)
    assert message == "Review process not yet started/restarted"


@pytest.mark.django_db
def test_editor_first_assignment_is_late(
    submitted_article: Article,
    review_form: review_models.ReviewForm,
    eo_user: JCOMProfile,
):
    """
    Attention condition message when no (present or past) editor exists starts from the submission date.
    """
    submitted_article.date_submitted = now() - timedelta(days=10)
    submitted_article.save()
    submitted_article.articleworkflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    submitted_article.articleworkflow.save()

    attention_conditions_rebuild(submitted_article)
    message = EditorToBeSelected.article_requires_eo_attention(submitted_article)
    assert "10 days" in message


# ---------------------------------------------------------------------------
# HAS_UNREAD_MESSAGE: the materialized AC of unread messages
# ---------------------------------------------------------------------------


def _unread_message_acs(article: Article, user: JCOMProfile):
    """Return the HAS_UNREAD_MESSAGE attention conditions of a user for an article (any status)."""
    return AttentionCondition.objects.filter(
        article=article,
        user=user,
        code=ac_service.HAS_UNREAD_MESSAGE,
    )


def _send_message(article: Article, actor: JCOMProfile, recipient: JCOMProfile) -> Message:
    """Create a message from actor to recipient, the way the business logic does."""
    return communication_utils.log_operation(
        article=article,
        message_subject="Subject",
        message_body="Body",
        actor=actor,
        recipients=[recipient],
    )


def _flag_message(message: Message, recipient: JCOMProfile, *, read: bool) -> None:
    """Flag a message as read/unread for one recipient, the way the toggle view does."""
    instance = MessageRecipients.objects.get(message=message, recipient=recipient)
    form = ToggleMessageReadForm(data={"read": "on"} if read else {}, instance=instance)
    assert form.is_valid(), f"Unexpected form errors: {form.errors}"
    form.save()


@pytest.mark.django_db
def test_new_message_creates_unread_message_ac(assigned_article: Article, normal_user: JCOMProfile):
    """The recipient of a new message gets one HAS_UNREAD_MESSAGE AC (and one only)."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    actor = normal_user.janeway_account
    # Drop the fixture's own messages/ACs, so that we look only at what we create here
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    _send_message(article, actor, editor)

    acs = _unread_message_acs(article, editor)
    assert acs.count() == 1, "The recipient of a new message should have one HAS_UNREAD_MESSAGE AC"
    assert acs.get().status == AttentionCondition.Status.ACTIVE, "The AC of a new message should be active"
    assert not _unread_message_acs(article, actor).exists(), "The actor of a message has nothing to read"

    # A second message does not add a second AC: one per (article, user) is enough
    _send_message(article, actor, editor)
    assert _unread_message_acs(article, editor).count() == 1, "A second message should not create a second AC"
    assert _unread_message_acs(article, editor).get().status == AttentionCondition.Status.ACTIVE


@pytest.mark.django_db
def test_unread_message_ac_is_resolved_only_when_nothing_is_left_unread(
    assigned_article: Article,
    normal_user: JCOMProfile,
):
    """The AC is resolved when the recipient has no other unread message, and comes back if flagged unread."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    actor = normal_user.janeway_account
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    m1 = _send_message(article, actor, editor)
    m2 = _send_message(article, actor, editor)
    assert _unread_message_acs(article, editor).get().status == AttentionCondition.Status.ACTIVE

    _flag_message(m1, editor, read=True)
    assert (
        _unread_message_acs(article, editor).get().status == AttentionCondition.Status.ACTIVE
    ), "The AC should survive: one message is still unread"

    _flag_message(m2, editor, read=True)
    assert (
        _unread_message_acs(article, editor).get().status == AttentionCondition.Status.RESOLVED
    ), "The AC should be resolved: no message is left unread"

    _flag_message(m2, editor, read=False)
    assert (
        _unread_message_acs(article, editor).get().status == AttentionCondition.Status.ACTIVE
    ), "The AC should come back when a message is flagged as unread again"


def _create_eo_human(create_jcom_user: Callable, eo_group: Group, journal: Journal) -> JCOMProfile:
    """Create an EO person: a member of the EO group, enrolled in the journal."""
    eo_human = create_jcom_user("eo_human")
    eo_human.groups.add(eo_group)
    eo_human.add_account_role(constants.SECTION_EDITOR_ROLE, journal)
    return eo_human


def _displayed_attention_condition(article: Article, user: JCOMProfile) -> str:
    """Return the AC that the given user sees for the article, through the display path."""
    return getattr(states, article.articleworkflow.state).article_requires_attention(article=article, user=user)


def _flag_message_read_by_eo(message: Message, *, read: bool) -> None:
    """Flag a message as read/unread by EO, the way the toggle view does."""
    form = ToggleMessageReadByEOForm(data={"read_by_eo": "on"} if read else {}, instance=message)
    assert form.is_valid(), f"Unexpected form errors: {form.errors}"
    form.save()


@pytest.mark.django_db
def test_new_message_creates_unread_message_ac_for_eo(
    assigned_article: Article,
    eo_user: JCOMProfile,
    normal_user: JCOMProfile,
    create_jcom_user: Callable,
    eo_group: Group,
    journal: Journal,
):
    """The editorial office gets one AC, on the EO system user, and every EO person sees it."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    eo_system_user = eo_user.janeway_account
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    message = communication_utils.log_operation(
        article=article,
        message_subject="Subject",
        message_body="Body",
        actor=normal_user.janeway_account,
        recipients=[editor],
        flag_as_read_by_eo=False,
    )
    assert not message.read_by_eo

    # One AC only, on the EO system user: it belongs to the office, not to its members
    acs = _unread_message_acs(article, eo_system_user)
    assert acs.count() == 1, "The EO system user should have one HAS_UNREAD_MESSAGE AC"
    assert acs.get().status == AttentionCondition.Status.ACTIVE, "The EO system user's AC should be active"
    assert not _unread_message_acs(article, eo_human.janeway_account).exists(), "EO people share the office's AC"

    # ... and every EO person sees it
    for eo in (eo_system_user, eo_human.janeway_account):
        assert (
            _displayed_attention_condition(article, eo) == "You have unread messages"
        ), f"{eo} should see the editorial office's AC"

    # Flagging the message as read-by-eo clears it for all of EO
    _flag_message_read_by_eo(message, read=True)
    assert (
        _unread_message_acs(article, eo_system_user).get().status == AttentionCondition.Status.RESOLVED
    ), "The office's AC should be resolved once the message is read by EO"
    for eo in (eo_system_user, eo_human.janeway_account):
        assert _displayed_attention_condition(article, eo) == "", f"{eo} should see no unread-messages AC any more"

    # ... and it comes back if the message is flagged as unread again
    _flag_message_read_by_eo(message, read=False)
    assert (
        _unread_message_acs(article, eo_system_user).get().status == AttentionCondition.Status.ACTIVE
    ), "The office's AC should come back when the message is flagged as unread by EO"
    for eo in (eo_system_user, eo_human.janeway_account):
        assert _displayed_attention_condition(article, eo) == "You have unread messages", f"{eo} should see it again"


@pytest.mark.django_db
def test_read_by_eo_clears_the_ac_of_an_eo_person_who_is_also_a_recipient(
    assigned_article: Article,
    eo_user: JCOMProfile,  # noqa: ARG001
    normal_user: JCOMProfile,
    create_jcom_user: Callable,
    eo_group: Group,
    journal: Journal,
):
    """An EO person reads through the office's AC: read-by-eo clears it even if their own row is unread."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    message = communication_utils.log_operation(
        article=article,
        message_subject="Subject",
        message_body="Body",
        actor=normal_user.janeway_account,
        recipients=[eo_human.janeway_account],
        flag_as_read_by_eo=False,
    )
    assert (
        MessageRecipients.objects.get(message=message, recipient=eo_human.janeway_account).read is False
    ), "The message is unread for this EO person"
    assert _displayed_attention_condition(article, eo_human.janeway_account) == "You have unread messages"
    assert not _unread_message_acs(article, eo_human.janeway_account).exists(), "EO people have no personal AC"

    _flag_message_read_by_eo(message, read=True)

    assert (
        MessageRecipients.objects.get(message=message, recipient=eo_human.janeway_account).read is False
    ), "Their own row is still unread..."
    assert (
        _displayed_attention_condition(article, eo_human.janeway_account) == ""
    ), "...but read-by-eo clears the AC for them too"


@pytest.mark.django_db
def test_populate_resolves_a_personal_unread_message_ac_of_an_eo_person(
    assigned_article: Article,
    eo_user: JCOMProfile,  # noqa: ARG001
    normal_user: JCOMProfile,
    create_jcom_user: Callable,
    eo_group: Group,
    journal: Journal,
):
    """EO people share the office's AC: a personal leftover of theirs is resolved by the populate command."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()
    # A personal AC as older versions used to write it for each EO person
    ac_service.upsert_ac(article, eo_human.janeway_account, ac_service.HAS_UNREAD_MESSAGE, "You have unread messages")

    call_command("populate_attention_conditions", verbosity=0)

    assert (
        _unread_message_acs(article, eo_human.janeway_account).get().status == AttentionCondition.Status.RESOLVED
    ), "The personal AC of an EO person should be resolved: they share the office's one"


@pytest.mark.django_db
def test_eo_unread_message_ac_is_resolved_only_when_nothing_is_left_unread(
    assigned_article: Article,
    eo_user: JCOMProfile,
    normal_user: JCOMProfile,
):
    """The EO AC survives as long as one message of the article is not flagged as read-by-eo."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    eo = eo_user.janeway_account
    actor = normal_user.janeway_account
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    messages = [
        communication_utils.log_operation(
            article=article,
            message_subject=f"Subject {i}",
            message_body="Body",
            actor=actor,
            recipients=[editor],
            flag_as_read_by_eo=False,
        )
        for i in (1, 2)
    ]
    assert _unread_message_acs(article, eo).get().status == AttentionCondition.Status.ACTIVE

    _flag_message_read_by_eo(messages[0], read=True)
    assert (
        _unread_message_acs(article, eo).get().status == AttentionCondition.Status.ACTIVE
    ), "The AC should survive: one message is still to be read by EO"

    _flag_message_read_by_eo(messages[1], read=True)
    assert (
        _unread_message_acs(article, eo).get().status == AttentionCondition.Status.RESOLVED
    ), "The AC should be resolved: EO has read everything"


@pytest.mark.django_db
def test_flagging_a_message_read_preserves_the_other_acs(
    client: Client,
    assigned_article: Article,
    reviewer: JCOMProfile,
    normal_user: JCOMProfile,
    fake_request: HttpRequest,
    review_form: ReviewForm,  # noqa: ARG001
):
    """Flagging a message as read should not resolve the other attention conditions of the article.

    The toggle-read view re-evaluates the ACs of the article: it must do so for the FSM state
    (ArticleWorkflow.state), not for the computed one (state_value). With the computed state, no AC
    code matches the state and every time-based AC is resolved as if it were stale.
    """
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor

    # A reviewer that does not answer the invitation: this is the editor's "reviewer is late" AC
    fake_request.user = editor
    assignment = AssignToReviewer(
        workflow=article.articleworkflow,
        reviewer=reviewer.janeway_account,
        editor=editor,
        form_data={
            "acceptance_due_date": localtime(timezone.now() + timezone.timedelta(1)).strftime("%Y-%m-%d"),
            "message": "random message",
            "author_note_visible": False,
        },
        request=fake_request,
    ).run()
    assignment.date_due = localtime(timezone.now()).date() - timezone.timedelta(days=1)
    assignment.save()
    for reminder in Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
    ):
        reminder.date_sent = localtime(timezone.now()).date() - timezone.timedelta(days=3)
        reminder.save()
    attention_conditions_rebuild(article)
    reviewer_late_ac = AttentionCondition.objects.get(article=article, user=editor, code=ac_service.REVIEWER_LATE)
    assert reviewer_late_ac.status == AttentionCondition.Status.ACTIVE, "The reviewer-is-late AC should be active"

    # Drop the messages of the setup above, so that the editor has only one message to read
    Message.objects.all().delete()
    _unread_message_acs(article, editor).delete()
    message = _send_message(article, normal_user.janeway_account, editor)
    recipient_row = MessageRecipients.objects.get(message=message, recipient=editor)

    client.force_login(editor)
    response = client.post(
        reverse("wjs_message_toggle_read", args=(message.pk, editor.pk)),
        data={f"toggle-{recipient_row.pk}-read": "on"},
    )
    assert response.status_code == 200

    reviewer_late_ac.refresh_from_db()
    assert (
        reviewer_late_ac.status == AttentionCondition.Status.ACTIVE
    ), "Flagging a message as read should not resolve the reviewer-is-late AC"
    assert (
        _unread_message_acs(article, editor).get().status == AttentionCondition.Status.RESOLVED
    ), "The editor has read their only message: the unread-messages AC should be resolved"


@pytest.mark.django_db
def test_populate_covers_unread_messages_in_any_state_for_any_recipient(
    assigned_article: Article,
    normal_user: JCOMProfile,
    eo_user: JCOMProfile,
):
    """The populate command heals the unread-message AC where the per-state evaluator cannot see it.

    I.e. in a state with no AC of its own (here: ReadyForTypesetter) and for a recipient that holds no role
    on the article (here: normal_user). The daily rebuild, on the contrary, leaves this AC alone:
    it is event-driven, and a drift should stay visible.
    """
    article = assigned_article
    workflow = article.articleworkflow
    workflow.state = ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
    workflow.save()
    assert workflow.state not in ACStateEvaluator.STATE_AC_MAP, "This state should have no AC of its own"
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    # A message to somebody with no role on the article: the event path creates the AC...
    message = _send_message(article, eo_user.janeway_account, normal_user.janeway_account)
    assert _unread_message_acs(article, normal_user.janeway_account).count() == 1

    # ... the daily rebuild does not bring it back if it goes missing ...
    AttentionCondition.objects.all().delete()
    call_command("rebuild_attention_conditions", verbosity=0)
    assert not _unread_message_acs(
        article, normal_user.janeway_account
    ).exists(), "The daily rebuild should leave the unread-message AC alone"

    # ... but the populate command does (e.g. after messages created by the import)
    call_command("populate_attention_conditions", verbosity=0)
    acs = _unread_message_acs(article, normal_user.janeway_account)
    assert acs.count() == 1, "populate should create the AC whatever the state and the role"
    assert acs.get().status == AttentionCondition.Status.ACTIVE

    # populate also resolves an AC left behind by a message that is gone
    message.delete()
    call_command("populate_attention_conditions", verbosity=0)
    assert (
        _unread_message_acs(article, normal_user.janeway_account).get().status == AttentionCondition.Status.RESOLVED
    ), "populate should resolve an AC whose messages are gone"


@pytest.mark.django_db
def test_attention_conditions_page_is_for_eo_only(
    client: Client,
    assigned_article: Article,
    eo_user: JCOMProfile,
    normal_user: JCOMProfile,
    create_jcom_user: Callable,
    eo_group: Group,
    journal: Journal,
):
    """The page listing all the ACs of an article is available to EO, and to EO only."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    url = reverse("wjs-article-attention-conditions", args=(article.articleworkflow.pk,))

    for forbidden_user in (editor, normal_user.janeway_account, article.correspondence_author):
        client.force_login(forbidden_user)
        assert client.get(url).status_code == 403, f"{forbidden_user} should not see the attention conditions"

    client.force_login(eo_human.janeway_account)
    assert client.get(url).status_code == 200, "EO should see the attention conditions"


@pytest.mark.django_db
def test_attention_conditions_page_groups_per_user_and_orders_per_status(
    client: Client,
    assigned_article: Article,
    normal_user: JCOMProfile,
    create_jcom_user: Callable,
    eo_group: Group,
    journal: Journal,
):
    """The page shows the ACs of every user, active ones first and then by priority."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    author = article.correspondence_author
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    AttentionCondition.objects.all().delete()
    # For the editor: one resolved AC and two active ones, the second more urgent than the first
    resolved = ac_service.upsert_ac(article, editor, ac_service.REVIEWS_COMPLETED, "Reviews completed", priority=20)
    ac_service.resolve_ac(article, editor, ac_service.REVIEWS_COMPLETED)
    less_urgent = ac_service.upsert_ac(article, editor, ac_service.NEEDS_ASSIGNMENT, "Needs assignment", priority=20)
    more_urgent = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late", priority=10)
    # ... a dismissed one, more urgent than all the others, to check that the status comes before the priority
    dismissed = ac_service.upsert_ac(article, editor, ac_service.EDITOR_REVIEW_OVERDUE, "Review overdue", priority=5)
    AttentionCondition.objects.filter(pk=dismissed.pk).update(status=AttentionCondition.Status.DISMISSED)
    # ... and one for the author, to check the grouping
    author_ac = ac_service.upsert_ac(article, author, ac_service.AUTHOR_REVISION_LATE, "Revision is late", priority=10)

    client.force_login(eo_human.janeway_account)
    response = client.get(reverse("wjs-article-attention-conditions", args=(article.articleworkflow.pk,)))
    assert response.status_code == 200

    groups = dict(response.context["attention_conditions_per_user"])
    assert set(groups) == {editor, author}, "The ACs should be grouped per user"
    assert groups[author] == [author_ac], "The author's group should hold the author's AC"
    assert groups[editor] == [
        more_urgent,
        less_urgent,
        dismissed,
        resolved,
    ], "Active ACs come first, most urgent first, then dismissed ones, and resolved ones last"


@pytest.mark.django_db
def test_displayable_and_dismissed_querysets(assigned_article: Article):
    """dismissed() returns the dismissed ACs, displayable() the active and the dismissed ones."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    AttentionCondition.objects.all().delete()
    active = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    dismissed = ac_service.upsert_ac(article, editor, ac_service.NEEDS_ASSIGNMENT, "Needs assignment")
    AttentionCondition.objects.filter(pk=dismissed.pk).update(status=AttentionCondition.Status.DISMISSED)
    ac_service.upsert_ac(article, editor, ac_service.REVIEWS_COMPLETED, "Reviews completed")
    ac_service.resolve_ac(article, editor, ac_service.REVIEWS_COMPLETED)

    assert set(AttentionCondition.objects.dismissed()) == {dismissed}, "dismissed() should return only DISMISSED rows"
    assert set(AttentionCondition.objects.displayable()) == {
        active,
        dismissed,
    }, "displayable() should return ACTIVE and DISMISSED rows"
    assert set(AttentionCondition.objects.for_articles([article.pk]).displayable()) == {
        active,
        dismissed,
    }, "for_articles() should keep the ACs of the given articles"
    assert not AttentionCondition.objects.for_articles(
        [article.pk + 1000]
    ).exists(), "for_articles() should drop the ACs of other articles"


@pytest.mark.django_db
def test_unread_message_ac_priority_is_low_for_users_and_high_for_eo(
    assigned_article: Article,
    eo_user: JCOMProfile,
    normal_user: JCOMProfile,
    create_jcom_user: Callable,
    eo_group: Group,
    journal: Journal,
):
    """Unread messages come last for the people working on the paper, and first for the editorial office."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    eo_system_user = eo_user.janeway_account
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    Message.objects.all().delete()
    AttentionCondition.objects.all().delete()

    # Everybody has something to read...
    _send_message(article, normal_user.janeway_account, editor)
    # ... and something the workflow expects of them
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late", priority=10)
    ac_service.upsert_ac(article, eo_system_user, ac_service.EDITOR_IS_LATE, "Editor is late", priority=10)

    assert (
        _unread_message_acs(article, editor).get().priority == ac_service.HAS_UNREAD_MESSAGE_PRIORITY
    ), "The editor's unread-messages AC should have the lowest priority"
    assert (
        _unread_message_acs(article, eo_system_user).get().priority == ac_service.HAS_UNREAD_MESSAGE_PRIORITY_FOR_EO
    ), "The editorial office's unread-messages AC should have the highest priority"

    assert (
        _displayed_attention_condition(article, editor) == "Reviewer is late"
    ), "What the workflow expects comes first for the editor"
    assert (
        _displayed_attention_condition(article, eo_human.janeway_account) == "You have unread messages"
    ), "Messages come first for EO"


# TODO: write test for exclusions of both authors and reviewers


@pytest.mark.django_db
def test_postpone_reviewer_due_date_clears_ac_immediately(
    assigned_article: Article,
    reviewer: JCOMProfile,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
):
    """Postponing a reviewer's due date immediately resolves reviewer-late ACs.

    This test verifies that PostponeReviewerDueDate.run() resolves the
    time-based reviewer ACs without needing a subsequent
    attention_conditions_rebuild() call (the daily cron).
    """
    from plugins.wjs_review import ac_service

    article = assigned_article
    workflow = article.articleworkflow

    editor_assignment = WjsEditorAssignment.objects.get_current(article)
    section_editor = editor_assignment.editor

    # 1. Assign a reviewer.
    fake_request.user = section_editor
    assignment = AssignToReviewer(
        workflow=workflow,
        reviewer=reviewer.janeway_account,
        editor=section_editor,
        form_data={
            "acceptance_due_date": (localtime(timezone.now() + timezone.timedelta(1))).strftime("%Y-%m-%d"),
            "message": "random message",
            "author_note_visible": False,
        },
        request=fake_request,
    ).run()

    # 2. Make the assignment overdue and send reminders far in the past so
    #    that REVIEWER_LATE and REVIEWER_LATE_ESCALATED fire.
    assignment.date_due = localtime(timezone.now()).date() - timezone.timedelta(days=1)
    assignment.save()

    all_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
        disabled=False,
    )
    for reminder in all_reminders:
        reminder.date_sent = timezone.now() - datetime.timedelta(days=10)
        reminder.save()

    # 3. Accept the review and set an overdue report due date so that
    #    REVIEWER_REPORT_OVERDUE also fires.
    EvaluateReview(
        assignment=assignment,
        reviewer=reviewer.janeway_account,
        editor=section_editor,
        form_data={
            "reviewer_decision": "1",  # "1" means "accept"
            "additional_comments": "Additional comments",
            "date_due": localtime(timezone.now()).date() - timezone.timedelta(days=1),
        },
        request=fake_request,
        token="",
    ).run()

    # Clear messages so they don't interfere with ACs.
    Message.objects.update(read_by_eo=True)
    MessageRecipients.objects.update(read=True)

    # 4. Send the new report reminders far in the past so that
    #    REVIEWER_LATE and REVIEWER_LATE_ESCALATED also fire.
    report_reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
        disabled=False,
        date_sent__isnull=True,
    )
    for reminder in report_reminders:
        reminder.date_sent = timezone.now() - datetime.timedelta(days=10)
        reminder.save()

    # 5. Materialise the ACs via the daily rebuild.
    attention_conditions_rebuild(article)

    # 6. Sanity-check: the reviewer-late ACs are ACTIVE.
    late_codes = [
        ac_service.REVIEWER_LATE,
        ac_service.REVIEWER_LATE_ESCALATED,
        ac_service.REVIEWER_REPORT_OVERDUE,
    ]
    active_acs = AttentionCondition.objects.filter(
        article=article,
        code__in=late_codes,
        status=AttentionCondition.Status.ACTIVE,
    )
    assert active_acs.exists(), "Expected reviewer-late ACs to be ACTIVE before postponement"
    # Capture the count as a plain int before the postponement, otherwise the
    # lazy queryset would re-query the DB after run() resolves the ACs.
    active_count = active_acs.count()

    # 7. Postpone the due date to the future.
    assignment.refresh_from_db()
    PostponeReviewerDueDate(
        assignment=assignment,
        editor=assignment.editor,
        user=assignment.editor,
        form_data={"date_due": localtime(timezone.now()).date() + datetime.timedelta(days=7)},
        request=fake_request,
        original_due_date=assignment.date_due,
    ).run()

    # 8. WITHOUT calling attention_conditions_rebuild(), verify that the
    #    late ACs have been resolved immediately by run().
    resolved_acs = AttentionCondition.objects.filter(
        article=article,
        code__in=late_codes,
        status=AttentionCondition.Status.RESOLVED,
    )
    assert resolved_acs.count() == active_count, (
        f"Expected {active_count} reviewer-late ACs to be RESOLVED immediately after postponement, "
        f"got {resolved_acs.count()}"
    )
    # No remaining ACTIVE late ACs.
    assert not AttentionCondition.objects.filter(
        article=article,
        code__in=late_codes,
        status=AttentionCondition.Status.ACTIVE,
    ).exists()


@pytest.mark.django_db
def test_postpone_revision_request_due_date_clears_ac_immediately(
    assigned_article: Article,
    fake_request: HttpRequest,
):
    """Postponing a revision request due date immediately resolves author-late ACs.

    This test verifies that PostponeRevisionRequestDueDate.run() resolves
    the time-based author revision ACs without needing a subsequent
    attention_conditions_rebuild() call (the daily cron).
    """
    from plugins.wjs_review import ac_service

    article = assigned_article
    workflow = article.articleworkflow
    section_editor = WjsEditorAssignment.objects.get_current(article).editor

    # 1. Create a MINOR_REVISION request with a past due date (author is late).
    days_past = 5
    expected = localtime(now() + timezone.timedelta(days=-days_past))
    form_data = {
        "decision": ArticleWorkflow.Decisions.MINOR_REVISION,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": expected,
    }
    editor_decision = HandleDecision(
        workflow=workflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    ).run()
    revision_request = editor_decision.revision_request
    article.refresh_from_db()
    workflow.refresh_from_db()

    # 2. Materialise the ACs via the daily rebuild.
    attention_conditions_rebuild(article)

    # 3. Sanity-check: the AUTHOR_REVISION_LATE AC is ACTIVE.
    late_codes = [ac_service.AUTHOR_REVISION_LATE]
    active_acs = AttentionCondition.objects.filter(
        article=article,
        code__in=late_codes,
        status=AttentionCondition.Status.ACTIVE,
    )
    assert active_acs.exists(), "Expected AUTHOR_REVISION_LATE AC to be ACTIVE before postponement"

    # 4. Postpone the due date to the future.
    revision_request.refresh_from_db()
    PostponeRevisionRequestDueDate(
        revision_request=revision_request,
        form_data={"date_due": localtime(timezone.now()).date() + datetime.timedelta(days=7)},
        request=fake_request,
        original_due_date=revision_request.date_due,
    ).run()

    # 5. WITHOUT calling attention_conditions_rebuild(), verify that the
    #    late AC has been resolved immediately by run().
    assert not AttentionCondition.objects.filter(
        article=article,
        code__in=late_codes,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "Expected AUTHOR_REVISION_LATE AC to be RESOLVED immediately after postponement"


@pytest.mark.django_db
def test_postpone_due_date_keeps_acs_for_other_late_reviewer(
    assigned_article: Article,
    reviewer: JCOMProfile,
    normal_user: JCOMProfile,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
):
    """Postponing one reviewer's due date must not clear ACs that are still true.

    The underlying conditions aggregate over ALL review assignments of the
    round: with two late reviewers, postponing reviewer 1 must NOT resolve
    the editor's REVIEWER_LATE (reviewer 2 is still overdue) nor reviewer
    2's own REVIEWER_INVITATION_PENDING.

    Regression test for https://gitlab.sissamedialab.it/wjs/specs/-/issues/2966
    review Finding 1 (blanket resolve clears ACs that are still true).
    """
    from plugins.wjs_review import ac_service
    from plugins.wjs_review.tests.test_helpers import _create_review_assignment

    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    reviewer2_account = normal_user.janeway_account

    assignment1 = _create_review_assignment(fake_request, reviewer, article)
    assignment2 = _create_review_assignment(fake_request, normal_user, article)

    for assignment in (assignment1, assignment2):
        assignment.date_due = localtime(timezone.now()).date() - datetime.timedelta(days=3)
        assignment.save()
        for reminder in Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(assignment),
            object_id=assignment.id,
            disabled=False,
        ):
            reminder.date_sent = timezone.now() - datetime.timedelta(days=10)
            reminder.save()

    attention_conditions_rebuild(article)

    assert AttentionCondition.objects.filter(
        article=article,
        user=editor,
        code=ac_service.REVIEWER_LATE,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "precondition: editor sees REVIEWER_LATE"
    assert AttentionCondition.objects.filter(
        article=article,
        user=reviewer2_account,
        code=ac_service.REVIEWER_INVITATION_PENDING,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "precondition: reviewer2 sees REVIEWER_INVITATION_PENDING"

    # Postpone reviewer 1's due date to the future.
    assignment1.refresh_from_db()
    PostponeReviewerDueDate(
        assignment=assignment1,
        editor=editor,
        user=editor,
        form_data={"date_due": localtime(timezone.now()).date() + datetime.timedelta(days=7)},
        request=fake_request,
        original_due_date=assignment1.date_due,
    ).run()

    # Reviewer 2 is STILL late: these must still be ACTIVE.
    assert AttentionCondition.objects.filter(
        article=article,
        user=editor,
        code=ac_service.REVIEWER_LATE,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "Editor's REVIEWER_LATE was cleared although reviewer2 is still late"
    assert AttentionCondition.objects.filter(
        article=article,
        user=reviewer2_account,
        code=ac_service.REVIEWER_INVITATION_PENDING,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "Reviewer2's own REVIEWER_INVITATION_PENDING was cleared"

    # Reviewer-late ACs aggregate over all reviewers: as long as reviewer2 is
    # late the condition stays true and the AC is visible to the whole role —
    # including reviewer1, even if their own due date was postponed. This is
    # the intended behaviour and matches the nightly rebuild.


@pytest.mark.django_db
def test_postpone_due_date_clears_editor_review_overdue(
    assigned_article: Article,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
):
    """Postponing the editor-as-reviewer's own due date resolves EDITOR_REVIEW_OVERDUE.

    An editor who self-assigns as reviewer and is late gets the
    EDITOR_REVIEW_OVERDUE condition; postponing their due date must clear
    it immediately (this code is now classified as time-based, see
    issue-2966 review Finding 3).
    """
    from plugins.wjs_review import ac_service

    article = assigned_article
    workflow = article.articleworkflow
    editor = WjsEditorAssignment.objects.get_current(article).editor

    # The editor assigns themselves as reviewer.
    fake_request.user = editor
    assignment = AssignToReviewer(
        workflow=workflow,
        reviewer=editor,
        editor=editor,
        form_data={
            "acceptance_due_date": (localtime(timezone.now() + timezone.timedelta(1))).strftime("%Y-%m-%d"),
            "message": "random message",
            "author_note_visible": False,
        },
        request=fake_request,
    ).run()

    # The editor accepts the assignment so that their report is pending, then
    # the report due date goes in the past -> EDITOR_REVIEW_OVERDUE.
    assignment.date_accepted = timezone.now()
    assignment.date_due = localtime(timezone.now()).date() - datetime.timedelta(days=1)
    assignment.save()

    attention_conditions_rebuild(article)
    assert AttentionCondition.objects.filter(
        article=article,
        user=editor,
        code=ac_service.EDITOR_REVIEW_OVERDUE,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "precondition: editor sees EDITOR_REVIEW_OVERDUE"

    # Postpone the editor's own due date to the future.
    assignment.refresh_from_db()
    PostponeReviewerDueDate(
        assignment=assignment,
        editor=editor,
        user=editor,
        form_data={"date_due": localtime(timezone.now()).date() + datetime.timedelta(days=7)},
        request=fake_request,
        original_due_date=assignment.date_due,
    ).run()

    # WITHOUT calling attention_conditions_rebuild(), the AC must be resolved.
    assert not AttentionCondition.objects.filter(
        article=article,
        user=editor,
        code=ac_service.EDITOR_REVIEW_OVERDUE,
        status=AttentionCondition.Status.ACTIVE,
    ).exists(), "Expected EDITOR_REVIEW_OVERDUE to be RESOLVED immediately after postponement"


@pytest.mark.django_db
def test_appeal_acs_resolved_when_author_submits_appeal(
    under_appeal_article: Article,
    fake_request: HttpRequest,
    normal_user: JCOMProfile,
):
    """Submitting the appeal resolves the UnderAppeal ACs (specs#3174).

    APPEAL_TO_SUBMIT is event-based: nothing else (stale cleanup, nightly
    rebuild) would ever resolve it once the paper left UnderAppeal.
    """
    article = under_appeal_article
    author = article.correspondence_author
    eo = get_eo_user(article)

    # Make APPEAL_LATE active too: the appeal is overdue.
    openappeal_err = EditorRevisionRequest.objects.get(
        article_id=article.id,
        date_completed__isnull=True,
        type=ArticleWorkflow.Decisions.OPEN_APPEAL,
    )
    openappeal_err.date_due = now() - timezone.timedelta(days=5)
    openappeal_err.save()
    attention_conditions_rebuild(article)
    assert AttentionCondition.objects.active().filter(article=article, code=ac_service.APPEAL_TO_SUBMIT).exists()
    assert AttentionCondition.objects.active().filter(article=article, code=ac_service.APPEAL_LATE).exists()

    # A row left for a user who no longer holds the author role (e.g. the
    # correspondence author changed during the appeal) must be resolved too.
    former_author = normal_user.janeway_account
    ac_service.upsert_ac(article, former_author, ac_service.APPEAL_TO_SUBMIT, "Appeal to submit")

    # The author submits the appeal through the wjs_submission revision flow.
    fake_request.user = author
    RevisionStartConfirmView()._init_revision_flow(article_id=article.pk)
    revision_storage = RevisionStorage.objects.get(article=article)
    revision_storage.data.update({"comments_editor": "author_note", "submission_requirements": True})
    revision_storage.save()
    AuthorHandleRevision(request=fake_request, article=article).run()

    article.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert not AttentionCondition.objects.active().filter(article=article, code=ac_service.APPEAL_TO_SUBMIT).exists()
    assert not AttentionCondition.objects.active().filter(article=article, code=ac_service.APPEAL_LATE).exists()
    state_cls = getattr(states, article.articleworkflow.state)
    assert state_cls.article_requires_attention(article=article, user=author) != "Appeal to submit"
    assert "Appeal is" not in state_cls.article_requires_attention(article=article, user=eo)


@pytest.mark.django_db
def test_migration_resolves_stale_appeal_acs(
    under_appeal_article: Article,
    article: Article,
):
    """The data migration resolves appeal ACs only on papers no longer UnderAppeal (specs#3174)."""
    migration = importlib.import_module("plugins.wjs_review.migrations.0018_resolve_stale_appeal_acs")
    stale_article = article
    assert stale_article.pk != under_appeal_article.pk
    assert stale_article.articleworkflow.state != ArticleWorkflow.ReviewStates.UNDER_APPEAL
    # Simulate the leaked rows (what the #3174 bug left in the database).
    ac_service.upsert_ac(
        stale_article, stale_article.correspondence_author, ac_service.APPEAL_TO_SUBMIT, "Appeal to submit"
    )
    ac_service.upsert_ac(stale_article, get_eo_user(stale_article), ac_service.APPEAL_LATE, "Appeal is late")
    # Legitimate row: the paper is still under appeal.
    attention_conditions_rebuild(under_appeal_article)
    assert (
        AttentionCondition.objects.active()
        .filter(article=under_appeal_article, code=ac_service.APPEAL_TO_SUBMIT)
        .exists()
    )

    migration.resolve_stale_appeal_acs(django_apps, None)

    assert (
        not AttentionCondition.objects.active()
        .filter(article=stale_article, code__in=[ac_service.APPEAL_TO_SUBMIT, ac_service.APPEAL_LATE])
        .exists()
    )
    assert (
        AttentionCondition.objects.active()
        .filter(article=under_appeal_article, code=ac_service.APPEAL_TO_SUBMIT)
        .exists()
    )


# ---------------------------------------------------------------------------
# Dismissal: lifecycle of a dismissed AC
# ---------------------------------------------------------------------------


def _dismiss(ac: AttentionCondition) -> None:
    """Flag an AC as dismissed, bypassing the toggle logic."""
    AttentionCondition.objects.filter(pk=ac.pk).update(status=AttentionCondition.Status.DISMISSED)


def _make_editor_late(article: Article) -> None:
    """Make the editor of the article late in starting the review process (as in test_editor_is_late)."""
    article.date_submitted = now() - timedelta(days=20)
    article.save()
    assignment = WjsEditorAssignment.objects.get_current(article)
    Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
        disabled=False,
    ).update(date_sent=timezone.now() - datetime.timedelta(days=5))


def _raised_normal_ac(article: Article) -> AttentionCondition:
    """Return an active AC raised by the evaluator for the article, other than unread messages."""
    ac = (
        AttentionCondition.objects.active()
        .filter(article=article)
        .exclude(code=ac_service.HAS_UNREAD_MESSAGE)
        .order_by("pk")
        .first()
    )
    assert ac is not None, "The evaluator should have raised at least one normal AC"
    return ac


@pytest.mark.django_db
def test_upsert_keeps_dismissed_and_refreshes_message(assigned_article: Article):
    """Upserting a dismissed AC keeps it dismissed, but refreshes its message and priority."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "A", priority=10)
    _dismiss(ac)

    upserted = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "B", priority=3)

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.DISMISSED, "A dismissed AC should stay dismissed on upsert"
    assert (ac.message, ac.priority) == ("B", 3), "Message and priority should be refreshed"
    assert (upserted.pk, upserted.status, upserted.message) == (
        ac.pk,
        AttentionCondition.Status.DISMISSED,
        "B",
    ), "The returned instance should reflect the stored row"


@pytest.mark.django_db
def test_upsert_reactivates_resolved(assigned_article: Article):
    """Upserting a resolved AC makes it active again (AC-4)."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "A")
    ac_service.resolve_ac(article, editor, ac_service.REVIEWER_LATE)

    upserted = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "A")

    upserted.refresh_from_db()
    assert upserted.status == AttentionCondition.Status.ACTIVE, "A resolved AC should become active on upsert"


@pytest.mark.django_db
def test_dismissed_resolved_then_retriggered_is_active(assigned_article: Article):
    """A dismissal is not carried over when the condition ends and then applies again (AC-4)."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "A")
    _dismiss(ac)
    ac_service.resolve_ac(article, editor, ac_service.REVIEWER_LATE)
    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.RESOLVED, "Resolving should resolve a dismissed AC"

    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "A")

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.ACTIVE, "The re-triggered AC should be active"


@pytest.mark.django_db
def test_upsert_keeps_dismissed_by_while_dismissed(assigned_article: Article, eo_user: JCOMProfile):
    article = assigned_article
    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late")
    AttentionCondition.objects.filter(pk=ac.pk).update(
        status=AttentionCondition.Status.DISMISSED,
        dismissed_by=eo_user.janeway_account,
    )

    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late by 2 days")

    assert ac.status == AttentionCondition.Status.DISMISSED
    assert ac.dismissed_by_id == eo_user.janeway_account.pk, "A dismissal still in force keeps its author"


@pytest.mark.django_db
def test_reraised_ac_clears_dismissed_by(assigned_article: Article, eo_user: JCOMProfile):
    """A resolved AC raised again is a fresh, active AC with nobody as dismisser."""
    article = assigned_article
    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late")
    AttentionCondition.objects.filter(pk=ac.pk).update(
        status=AttentionCondition.Status.DISMISSED,
        dismissed_by=eo_user.janeway_account,
    )
    ac_service.resolve_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE)

    ac = ac_service.upsert_ac(article, eo_user.janeway_account, ac_service.EDITOR_IS_LATE, "Late again")
    ac.refresh_from_db()

    assert ac.status == AttentionCondition.Status.ACTIVE
    assert ac.dismissed_by is None, "A re-raised AC must not carry the old dismisser"


@pytest.mark.parametrize(
    "resolver",
    (
        lambda article, user, code: ac_service.resolve_all_for_user_on_article(article, user),
        lambda article, user, code: ac_service.resolve_ac_batch(article, user, [code]),
        lambda article, user, code: ac_service.resolve_for_role_batch(article, constants.EDITOR_ROLE, [code]),
    ),
    ids=("resolve_all_for_user_on_article", "resolve_ac_batch", "resolve_for_role_batch"),
)
@pytest.mark.django_db
def test_batch_resolvers_resolve_dismissed(assigned_article: Article, resolver: Callable):
    """The batch resolvers resolve dismissed ACs too, so that a dismissal does not outlive its condition."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "A")
    _dismiss(ac)

    resolver(article, editor, ac_service.REVIEWER_LATE)

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.RESOLVED, "A dismissed AC should be resolved"


@pytest.mark.django_db
def test_dismissed_ac_survives_evaluate_all(assigned_article: Article, eo_user: JCOMProfile):
    """Re-evaluating the ACs (e.g. on a message read/unread toggle) does not undo a dismissal."""
    article = assigned_article
    _make_editor_late(article)
    attention_conditions_rebuild(article)
    ac = _raised_normal_ac(article)
    _dismiss(ac)

    attention_conditions_rebuild(article)

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.DISMISSED, "evaluate_all() should not reactivate a dismissed AC"


@pytest.mark.django_db
def test_dismissed_ac_survives_rebuild(assigned_article: Article, eo_user: JCOMProfile):
    """The nightly rebuild does not undo a dismissal while the condition still applies."""
    article = assigned_article
    _make_editor_late(article)
    attention_conditions_rebuild(article)
    ac = _raised_normal_ac(article)
    _dismiss(ac)

    call_command("rebuild_attention_conditions")

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.DISMISSED, "The nightly rebuild should not reactivate it"


# ---------------------------------------------------------------------------
# Dismissal: EO visibility
# ---------------------------------------------------------------------------


def _visible_rows(article: Article, user: JCOMProfile, code: str) -> list[AttentionCondition]:
    """Return the displayable ACs with the given code that the user sees on the article."""
    return list(AttentionCondition.objects.displayable().filter(article=article, code=code).visible_to(user, article))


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

    owners = set(
        AttentionCondition.objects.filter(article=article, code=ac_service.EDITOR_IS_LATE).values_list(
            "user_id", flat=True
        )
    )
    assert owners == {get_eo_user(article).pk}, "Only the EO system user should own the EO AC"
    assert eo_human.janeway_account.pk not in owners


@pytest.mark.django_db
def test_listing_without_journal_shows_only_own_acs(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """With no journal (press-level page) an EO person gets only their own ACs, none of them shared."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    ac_service.upsert_ac(article, get_eo_user(article), ac_service.HAS_UNREAD_MESSAGE, "Unread")

    result = ac_service.get_articles_attention_conditions([article.pk], eo_human.janeway_account, None)

    assert article.pk in result, "The article should be in the result"
    acs = result[article.pk]
    assert not acs.active and not acs.dismissed and acs.unread is None, "No shared EO AC without a journal"


@pytest.mark.django_db
def test_eo_member_still_sees_shared_unread_ac(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """The unread-messages AC of the editorial office stays visible to every EO member."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    shared = ac_service.upsert_ac(article, get_eo_user(article), ac_service.HAS_UNREAD_MESSAGE, "Unread")

    assert shared in _visible_rows(article, eo_human, ac_service.HAS_UNREAD_MESSAGE), "EO should see the shared AC"


@pytest.mark.django_db
def test_eo_dismissal_is_shared(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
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
    ], "The other EO person should see the shared AC dismissed, by the first one"


@pytest.mark.django_db
def test_any_eo_person_can_restore_a_shared_ac(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """One EO person dismisses the shared AC, another restores it: it is active again, with no dismissed_by."""
    article = assigned_article
    eo_1 = _create_eo_human(create_jcom_user, eo_group, journal)
    eo_2 = create_jcom_user("eo_human_2")
    eo_2.groups.add(eo_group)
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]
    ToggleAttentionConditionDismissal(attention_condition=ac, user=eo_1.janeway_account, dismiss=True).run()

    ToggleAttentionConditionDismissal(attention_condition=ac, user=eo_2.janeway_account, dismiss=False).run()

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.ACTIVE, "The second EO person should restore the AC"
    assert ac.dismissed_by is None, "A restored AC should have no dismissed_by"


@pytest.mark.django_db
def test_stale_dismiss_is_a_no_op(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """A second "dismiss" on an already dismissed AC keeps it dismissed, by the first person."""
    article = assigned_article
    eo_1 = _create_eo_human(create_jcom_user, eo_group, journal)
    eo_2 = create_jcom_user("eo_human_2")
    eo_2.groups.add(eo_group)
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]
    ToggleAttentionConditionDismissal(attention_condition=ac, user=eo_1.janeway_account, dismiss=True).run()

    ToggleAttentionConditionDismissal(attention_condition=ac, user=eo_2.janeway_account, dismiss=True).run()

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.DISMISSED, "A stale dismiss should not restore the AC"
    assert ac.dismissed_by == eo_1.janeway_account, "A stale dismiss should keep the first person as dismissed_by"


@pytest.mark.django_db
def test_eo_system_user_ac_is_dismissible_for_every_eo_person(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """An EO person with a role and one without both see the shared AC once, dismissible."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    eo_without_role = create_jcom_user("eo_without_role")
    eo_without_role.groups.add(eo_group)
    ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")

    for eo_person in (eo_human, eo_without_role):
        rows = _visible_rows(article, eo_person, ac_service.EDITOR_IS_LATE)
        assert [row.user for row in rows] == [get_eo_user(article)], "The shared row should be shown, once"
        active = ac_service.get_article_attention_conditions(article, eo_person).active
        assert [(ac.code, ac.dismissible) for ac in active] == [
            (ac_service.EDITOR_IS_LATE, True)
        ], "The shared row should be dismissible"
        batch = ac_service.get_articles_attention_conditions([article.pk], eo_person, journal)[article.pk].active
        assert [ac.dismissible for ac in batch] == [True], "The batch path should agree"


@pytest.mark.django_db
def test_non_eo_user_cannot_toggle_a_shared_ac(assigned_article: Article):
    """The editor of the paper cannot dismiss the EO system user's AC."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]

    assert not ac_service.can_toggle_dismissal(ac, editor), "A non-EO user should not toggle a shared AC"
    with pytest.raises(ValidationError):
        ToggleAttentionConditionDismissal(attention_condition=ac, user=editor, dismiss=True).run()

    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.ACTIVE, "A rejected toggle should not change the status"


# ---------------------------------------------------------------------------
# Dismissal: toggle logic and form
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_toggle_dismissal_flips_active_and_dismissed(assigned_article: Article):
    """The owner of an AC can dismiss it and restore it."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")

    dismissed = ToggleAttentionConditionDismissal(attention_condition=ac, user=editor, dismiss=True).run()
    assert dismissed.status == AttentionCondition.Status.DISMISSED, "Dismissing should dismiss the AC"

    restored = ToggleAttentionConditionDismissal(attention_condition=ac, user=editor, dismiss=False).run()
    assert restored.status == AttentionCondition.Status.ACTIVE, "Restoring should restore the AC"
    ac.refresh_from_db()
    assert ac.status == AttentionCondition.Status.ACTIVE, "The status should be stored"


@pytest.mark.parametrize("case", ("other_user", "unread", "resolved"))
@pytest.mark.django_db
def test_toggle_dismissal_rejects(assigned_article: Article, case: str):
    """Only the owner can toggle, only normal ACs, and only active or dismissed ones."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    user = editor
    code = ac_service.HAS_UNREAD_MESSAGE if case == "unread" else ac_service.REVIEWER_LATE
    ac = ac_service.upsert_ac(article, editor, code, "Message")
    if case == "other_user":
        user = article.correspondence_author
    elif case == "resolved":
        ac_service.resolve_ac(article, editor, code)
        ac.refresh_from_db()
    status_before = ac.status

    with pytest.raises(ValidationError):
        ToggleAttentionConditionDismissal(attention_condition=ac, user=user, dismiss=True).run()

    ac.refresh_from_db()
    assert ac.status == status_before, f"A rejected toggle ({case}) should not change the status"


@pytest.mark.django_db
def test_toggle_form_requires_action(assigned_article: Article):
    """The form needs an explicit action."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")

    form = ToggleAttentionConditionDismissalForm(data={}, instance=ac, user=editor)

    assert not form.is_valid(), "A form without an action should be invalid"
    assert form.non_field_errors(), "The missing action should be reported as a non-field error"


@pytest.mark.django_db
def test_toggle_dismissal_form_adds_non_field_error(assigned_article: Article):
    """The form reports the logic's refusal as a non-field error."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.HAS_UNREAD_MESSAGE, "Unread")
    form = ToggleAttentionConditionDismissalForm(data={"action": "dismiss"}, instance=ac, user=editor)
    assert form.is_valid(), f"Unexpected form errors: {form.errors}"

    with pytest.raises(ValidationError):
        form.save()

    assert form.non_field_errors(), "The refusal should be a non-field error"


# ---------------------------------------------------------------------------
# Dismissal: read path
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_article_attention_splits_active_dismissed_unread(assigned_article: Article):
    """The read path separates active, dismissed and unread ACs, in priority order."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    AttentionCondition.objects.all().delete()
    late = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late", priority=20)
    urgent = ac_service.upsert_ac(article, editor, ac_service.NEEDS_ASSIGNMENT, "Needs assignment", priority=10)
    dismissed = ac_service.upsert_ac(article, editor, ac_service.REVIEWS_COMPLETED, "Reviews completed")
    _dismiss(dismissed)
    unread = ac_service.upsert_ac(article, editor, ac_service.HAS_UNREAD_MESSAGE, "Unread", priority=90)

    attention = ac_service.get_article_attention_conditions(article, editor)

    assert attention.active == [urgent, late], "Active normal ACs, most urgent first"
    assert attention.dismissed == [dismissed], "Dismissed normal ACs"
    assert attention.unread == unread, "The active unread AC"
    assert attention.has_active and attention.has_any, "Active ACs and unread messages are both shown"
    assert attention.legacy_message == "Needs assignment", "The legacy message is the most urgent active one"

    _dismiss(urgent)
    _dismiss(late)
    ac_service.resolve_ac(article, editor, ac_service.HAS_UNREAD_MESSAGE)
    attention = ac_service.get_article_attention_conditions(article, editor)

    assert attention.unread is None, "A resolved unread AC is not shown"
    assert not attention.has_active, "Only dismissed ACs left: nothing active"
    assert attention.has_any, "Dismissed ACs are still displayable"
    assert attention.legacy_message == "", "Dismissed ACs are not shown by the legacy display"


@pytest.mark.django_db
def test_articles_attention_batch_matches_single(
    assigned_article: Article, author: JCOMProfile, coauthor: JCOMProfile, journal: Journal, sections
):
    """The batch read path gives the same result as the per-article one, and an empty value for no ACs."""
    from wjs.jcom_profile.tests.conftest import _article

    article = assigned_article
    other_article = _article(author, coauthor, journal, sections)
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")

    batch = ac_service.get_articles_attention_conditions([article.pk, other_article.pk], editor, journal)

    assert batch[article.pk] == ac_service.get_article_attention_conditions(article, editor), "Same as the single read"
    assert not batch[other_article.pk].has_any, "An article with no ACs gets an empty value"


@pytest.mark.django_db
def test_article_attention_filter_uses_prefetch(assigned_article: Article, django_assert_num_queries):
    """The template filter uses the value prefetched by the view, without queries."""
    from plugins.wjs_review.templatetags.wjs_review import article_attention_conditions

    workflow = assigned_article.articleworkflow
    prefetched = ac_service.ArticleAttentionConditions()
    workflow._prefetched_attention_conditions = {assigned_article.pk: prefetched}

    with django_assert_num_queries(0):
        assert article_attention_conditions(workflow, None) is prefetched, "The prefetched value should be returned"


@pytest.mark.django_db
def test_listing_prefetch_limited_to_current_page(
    assigned_article: Article, author: JCOMProfile, coauthor: JCOMProfile, journal: Journal, sections, client: Client
):
    """The listing loads the ACs of the listed articles only, and keeps feeding the legacy display."""
    from wjs.jcom_profile.tests.conftest import _article

    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late", priority=20)
    ac_service.upsert_ac(article, editor, ac_service.NEEDS_ASSIGNMENT, "Needs assignment", priority=10)
    off_page = _article(author, coauthor, journal, sections)
    ac_service.upsert_ac(off_page, editor, ac_service.REVIEWER_LATE, "Not listed")

    client.force_login(editor)
    response = client.get(f"/{journal.code}/plugins/wjs-review-articles/editor/pending/")
    assert response.status_code == 200
    workflow = next(w for w in response.context["workflows"] if w.article_id == article.pk)

    assert off_page.pk not in workflow._prefetched_attention_conditions, "Articles not listed should not be loaded"
    assert [ac.message for ac in workflow._prefetched_attention_conditions[article.pk].active] == [
        "Needs assignment",
        "Reviewer is late",
    ], "The listed article's ACs should be prefetched"
    assert workflow._prefetched_acs == {article.pk: "Needs assignment"}, "The legacy dict keeps the top message"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "dismiss_all,unread,warning_icon,mail_icon,highlighted",
    [
        (False, True, True, True, True),  # LST-2/LST-3: both icons side by side (wjs/specs#3272 note 82017)
        (False, False, True, False, True),  # Acceptance 1
        (True, True, False, True, True),  # Acceptance 3 / LST-9
        (True, False, False, False, False),  # Acceptance 4 / LST-8
    ],
)
def test_listing_shows_warning_and_mail_icons(
    assigned_article: Article,
    client: Client,
    dismiss_all: bool,
    unread: bool,
    warning_icon: bool,
    mail_icon: bool,
    highlighted: bool,
):
    """The listing shows a warning icon for the active normal ACs and, independently, a mail icon for unread."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late", priority=20)
    ac_service.upsert_ac(article, editor, ac_service.NEEDS_ASSIGNMENT, "Needs assignment", priority=10)
    if dismiss_all:
        AttentionCondition.objects.filter(article=article, user=editor).update(
            status=AttentionCondition.Status.DISMISSED
        )
    if unread:
        ac_service.upsert_ac(article, editor, ac_service.HAS_UNREAD_MESSAGE, "You have unread messages", priority=1)

    client.force_login(editor)
    response = client.get(f"/{article.journal.code}/plugins/wjs-review-articles/editor/pending/")
    assert response.status_code == 200
    content = response.content.decode()

    assert ('aria-label="2 attention conditions"' in content) is warning_icon, "Warning icon presence"
    assert (
        "Reviewer is late" in content and "Needs assignment" in content
    ) is warning_icon, "The warning popover should list the active ACs, and never the dismissed ones"
    assert ('aria-label="Unread messages"' in content) is mail_icon, "Mail icon presence"
    assert ('class="table-warning' in content) is highlighted, "Row highlight"


@pytest.mark.django_db
def test_detail_context_has_attention(assigned_article: Article, client: Client, install_wjs_submission_settings):
    """The article page gets the read-path value for the current user."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    late = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")

    client.force_login(editor)
    response = client.get(f"/{article.journal.code}/plugins/wjs-review-articles/status/{article.articleworkflow.pk}/")

    assert response.status_code == 200
    assert late in response.context["attention"].active, "The detail context should hold the user's ACs"


# ---------------------------------------------------------------------------
# Dismissal: HTMX endpoint and minimal panel
# ---------------------------------------------------------------------------


def _toggle_url(article: Article, ac: AttentionCondition) -> str:
    """Return the URL of the toggle endpoint for an AC, through the given article's workflow."""
    return reverse("toggle-attention-condition", args=(article.articleworkflow.pk, ac.pk))


@pytest.mark.django_db
def test_toggle_view_dismisses_and_restores(assigned_article: Article, client: Client):
    """The owner dismisses and restores an AC through the endpoint, which re-renders the panel."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    client.force_login(editor)

    response = client.post(_toggle_url(article, ac), {"action": "dismiss"})
    ac.refresh_from_db()
    assert response.status_code == 200
    assert ac.status == AttentionCondition.Status.DISMISSED, "The first POST should dismiss the AC"
    content = response.content.decode()
    assert 'id="attention-panel"' in content, "The response should be the panel"
    assert "Reviewer is late" in content, "The dismissed AC should still be listed in the panel"

    response = client.post(_toggle_url(article, ac), {"action": "restore"})
    ac.refresh_from_db()
    assert response.status_code == 200
    assert ac.status == AttentionCondition.Status.ACTIVE, "The second POST should restore the AC"


@pytest.mark.django_db
def test_toggle_view_without_action_shows_an_error(assigned_article: Article, client: Client):
    """A stale page posting without an action gets a visible message in the panel, and nothing changes."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    client.force_login(editor)

    response = client.post(_toggle_url(article, ac), {})

    ac.refresh_from_db()
    assert response.status_code == 200
    assert "This page is out of date: reload it and try again." in response.content.decode()
    assert ac.status == AttentionCondition.Status.ACTIVE, "A toggle without action should not change the status"


@pytest.mark.django_db
def test_toggle_view_rejects_foreign_or_mismatched_ac(
    assigned_article: Article,
    author: JCOMProfile,
    coauthor: JCOMProfile,
    journal: Journal,
    sections,
    client: Client,
):
    """Someone else's AC is forbidden, an AC of another article is not found, and GET is not allowed."""
    from wjs.jcom_profile.tests.conftest import _article

    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    other_article = _article(author, coauthor, journal, sections)
    other_ac = ac_service.upsert_ac(other_article, editor, ac_service.REVIEWER_LATE, "Elsewhere")

    client.force_login(article.correspondence_author)
    assert (
        client.post(_toggle_url(article, ac), {"action": "dismiss"}).status_code == 403
    ), "Someone else's AC should be forbidden"

    client.force_login(editor)
    mismatched = reverse("toggle-attention-condition", args=(article.articleworkflow.pk, other_ac.pk))
    assert (
        client.post(mismatched, {"action": "dismiss"}).status_code == 404
    ), "An AC of another article should not be found"
    assert client.get(_toggle_url(article, ac)).status_code == 405, "Only POST should be allowed"

    for attention_condition in (ac, other_ac):
        attention_condition.refresh_from_db()
        assert attention_condition.status == AttentionCondition.Status.ACTIVE, "No AC should have changed"


@pytest.mark.django_db
def test_toggle_view_forbids_non_eo_on_shared_ac(assigned_article: Article, client: Client):
    """The editor of the paper gets a 403 when dismissing the EO system user's AC."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]
    client.force_login(editor)

    response = client.post(_toggle_url(article, ac), {"action": "dismiss"})

    ac.refresh_from_db()
    assert response.status_code == 403, "A non-EO user should be forbidden"
    assert ac.status == AttentionCondition.Status.ACTIVE, "The AC should not change"


@pytest.mark.django_db
def test_toggle_view_lets_eo_person_dismiss_shared_ac(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, client: Client
):
    """An EO person without a role on the journal can dismiss the shared AC."""
    article = assigned_article
    eo_without_role = create_jcom_user("eo_without_role")
    eo_without_role.groups.add(eo_group)
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]
    client.force_login(eo_without_role.janeway_account)

    response = client.post(_toggle_url(article, ac), {"action": "dismiss"})

    ac.refresh_from_db()
    assert response.status_code == 200
    assert ac.status == AttentionCondition.Status.DISMISSED, "The EO person should dismiss the shared AC"
    assert ac.dismissed_by == eo_without_role.janeway_account, "The EO person should be recorded"


@pytest.mark.django_db
def test_toggle_view_unread_ac_renders_error(assigned_article: Article, client: Client):
    """Trying to dismiss the unread-messages AC renders the panel with an error, and changes nothing."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.HAS_UNREAD_MESSAGE, "Unread")
    client.force_login(editor)

    response = client.post(_toggle_url(article, ac), {"action": "dismiss"})

    ac.refresh_from_db()
    assert response.status_code == 200
    assert ac.status == AttentionCondition.Status.ACTIVE, "The unread AC should not be dismissed"
    assert response.context["form"].non_field_errors(), "The refusal should be reported"


@pytest.mark.django_db
def test_toggle_view_echoes_show_all(assigned_article: Article, client: Client):
    """The "show all" state sent with the request is passed back to the panel."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    client.force_login(editor)

    assert (
        client.post(_toggle_url(article, ac), data={"show_all": "1", "action": "dismiss"}).context["show_all"] is True
    ), "Echoed"
    assert (
        client.post(_toggle_url(article, ac), data={"action": "restore"}).context["show_all"] is False
    ), "Off by default"


@pytest.mark.django_db
def test_detail_page_includes_panel(assigned_article: Article, client: Client, install_wjs_submission_settings):
    """The attention panel is always on the article page."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    client.force_login(editor)
    url = f"/{article.journal.code}/plugins/wjs-review-articles/status/{article.articleworkflow.pk}/"

    assert 'id="attention-panel"' in client.get(url).content.decode(), "Panel on the article page"


# ---------------------------------------------------------------------------
# Dismissal: evaluators looping over several assignments
# ---------------------------------------------------------------------------


def _add_not_late_copy(assignment, due) -> None:
    """Add a copy of the assignment that is not late (due in the future), in a copy of its round if needed."""
    if isinstance(assignment, TypesettingAssignment):
        new_round = assignment.round
        new_round.pk = None
        new_round.id = None
        if hasattr(new_round, "round_number"):
            new_round.round_number += 1
        new_round.save()
        assignment.round = new_round
    assignment.pk = None
    assignment.id = None
    assignment.due = due
    assignment.save()


@pytest.mark.django_db
def test_dismissed_typesetter_late_survives_a_second_assignment(assigned_to_typesetter_article: Article):
    """A not-late assignment next to a late one neither resolves nor reactivates a dismissed TYPESETTER_LATE."""
    article = assigned_to_typesetter_article
    late = TypesettingAssignment.objects.get(round__article=article)
    late.due = timezone.localdate() - timedelta(days=3)
    late.save()
    attention_conditions_rebuild(article)
    rows = AttentionCondition.objects.filter(article=article, code=ac_service.TYPESETTER_LATE)
    assert rows.active().exists(), "Precondition: the late assignment should raise the AC"
    rows.update(status=AttentionCondition.Status.DISMISSED)
    _add_not_late_copy(TypesettingAssignment.objects.get(pk=late.pk), timezone.localdate() + timedelta(days=10))

    attention_conditions_rebuild(article)

    assert set(rows.values_list("status", flat=True)) == {
        AttentionCondition.Status.DISMISSED
    }, "The dismissals should survive the re-evaluation"


@pytest.mark.django_db
def test_dismissed_author_proofing_late_survives_a_second_proofing(stage_proofing_article: Article):
    """A not-late proofing next to a late one neither resolves nor reactivates a dismissed AUTHOR_PROOFING_LATE."""
    article = stage_proofing_article
    late = GalleyProofing.objects.get(round__article=article, proofreader=article.correspondence_author)
    late.due = timezone.now() - timedelta(days=3)
    late.save()
    attention_conditions_rebuild(article)
    rows = AttentionCondition.objects.filter(article=article, code=ac_service.AUTHOR_PROOFING_LATE)
    assert rows.active().exists(), "Precondition: the late proofing should raise the AC"
    rows.update(status=AttentionCondition.Status.DISMISSED)
    _add_not_late_copy(GalleyProofing.objects.get(pk=late.pk), timezone.now() + timedelta(days=10))

    attention_conditions_rebuild(article)

    assert set(rows.values_list("status", flat=True)) == {
        AttentionCondition.Status.DISMISSED
    }, "The dismissals should survive the re-evaluation"


# ---------------------------------------------------------------------------
# Dismissal: read path and "Dismissed by" label
# ---------------------------------------------------------------------------


def _details_url(article: Article) -> str:
    """Return the URL of the article status page, which includes the attention panel."""
    return reverse("wjs_article_details", args=(article.articleworkflow.pk,))


@pytest.mark.django_db
def test_eo_director_sees_shared_code_once(assigned_article: Article, eo_group: Group, director: JCOMProfile):
    """An EO person who is also director sees EDITOR_NOT_SELECTED once, as their own row."""
    article = assigned_article
    director.groups.add(eo_group)
    ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_NOT_SELECTED, "Editor has not been selected")
    ac_service.upsert_for_role(article, "director", ac_service.EDITOR_NOT_SELECTED, "Editor has not been selected")

    rows = _visible_rows(article, director, ac_service.EDITOR_NOT_SELECTED)
    assert [r.user_id for r in rows] == [director.janeway_account.pk], "Only the personal row should be visible"
    attention = ac_service.get_article_attention_conditions(article, director.janeway_account)
    assert [ac.code for ac in attention.active] == [ac_service.EDITOR_NOT_SELECTED], "Shown once in the panel"


@pytest.mark.django_db
def test_panel_shows_who_dismissed_a_shared_ac(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, client: Client
):
    """Another EO person sees who dismissed the shared AC; the dismisser does not see the label."""
    article = assigned_article
    eo_1 = create_jcom_user("eo_dismisser")
    eo_2 = create_jcom_user("eo_observer")
    eo_1.groups.add(eo_group)
    eo_2.groups.add(eo_group)
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]
    client.force_login(eo_1.janeway_account)
    assert client.post(_toggle_url(article, ac), {"action": "dismiss"}).status_code == 200

    response = client.get(_details_url(article))
    assert response.status_code == 200
    assert "Dismissed by" not in response.content.decode(), "The dismisser should not see the label"
    assert "Editor is late" in response.content.decode(), "The dismissed AC is still shown to the dismisser"

    client.force_login(eo_2.janeway_account)
    content = client.get(_details_url(article)).content.decode()
    assert "Editor is late" in content
    assert "Dismissed by" in content, "Another EO person should see the label"
    assert eo_1.janeway_account.full_name() in content, "The label should name the dismisser"


@pytest.mark.django_db
def test_panel_renders_when_dismisser_was_deleted(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, client: Client
):
    """dismissed_by becomes NULL when the account is deleted: no label and no error."""
    article = assigned_article
    eo_1 = create_jcom_user("eo_dismisser")
    eo_2 = create_jcom_user("eo_observer")
    eo_1.groups.add(eo_group)
    eo_2.groups.add(eo_group)
    ac = ac_service.upsert_for_role(article, "eo", ac_service.EDITOR_IS_LATE, "Editor is late")[0]
    client.force_login(eo_1.janeway_account)
    client.post(_toggle_url(article, ac), {"action": "dismiss"})
    eo_1.janeway_account.delete()
    ac.refresh_from_db()
    assert ac.dismissed_by is None, "The dismisser should be cleared on delete"

    client.force_login(eo_2.janeway_account)
    response = client.get(_details_url(article))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Editor is late" in content, "The dismissed AC should still be listed"
    assert "Dismissed by" not in content


@pytest.mark.django_db
def test_eo_person_cannot_toggle_another_users_personal_ac(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, client: Client
):
    """The shared-AC rule is limited to the EO system user's rows: personal ACs stay private to their owner."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    eo_person = create_jcom_user("eo_person")
    eo_person.groups.add(eo_group)
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")

    assert not ac_service.can_toggle_dismissal(ac, eo_person.janeway_account)
    with pytest.raises(ValidationError):
        ToggleAttentionConditionDismissal(attention_condition=ac, user=eo_person.janeway_account, dismiss=True).run()
    client.force_login(eo_person.janeway_account)
    response = client.post(_toggle_url(article, ac), {"action": "dismiss"})

    ac.refresh_from_db()
    assert response.status_code == 403
    assert ac.status == AttentionCondition.Status.ACTIVE, "The status should be unchanged"


@pytest.mark.django_db
def test_panel_buttons_send_the_action(assigned_article: Article, client: Client):
    """The Dismiss and Restore buttons send the action the toggle form requires."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    ac = ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "Reviewer is late")
    client.force_login(editor)

    content = client.get(_details_url(article)).content.decode()
    assert 'action: "dismiss"' in content, "The Dismiss button should send action=dismiss"

    response = client.post(_toggle_url(article, ac), {"action": "dismiss"})
    assert '"action": "restore"' in response.content.decode(), "The Restore button should send action=restore"
