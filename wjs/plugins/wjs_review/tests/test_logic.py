import datetime
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Callable, List, Optional
from unittest.mock import patch

import freezegun
import html2text
import pycountry
import pytest
import requests
from core.files import save_file_to_article
from core.models import (
    Account,
    ControlledAffiliation,
    Setting,
    SettingGroup,
    SettingValue,
)
from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages.storage.cookie import CookieStorage
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms import models as model_forms
from django.http import HttpRequest
from django.template import defaultfilters
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import reverse
from django.utils import formats, timezone, translation
from django.utils.timezone import localtime, now
from events import logic as events_logic
from faker import Faker
from journal import models as journal_models
from plugins.wjs_review.logic__production import reunite_divided_kwds
from plugins.wjs_review.synctex.forms import (
    AuthorsMapper,
    CreateCorrespondenceForm,
    DeleteAuthorRecordForm,
    OrphanAuthorRow,
    RegistryFunder,
    SyncAuthorsForm,
    SyncCasDasForm,
    SyncCollaborationsForm,
    SyncFundingsForm,
    SyncKeywordsForm,
    SyncLicenseForm,
    SyncRightsForm,
    SyncTitleAbstractForm,
)
from plugins.wjs_review.synctex.logic import MetadataFromTeX
from plugins.wjs_review.synctex.views import SyncTeXDB
from plugins.wjs_submission import settings as wjs_submission_settings
from plugins.wjs_submission.models import (
    ArticleCollaboration,
    ArticleSubmission,
    Collaboration,
    CollaborationRelation,
    RevisionStorage,
    SubmissionArticleFunding,
)
from plugins.wjs_submission.revision import RevisionStartConfirmView
from plugins.wjs_submission.step8.views import SubmissionStep8View
from review import models as review_models
from submission import models as submission_models
from submission.models import STAGE_ARCHIVED, STAGE_REJECTED, Article, Keyword
from typesetting.models import TypesettingAssignment, TypesettingRound
from utils import setting_handler
from utils.setting_handler import get_setting

from wjs.jcom_profile.models import Correspondence, JCOMProfile
from wjs.jcom_profile.utils import (
    generate_token,
    get_eo_user,
    render_template_from_setting,
)

from ...wjs_submission.events import SubmissionEvent
from .. import permissions
from ..communication_utils import get_system_user
from ..events.handlers import (
    dispatch_eo_assignment,
    restart_review_process_after_revision_submission,
    sync_article_articleworkflow,
)
from ..forms import (
    AssignEoForm,
    BaseReportForm,
    EditorRevisionRequestEditForm,
    MessageForm,
    OpenAppealForm,
    SupervisorAssignEditorForm,
    WithdrawPreprintForm,
)
from ..logic import (  # WithdrawPreprint,
    AdminActions,
    AffiliationChangedInRevisionNotification,
    AssignToEditor,
    AssignToReviewer,
    AuthorHandleRevision,
    AuthorHandleRevisionObsolete,
    CreateReviewRound,
    DeselectReviewer,
    EvaluateReview,
    HandleDecision,
    HandleEditorDeclinesAssignment,
    InviteReviewer,
    PopulateRevisionStep4,
    PopulateRevisionStep6,
    PopulateRevisionStep7,
    PostponeReviewerDueDate,
    PostponeRevisionRequestDueDate,
    SubmitReview,
)
from ..logic__visibility import PermissionChecker
from ..mixins import OpenReviewMixin
from ..models import (
    ArticleWorkflow,
    EditorDecision,
    EditorRevisionRequest,
    Message,
    MessageRecipients,
    PastEditorAssignment,
    PermissionAssignment,
    Reminder,
    WjsEditorAssignment,
    WorkflowReviewAssignment,
)
from ..plugin_settings import STAGE
from ..reminders.settings import (
    EditorShouldSelectReviewerReminderManager,
    ReviewerShouldEvaluateAssignmentReminderManager,
    ReviewerShouldWriteReviewReminderManager,
)
from ..templatetags.wjs_articles import last_eo_note, last_user_note
from ..utils import get_report_form
from ..views import ArticleRevisionUpdate, ReviewSubmit
from .test_helpers import (
    _create_review_assignment,
    _submit_review,
    jcom_report_form_data,
    raw,
)

fake_factory = Faker()


@pytest.mark.django_db
def test_articleworkflow__get_sorted_review_assignments(
    fake_request: HttpRequest,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    assigned_article: submission_models.Article,
    review_settings,
    review_form: review_models.ReviewForm,
) -> None:
    """Test the ordering of review-assignments.

    RAs are first grouped by type: all the completed ones, then all the accepted ones, etc.
    Then, RAs of each group are sorted wrt the interesting date for that group:
    - completed assignments are sorted using their "competed" date, ignoring the other dates
    - accepted assignments are sorted using their "accepted" date,
    - etc.

    Here we create 3 assignments (one in each state: completed, accepted (only), and declined)
    for two reviewers, for a total of 6 assignments.

    We change the dates of the two assignments in each state,
    and verify that the sorting function behaves correctly.
    """
    today = localtime(now()).date()

    reviewers = [create_jcom_user(f"reviewer_{i}") for i in range(6)]
    # Submitted assignments
    submitted_review1 = _create_review_assignment(fake_request, reviewers[0], assigned_article)
    _submit_review(submitted_review1, fake_request)
    submitted_review1.date_complete = today
    submitted_review1.save()

    submitted_review2 = _create_review_assignment(fake_request, reviewers[1], assigned_article)
    _submit_review(submitted_review2, fake_request)
    submitted_review2.date_complete = today + datetime.timedelta(days=3)
    submitted_review2.save()

    # Accepted assignments
    accepted_review1 = _create_review_assignment(fake_request, reviewers[2], assigned_article)
    accepted_review1.date_accepted = today + datetime.timedelta(days=3)
    accepted_review1.save()

    accepted_review2 = _create_review_assignment(fake_request, reviewers[3], assigned_article)
    accepted_review2.date_accepted = today
    accepted_review2.save()

    # Declined assignments
    declined_review1 = _create_review_assignment(fake_request, reviewers[4], assigned_article)
    declined_review1.date_declined = today
    declined_review1.date_accepted = None
    declined_review1.is_complete = True
    declined_review1.save()

    declined_review2 = _create_review_assignment(fake_request, reviewers[5], assigned_article)
    declined_review2.date_declined = today + datetime.timedelta(days=3)
    declined_review2.date_accepted = None
    declined_review2.is_complete = True
    declined_review2.save()

    sorted_review_assignments = assigned_article.articleworkflow._get_sorted_review_assignments(
        assigned_article.current_review_round_object()
    )
    # Declined assignments:
    assert sorted_review_assignments.filter(date_declined__isnull=False).first().reviewer.jcomprofile == reviewers[5]

    # Completed assignments:
    assert sorted_review_assignments.filter(date_complete__isnull=False).first().reviewer.jcomprofile == reviewers[1]
    # Accepted assignments:
    # warning: do not use date_accepted only, becuase it is also set (i.e. it is not-null)
    #          for completed-assignments

    assert (
        sorted_review_assignments.filter(
            date_accepted__isnull=False,
            date_complete__isnull=True,
        )
        .first()
        .reviewer.jcomprofile
        == reviewers[2]
    )


@pytest.mark.django_db
def test_low_level_dispatch_eo_assign(article: submission_models.Article, eo_user: JCOMProfile) -> None:
    """Dispatch assignment to EO."""
    assert not article.articleworkflow.eo_in_charge
    dispatch_eo_assignment(article=article)
    article.articleworkflow.refresh_from_db()
    assert article.articleworkflow.eo_in_charge


@pytest.mark.django_db
def test_assign_to_eo(article: submission_models.Article, eo_user: JCOMProfile) -> None:
    """Rung post-submission event handler to assign to EO."""
    article.stage = STAGE
    article.save()
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION
    article.articleworkflow.save()
    assert not article.articleworkflow.eo_in_charge
    sync_article_articleworkflow(article=article)
    article.articleworkflow.refresh_from_db()
    assert article.articleworkflow.eo_in_charge


@pytest.mark.django_db
def test_manual_assign_eo_form(
    assigned_article: submission_models.Article,
    eo_user: JCOMProfile,
    fake_request: HttpRequest,
    eo_group: Group,
    create_jcom_user: Callable,
):
    """
    Test the form to manually assign an EO to an article.

        :param assigned_article: Article to assign EO to
        :param eo_user: Executing EO User
        :param fake_request: Fake request object
        :param eo_group: EO Group object
        :param create_jcom_user: function to create users
    """
    second_eo = create_jcom_user("second_eo")
    second_eo.groups.add(eo_group)
    Message.objects.first()
    assert not assigned_article.articleworkflow.eo_in_charge
    fake_request.user = eo_user.janeway_account
    form_data = {
        "eo_in_charge": second_eo.janeway_account,
    }
    form = AssignEoForm(data=form_data, instance=assigned_article.articleworkflow, user=eo_user, request=fake_request)
    assert form.is_valid()
    workflow = form.save()
    assert workflow.eo_in_charge == second_eo.janeway_account
    assigned_article.articleworkflow.refresh_from_db()
    assert assigned_article.articleworkflow.eo_in_charge == second_eo.janeway_account
    assert Message.objects.count() == 1
    msg = Message.objects.first()
    assert msg.actor == eo_user.janeway_account
    assert msg.recipients.filter(pk=second_eo.janeway_account.pk).exists()


@pytest.mark.parametrize("current_user_editor", (True, False))
@pytest.mark.django_db
def test_assign_to_editor(
    review_settings,
    fake_request: HttpRequest,
    director: JCOMProfile,
    section_editor: JCOMProfile,
    article: submission_models.Article,
    current_user_editor: bool,
):
    """An editor can be assigned to an article and objects states are updated."""
    # Note that having request.user == editor means that the same person that is doing the action
    # is assignining himself as editor, which should not happen.
    # See specs#1644 and related MR for a discussion.
    if current_user_editor:
        fake_request.user = section_editor.janeway_account
    else:
        fake_request.user = director.janeway_account
    article.stage = submission_models.STAGE_UNSUBMITTED
    article.save()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    article.articleworkflow.save()

    service = AssignToEditor(
        article=article,
        editor=section_editor.janeway_account,
        request=fake_request,
        first_assignment=True,
    )
    assert WjsEditorAssignment.objects.get_all(article).count() == 0
    assert article.reviewround_set.count() == 0

    assignment = service.run()

    workflow = assignment.article.articleworkflow
    assert workflow.article == article
    article.refresh_from_db()
    assert article.stage == submission_models.STAGE_ASSIGNED
    assert WjsEditorAssignment.objects.get_all(article).count() == 1
    assert WjsEditorAssignment.objects.get_current(article).editor == section_editor.janeway_account
    assert article.reviewround_set.count() == 1
    assert article.reviewround_set.filter(round_number=1).count() == 1
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    # Check messages
    assert Message.objects.count() == 1
    message_to_editor = Message.objects.first()
    editor_assignment_message = render_template_from_setting(
        setting_group_name="email",
        setting_name="editor_assignment",
        journal=article.journal,
        request=fake_request,
        context={
            "article": article,
            "request": fake_request,
            "editor": section_editor.janeway_account,
            "default_editor_assign_reviewer_days": get_setting(
                setting_group_name="wjs_review",
                setting_name="default_editor_assign_reviewer_days",
                journal=article.journal,
            ).processed_value,
        },
        template_is_setting=True,
    )
    assert message_to_editor.body == editor_assignment_message
    assert message_to_editor.message_type == Message.MessageTypes.SYSTEM
    assert list(message_to_editor.recipients.all()) == [section_editor.janeway_account]
    if current_user_editor:
        assert message_to_editor.actor == section_editor.janeway_account
    else:
        assert message_to_editor.actor == director.janeway_account


@pytest.mark.parametrize(
    "user_with_role,si,initial_state,expected",
    (
        ("eo", True, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, True),
        ("eo", True, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, True),
        ("eo", True, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, True),
        ("eo", False, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, True),
        ("eo", False, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, True),
        ("eo", False, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, True),
        ("director", True, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, True),
        ("director", True, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, True),
        ("director", True, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, True),
        ("director", False, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, True),
        ("director", False, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, True),
        ("director", False, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, True),
        ("section-editor", True, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, True),
        ("section-editor", True, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, True),
        ("section-editor", True, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, True),
        ("section-editor", False, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, False),
        ("section-editor", False, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, False),
        ("section-editor", False, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, False),
        ("reviewer", True, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, False),
        ("reviewer", True, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, False),
        ("reviewer", True, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, False),
        ("reviewer", False, ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, False),
        ("reviewer", False, ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED, False),
        ("reviewer", False, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, False),
    ),
    indirect=["user_with_role"],
)
@pytest.mark.django_db
def test_user_is_article_supervisor(
    review_settings,
    fake_request: HttpRequest,
    article: submission_models.Article,
    section_editor: JCOMProfile,
    special_issue: journal_models.Issue,
    user_with_role,
    si,
    initial_state,
    expected,
):
    """A user is article supervisor only when EO/director or special issue editor."""
    fake_request.user = user_with_role.janeway_account
    article.stage = submission_models.STAGE_UNSUBMITTED
    article.save()
    article.articleworkflow.state = initial_state
    article.articleworkflow.save()
    if si:
        special_issue.articles.add(article)
        special_issue.managing_editors.add(user_with_role)
        article.refresh_from_db()

    if expected:
        assert permissions.is_article_supervisor(article.articleworkflow, user_with_role)
    else:
        assert not permissions.is_article_supervisor(article.articleworkflow, user_with_role)


@pytest.mark.django_db
def test_assign_to_non_editor(
    fake_request: HttpRequest,
    reviewer: JCOMProfile,
    article: submission_models.Article,
):
    """A non editor cannot be assigned to an article and objects states are unchanged."""
    fake_request.user = reviewer.janeway_account
    article.stage = "Unsubmitted"
    article.save()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    article.articleworkflow.save()

    service = AssignToEditor(
        article=article,
        editor=reviewer.janeway_account,
        request=fake_request,
    )
    assert WjsEditorAssignment.objects.get_all(article).count() == 0

    with pytest.raises(ValueError, match="Invalid state transition"):
        service.run()
    article.refresh_from_db()
    assert WjsEditorAssignment.objects.get_all(article).count() == 0
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    # Check messages
    assert Message.objects.count() == 0


@pytest.mark.django_db
def test_assign_to_reviewer_hijacked(
    review_settings,
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    eo_user: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
):
    """
    A reviewer can be assigned to an article and objects states are updated.

    When the user is hijacked, an additional notification is sent to the hijacked user.
    """
    fake_request.user = section_editor.janeway_account
    fake_request.user.is_hijacked = True
    setattr(fake_request, "session", {"hijack_history": [eo_user.pk]})  # noqa: B010

    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=normal_user.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
            "message": "random message",
            "author_note_visible": False,
        },
        request=fake_request,
    )
    service.run()
    assigned_article.refresh_from_db()
    assert len(mail.outbox) == 2
    user_emails = [m for m in mail.outbox if m.to[0] == normal_user.email]
    editor_emails = [m for m in mail.outbox if m.to[0] == section_editor.email]

    review_assignment_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_review_assignment",
        journal=assigned_article.journal,
        request=fake_request,
        context={"article": assigned_article, "reviewer": normal_user.janeway_account},
        template_is_setting=True,
    )

    hijack_notification_subject = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="hijack_notification_subject",
        journal=assigned_article.journal,
        request=fake_request,
        context={
            "journal": assigned_article.journal,
            "original_subject": review_assignment_subject,
        },
        template_is_setting=True,
    )

    assert len(user_emails) == 1
    assert len(editor_emails) == 1
    assert review_assignment_subject in user_emails[0].subject
    assert assigned_article.journal.code in user_emails[0].subject
    assert hijack_notification_subject in editor_emails[0].subject


@pytest.mark.django_db
def test_editor_assigns_themselves_as_reviewer(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
):
    """An editor assigns themselves as reviewer of an article."""
    fake_request.user = section_editor.janeway_account
    _now = localtime(now())

    acceptance_due_date = _now.date() + datetime.timedelta(days=7)
    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=section_editor.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": acceptance_due_date.strftime("%Y-%m-%d"),
            "message": "random message",
        },
        request=fake_request,
    )
    assert section_editor.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    assert Message.objects.count() == 0
    assignment = service.run()
    assigned_article.refresh_from_db()

    context = service._get_message_context()
    assert context["article"] == assigned_article
    assert context["journal"] == assigned_article.journal
    assert context["request"] == fake_request
    assert context["user_message_content"] == "random message"
    assert context["review_assignment"] == assignment
    assert context["acceptance_due_date"] == acceptance_due_date
    assert context["reviewer"] == section_editor.janeway_account
    assert not context["major_revision"]
    assert not context["minor_revision"]
    assert not context["already_reviewed"]
    assert isinstance(context["acceptance_due_date"], datetime.date)

    assert section_editor.janeway_account in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.stage == "Under Review"
    assert assigned_article.reviewassignment_set.count() == 1
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    # This is "delicate": the presence or absence of ReviewAssignments does not change the article's state
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert assignment.reviewer == section_editor.janeway_account
    assert assignment.editor == section_editor.janeway_account
    assert localtime(assignment.date_accepted).date() == _now.date()

    context = {"article": assigned_article, "review_assignment": assignment}
    message_subject = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="wjs_editor_i_will_review_message_subject",
        journal=assigned_article.journal,
        request=fake_request,
        context=context,
        template_is_setting=True,
    )
    message_body = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="wjs_editor_i_will_review_message_body",
        journal=assigned_article.journal,
        request=fake_request,
        context=context,
        template_is_setting=True,
    )
    # Check message
    assert Message.objects.count() == 1
    message = Message.objects.first()
    assert message.subject == message_subject
    # Check that the message body passed via form is ignored, and that the setting's text is used
    assert message.body == message_body
    assert message.message_type == Message.MessageTypes.SYSTEM
    assert message.actor == section_editor.janeway_account
    assert list(message.recipients.all()) == [section_editor.janeway_account]


@pytest.mark.django_db
def test_assign_to_reviewer(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
):
    """A reviewer can be assigned to an article and objects states are updated."""
    fake_request.user = section_editor.janeway_account

    acceptance_due_date = localtime(now()).date() + datetime.timedelta(days=7)
    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=normal_user.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": acceptance_due_date.strftime("%Y-%m-%d"),
            "message": "random message",
            "author_note_visible": False,
        },
        request=fake_request,
    )
    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    assignment = service.run()
    assigned_article.refresh_from_db()

    context = service._get_message_context()
    assert context["article"] == assigned_article
    assert context["journal"] == assigned_article.journal
    assert context["request"] == fake_request
    assert context["user_message_content"] == "random message"
    assert context["review_assignment"] == assignment
    assert context["acceptance_due_date"] == acceptance_due_date
    assert context["reviewer"] == normal_user.janeway_account
    assert not context["major_revision"]
    assert not context["minor_revision"]
    assert not context["already_reviewed"]
    assert isinstance(context["acceptance_due_date"], datetime.date)

    assert normal_user.janeway_account in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.stage == "Under Review"
    assert assigned_article.reviewassignment_set.count() == 1
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    # This is "delicate": the presence or absence of ReviewAssignments does not change the article's state
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert assignment.reviewer == normal_user.janeway_account
    assert assignment.editor == section_editor.janeway_account
    last_version = assigned_article.articleworkflow.get_review_versions(normal_user.janeway_account)[0]
    assert PermissionAssignment.objects.filter(
        user=normal_user.janeway_account,
        content_type_id=ContentType.objects.get_for_model(last_version.cover_letter.object).pk,
        object_id=last_version.cover_letter.object.pk,
        permission=PermissionAssignment.PermissionType.NO_NAMES,
        permission_secondary=PermissionAssignment.BinaryPermissionType.DENY,
    ).exists()

    review_assignment_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_review_assignment",
        journal=assigned_article.journal,
        request=fake_request,
        context={"article": assigned_article, "reviewer": normal_user.janeway_account},
        template_is_setting=True,
    )
    url = reverse(
        "wjs_evaluate_review",
        kwargs={"assignment_id": assignment.pk},
    )
    acceptance_url = f"{url}?access_code={assigned_article.reviewassignment_set.first().access_code}"
    # 1 notification to the reviewer (by AssignToReviewer)
    # Check emails
    assert len(mail.outbox) == 1
    emails = [m for m in mail.outbox if m.to[0] == normal_user.email]
    assert len(emails) == 1
    assert review_assignment_subject in emails[0].subject
    assert assigned_article.journal.code in emails[0].subject
    assert "You have been invited" not in emails[0].body
    assert acceptance_url in emails[0].body.replace("\n", "")  # ATM, URL is broken by newline... why???
    assert "random message" in emails[0].body
    # Check messages
    assert Message.objects.count() == 1
    message_to_invited_user = Message.objects.first()
    assert message_to_invited_user.subject == review_assignment_subject
    assert "random message" in message_to_invited_user.body
    assert acceptance_url in message_to_invited_user.body
    assert "You have been invited" not in message_to_invited_user.body
    assert message_to_invited_user.message_type == Message.MessageTypes.SYSTEM
    assert message_to_invited_user.actor == section_editor.janeway_account
    assert list(message_to_invited_user.recipients.all()) == [normal_user.janeway_account]


@pytest.mark.django_db
def test_cannot_assign_to_reviewer_if_revision_requested(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
):
    """A reviewer cannot be assigned if a revision request is in progress."""
    fake_request.user = section_editor.janeway_account
    form_data = {
        "decision": ArticleWorkflow.Decisions.MINOR_REVISION,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()

    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=normal_user.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
            "message": "random message",
        },
        request=fake_request,
    )
    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED

    with pytest.raises(ValueError, match="Transition conditions not met"):
        service.run()

    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED
    # Prepare templates
    revision_request_message_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_request_revisions",
        journal=assigned_article.journal,
        request=fake_request,
        context={
            "minor_revision": form_data["decision"] == ArticleWorkflow.Decisions.MINOR_REVISION,
            "major_revision": form_data["decision"] == ArticleWorkflow.Decisions.MAJOR_REVISION,
        },
        template_is_setting=True,
    )
    revision = EditorRevisionRequest.objects.get(
        article=assigned_article,
        review_round=assigned_article.reviewround_set.get(),
    )
    revision_request_message_body = render_template_from_setting(
        setting_group_name="email",
        setting_name="request_revisions",
        journal=assigned_article.journal,
        request=fake_request,
        context={
            "article": assigned_article,
            "request": None,
            "revision": revision,
            "decision": form_data["decision"],
            "user_message_content": form_data["decision_editor_report"],
            "withdraw_notice": form_data["withdraw_notice"],
            "skip": False,
            "minor_revision": form_data["decision"] == ArticleWorkflow.Decisions.MINOR_REVISION,
            "major_revision": form_data["decision"] == ArticleWorkflow.Decisions.MAJOR_REVISION,
        },
        template_is_setting=True,
    )
    # Try to avoid test-rot and simplify comparison:
    revision_request_message_body = raw(revision_request_message_body)
    # Check message
    assert Message.objects.count() == 1
    message_to_correspondence_author = Message.objects.get()
    assert message_to_correspondence_author.subject == revision_request_message_subject
    assert revision_request_message_body in raw(message_to_correspondence_author.body)
    assert message_to_correspondence_author.message_type == Message.MessageTypes.SYSTEM
    assert message_to_correspondence_author.actor == section_editor.janeway_account
    assert list(message_to_correspondence_author.recipients.all()) == [assigned_article.correspondence_author]
    # Check email
    assert len(mail.outbox) == 1
    mail_to_correspondence_author = mail.outbox[0]
    assert revision_request_message_subject in mail_to_correspondence_author.subject
    # If message must be split, check that the first part is in the email body
    if Message.SPLIT_MARKER in revision_request_message_body:
        assert revision_request_message_body.partition(Message.SPLIT_MARKER)[0] in raw(
            mail_to_correspondence_author.body
        )
    else:
        assert revision_request_message_body in raw(mail_to_correspondence_author.body)
    assert (
        mail_to_correspondence_author.from_email
        == get_setting(
            "general",
            "from_address",
            assigned_article.journal,
        ).processed_value
    )
    assert mail_to_correspondence_author.from_email != section_editor.email
    assert list(mail_to_correspondence_author.recipients()) == [assigned_article.correspondence_author.email]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "revision_type,has_previous_assignment",
    (
        (ArticleWorkflow.Decisions.MINOR_REVISION, False),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, False),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, False),
        (ArticleWorkflow.Decisions.MINOR_REVISION, True),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, True),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, True),
    ),
)
def test_assign_to_reviewer_after_revision(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
    review_settings,
    revision_type: str,
    has_previous_assignment: bool,
):
    """
    AssignToReviewer context contains flags for each revision type and customized based on reviewer history.

    For technical revision the review assignment is not considered because it does not trigger a new
     review round and the generated context refers to the same review round.
    """
    fake_request.user = section_editor.janeway_account
    form_data = {
        "decision": revision_type,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    if has_previous_assignment:
        review_assignment = _create_review_assignment(
            fake_request=fake_request,
            reviewer_user=normal_user,
            assigned_article=assigned_article,
        )
        # fake a "completed" review assignment
        review_assignment.date_accepted = localtime(now())
        review_assignment.is_complete = True
        review_assignment.save()

    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()
    revision_request = EditorRevisionRequest.objects.get(article=assigned_article)
    revision_request.date_completed = now()
    revision_request.save()
    restart_review_process_after_revision_submission(revision=revision_request)

    acceptance_due_date = localtime(now()).date() + datetime.timedelta(days=7)
    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        reviewer=normal_user.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": acceptance_due_date,
            "message": "random message",
        },
        request=fake_request,
    )
    assignment = service.run()
    context = service._get_message_context()

    if revision_type == ArticleWorkflow.Decisions.MINOR_REVISION:
        assert context["minor_revision"]
        assert not context["major_revision"]
    elif revision_type == ArticleWorkflow.Decisions.MAJOR_REVISION:
        assert not context["minor_revision"]
        assert context["major_revision"]
    elif revision_type == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
        assert not context["minor_revision"]
        assert not context["major_revision"]
    assert context["article"] == assigned_article
    assert context["journal"] == assigned_article.journal
    assert context["request"] == fake_request
    assert context["user_message_content"] == "random message"
    assert context["review_assignment"] == assignment
    assert context["acceptance_due_date"] == acceptance_due_date
    assert context["reviewer"] == normal_user.janeway_account
    if revision_type == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
        already_reviewed = False
    else:
        already_reviewed = has_previous_assignment
    assert context["already_reviewed"] == already_reviewed


@pytest.mark.django_db
def test_assign_to_reviewer_delete_editor_reminder(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
    review_settings,
):
    """
    EDMD* reminders are deleted when the editor assigns a new reviewer.
    """
    fake_request.user = section_editor.janeway_account
    review_assignment = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=normal_user,
        assigned_article=assigned_article,
    )
    _submit_review(review_assignment, fake_request)

    # We want to test that we have exactly one reminder per type. get() ensure against multiple reminder count per code
    assert Reminder.objects.all().count() == 3
    assert Reminder.objects.get(code=Reminder.ReminderCodes.EDITOR_SHOULD_MAKE_DECISION_1)
    assert Reminder.objects.get(code=Reminder.ReminderCodes.EDITOR_SHOULD_MAKE_DECISION_2)
    assert Reminder.objects.get(code=Reminder.ReminderCodes.EDITOR_SHOULD_MAKE_DECISION_3)

    acceptance_due_date = localtime(now()).date() + datetime.timedelta(days=7)
    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        reviewer=normal_user.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": acceptance_due_date,
            "message": "random message",
        },
        request=fake_request,
    )
    service.run()

    # We want to test that we have exactly one reminder per type. get() ensure against multiple reminder count per code
    assert Reminder.objects.all().count() == 3
    assert Reminder.objects.get(code=Reminder.ReminderCodes.REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_1)
    assert Reminder.objects.get(code=Reminder.ReminderCodes.REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_2)
    assert Reminder.objects.get(code=Reminder.ReminderCodes.REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_3)


@pytest.mark.django_db
def test_assign_to_reviewer_fails_no_form(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
):
    """A reviewer cannot be assigned if the review form is not assigned."""
    fake_request.user = section_editor.janeway_account

    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=normal_user.janeway_account,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
            "message": "random message",
        },
        request=fake_request,
    )
    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.stage == "Assigned"
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    with pytest.raises(ValueError, match="Cannot assign review"):
        service.run()

    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.stage == "Assigned"
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert len(mail.outbox) == 0
    # Check messages
    assert Message.objects.count() == 0


@pytest.mark.django_db
def test_assign_to_reviewer_no_editor(
    fake_request: HttpRequest,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
):
    """A reviewer cannot be assigned if the requestor is not an editor."""
    fake_request.user = normal_user.janeway_account

    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=normal_user.janeway_account,
        editor=normal_user.janeway_account,
        form_data={
            "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
            "message": "random message",
        },
        request=fake_request,
    )
    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("editor")
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert service.check_editor_conditions(assigned_article.articleworkflow, normal_user.janeway_account) is False
    assert service.check_reviewer_conditions(assigned_article.articleworkflow, normal_user.janeway_account) is True

    with pytest.raises(ValueError, match="Transition conditions not met"):
        service.run()

    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("editor")
    assert normal_user.janeway_account not in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.stage == "Assigned"
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert len(mail.outbox) == 0
    # Check messages
    assert Message.objects.count() == 0


@pytest.mark.django_db
def test_assign_to_reviewer_author(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    assigned_article: submission_models.Article,
):
    """A reviewer cannot be assigned if the reviewer is one of the article authors."""
    fake_request.user = section_editor.janeway_account

    author = assigned_article.author_accounts.first()
    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=author,
        editor=section_editor.janeway_account,
        form_data={
            "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
            "message": "random message",
        },
        request=fake_request,
    )
    assert author not in assigned_article.journal.users_with_role("reviewer")
    assert section_editor.janeway_account in assigned_article.journal.users_with_role("section-editor")
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert service.check_editor_conditions(assigned_article.articleworkflow, section_editor.janeway_account) is True
    assert service.check_reviewer_conditions(assigned_article.articleworkflow, author) is False

    with pytest.raises(ValueError, match="Transition conditions not met"):
        service.run()

    assert author not in assigned_article.journal.users_with_role("reviewer")
    assert section_editor.janeway_account in assigned_article.journal.users_with_role("section-editor")
    assert assigned_article.stage == "Assigned"
    assert assigned_article.reviewassignment_set.count() == 0
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert len(mail.outbox) == 0
    # Check messages
    assert Message.objects.count() == 0


@pytest.mark.django_db
def test_invite_reviewer(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
):
    """A user can be invited and a user a review assignment must be created."""
    fake_request.user = section_editor.janeway_account

    user_data = {
        "first_name": fake_factory.first_name(),
        "last_name": fake_factory.last_name(),
        "suffix": fake_factory.suffix(),
        "email": fake_factory.email(),
        "message": "random message",
        "author_note_visible": True,
    }

    service = InviteReviewer(
        workflow=assigned_article.articleworkflow,
        editor=section_editor.janeway_account,
        form_data=user_data,
        request=fake_request,
    )
    assert not JCOMProfile.objects.filter(email=user_data["email"]).exists()
    assert assigned_article.reviewassignment_set.count() == 0

    invited_user = service.run()
    assigned_article.refresh_from_db()
    invitation_token = generate_token(user_data["email"], assigned_article.journal.code)

    assert invited_user.janeway_account in assigned_article.journal.users_with_role("reviewer")
    assert not invited_user.is_active
    assert assigned_article.stage == "Under Review"
    assert assigned_article.reviewassignment_set.count() == 1
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assignment = assigned_article.reviewassignment_set.first()
    assert assignment.reviewer == invited_user.janeway_account
    assert assignment.editor == section_editor.janeway_account
    last_version = assigned_article.articleworkflow.get_review_versions(invited_user.janeway_account)[0]
    assert PermissionAssignment.objects.filter(
        user=invited_user.janeway_account,
        content_type_id=ContentType.objects.get_for_model(last_version.cover_letter.object).pk,
        object_id=last_version.cover_letter.object.pk,
        permission=PermissionAssignment.PermissionType.NO_NAMES,
        permission_secondary=PermissionAssignment.BinaryPermissionType.ALL,
    ).exists()

    review_assignment_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_review_assignment",
        journal=assigned_article.journal,
        request=fake_request,
        context={"article": assigned_article, "reviewer": invited_user.janeway_account},
        template_is_setting=True,
    )
    url = reverse(
        "wjs_evaluate_review",
        kwargs={"token": invitation_token, "assignment_id": assigned_article.reviewassignment_set.first().pk},
    )
    acceptance_url = f"{url}?access_code={assigned_article.reviewassignment_set.first().access_code}"

    # 1 notification to the reviewer (by InviteReviewer)
    # Check emails
    assert len(mail.outbox) == 1
    emails = [m for m in mail.outbox if m.to[0] == invited_user.email]
    assert len(emails) == 1
    assert review_assignment_subject in emails[0].subject
    assert assigned_article.journal.code in emails[0].subject
    assert "is a diamond open-access" in emails[0].body
    assert acceptance_url in emails[0].body.replace("\n", "")  # ATM, URL is broken by newline... why???
    assert "random message" in emails[0].body
    # Check messages
    assert Message.objects.count() == 1
    message_to_invited_user = Message.objects.first()
    assert message_to_invited_user.subject == review_assignment_subject
    assert "random message" in message_to_invited_user.body
    assert acceptance_url in message_to_invited_user.body
    assert "is a diamond open-access" in message_to_invited_user.body
    assert message_to_invited_user.message_type == Message.MessageTypes.SYSTEM
    assert message_to_invited_user.actor == section_editor.janeway_account
    assert list(message_to_invited_user.recipients.all()) == [invited_user.janeway_account]


@pytest.mark.parametrize("accept_gdpr", (True, False))
@pytest.mark.django_db
def test_handle_accept_invite_reviewer(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
    review_assignment_invited_user: review_models.ReviewAssignment,
    accept_gdpr: bool,
):
    """If the user accepts the invitation, assignment is accepted and user is confirmed if they accept GDPR."""

    invited_user = review_assignment_invited_user.reviewer
    assignment = assigned_article.reviewassignment_set.first()
    additional_comments = "Additional comments"
    evaluate_data = {
        "reviewer_decision": "1",
        "accept_gdpr": accept_gdpr,
        "additional_comments": additional_comments,
        "date_due": localtime(now()).date() + datetime.timedelta(days=21),
    }

    # Message related to the editor assignment
    assert Message.objects.count() == 1
    fake_request.user = invited_user
    evaluate = EvaluateReview(
        assignment=assignment,
        reviewer=invited_user,
        editor=section_editor.janeway_account,
        form_data=evaluate_data,
        request=fake_request,
        token=invited_user.jcomprofile.invitation_token,
    )
    if accept_gdpr:
        evaluate.run()
    else:
        with pytest.raises(ValidationError, match="Transition conditions not met"):
            evaluate.run()
    assignment.refresh_from_db()
    invited_user.refresh_from_db()
    invited_user.jcomprofile.refresh_from_db()

    if accept_gdpr:
        # Expected message:
        # - invitation to reviewer (note to reviewer)
        # - reviewer's acceptance - reviewer_acknowledgement (from rev to ed: rev accepts/declines assignment)
        # - acknowledgement to reviewer - review_accept_acknowledgement (from ed to rev: ed thanks rev for accepting)
        assert Message.objects.count() == 3
        # Message related to the reviewer accepting the assignment
        message = Message.objects.get(recipients__in=[section_editor.janeway_account])
        assert message.actor == invited_user
        assert list(message.recipients.all()) == [section_editor.janeway_account]
        context = {
            "article": assignment.article,
            "request": fake_request,
            "review_assignment": assignment,
            "review_url": reverse("wjs_review_review", kwargs={"assignment_id": assignment.id}),
            "additional_comments": additional_comments,
        }

        message_subject = render_template_from_setting(
            setting_group_name="email_subject",
            setting_name="subject_reviewer_acknowledgement",
            journal=assignment.article.journal,
            request=fake_request,
            context=context,
            template_is_setting=True,
        )
        message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="reviewer_acknowledgement",
            journal=assignment.article.journal,
            request=fake_request,
            context=context,
            template_is_setting=True,
        )
        assert message.subject == message_subject
        assert message.body == message_body
    else:
        # No new message created
        assert Message.objects.count() == 1
    default_review_days = int(get_setting("general", "default_review_days", fake_request.journal).value)

    assert not assignment.date_declined
    assert not assignment.is_complete
    calculated_date = localtime(now()).date() + datetime.timedelta(default_review_days)
    assert assignment.date_due == calculated_date

    if accept_gdpr:
        assert invited_user.is_active
        assert invited_user.jcomprofile.gdpr_checkbox
        assert not invited_user.jcomprofile.invitation_token
        assert assignment.date_accepted
    else:
        assert not invited_user.is_active
        assert not invited_user.jcomprofile.gdpr_checkbox
        assert invited_user.jcomprofile.invitation_token
        assert not assignment.date_accepted


@pytest.mark.parametrize("accept_gdpr", (True, False))
@pytest.mark.django_db
def test_handle_decline_invite_reviewer(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
    review_assignment_invited_user: review_models.ReviewAssignment,
    accept_gdpr: bool,
):
    """If the user declines the invitation, assignment is declined and user is confirmed if they accept GDPR."""

    invited_user = review_assignment_invited_user.reviewer
    assignment = assigned_article.reviewassignment_set.first()
    fake_request.GET = {"access_code": assignment.access_code}
    additional_comments = "Additional comments"
    evaluate_data = {
        "reviewer_decision": "0",
        "accept_gdpr": accept_gdpr,
        "additional_comments": additional_comments,
    }

    # Message related to the editor assignment
    assert Message.objects.count() == 1

    fake_request.user = invited_user
    evaluate = EvaluateReview(
        assignment=assignment,
        reviewer=invited_user,
        editor=section_editor.janeway_account,
        form_data=evaluate_data,
        request=fake_request,
        token=invited_user.jcomprofile.invitation_token,
    )
    evaluate.run()
    assignment.refresh_from_db()
    invited_user.refresh_from_db()
    # Regardless of the value of accept_gdpr, the message is created and sent
    # See also test_logic.test_handle_accept_invite_reviewer()
    assert Message.objects.count() == 3
    # Message related to the reviewer declining the assignment
    message = Message.objects.get(recipients__in=[section_editor.janeway_account])
    assert message.actor == invited_user
    assert list(message.recipients.all()) == [section_editor.janeway_account]
    context = {
        "article": assignment.article,
        "request": fake_request,
        "review_assignment": assignment,
        "review_url": reverse("wjs_review_review", kwargs={"assignment_id": assignment.id}),
        "additional_comments": additional_comments,
    }
    message_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_reviewer_acknowledgement",
        journal=assignment.article.journal,
        request=fake_request,
        context=context,
        template_is_setting=True,
    )
    message_body = render_template_from_setting(
        setting_group_name="email",
        setting_name="reviewer_acknowledgement",
        journal=assignment.article.journal,
        request=fake_request,
        context=context,
        template_is_setting=True,
    )
    assert message.subject == message_subject
    assert message.body == message_body
    default_review_days = int(get_setting("general", "default_review_days", fake_request.journal).value)
    # Notification is from the system, not from the reviewer
    assert invited_user.signature not in message.body
    assert f"{assignment.article.journal.code} Journal" in message.body

    assert invited_user.is_active == accept_gdpr
    assert invited_user.jcomprofile.gdpr_checkbox == accept_gdpr
    assert bool(invited_user.jcomprofile.invitation_token) != accept_gdpr
    assert not assignment.date_accepted
    assert assignment.date_declined
    assert assignment.is_complete
    assert assignment.date_due == localtime(now()).date() + datetime.timedelta(default_review_days)


@pytest.mark.django_db
def test_handle_update_due_date_in_evaluate_review_one_day_in_the_future(
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
    review_assignment: review_models.ReviewAssignment,
):
    """
    Test what happens if the user decides to postpone the due date, and it's just one day in the future with respect
    to the current due date.
    """

    invited_user = review_assignment.reviewer
    fake_request.GET = {"access_code": review_assignment.access_code}

    default_review_days = int(get_setting("general", "default_review_days", fake_request.journal).value)
    default_review_days_plus_one = default_review_days + 1
    default_date_due = localtime(now()).date() + datetime.timedelta(days=default_review_days)
    new_date_due = localtime(now()).date() + datetime.timedelta(days=default_review_days_plus_one)
    # Check that the new date due is not too far in the future (i.e. it does not trigger an EO message/notification)
    assert default_review_days_plus_one < settings.REVIEW_REQUEST_DATE_DUE_MAX_THRESHOLD
    # Please note that Janeway' quick_assign() sets date_due as timezone.now() + timedelta(something), so it's a
    # datetime.datetime object
    assert review_assignment.date_due == default_date_due

    evaluate_data = {"reviewer_decision": "2", "date_due": new_date_due}

    # Message related to the editor assignment
    assert Message.objects.count() == 1

    fake_request.user = invited_user
    evaluate = EvaluateReview(
        assignment=review_assignment,
        reviewer=invited_user,
        editor=review_assignment.editor,
        form_data=evaluate_data,
        request=fake_request,
        token=invited_user.jcomprofile.invitation_token,
    )
    evaluate.run()
    review_assignment.refresh_from_db()

    # No new message created
    assert Message.objects.count() == 1

    # check that the due date is updated
    # In the database ReviewAssignment.date_due is a DateField, so when loaded from the db it's a datetime.date object
    assert review_assignment.date_due == new_date_due


@pytest.mark.django_db
def test_handle_update_due_date_in_evaluate_review_far_in_the_future_triggers_a_message_to_eo(
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
    review_assignment: review_models.ReviewAssignment,
):
    """
    Test what happens if the user decides to postpone the due date, and it's "far" in the future, so to trigger an EO
    message/notification.
    """

    invited_user = review_assignment.reviewer
    fake_request.GET = {"access_code": review_assignment.access_code}

    default_review_days = int(get_setting("general", "default_review_days", fake_request.journal).value)
    days_far_in_the_future = default_review_days + settings.REVIEW_REQUEST_DATE_DUE_MAX_THRESHOLD + 1
    default_date_due = localtime(now()).date() + datetime.timedelta(days=default_review_days)
    new_date_due = localtime(now()).date() + datetime.timedelta(days=days_far_in_the_future)
    # Please note that Janeway' quick_assign() sets date_due as timezone.now() + timedelta(something), so it's a
    # datetime.datetime object
    assert review_assignment.date_due == default_date_due

    evaluate_data = {"reviewer_decision": "2", "date_due": new_date_due}

    eo_message_subject = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="due_date_far_future_subject",
        request=fake_request,
        context={"reviewer": review_assignment.reviewer},
        journal=fake_request.journal,
    )

    # Message related to the editor assignment
    assert Message.objects.count() == 1
    assert Message.objects.first().subject != eo_message_subject

    fake_request.user = invited_user
    evaluate = EvaluateReview(
        assignment=review_assignment,
        reviewer=invited_user,
        editor=review_assignment.editor,
        form_data=evaluate_data,
        request=fake_request,
        token=invited_user.jcomprofile.invitation_token,
    )
    evaluate.run()
    review_assignment.refresh_from_db()

    # One new message created
    assert Message.objects.count() == 2
    eo_message = Message.objects.get(subject=eo_message_subject)
    assert list(eo_message.recipients.all()) == [get_eo_user(review_assignment.article)]

    # check that the due date is updated
    # In the database ReviewAssignment.date_due is a DateField, so when loaded from the db it's a datetime.date object
    assert review_assignment.date_due == new_date_due


@pytest.mark.django_db
def test_handle_update_due_date_in_evaluate_review_in_the_past(
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
    review_assignment: review_models.ReviewAssignment,
):
    """If the user decides to postpone the due date, and it's in the past with respect to the current due date."""

    invited_user = review_assignment.reviewer
    fake_request.GET = {"access_code": review_assignment.access_code}

    default_review_days = int(get_setting("general", "default_review_days", fake_request.journal).value)
    # Janeway' quick_assign() sets date_due as timezone.now() + timedelta(something), so it's a datetime.datetime
    assert review_assignment.date_due == localtime(now()).date() + datetime.timedelta(default_review_days)
    new_date_due = review_assignment.date_due - datetime.timedelta(days=1)

    evaluate_data = {"reviewer_decision": "2", "date_due": new_date_due}

    # Message related to the editor assignment
    assert Message.objects.count() == 1

    fake_request.user = invited_user
    evaluate = EvaluateReview(
        assignment=review_assignment,
        reviewer=invited_user,
        editor=review_assignment.editor,
        form_data=evaluate_data,
        request=fake_request,
        token=invited_user.jcomprofile.invitation_token,
    )
    evaluate.run()
    review_assignment.refresh_from_db()

    # No new message created
    assert Message.objects.count() == 1

    # Check that the low level logic class allows to update the due date even if it's in the past
    # In the database ReviewAssignment.date_due is a DateField, so when loaded from the db it's a datetime.date object
    assert review_assignment.date_due == new_date_due


# TODO: test failure in AssignToReviewer are bubbled up


@pytest.mark.django_db
def test_invite_reviewer_but_user_already_exists(
    fake_request: HttpRequest,
    section_editor: JCOMProfile,
    normal_user: JCOMProfile,
    assigned_article: submission_models.Article,
    review_form: review_models.ReviewForm,
):
    """A user can be invited but if the email is of an existing user the assignment is automatically created."""
    fake_request.user = section_editor.janeway_account

    user_data = {
        "first_name": normal_user.first_name,
        "last_name": normal_user.last_name,
        "email": normal_user.email,
        "message": "random message",
    }

    service = InviteReviewer(
        workflow=assigned_article.articleworkflow,
        editor=section_editor.janeway_account,
        form_data=user_data,
        request=fake_request,
    )
    assert JCOMProfile.objects.filter(email=user_data["email"]).exists()
    assert assigned_article.reviewassignment_set.count() == 0

    invited_user = service.run()
    assigned_article.refresh_from_db()

    assert invited_user == normal_user
    assert invited_user.janeway_account in assigned_article.journal.users_with_role("reviewer")
    assert assigned_article.stage == "Under Review"
    assert assigned_article.reviewassignment_set.count() == 1
    assert assigned_article.reviewround_set.count() == 1
    assert assigned_article.reviewround_set.filter(round_number=1).count() == 1
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assignment = assigned_article.reviewassignment_set.first()
    assert assignment.reviewer == invited_user.janeway_account
    assert assignment.editor == section_editor.janeway_account
    assert len(mail.outbox) == 1
    # Check messages
    assert Message.objects.count() == 1
    subject_from_setting = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_review_assignment",
        journal=assigned_article.journal,
        request=fake_request,
        context={"reviewer": normal_user.janeway_account},
        template_is_setting=True,
    )
    message_to_reviewer = Message.objects.get(subject=subject_from_setting)
    assert "random message" in message_to_reviewer.body
    assert message_to_reviewer.message_type == Message.MessageTypes.SYSTEM
    assert message_to_reviewer.actor == section_editor.janeway_account
    assert list(message_to_reviewer.recipients.all()) == [normal_user.janeway_account]


@patch("plugins.wjs_review.logic.events_logic.Events.raise_event")
@pytest.mark.parametrize(
    "submit_final",
    (True, False),
)
@pytest.mark.django_db
def test_submit_review(
    raise_event,
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    review_form: review_models.ReviewForm,
    submit_final: bool,
):
    """
    If the reviewer submits a review, reviewassignment is marked as complete (and accepted if not).
    """

    assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(is_complete=False).count() == 1
    fake_request.user = review_assignment.reviewer
    _submit_review(review_assignment, fake_request, submit_final)
    assert assigned_article.reviewassignment_set.all().count() == 1
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=True).count() == 1

    if submit_final:
        # When submitting a review, reviewassignment is marked as accepted
        assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=False).count() == 1
        assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 1
        raise_event.assert_called_with(
            "on_review_complete",
            task_object=assigned_article,
            review_assignment=review_assignment,
            request=fake_request,
        )
    else:
        # review_assignment is not accepted by the user
        assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
        assert assigned_article.reviewassignment_set.filter(is_complete=False).count() == 1
        raise_event.assert_not_called()


@patch("plugins.wjs_review.logic.events_logic.Events.raise_event")
@pytest.mark.parametrize(
    "submit_final",
    (True, False),
)
@pytest.mark.django_db
def test_submit_review_messages(
    raise_event,
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    review_form: review_models.ReviewForm,
    submit_final: bool,
):
    """
    If the reviewer submits a review, two messages are created, and sent to the editor and
    the reviewer.
    """

    fake_request.user = review_assignment.reviewer
    assert Message.objects.count() == 1
    _submit_review(review_assignment, fake_request, submit_final)
    assert Message.objects.count() == 3
    message_to_the_reviewer = (
        Message.objects.filter(recipients__pk=review_assignment.reviewer.pk).order_by("created").last()
    )
    reviewer_message_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_review_complete_reviewer_acknowledgement",
        journal=assigned_article.journal,
        request=fake_request,
        context={
            "review_assignment": review_assignment,
            "article": assigned_article,
        },
        template_is_setting=True,
    )
    reviewer_message_body = render_template_from_setting(
        setting_group_name="email",
        setting_name="review_complete_reviewer_acknowledgement",
        journal=assigned_article.journal,
        request=fake_request,
        context={
            "review_assignment": review_assignment,
            "article": assigned_article,
        },
        template_is_setting=True,
    )
    assert message_to_the_reviewer.subject == reviewer_message_subject
    assert message_to_the_reviewer.body == reviewer_message_body
    assert message_to_the_reviewer.message_type == Message.MessageTypes.SYSTEM
    message_to_the_editor = Message.objects.get(recipients__pk=review_assignment.editor.pk)
    context = {
        "review_assignment": review_assignment,
        "article": assigned_article,
    }
    editor_message_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_review_complete_acknowledgement",
        journal=assigned_article.journal,
        request=fake_request,
        context=context,
        template_is_setting=True,
    )
    assert message_to_the_editor.subject == editor_message_subject
    editor_message_body = render_template_from_setting(
        setting_group_name="email",
        setting_name="review_complete_acknowledgement",
        journal=assigned_article.journal,
        request=fake_request,
        context=context,
        template_is_setting=True,
    )
    assert message_to_the_editor.body == editor_message_body.replace("<br/>", "<br>")  # FIXME: janeway settings?
    assert message_to_the_editor.message_type == Message.MessageTypes.SYSTEM


@pytest.mark.parametrize(
    "initial_state,decision,final_state",
    (
        (
            ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            "dispatch",
            ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED,
        ),
    ),
)
@pytest.mark.django_db
def test_handle_issues_to_selected(
    review_settings,
    fake_request: HttpRequest,
    article: submission_models.Article,
    eo_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    initial_state: str,
    decision: str,
    final_state: str,
):
    """
    If the EO deems a paper's issues not important, article.stage and workflow.state are set as expected.
    """
    article.stage = STAGE
    article.save()
    article.articleworkflow.state = initial_state
    article.articleworkflow.save()
    fake_request.user = eo_user
    # Reset email and messages just before running the service
    mail.outbox = []
    Message.objects.all().delete()

    handle = AdminActions(
        workflow=article.articleworkflow,
        user=eo_user,
        request=fake_request,
        decision="dispatch",
    )
    handle.run()
    article.refresh_from_db()
    article.articleworkflow.refresh_from_db()
    if decision == "dispatch":
        assert article.stage == STAGE
        assert article.articleworkflow.state == final_state
        assert Message.objects.count() == 1
        message = Message.objects.get()
        context = {
            "article": article,
            "request": fake_request,
        }
        requeue_article_subject = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="requeue_article_subject",
            journal=article.journal,
            request=fake_request,
            context=context,
            template_is_setting=True,
        )
        requeue_article_message = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="requeue_article_body",
            journal=article.journal,
            request=fake_request,
            context=context,
            template_is_setting=True,
        )
        assert message.subject == requeue_article_subject
        assert message.body == requeue_article_message
        assert message.message_type == message.MessageTypes.SYSTEM
        # no notification sent to EO
        assert message.recipients.count() == 0
        # no email because message verbosity is TIMELINE
        assert message.verbosity == Message.MessageVerbosity.TIMELINE
        assert len(mail.outbox) == 0


@pytest.mark.parametrize(
    "initial_state,decision,final_state",
    (
        (
            ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            "dispatch",
            ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED,
        ),
    ),
)
@pytest.mark.django_db
def test_handle_issues_to_selected_wrong_user(
    fake_request: HttpRequest,
    article: submission_models.Article,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    initial_state: str,
    decision: str,
    final_state: str,
):
    """
    If user validation fails in business logic, article stages are not changed.
    """
    article.articleworkflow.state = initial_state
    article.articleworkflow.save()
    fake_request.user = jcom_user
    # Reset email and messages just before calling HandleDecision.run()
    mail.outbox = []
    Message.objects.all().delete()

    with pytest.raises(ValidationError):
        handle = AdminActions(
            workflow=article.articleworkflow,
            user=jcom_user,
            request=fake_request,
            decision="dispatch",
        )
        handle.run()
    article.refresh_from_db()
    article.articleworkflow.refresh_from_db()
    if decision == "dispatch":
        assert article.stage == submission_models.STAGE_UNSUBMITTED
        assert article.articleworkflow.state == initial_state
        assert Message.objects.count() == 0
        assert len(mail.outbox) == 0


@pytest.mark.parametrize(
    "initial_state,decision",
    (
        (
            ArticleWorkflow.ReviewStates.EDITOR_SELECTED,
            "dispatch",
        ),
        (
            ArticleWorkflow.ReviewStates.SUBMITTED,
            "dispatch",
        ),
    ),
)
@pytest.mark.django_db
def test_handle_issues_to_selected_wrong_state(
    fake_request: HttpRequest,
    article: submission_models.Article,
    eo_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    initial_state: str,
    decision: str,
):
    """
    If initial state validation fails in business logic, article stages are not changed.
    """
    article.articleworkflow.state = initial_state
    article.articleworkflow.save()
    fake_request.user = eo_user
    # Reset email and messages just before calling HandleDecision.run()
    mail.outbox = []
    Message.objects.all().delete()

    with pytest.raises(ValidationError):
        handle = AdminActions(
            workflow=article.articleworkflow,
            user=eo_user,
            request=fake_request,
            decision="dispatch",
        )
        handle.run()
    article.refresh_from_db()
    article.articleworkflow.refresh_from_db()
    if decision == "dispatch":
        assert article.stage == submission_models.STAGE_UNSUBMITTED
        assert article.articleworkflow.state == initial_state
        assert Message.objects.count() == 0
        assert len(mail.outbox) == 0


@pytest.mark.parametrize(
    "initial_state,decision,final_state",
    (
        (
            ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ArticleWorkflow.Decisions.NOT_SUITABLE,
            ArticleWorkflow.ReviewStates.NOT_SUITABLE,
        ),
        (
            ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION,
            ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION,
        ),
    ),
)
@pytest.mark.django_db
def test_handle_admin_decision(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    eo_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    initial_state: str,
    decision: str,
    final_state: str,
):
    """
    When EO makes an admin-only decision, the article stage is updated and messages are created and sent.
    """
    assigned_article.articleworkflow.state = initial_state
    assigned_article.articleworkflow.save()
    fake_request.user = eo_user
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
    }
    # Reset email and messages just before calling HandleDecision.run()
    mail.outbox = []
    Message.objects.all().delete()
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=eo_user,
        request=fake_request,
        admin_form=True,
    )
    handle.run()
    assigned_article.refresh_from_db()
    if decision == ArticleWorkflow.Decisions.NOT_SUITABLE:
        assert assigned_article.stage == submission_models.STAGE_REJECTED
        assert assigned_article.articleworkflow.state == final_state
        review = assigned_article.reviewassignment_set.first()
        # Prepare subject and body
        message_context = {
            "article": assigned_article,
            "request": fake_request,
            "revision": None,
            "decision": form_data["decision"],
            "user_message_content": form_data["decision_editor_report"],
            "skip": False,
            "recipient": review.reviewer,
        }
        assert Message.objects.count() == 2
        withdrawn_message = Message.objects.first()
        not_suitable_message = Message.objects.last()
        not_suitable_message_subject = get_setting(
            setting_group_name="wjs_review",
            setting_name="review_decision_not_suitable_subject",
            journal=assigned_article.journal,
        ).processed_value
        not_suitable_message_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="review_decision_not_suitable_body",
            journal=assigned_article.journal,
            request=fake_request,
            context=message_context,
            template_is_setting=True,
        )
        not_suitable_message_body = raw(not_suitable_message_body)

        # See here for a map of which setting is used in each withdrawal situation:
        # https://gitlab.sissamedialab.it/wjs/specs/-/issues/1089#review-assignments-withdrawal
        withdrawn_message_subject = get_setting(
            setting_group_name="wjs_review",
            setting_name="editor_deassign_reviewer_subject",
            journal=assigned_article.journal,
        ).processed_value
        withdrawn_message_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="editor_deassign_reviewer_default",
            journal=assigned_article.journal,
            request=fake_request,
            context=message_context,
            template_is_setting=True,
        )
        # Try to avoid test-rot and simplify comparison:
        withdrawn_message_body = raw(withdrawn_message_body)

        # Check the message
        assert not_suitable_message.actor == eo_user.janeway_account
        assert list(not_suitable_message.recipients.all()) == [assigned_article.correspondence_author]
        assert not_suitable_message.subject == not_suitable_message_subject
        assert not_suitable_message_body in raw(not_suitable_message.body)
        assert withdrawn_message.actor == eo_user.janeway_account
        assert list(withdrawn_message.recipients.all()) == [review.reviewer]
        assert withdrawn_message.subject == withdrawn_message_subject
        assert withdrawn_message_body in raw(withdrawn_message.body)
        # Check the mail
        assert len(mail.outbox) == 2
        # In HandleDecision.run,
        # - first we _withdraw_unfinished_review_requests
        # - then we _log_not_suitable
        # so the _last_ email is the one about the "not suitable" notification to the author
        not_suitable_mail = mail.outbox[1]
        assert not_suitable_message_subject in not_suitable_mail.subject
        assert not_suitable_message_body in raw(not_suitable_message.body)
        withdrawn_mail = mail.outbox[0]
        assert withdrawn_message_subject in withdrawn_mail.subject
        assert withdrawn_message_body in raw(withdrawn_mail.body)


@pytest.mark.parametrize(
    "initial_state,decision,final_state",
    (
        (
            ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ArticleWorkflow.Decisions.NOT_SUITABLE,
            ArticleWorkflow.ReviewStates.NOT_SUITABLE,
        ),
        (
            ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION,
            ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION,
        ),
    ),
)
@pytest.mark.django_db
def test_handle_admin_decision_wrong_user(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    initial_state: str,
    decision: str,
    final_state: str,
):
    """
    If user validation fails in business logic, article stages are not changed.
    """
    assigned_article.articleworkflow.state = initial_state
    assigned_article.articleworkflow.save()
    fake_request.user = jcom_user
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
    }
    # Reset email and messages just before calling HandleDecision.run()
    mail.outbox = []
    Message.objects.all().delete()
    with pytest.raises(ValidationError):
        handle = HandleDecision(
            workflow=assigned_article.articleworkflow,
            form_data=form_data,
            user=jcom_user,
            request=fake_request,
            admin_form=True,
        )
        handle.run()
    assigned_article.refresh_from_db()
    if decision == ArticleWorkflow.Decisions.NOT_SUITABLE:
        assert assigned_article.stage == submission_models.STAGE_UNDER_REVIEW
        assert assigned_article.articleworkflow.state == initial_state
    elif decision == ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION:
        assert assigned_article.stage == submission_models.STAGE_UNDER_REVIEW
        assert assigned_article.articleworkflow.state == initial_state


@pytest.mark.parametrize(
    "initial_state,decision,final_state",
    (
        (
            ArticleWorkflow.ReviewStates.EDITOR_SELECTED,
            ArticleWorkflow.Decisions.NOT_SUITABLE,
            ArticleWorkflow.ReviewStates.EDITOR_SELECTED,
        ),
        (
            ArticleWorkflow.ReviewStates.SUBMITTED,
            ArticleWorkflow.Decisions.NOT_SUITABLE,
            ArticleWorkflow.ReviewStates.SUBMITTED,
        ),
        (
            ArticleWorkflow.ReviewStates.EDITOR_SELECTED,
            ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION,
            ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION,
        ),
        (
            ArticleWorkflow.ReviewStates.SUBMITTED,
            ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION,
            ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION,
        ),
    ),
)
@pytest.mark.django_db
def test_handle_admin_decision_wrong_state(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    eo_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    initial_state: str,
    decision: str,
    final_state: str,
):
    """
    If initial state validation fails in business logic, article stages are not changed.
    """
    assigned_article.articleworkflow.state = initial_state
    assigned_article.articleworkflow.save()
    fake_request.user = eo_user
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
    }
    # Reset email and messages just before calling HandleDecision.run()
    mail.outbox = []
    Message.objects.all().delete()
    with pytest.raises(ValidationError):
        handle = HandleDecision(
            workflow=assigned_article.articleworkflow,
            form_data=form_data,
            user=eo_user,
            request=fake_request,
            admin_form=True,
        )
        handle.run()
    assigned_article.refresh_from_db()
    if decision == ArticleWorkflow.Decisions.NOT_SUITABLE:
        assert assigned_article.stage == submission_models.STAGE_UNDER_REVIEW
        assert assigned_article.articleworkflow.state == initial_state
    elif decision == ArticleWorkflow.Decisions.REQUIRES_RESUBMISSION:
        assert assigned_article.stage == submission_models.STAGE_UNDER_REVIEW
        assert assigned_article.articleworkflow.state == initial_state


@pytest.mark.parametrize(
    "decision,final_state",
    (
        (ArticleWorkflow.Decisions.ACCEPT, ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER),
        (ArticleWorkflow.Decisions.REJECT, ArticleWorkflow.ReviewStates.REJECTED),
        (ArticleWorkflow.Decisions.NOT_SUITABLE, ArticleWorkflow.ReviewStates.NOT_SUITABLE),
        (ArticleWorkflow.Decisions.MINOR_REVISION, ArticleWorkflow.ReviewStates.TO_BE_REVISED),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, ArticleWorkflow.ReviewStates.TO_BE_REVISED),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, ArticleWorkflow.ReviewStates.TO_BE_REVISED),
    ),
)
@pytest.mark.django_db
def test_handle_editor_decision(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    decision: str,
    final_state: str,
):
    """
    If the editor makes a decision, article.stage is set to the next workflow stage if decision is final
    and articleworkflow.state is updated according to the decision.
    """
    editor_user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    fake_request.user = jcom_user
    review_2 = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=jcom_user,
        assigned_article=assigned_article,
    )
    _submit_review(review_2, fake_request)
    # Ensure initial data is consistent: review_2 is accepted and complete, review_assignment is not
    assert assigned_article.reviewassignment_set.all().count() == 2
    assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=False).count() == 0
    assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 1

    fake_request.user = editor_user
    form_data = {
        "decision": decision,
        "withdraw_notice": "notice",
        **(
            {"decision_editor_report": "random message"}
            if decision != ArticleWorkflow.Decisions.TECHNICAL_REVISION
            else {}
        ),
    }
    if final_state not in (
        ArticleWorkflow.ReviewStates.ACCEPTED,
        ArticleWorkflow.ReviewStates.REJECTED,
        ArticleWorkflow.ReviewStates.NOT_SUITABLE,
    ):
        form_data["date_due"] = localtime(now()).date() + datetime.timedelta(days=7)
    # Reset email and messages just before calling HandleDecision.run()
    mail.outbox = []
    Message.objects.all().delete()
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=editor_user,
        request=fake_request,
    )
    editor_decision = handle.run()
    try:
        revision = EditorRevisionRequest.objects.get(
            article=assigned_article, review_round=assigned_article.current_review_round_object()
        )
        assert revision.editor_decision == editor_decision
    except EditorRevisionRequest.DoesNotExist:
        pass
    assigned_article.refresh_from_db()

    # We had an incomplete review assignment; when the editor makes a decision (except for technical revision),
    # these are withdrawn and the reviewer informed.
    # Test this case for all the states at once to ease detailed testing.
    message_template_context = {
        "article": assigned_article,
        "request": fake_request,
        "decision": form_data["decision"],
        "user_message_content": (
            form_data["decision_editor_report"]
            if form_data["decision"] != ArticleWorkflow.Decisions.TECHNICAL_REVISION
            else ""
        ),
        "withdraw_notice": form_data["withdraw_notice"],
        "skip": False,
        "recipient": review_assignment.reviewer,
    }
    review_withdraw_message_subject = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="editor_deassign_reviewer_subject",
        journal=assigned_article.journal,
        request=fake_request,
        context=message_template_context,
        template_is_setting=True,
    )

    # A paper that passes the acceptance checks goes straight to READY_FOR_TYPESETTER and the system logs it on the
    # timeline (specs#3178). We test it here and then remove it, so that the message counts below stay focused on
    # the decision-specific messages.
    if final_state == ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER:
        ready_subject = get_setting(
            setting_group_name="wjs_review",
            setting_name="ready_for_typesetter_subject",
            journal=assigned_article.journal,
        ).processed_value
        ready_message = Message.objects.get(subject=ready_subject)
        assert ready_message.verbosity == Message.MessageVerbosity.TIMELINE
        assert ready_message.actor == get_system_user(assigned_article.journal)
        ready_message.delete()

    # In all the cases except technical revision, pending review assignments are
    # withdrawn. In this case the reviewer receive a message to notify this
    # At this stage two messages exist:
    # - first message: RA withdraw notice to the reviewer, created in any case
    #   (which is always created before any further action thus it's guaranteed to be the first message in the queue)
    # - second message: decision specific message
    # In order to avoid duplicated code, we test the withdraw messages here and then remove withdraw notifications
    # to test condition-specific messages futher down the test
    # TECHNICAL_REVISION does not cause a withdrawal of the review assignment, so it's skipped here
    if decision not in (ArticleWorkflow.Decisions.TECHNICAL_REVISION,):
        # Message body is taken from the form, not from the setting as we use the setting only to initialize the form
        review_withdraw_message_body = form_data["withdraw_notice"]
        assert Message.objects.count() == 2
        withdrawn_review_message = Message.objects.order_by("created").first()
        assert withdrawn_review_message.subject == review_withdraw_message_subject
        assert review_withdraw_message_body == withdrawn_review_message.body
        assert withdrawn_review_message.message_type == Message.MessageTypes.SYSTEM
        assert len(mail.outbox) == 2
        withdrawn_review_mail = mail.outbox[0]
        assert review_withdraw_message_subject in withdrawn_review_mail.subject
        # If message must be split, check that the first part is in the email body
        if Message.SPLIT_MARKER in review_withdraw_message_body:
            assert review_withdraw_message_body.partition(Message.SPLIT_MARKER)[0] in raw(withdrawn_review_mail.body)
        else:
            assert review_withdraw_message_body in raw(withdrawn_review_mail.body)

        Message.objects.get(subject=review_withdraw_message_subject).delete()
        for message in mail.outbox:
            if review_withdraw_message_subject in message.subject:
                mail.outbox.remove(message)
                break

    if decision in (ArticleWorkflow.Decisions.MAJOR_REVISION, ArticleWorkflow.Decisions.MINOR_REVISION):
        # article is kept the as ON_WORKFLOW_ELEMENT_COMPLETE event is not triggered
        assert assigned_article.stage == submission_models.STAGE_UNDER_REVISION
        assert assigned_article.articleworkflow.state == final_state
        revision = EditorRevisionRequest.objects.get(
            article=assigned_article,
            review_round=review_assignment.review_round,
        )
        assert revision.editor_note == "random message"
        assert revision.date_due == form_data["date_due"]
        assert revision.type == form_data["decision"]
        # Prepare subjects and bodies
        message_template_context = {
            "article": assigned_article,
            "request": fake_request,
            "revision": revision,
            "major_revision": revision.type == ArticleWorkflow.Decisions.MAJOR_REVISION,
            "minor_revision": revision.type == ArticleWorkflow.Decisions.MINOR_REVISION,
            "tech_revision": revision.type == ArticleWorkflow.Decisions.TECHNICAL_REVISION,
            "decision": form_data["decision"],
            "user_message_content": (
                form_data["decision_editor_report"]
                if form_data["decision"] != ArticleWorkflow.Decisions.TECHNICAL_REVISION
                else ""
            ),
            "withdraw_notice": form_data["withdraw_notice"],
            "skip": False,
        }
        revision_request_message_subject = render_template_from_setting(
            setting_group_name="email_subject",
            setting_name="subject_request_revisions",
            journal=assigned_article.journal,
            request=fake_request,
            context=message_template_context,
            template_is_setting=True,
        )
        revision_request_message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="request_revisions",
            journal=assigned_article.journal,
            request=fake_request,
            context=message_template_context,
            template_is_setting=True,
        )
        revision_request_message_body = raw(revision_request_message_body)

        # Check the messages - withdraw message testsed above
        assert Message.objects.count() == 1
        revision_request_message = Message.objects.order_by("created").last()
        assert revision_request_message.subject == revision_request_message_subject
        assert revision_request_message_body in raw(revision_request_message.body)
        assert revision_request_message.message_type == Message.MessageTypes.SYSTEM
        # Check the emails - withdraw message testsed above
        assert len(mail.outbox) == 1
        revision_request_mail = mail.outbox[0]
        assert revision_request_message_subject in revision_request_mail.subject
        # If message must be split, check that the first part is in the email body
        if Message.SPLIT_MARKER in revision_request_message_body:
            assert revision_request_message_body.partition(Message.SPLIT_MARKER)[0] in raw(revision_request_mail.body)
        else:
            assert revision_request_message_body in raw(revision_request_mail.body)
    elif decision == ArticleWorkflow.Decisions.ACCEPT:
        assert assigned_article.stage == submission_models.STAGE_ACCEPTED
        assert assigned_article.articleworkflow.state == final_state
        # Prepare subject and body
        accept_message_subject = get_setting(
            setting_group_name="email_subject",
            setting_name="subject_review_decision_accept",
            journal=assigned_article.journal,
        ).processed_value
        accept_message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="review_decision_accept",
            journal=assigned_article.journal,
            request=fake_request,
            context={
                "article": assigned_article,
                "request": fake_request,
                "revision": None,
                "decision": form_data["decision"],
                "user_message_content": (
                    form_data["decision_editor_report"]
                    if form_data["decision"] != ArticleWorkflow.Decisions.TECHNICAL_REVISION
                    else ""
                ),
                "withdraw_notice": form_data["withdraw_notice"],
                "skip": False,
            },
            template_is_setting=True,
        )
        accept_message_body = raw(accept_message_body)

        # Check the message
        assert Message.objects.count() == 1
        accept_message = Message.objects.get()
        assert accept_message.actor == editor_user
        assert list(accept_message.recipients.all()) == [assigned_article.correspondence_author]
        assert accept_message_subject == accept_message.subject
        assert accept_message_body in raw(accept_message.body)
        assert accept_message.message_type == Message.MessageTypes.SYSTEM
        # Check that one email is sent by us (and not by Janeway)
        assert len(mail.outbox) == 1
        accept_mail = mail.outbox[0]
        assert accept_message_subject in accept_mail.subject
        # If message must be split, check that the first part is in the email body
        if Message.SPLIT_MARKER in accept_message_body:
            assert accept_message_body.partition(Message.SPLIT_MARKER)[0] in raw(accept_mail.body)
        else:
            assert accept_message_body in raw(accept_mail.body)
    elif decision == ArticleWorkflow.Decisions.NOT_SUITABLE:
        assert assigned_article.stage == submission_models.STAGE_REJECTED
        assert assigned_article.articleworkflow.state == final_state
        # Prepare subject and body
        not_suitable_message = Message.objects.get()
        not_suitable_message_subject = get_setting(
            setting_group_name="wjs_review",
            setting_name="review_decision_not_suitable_subject",
            journal=assigned_article.journal,
        ).processed_value
        not_suitable_message_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="review_decision_not_suitable_body",
            journal=assigned_article.journal,
            request=fake_request,
            context={
                "article": assigned_article,
                "request": fake_request,
                "revision": None,
                "decision": form_data["decision"],
                "user_message_content": (
                    form_data["decision_editor_report"]
                    if form_data["decision"] != ArticleWorkflow.Decisions.TECHNICAL_REVISION
                    else ""
                ),
                "withdraw_notice": form_data["withdraw_notice"],
                "skip": False,
            },
            template_is_setting=True,
        )
        not_suitable_message_body = raw(not_suitable_message_body)

        # Check the message
        assert Message.objects.count() == 1
        assert not_suitable_message.actor == editor_user
        assert list(not_suitable_message.recipients.all()) == [assigned_article.correspondence_author]
        assert not_suitable_message.subject == not_suitable_message_subject
        assert not_suitable_message_body in raw(not_suitable_message.body)
        # Check the mail
        assert len(mail.outbox) == 1
        not_suitable_mail = mail.outbox[0]
        assert not_suitable_message_subject in not_suitable_mail.subject
        # If message must be split, check that the first part is in the email body
        if Message.SPLIT_MARKER in not_suitable_message_body:
            assert not_suitable_message_body.partition(Message.SPLIT_MARKER)[0] in raw(not_suitable_mail.body)
        else:
            assert not_suitable_message_body in raw(not_suitable_mail.body)
    elif decision == ArticleWorkflow.Decisions.REJECT:
        assert assigned_article.stage == submission_models.STAGE_REJECTED
        assert assigned_article.articleworkflow.state == final_state
        # Prepare subject and body
        reject_message_subject = get_setting(
            setting_group_name="email_subject",
            setting_name="subject_review_decision_decline",
            journal=assigned_article.journal,
        ).processed_value
        reject_message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="review_decision_decline",
            journal=assigned_article.journal,
            request=fake_request,
            context={
                "article": assigned_article,
                "request": fake_request,
                "revision": None,
                "decision": form_data["decision"],
                "user_message_content": (
                    form_data["decision_editor_report"]
                    if form_data["decision"] != ArticleWorkflow.Decisions.TECHNICAL_REVISION
                    else ""
                ),
                "withdraw_notice": form_data["withdraw_notice"],
                "skip": False,
            },
            template_is_setting=True,
        )
        reject_message_body = raw(reject_message_body)

        # Check the message
        assert Message.objects.count() == 1
        reject_message = Message.objects.get()
        assert reject_message.actor == editor_user
        assert list(reject_message.recipients.all()) == [assigned_article.correspondence_author]
        assert reject_message.subject == reject_message_subject
        assert reject_message_body in raw(reject_message.body)
        assert reject_message.message_type == Message.MessageTypes.SYSTEM
        # Check that one email is sent by us (and not by Janeway)
        assert len(mail.outbox) == 1
        reject_mail = mail.outbox[0]
        assert reject_message_subject in reject_mail.subject
        # If message must be split, check that the first part is in the email body
        if Message.SPLIT_MARKER in reject_message_body:
            assert reject_message_body.partition(Message.SPLIT_MARKER)[0] in raw(reject_mail.body)
        else:
            assert reject_message_body in raw(reject_mail.body)
    elif decision == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
        # Article stage changes also for TRs; see wjs/specs#2267
        assert assigned_article.stage == submission_models.STAGE_UNDER_REVISION
        assert assigned_article.articleworkflow.state == final_state
        # Prepare subject and body
        technical_revision_message_subject = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="technical_revision_subject",
            journal=assigned_article.journal,
            request=fake_request,
            context={"article": assigned_article},
            template_is_setting=True,
        )
        technical_revision_message_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="technical_revision_body",
            journal=assigned_article.journal,
            request=fake_request,
            context={
                "article": assigned_article,
                "request": fake_request,
                "revision": revision,
                "decision": form_data["decision"],
                "user_message_content": None,
                "skip": False,
            },
            template_is_setting=True,
        )
        technical_revision_message_body = raw(technical_revision_message_body)

        # Check the message
        assert Message.objects.count() == 1
        technical_revision_message = Message.objects.get()
        assert technical_revision_message.actor == editor_user
        assert list(technical_revision_message.recipients.all()) == [assigned_article.correspondence_author]
        assert technical_revision_message.subject == technical_revision_message_subject
        assert technical_revision_message_body in raw(technical_revision_message.body)
        assert technical_revision_message.message_type == Message.MessageTypes.SYSTEM
        # Check that one email is sent by us (and not by Janeway)
        assert len(mail.outbox) == 1
        reject_mail = mail.outbox[0]
        assert reject_mail.recipients() == [assigned_article.correspondence_author.email]
        assert technical_revision_message_subject in reject_mail.subject
        # If message must be split, check that the first part is in the email body
        if Message.SPLIT_MARKER in technical_revision_message_body:
            assert technical_revision_message_body.partition(Message.SPLIT_MARKER)[0] in raw(reject_mail.body)
        else:
            assert technical_revision_message_body in raw(reject_mail.body)

    # Assert conditions on model instances
    if decision == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
        # All review assignments are marked as complete; the one that was pending when the editor decision was take is
        # marked as "withdrawn".
        assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
        assert assigned_article.reviewassignment_set.filter(date_declined__isnull=False).count() == 0
        assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 1
        assert assigned_article.reviewassignment_set.filter(decision="withdrawn").count() == 0
    else:
        # All review assignments are marked as complete; the one that was pending when the editor decision was take is
        # marked as "withdrawn".
        assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
        assert assigned_article.reviewassignment_set.filter(date_declined__isnull=False).count() == 0
        assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 2
        assert assigned_article.reviewassignment_set.filter(decision="withdrawn").count() == 1

    editor_decision = EditorDecision.objects.get(
        workflow=assigned_article.articleworkflow,
        review_round=assigned_article.articleworkflow.article.current_review_round_object(),
    )
    assert editor_decision.decision == decision
    if decision != ArticleWorkflow.Decisions.TECHNICAL_REVISION:
        assert editor_decision.decision_editor_report == form_data["decision_editor_report"]
    else:
        assert editor_decision.decision_editor_report == ""


@pytest.mark.xfail(reason="See wjs/specs#2268")
@pytest.mark.django_db
def test_multiple_metadata_changes(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
):
    """
    Test article "state" when multiple technical-revisions are done in the same version.

    Expect that:
    - A.stage changes to under-revision during TR and back to under-review when TR is completed
    - AW.state does not change (?)
    - At most one non-completed RevisionRequest exists at any moment
    - The EditorDecision is ???

    Ignoring, because tested elsewhere:
    - messages and notifications
    - existing review assignments are not closed

    """
    # Some aliases to ease the reader
    article = assigned_article
    author = article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(article).editor
    current_round = article.current_review_round_object()
    ra_1 = review_assignment
    reviewer = jcom_user

    fake_request.user = reviewer
    ra_2 = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer,
        assigned_article=article,
    )
    _submit_review(ra_2, fake_request)

    # Ensure initial data is consistent: ra_2 is accepted and complete, ra_1 is not
    assert article.reviewassignment_set.all().count() == len({ra_1, ra_2})
    assert article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
    assert article.reviewassignment_set.filter(date_declined__isnull=False).count() == 0
    assert article.reviewassignment_set.filter(is_complete=True).count() == 1
    assert article.reviewassignment_set.filter(decision="withdrawn").count() == 0

    # Let the editor request/allow a metadata change:
    fake_request.user = editor
    form_data = {
        "decision": ArticleWorkflow.Decisions.TECHNICAL_REVISION,
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    HandleDecision(
        workflow=article.articleworkflow,
        form_data=form_data,
        user=editor,
        request=fake_request,
    ).run()
    article.refresh_from_db()

    # Sanity check: 1 revision-request and 1 editor-decision only:
    assert EditorRevisionRequest.objects.filter(article=article, review_round=current_round).count() == 1
    assert EditorDecision.objects.filter(workflow=article.articleworkflow, review_round=current_round).count() == 1

    # Article stage changes also for TRs; see wjs/specs#2267
    assert article.stage == submission_models.STAGE_UNDER_REVISION
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED

    # Review assignment have not changed (same asserts as before):
    assert article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
    assert article.reviewassignment_set.filter(date_declined__isnull=False).count() == 0
    assert article.reviewassignment_set.filter(is_complete=True).count() == 1
    assert article.reviewassignment_set.filter(decision="withdrawn").count() == 0

    # Let the author perform the metadata change
    revision = EditorRevisionRequest.objects.get(article=assigned_article)
    view_obj = ArticleRevisionUpdate()
    view_obj.object = revision
    view_obj.confirm_version = False

    edit_form_class = view_obj._get_metadata_form_class()  # noqa: SLF001
    edit_form_data = {"title": "title", "abstract": "abstract"}
    edit_form = edit_form_class(data=edit_form_data, instance=revision)
    assert edit_form.is_valid()
    edit_form.save()

    confirm_form_class = view_obj.get_form_class()
    confirm_form_data = {"author_note": "author_note_edit", "confirm_cover_metadata": "on"}
    confirm_form = confirm_form_class(data=confirm_form_data, instance=revision, request=fake_request, user=author)
    assert confirm_form.is_valid()
    confirm_form.save()
    confirm_form.finish()
    assigned_article.refresh_from_db()
    revision.refresh_from_db()

    # Let the editor request/allow **another** metadata change:
    HandleDecision(
        workflow=article.articleworkflow,
        form_data=form_data,
        user=editor,
        request=fake_request,
    ).run()
    article.refresh_from_db()


@pytest.mark.django_db
def test_article_stage_and_metadata_change(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
):
    """
    Test article stage during and after a technical-revision has been requested and done.

    Expect that:
    - when an article is assigned to the editor, the article's stage is STAGE_ASSIGNED
    - after a reviewer is selected, the article stage is STAGE_UNDER_REVIEW
    - when a TR is requested, the A.stage moves to UNDER_REVISION
    - when a TR is submitted, the A.stage moves to ASSIGNED

    """
    # Some aliases to ease the reader
    article = assigned_article
    author = article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(article).editor
    current_round = article.current_review_round_object()
    reviewer = jcom_user

    # Check initial state: article is assigned to editor
    assert article.stage == submission_models.STAGE_ASSIGNED

    # Assign a reviewer
    fake_request.user = reviewer
    ra = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer,
        assigned_article=article,
    )
    article.refresh_from_db()

    # After reviewer is selected, article stage should be UNDER_REVIEW
    assert article.stage == submission_models.STAGE_UNDER_REVIEW

    # Create an OpenReviewMixin instance to test queryset filtering
    class TestOpenReviewMixin(OpenReviewMixin):
        def __init__(self, request, assignment_id):
            self.request = request
            self.kwargs = {"assignment_id": assignment_id}
            # Note that incomplete_review_only is set to "False"
            # only when OpenReviewMixin is used in views that show completed reviews.
            self.incomplete_review_only = True
            self.use_access_code = False
            self.allow_editor_access = False
            self.allow_typesetter_access = False

    # Before the editor requests the metadata change, check that the OpenReviewMixin queryset contains "ra"
    fake_request.user = reviewer.janeway_account
    mixin_before = TestOpenReviewMixin(fake_request, ra.pk)
    queryset_before = mixin_before.get_queryset()
    assert ra in queryset_before

    # Ensure initial data is consistent: ra is not complete
    assert article.reviewassignment_set.all().count() == len({ra})
    assert article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1

    # Let the editor request/allow a metadata change:
    fake_request.user = editor
    form_data = {
        "decision": ArticleWorkflow.Decisions.TECHNICAL_REVISION,
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    HandleDecision(
        workflow=article.articleworkflow,
        form_data=form_data,
        user=editor,
        request=fake_request,
    ).run()
    article.refresh_from_db()

    # Sanity check: 1 revision-request and 1 editor-decision only:
    assert EditorRevisionRequest.objects.filter(article=article, review_round=current_round).count() == 1
    assert EditorDecision.objects.filter(workflow=article.articleworkflow, review_round=current_round).count() == 1

    # Article stage changes also for TRs; see wjs/specs#2267
    assert article.stage == submission_models.STAGE_UNDER_REVISION
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED

    # While waiting for the author, check that the OpenReviewMixin queryset is not empty:
    # the article's stage is no longer UNDER_REVIEW, but it's not used anymore to filter review assignments.
    fake_request.user = reviewer.janeway_account
    mixin_during = TestOpenReviewMixin(fake_request, ra.pk)
    queryset_during = mixin_during.get_queryset()
    assert ra in queryset_during

    # Review assignment have not changed (same asserts as before):
    assert article.reviewassignment_set.all().count() == len({ra})
    assert article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1

    # Let the author perform the metadata change
    revision = EditorRevisionRequest.objects.get(article=assigned_article)
    view_obj = ArticleRevisionUpdate()
    view_obj.object = revision
    view_obj.confirm_version = False

    edit_form_class = view_obj._get_metadata_form_class()  # noqa: SLF001
    edit_form_data = {"title": "title", "abstract": "abstract"}
    edit_form = edit_form_class(data=edit_form_data, instance=revision)
    assert edit_form.is_valid()
    edit_form.save()

    confirm_form_class = view_obj.get_form_class()
    confirm_form_data = {"author_note": "author_note_edit", "confirm_cover_metadata": "on"}
    confirm_form = confirm_form_class(data=confirm_form_data, instance=revision, request=fake_request, user=author)
    assert confirm_form.is_valid()
    confirm_form.save()
    confirm_form.finish()
    assigned_article.refresh_from_db()
    revision.refresh_from_db()

    # After the technical revision is submitted, the article stage should be under-review,
    # because there are incomplete RAs
    assert article.stage == submission_models.STAGE_UNDER_REVIEW

    # After the author submits the revision, check that the OpenReviewMixin queryset is not empty
    fake_request.user = reviewer.janeway_account
    mixin_after = TestOpenReviewMixin(fake_request, ra.pk)
    queryset_after = mixin_after.get_queryset()
    assert ra in queryset_after


@pytest.mark.parametrize(
    ("decision", "confirm_version"),
    (
        (ArticleWorkflow.Decisions.MINOR_REVISION, True),
        (ArticleWorkflow.Decisions.MINOR_REVISION, False),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, True),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, False),
        # Tech-revision should never be solved by a confirm-previous-version!
        # No! (ArticleWorkflow.Decisions.TECHNICAL_REVISION, True),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, False),
        ("something", False),
    ),
)
@pytest.mark.django_db
def test_author_handle_revision(
    assigned_article: submission_models.Article,
    fake_request: HttpRequest,
    review_assignment: review_models.ReviewAssignment,
    decision: str,
    *,
    confirm_version: bool,
):
    """
    Author submitting a revision change the article state.

    If it's a technical revision, the author submits the updated article title and abstract as a first step and then
    submits the revision (which is handled by the AuthorHandleRevision service): we are actually testing the latter.

    In this case the revision round is not updated.

    If it's a minor or major revision, the author uploads updated files using an existing Janeway's view which does not
    trigger our logic and then submits the revision (which is handled by the AuthorHandleRevision service).
    """
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    author = assigned_article.correspondence_author
    fake_request.user = editor
    original_review_round = assigned_article.current_review_round()
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=WjsEditorAssignment.objects.get_current(assigned_article).editor,
        request=fake_request,
    )

    confirm_form_data = {}
    if decision not in HandleDecision._decision_handlers:
        with pytest.raises(ValidationError):
            handle.run()
    else:
        handle.run()
        assigned_article.refresh_from_db()
        revision = EditorRevisionRequest.objects.get(article=assigned_article)
        if confirm_version:
            # Setup the RevisionStorage:
            revision_start_view = RevisionStartConfirmView()
            revision_start_view._init_revision_flow(article_id=assigned_article.pk)

            # When using wjs_submission to process a revision, the last form has no data.
            # All data has already been collected in the step-forms.
            rs = RevisionStorage.objects.get(article=assigned_article)
            rs.data.update(
                {
                    "comments_editor": "author_note_confirm",
                    "submission_requirements": True,
                },
            )
            rs.save()

            # Article should always have `submission_requirements` set
            assigned_article.submission_requirements = True
            assigned_article.save()

            view_obj = SubmissionStep8View()
            view_obj.object = assigned_article
        else:
            view_obj = ArticleRevisionUpdate()
            view_obj.object = revision
            view_obj.confirm_version = confirm_version
        form_class = view_obj.get_form_class()

        if decision == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
            edit_form_class = view_obj._get_metadata_form_class()
            edit_form_data = {
                "title": "title",
                "abstract": "abstract",
            }
            edit_form = edit_form_class(data=edit_form_data, instance=revision)
            assert edit_form.is_valid()
            edit_form.save()
            if confirm_version:
                pass
            else:
                confirm_form_data = {
                    "author_note": "author_note_edit",
                    "confirm_cover_metadata": "on",
                }
        else:
            if confirm_version:
                pass
            else:
                confirm_form_data = {
                    "author_note": "author_note_edit",
                    "confirm_title": "on",
                    "confirm_styles": "on",
                    "confirm_blind": "on",
                    "confirm_cover": "on",
                }
        if confirm_version:
            form = form_class(
                data=confirm_form_data,
                instance=assigned_article,
                request=fake_request,
                step=8,
                revision=True,
            )
        else:
            # TBV: is this class correct?
            form = form_class(data=confirm_form_data, instance=revision, request=fake_request, user=author)
        assert form.is_valid()
        form.save()
        if not confirm_version:
            form.finish()
        assigned_article.refresh_from_db()
        revision.refresh_from_db()
        # we need a stable ordering of the messages because we pick them in specific order
        messages = Message.objects.all().order_by("created")
        assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
        if decision == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
            technical_revision_message_subject = render_template_from_setting(
                setting_group_name="wjs_review",
                setting_name="technical_revision_subject",
                journal=assigned_article.journal,
                request=fake_request,
                context={"article": assigned_article},
                template_is_setting=True,
            )
            technicalrevisions_complete_reviewer_notification_subject = render_template_from_setting(
                setting_group_name="wjs_review",
                setting_name="technicalrevisions_complete_reviewer_notification_subject",
                journal=assigned_article.journal,
                request=fake_request,
                context={"article": assigned_article},
                template_is_setting=True,
            )
            assert assigned_article.title == "title"
            assert assigned_article.abstract == "abstract"
            assert assigned_article.current_review_round() == original_review_round
            assert messages.count() == 4
            # messages.all()[0] contains reviewer invitation, ignore it
            # Author notification
            metadata_change_open_notification = messages.all()[1]
            assert metadata_change_open_notification.actor == editor
            assert list(metadata_change_open_notification.recipients.all()) == [assigned_article.correspondence_author]
            assert metadata_change_open_notification.subject == technical_revision_message_subject
            # Editor notification for updated metadata
            technical_revision_submission_editor_message = messages.all()[2]
            assert technical_revision_submission_editor_message.actor == get_system_user(
                journal=assigned_article.journal
            )
            assert list(technical_revision_submission_editor_message.recipients.all()) == [editor]
            assert (
                technical_revision_submission_editor_message.subject
                == technicalrevisions_complete_reviewer_notification_subject
            )
            # Reviewer notification for updated metadata
            technical_revision_submission_reviewer_message = messages.all()[3]
            assert technical_revision_submission_reviewer_message.actor == editor
            assert list(technical_revision_submission_reviewer_message.recipients.all()) == [
                review_assignment.reviewer
            ]
            assert (
                technical_revision_submission_reviewer_message.subject
                == technicalrevisions_complete_reviewer_notification_subject
            )
        else:
            assert assigned_article.current_review_round() == original_review_round + 1
            subject_request_revisions = render_template_from_setting(
                setting_group_name="email_subject",
                setting_name="subject_request_revisions",
                journal=assigned_article.journal,
                request=fake_request,
                context={
                    "article": assigned_article,
                    "major_revision": revision.type == ArticleWorkflow.Decisions.MAJOR_REVISION,
                    "minor_revision": revision.type == ArticleWorkflow.Decisions.MINOR_REVISION,
                },
                template_is_setting=True,
            )
            review_withdraw_notification_subject = render_template_from_setting(
                setting_group_name="wjs_review",
                setting_name="editor_deassign_reviewer_subject",
                journal=assigned_article.journal,
                request=fake_request,
                context={"article": assigned_article},
                template_is_setting=True,
            )
            subject_revisions_complete_receipt_subject = render_template_from_setting(
                setting_group_name="email_subject",
                setting_name="subject_revisions_complete_receipt",
                journal=assigned_article.journal,
                request=fake_request,
                context={"article": assigned_article},
                template_is_setting=True,
            )
            assert assigned_article.current_review_round() == original_review_round + 1
            assert messages.count() == 5
            # messages.all()[0] contains reviewer invitation, ignore it
            # Withdraw notification to reviewer
            review_withdraw_notification = messages.all()[1]
            assert review_withdraw_notification.actor == editor
            assert review_withdraw_notification.subject == review_withdraw_notification_subject
            assert list(review_withdraw_notification.recipients.all()) == [review_assignment.reviewer]
            # Author notification for revision request
            request_revisions_author_message = messages.all()[2]
            assert request_revisions_author_message.actor == editor
            assert list(request_revisions_author_message.recipients.all()) == [assigned_article.correspondence_author]
            assert request_revisions_author_message.subject == subject_request_revisions
            # Editor notification for revision submission
            revision_complete_editor_message = messages.all()[3]
            assert revision_complete_editor_message.actor == get_system_user(journal=assigned_article.journal)
            assert list(revision_complete_editor_message.recipients.all()) == [review_assignment.editor]
            assert revision_complete_editor_message.subject == subject_revisions_complete_receipt_subject
            # Author notification of successful revision submission
            revision_complete_author_message = messages.all()[4]
            assert revision_complete_author_message.actor == get_system_user(journal=assigned_article.journal)
            assert list(revision_complete_author_message.recipients.all()) == [assigned_article.correspondence_author]
            assert revision_complete_author_message.subject == subject_revisions_complete_receipt_subject
        if confirm_version:
            assert revision.author_note == "author_note_confirm"
        else:
            assert revision.author_note == "author_note_edit"


@pytest.mark.parametrize(
    "decision",
    (
        ArticleWorkflow.Decisions.MINOR_REVISION,
        ArticleWorkflow.Decisions.MAJOR_REVISION,
        ArticleWorkflow.Decisions.TECHNICAL_REVISION,
    ),
)
@pytest.mark.django_db
def test_author_submit_checklist(
    assigned_article: submission_models.Article,
    fake_request: HttpRequest,
    decision: str,
):
    """
    Author must submit the checklist before submitting a revision.
    """
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    fake_request.user = editor
    form_data = {
        "decision": decision,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=WjsEditorAssignment.objects.get_current(assigned_article).editor,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()
    revision = EditorRevisionRequest.objects.get(article=assigned_article)

    base_form_data = {
        "author_note": "author_note",
        "confirm_title": "on",
        "confirm_styles": "on",
        "confirm_blind": "on",
        "confirm_cover": "on",
    }
    for field in ["confirm_title", "confirm_styles", "confirm_blind", "confirm_cover"]:
        form_data = base_form_data.copy()
        form_data.pop(field)
        form = EditorRevisionRequestEditForm(data=form_data, instance=revision)
        assert not form.is_valid()
        assert form.check_for_potential_errors()


@pytest.mark.parametrize(
    "decision1,decision2",
    (
        (ArticleWorkflow.Decisions.MAJOR_REVISION, ArticleWorkflow.Decisions.MINOR_REVISION),
        (ArticleWorkflow.Decisions.MINOR_REVISION, ArticleWorkflow.Decisions.MAJOR_REVISION),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, ArticleWorkflow.Decisions.TECHNICAL_REVISION),
        (ArticleWorkflow.Decisions.MINOR_REVISION, ArticleWorkflow.Decisions.TECHNICAL_REVISION),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, ArticleWorkflow.Decisions.MINOR_REVISION),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, ArticleWorkflow.Decisions.MAJOR_REVISION),
    ),
)
@pytest.mark.django_db
def test_handle_multiple_revision_request_with_author_submission(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    decision1: str,
    decision2: str,
):
    """
    A second editor revision can be created after the author has submitted the first revision.
    """
    editor_user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    fake_request.user = editor_user

    form_data = {
        "decision": decision1,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=editor_user,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()
    revision = EditorRevisionRequest.objects.get(article=assigned_article)

    if decision1 == ArticleWorkflow.Decisions.TECHNICAL_REVISION:
        # submit technical revision
        form_class = model_forms.modelform_factory(
            submission_models.Article,
            fields=ArticleRevisionUpdate.meta_data_fields,
        )
        form_data = {
            "title": "title",
            "abstract": "abstract",
        }
        form = form_class(data=form_data, instance=assigned_article)
        assert form.is_valid()
        form.save()

    form_data = {
        "author_note": "author_note",
        "confirm_title": "on",
        "confirm_styles": "on",
        "confirm_blind": "on",
        "confirm_cover": "on",
    }
    form = EditorRevisionRequestEditForm(data=form_data, instance=revision)
    assert form.is_valid()
    form.save()

    # TODO specs#2347: remove the lines and fix revision initialization
    author = assigned_article.correspondence_author
    handler = AuthorHandleRevisionObsolete(revision=revision, form_data=form_data, user=author, request=fake_request)

    # specs#2347 handler = AuthorHandleRevision(request=fake_request, article=assigned_article)
    # specs#2347 handler.run()
    # specs#2347 assigned_article.refresh_from_db()
    # specs#2347 plugins.wjs_submission.revision.logic.SetupRevisionStorageFull()
    # specs#2347 ...

    handler.run()
    assigned_article.refresh_from_db()

    form_data = {
        "decision": decision2,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=editor_user,
        request=fake_request,
    )
    handle.run()
    new_revision = EditorRevisionRequest.objects.filter(article=assigned_article).last()
    assigned_article.refresh_from_db()
    assigned_article.articleworkflow.refresh_from_db()
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TO_BE_REVISED
    assert new_revision.type == decision2


@pytest.mark.parametrize(
    "decision1,decision2",
    (
        (ArticleWorkflow.Decisions.MAJOR_REVISION, ArticleWorkflow.Decisions.MINOR_REVISION),
        (ArticleWorkflow.Decisions.MINOR_REVISION, ArticleWorkflow.Decisions.MAJOR_REVISION),
        (ArticleWorkflow.Decisions.MAJOR_REVISION, ArticleWorkflow.Decisions.TECHNICAL_REVISION),
        (ArticleWorkflow.Decisions.MINOR_REVISION, ArticleWorkflow.Decisions.TECHNICAL_REVISION),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, ArticleWorkflow.Decisions.MINOR_REVISION),
        (ArticleWorkflow.Decisions.TECHNICAL_REVISION, ArticleWorkflow.Decisions.MAJOR_REVISION),
    ),
)
@pytest.mark.django_db
def test_handle_multiple_revision_request_no_author_submission(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
    decision1: str,
    decision2: str,
):
    """
    A second editor revision can never be created.

    I.e., when the paper is under revision by the author, the editor cannot ask another revision,
    no matter what kind of revision (major, minor, technical).
    """
    editor_user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    fake_request.user = editor_user

    form_data = {
        "decision": decision1,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=editor_user,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()

    form_data = {
        "decision": decision2,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=editor_user,
        request=fake_request,
    )
    with pytest.raises(ValidationError):
        handle.run()


@pytest.mark.django_db
def test_handle_withdraw_review_assignment(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    review_form: review_models.ReviewForm,
):
    """
    If the editor request a revision, pending review assignment are marked as withdrawn.
    """
    section_editor = WjsEditorAssignment.objects.get_current(assigned_article).editor

    reviewer_submitted = create_jcom_user("rev_submitted")
    reviewer_accepted = create_jcom_user("rev_accepted")
    reviewer_declined = create_jcom_user("rev_declined")

    fake_request.user = reviewer_submitted
    submitted_review = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer_submitted,
        assigned_article=assigned_article,
    )
    _submit_review(submitted_review, fake_request)

    fake_request.user = reviewer_accepted
    accepted_review = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer_accepted,
        assigned_article=assigned_article,
    )
    accepted_review.date_accepted = now()
    accepted_review.save()

    fake_request.user = reviewer_declined
    declined_review = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer_declined,
        assigned_article=assigned_article,
    )
    declined_review.date_declined = now()
    declined_review.date_accepted = None
    declined_review.is_complete = True
    declined_review.save()
    # Ensure initial data is consistent
    # review_assignment is not accepted by the user
    # submitted_review is accepted and submitted
    # accepted_review is accepted and not submitted
    # declined_review is declined
    assert assigned_article.reviewassignment_set.all().count() == 4
    assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=False).count() == 2
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=False).count() == 1
    assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 2

    fake_request.user = section_editor
    form_data = {
        "decision": ArticleWorkflow.Decisions.MINOR_REVISION,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    mail.outbox = []
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()

    # All review assignment are closed
    # review_assignment is withdrawn
    # submitted_review is accepted and submitted
    # accepted_review is withdrawn
    # declined_review is declined
    assert assigned_article.reviewassignment_set.all().count() == 4
    assert assigned_article.reviewassignment_set.filter(decision="withdrawn").count() == 2
    assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 4
    assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=False).count() == 2
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=False).count() == 1


@pytest.mark.django_db
def test_article_snapshot_on_revision_request(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
):
    """
    If the editor requests a revision, title, abstract and kwds are "saved" into article_history.
    """
    for __ in range(3):
        assigned_article.keywords.add(Keyword.objects.create(word=fake_factory.word()))
    section_editor = WjsEditorAssignment.objects.get_current(assigned_article).editor

    fake_request.user = section_editor
    form_data = {
        "decision": ArticleWorkflow.Decisions.MINOR_REVISION,
        "decision_editor_report": "random message",
        "withdraw_notice": "notice",
        "date_due": localtime(now()).date() + datetime.timedelta(days=7),
    }
    mail.outbox = []
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=section_editor,
        request=fake_request,
    )
    handle.run()
    assigned_article.refresh_from_db()
    revision = EditorRevisionRequest.objects.get(article=assigned_article)
    assert revision.article_history["title"] == assigned_article.title
    assert revision.article_history["abstract"] == assigned_article.abstract
    assert revision.article_history["keywords"] == list(assigned_article.keywords.values_list("word", flat=True))


@pytest.mark.django_db
def test_handle_editor_decision_check_conditions(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    jcom_user: JCOMProfile,
    review_form: review_models.ReviewForm,
):
    """
    If the HandleDecision is triggered by a non editor, an exception is raised and article is not updated.
    """

    assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 0
    jcom_user.add_account_role("section-editor", assigned_article.journal)
    fake_request.user = jcom_user
    form_data = {
        "decision": ArticleWorkflow.Decisions.ACCEPT,
        "decision_editor_report": "random message",
    }
    handle = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data=form_data,
        user=jcom_user,
        request=fake_request,
    )
    with pytest.raises(ValidationError, match="You cannot perform this action on this paper"):
        handle.run()
    assigned_article.refresh_from_db()
    assert assigned_article.stage == submission_models.STAGE_UNDER_REVIEW
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    assert not EditorDecision.objects.filter(
        workflow=assigned_article.articleworkflow,
        review_round=assigned_article.articleworkflow.article.current_review_round_object(),
    ).exists()
    assert assigned_article.reviewassignment_set.filter(date_accepted__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(date_declined__isnull=True).count() == 1
    assert assigned_article.reviewassignment_set.filter(is_complete=True).count() == 0


@pytest.mark.parametrize(
    "postpone_date",
    (
        -1001,  # certainly in the past
        -5,  # before the current due date
        0,  # today
        1,  # tomorrow
        10,  # in the future
        settings.REVIEW_REQUEST_DATE_DUE_MAX_THRESHOLD + 1,  # too far in the future
    ),
)
@pytest.mark.django_db
def test_postpone_due_date(
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    fake_request: HttpRequest,
    postpone_date: int,
):
    """
    PostponeReviewerDueDate service postpones the due date of a review assignment.

    Different conditions are tested:

     - date is in the past, the due date is not changed and an error is raised.
     - date is today, the due date is not changed and an error is raised.
     - date is tomorrow, the due date is changed and a message is created and sent.
     - date is in the future, the due date is changed and a message is created and sent.
     - date is too far in the future, the due date is changed and two messages are created and sent.
    """
    # reset messages from article fixture processing
    Message.objects.all().delete()
    review_assignment.refresh_from_db()
    mail.outbox = []
    eo_user = get_eo_user(assigned_article)

    fake_request.user = review_assignment.editor
    initial_date_due = review_assignment.date_due
    form_data = {
        "date_due": initial_date_due + datetime.timedelta(days=postpone_date),
    }
    service = PostponeReviewerDueDate(
        assignment=review_assignment,
        editor=review_assignment.editor,
        user=review_assignment.editor,
        form_data=form_data,
        request=fake_request,
        original_due_date=initial_date_due,
    )
    reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(review_assignment),
        object_id=review_assignment.pk,
    )
    reminder_dates = {r[0]: r[1] for r in reminders.values_list("code", "date_due")}
    date_diff = form_data["date_due"] - initial_date_due
    if postpone_date < -1000:
        with pytest.raises(ValueError):
            service.run()
        review_assignment.refresh_from_db()
        assert review_assignment.date_due == initial_date_due
        assert Message.objects.count() == 0
        assert len(mail.outbox) == 0
        return
    if postpone_date < 1:
        # The logic actually allows to change date due in the past
        service.run()
        review_assignment.refresh_from_db()
        assert review_assignment.date_due == initial_date_due + datetime.timedelta(days=postpone_date)
        assert Message.objects.count() == 1
        assert len(mail.outbox) == 1
    elif postpone_date < settings.REVIEW_REQUEST_DATE_DUE_MAX_THRESHOLD:
        service.run()
        review_assignment.refresh_from_db()
        assert review_assignment.date_due == initial_date_due + datetime.timedelta(days=postpone_date)
        assert Message.objects.count() == 1
        assert Message.objects.filter(recipients__pk=review_assignment.reviewer.pk).count() == 1
        assert Message.objects.filter(recipients__pk=eo_user.pk).count() == 0
        assert len(mail.outbox) == 1
        updated_reminder_dates = {r[0]: r[1] for r in reminders.values_list("code", "date_due")}
        for reminder in updated_reminder_dates.keys():
            assert updated_reminder_dates[reminder] == reminder_dates[reminder] + date_diff
    else:
        service.run()
        review_assignment.refresh_from_db()
        assert review_assignment.date_due == initial_date_due + datetime.timedelta(days=postpone_date)
        assert Message.objects.count() == 2
        assert Message.objects.filter(recipients__pk=review_assignment.reviewer.pk).count() == 1
        assert Message.objects.filter(recipients__pk=eo_user.pk).count() == 1
        assert len(mail.outbox) == 2
        updated_reminder_dates = {r[0]: r[1] for r in reminders.values_list("code", "date_due")}
        for reminder in updated_reminder_dates.keys():
            assert updated_reminder_dates[reminder] == reminder_dates[reminder] + date_diff


@pytest.mark.django_db
def test_postpone_due_date_by_reviewer_notifies_editor(
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    fake_request: HttpRequest,
):
    """When the reviewer changes the due date, the editor is notified, the reviewer's message is unchanged."""
    Message.objects.all().delete()
    review_assignment.refresh_from_db()
    mail.outbox = []
    reviewer = review_assignment.reviewer
    editor = review_assignment.editor
    initial_date_due = review_assignment.date_due
    new_date_due = initial_date_due + datetime.timedelta(days=2)

    fake_request.user = reviewer
    PostponeReviewerDueDate(
        assignment=review_assignment,
        editor=editor,
        user=reviewer,
        form_data={"date_due": new_date_due},
        request=fake_request,
        original_due_date=initial_date_due,
    ).run()

    review_assignment.refresh_from_db()
    assert review_assignment.date_due == new_date_due
    assert Message.objects.count() == 1, "only one message is generated"
    assert Message.objects.filter(recipients__pk=editor.pk).count() == 1, "editor is the recipient"
    assert Message.objects.filter(actor=reviewer).count() == 1, "reviewer is the sender"
    editor_messages = Message.objects.filter(recipients__pk=editor.pk)
    assert editor_messages.count() == 1, "the editor must be notified"
    editor_message = editor_messages.get()
    assert editor_message.actor == reviewer, "the reviewer is the author of the change"
    # the message body is rendered by a template: the date is formatted as {{ date_due }} does
    new_rendered_due_date = defaultfilters.date(new_date_due)
    assert new_rendered_due_date in editor_message.body, "the message must report the new due date"
    assert len(mail.outbox) == 1, "only one message is sent by email"


@pytest.mark.django_db
def test_postpone_due_date_by_editor_does_not_notify_editor(
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    fake_request: HttpRequest,
):
    """When the editor changes the due date, only the reviewer is notified."""
    Message.objects.all().delete()
    review_assignment.refresh_from_db()
    mail.outbox = []
    editor = review_assignment.editor
    initial_date_due = review_assignment.date_due

    fake_request.user = editor
    PostponeReviewerDueDate(
        assignment=review_assignment,
        editor=editor,
        user=editor,
        form_data={"date_due": initial_date_due + datetime.timedelta(days=2)},
        request=fake_request,
        original_due_date=initial_date_due,
    ).run()

    assert Message.objects.count() == 1, "only the reviewer is notified"
    assert Message.objects.filter(recipients__pk=editor.pk).count() == 0, "the editor must not notify themselves"


@pytest.mark.parametrize(
    "postpone_date",
    (
        -1001,  # certainly in the past
        -5,  # before the current due date
        0,  # today
        1,  # tomorrow
        10,  # in the future
    ),
)
@pytest.mark.django_db
def test_postpone_revision_due_date(
    assigned_article: submission_models.Article,
    editor_revision: EditorRevisionRequest,
    fake_request: HttpRequest,
    postpone_date: int,
):
    """
    PostponeRevisionRequestDueDate service postpones the due date of a revision request.

    Different conditions are tested:

     - date is in the past, the due date is not changed and an error is raised.
     - date is today, the due date is not changed and an error is raised.
     - date is tomorrow, the due date is changed and a message is created and sent.
     - date is in the future, the due date is changed and a message is created and sent.
     - date is too far in the future, the due date is changed and two messages are created and sent.
    """
    # reset messages from article fixture processing
    Message.objects.all().delete()
    editor_revision.refresh_from_db()
    mail.outbox = []
    eo_user = get_eo_user(assigned_article)
    editor_revision.date_due = localtime(now()).date()
    editor_revision.save()

    fake_request.user = editor_revision.editor
    initial_date_due = editor_revision.date_due
    form_data = {
        "date_due": initial_date_due + datetime.timedelta(days=postpone_date),
    }
    service = PostponeRevisionRequestDueDate(
        revision_request=editor_revision,
        form_data=form_data,
        request=fake_request,
        original_due_date=initial_date_due,
    )
    reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(editor_revision),
        object_id=editor_revision.pk,
    )
    reminder_dates = {r[0]: r[1] for r in reminders.values_list("code", "date_due")}
    reminder_bodies = {r.code: r.message_body for r in reminders}
    initial_rendered_due_date = formats.date_format(initial_date_due, settings.DATE_FORMAT)
    date_diff = form_data["date_due"] - initial_date_due
    if postpone_date < 1:
        with pytest.raises(ValidationError):
            service.run()
        editor_revision.refresh_from_db()
        assert editor_revision.date_due == initial_date_due
        assert Message.objects.count() == 0
        assert len(mail.outbox) == 0
        return
    else:
        service.run()
        editor_revision.refresh_from_db()
        assert editor_revision.date_due == initial_date_due + datetime.timedelta(days=postpone_date)
        assert Message.objects.count() == 1
        assert Message.objects.filter(recipients__pk=assigned_article.correspondence_author.pk).count() == 1
        assert Message.objects.filter(recipients__pk=eo_user.pk).count() == 0
        assert len(mail.outbox) == 1
        updated_reminder_dates = {r[0]: r[1] for r in reminders.values_list("code", "date_due")}
        for reminder in updated_reminder_dates.keys():
            assert updated_reminder_dates[reminder] == reminder_dates[reminder] + date_diff
        # Some reminders include the due date in their body;
        # here we test that, if the "old" body had the "old" due date,
        # then the current/new body must have the new due date
        new_rendered_due_date = formats.date_format(editor_revision.date_due, settings.DATE_FORMAT)
        for reminder_obj in reminders:
            reminder_obj.refresh_from_db()
            if initial_rendered_due_date in reminder_bodies[reminder_obj.code]:
                assert (
                    new_rendered_due_date in reminder_obj.message_body
                ), f"Reminder {reminder_obj.code} message_body was not re-rendered with the postponed due date"


@pytest.mark.parametrize("actor_role", ("Reviewer", "Editor"))
@pytest.mark.django_db
def test_actors_postpone_due_date(
    assigned_article: submission_models.Article,
    review_assignment: review_models.ReviewAssignment,
    fake_request: HttpRequest,
    actor_role: str,
):
    """
    Test that this action can be performed by the editor and the reviewer and that in both scenarios the actor of the
    message is the user who performed the action.
    """
    Message.objects.all().delete()
    review_assignment.refresh_from_db()
    mail.outbox = []

    fake_request.user = review_assignment.editor

    form_data = {
        "date_due": review_assignment.date_due + datetime.timedelta(days=5),
    }

    if actor_role == "Reviewer":
        actor_user = review_assignment.reviewer
        expected_emails = 1
    elif actor_role == "Editor":
        actor_user = review_assignment.editor
        expected_emails = 1

    PostponeReviewerDueDate(
        assignment=review_assignment,
        editor=review_assignment.editor,
        user=actor_user,
        form_data=form_data,
        request=fake_request,
        original_due_date=review_assignment.date_due,
    ).run()

    assert len(mail.outbox) == expected_emails
    assert Message.objects.exclude(actor=actor_user).count() == 0, "the actor of every message is the acting user"


@pytest.mark.django_db
def test_past_assignment(
    assigned_article: Article,
    section_editor: JCOMProfile,
    create_jcom_user: Callable,
    fake_request: HttpRequest,
):
    """
    Past assignment is created when editor declines and assignment and the review round are migrated.

    Test timeline:

    - fixture: article is submitted and assigned to section_editor
    - t1: review round 2 is created
    - t2: review round 3 is created
    - t3: section editor declines assignment
      - state is changed to EDITOR_TO_BE_SELECTED
      - past assignment is created
      - r 1..3 assigned to past assignment
    - t4: editor_2 is assigned to the article
      - state is changed to EDITOR_SELECTED
    - t5: review round 4 is created
    - t6: editor_2 declines assignment
      - state is changed to EDITOR_TO_BE_SELECTED
      - past assignment is created
      - r 3,4 assigned to past assignment
        - r3 is the last round of the past assignment and so the first the new editor is allowed to see
    - t7: editor_3 is assigned to the article

    """
    fake_request.user = section_editor.janeway_account
    editor_2 = create_jcom_user("editor_2")
    editor_2.add_account_role("section-editor", assigned_article.journal)
    editor_3 = create_jcom_user("editor_3")
    editor_3.add_account_role("section-editor", assigned_article.journal)
    assignment_1 = WjsEditorAssignment.objects.get_current(assigned_article)

    t1 = now() + datetime.timedelta(days=1)
    t2 = t1 + datetime.timedelta(days=2)
    t3 = t2 + datetime.timedelta(days=2)
    t4 = t3 + datetime.timedelta(days=2)
    t5 = t4 + datetime.timedelta(days=2)
    t6 = t5 + datetime.timedelta(days=2)
    t7 = t6 + datetime.timedelta(days=2)

    # Preparing the history for section_editor
    r1 = review_models.ReviewRound.objects.get(article=assigned_article, round_number=1)
    with freezegun.freeze_time(t1):
        r2 = CreateReviewRound(assignment=assignment_1).run()
    with freezegun.freeze_time(t2):
        r3 = CreateReviewRound(assignment=assignment_1).run()

    with freezegun.freeze_time(t3):
        service = HandleEditorDeclinesAssignment(
            editor=section_editor.janeway_account,
            assignment=assignment_1,
            request=fake_request,
            form_data={"decline_reason": "other"},
        )
        service.run()
        assigned_article.refresh_from_db()
        assigned_article.articleworkflow.refresh_from_db()
        assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
        assert PastEditorAssignment.objects.filter(editor=section_editor.janeway_account).count() == 1
        past_assignment_1 = PastEditorAssignment.objects.get(editor=section_editor.janeway_account)
        assert r1 in past_assignment_1.review_rounds.all()
        assert r2 in past_assignment_1.review_rounds.all()
        assert r3 in past_assignment_1.review_rounds.all()

    fake_request.user = editor_2.janeway_account
    with freezegun.freeze_time(t4):
        assignment_2 = AssignToEditor(
            editor=editor_2.janeway_account,
            article=assigned_article,
            request=fake_request,
        ).run()
        assigned_article.articleworkflow.refresh_from_db()
        assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    with freezegun.freeze_time(t5):
        r4 = CreateReviewRound(assignment=assignment_2).run()

    with freezegun.freeze_time(t6):
        service = HandleEditorDeclinesAssignment(
            editor=editor_2.janeway_account,
            assignment=assignment_2,
            request=fake_request,
            form_data={"decline_reason": "other"},
        )
        service.run()
        assigned_article.articleworkflow.refresh_from_db()
        assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
        assert PastEditorAssignment.objects.filter(editor=editor_2.janeway_account).count() == 1
        past_assignment_2 = PastEditorAssignment.objects.get(editor=editor_2.janeway_account)
        assert r3 in past_assignment_2.review_rounds.all()
        assert r4 in past_assignment_2.review_rounds.all()

    fake_request.user = editor_3.janeway_account
    with freezegun.freeze_time(t7):
        assignment_3 = AssignToEditor(
            editor=editor_3.janeway_account,
            article=assigned_article,
            request=fake_request,
        ).run()
        assigned_article.articleworkflow.refresh_from_db()
        assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    # All editors that saw this article, should be able
    # - to access the article itself
    # - to access their own assignments

    # Editor 1
    assert PermissionChecker()(
        assigned_article.articleworkflow,
        section_editor.janeway_account,
        assigned_article,
        permission_type=PermissionAssignment.PermissionType.ALL,
    )
    assert PermissionChecker()(
        assigned_article.articleworkflow,
        section_editor.janeway_account,
        past_assignment_1,
        permission_type=PermissionAssignment.PermissionType.ALL,
    )

    # Editor 2
    assert PermissionChecker()(
        assigned_article.articleworkflow,
        editor_2.janeway_account,
        assigned_article,
        permission_type=PermissionAssignment.PermissionType.ALL,
    )
    assert PermissionChecker()(
        assigned_article.articleworkflow,
        editor_2.janeway_account,
        past_assignment_2,
        permission_type=PermissionAssignment.PermissionType.ALL,
    )

    # Editor 3
    assert PermissionChecker()(
        assigned_article.articleworkflow,
        editor_3.janeway_account,
        assigned_article,
        permission_type=PermissionAssignment.PermissionType.ALL,
    )
    assert PermissionChecker()(
        assigned_article.articleworkflow,
        editor_3.janeway_account,
        assignment_3,
        permission_type=PermissionAssignment.PermissionType.ALL,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "send_reviewer_notification,approved_assignment", [(True, True), (False, True), (True, False), (False, False)]
)
def test_deassign_reviewer(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: WorkflowReviewAssignment,
    eo_user: Account,
    send_reviewer_notification: bool,
    approved_assignment: bool,
):
    """
    When reviewer is deassigned, the assignment is deleted and messages are created.

    If send_reviewer_notification is True, the reviewer is notified.
    For any value of approved_assignment, reviewer reminders are deleted. The flag is not really used to assert clauses
    as we want to check any review reminder, but we want to use it to prepare data differently.
    """
    if approved_assignment:
        EvaluateReview(
            assignment=review_assignment,
            reviewer=review_assignment.reviewer,
            editor=review_assignment.editor,
            request=fake_request,
            form_data={
                "reviewer_decision": "1",
                "accept_gdpr": True,
                "additional_comments": "Additional comments",
                "date_due": localtime(now()).date() + datetime.timedelta(days=21),
            },
            token="",
        ).run()
    # reset messages from article fixture processing
    Message.objects.all().delete()
    review_assignment.refresh_from_db()
    mail.outbox = []
    run = DeselectReviewer(
        assignment=review_assignment,
        actor=review_assignment.editor,
        request=fake_request,
        send_reviewer_notification=send_reviewer_notification,
        form_data={"notification_subject": "subject", "notification_body": "body"},
    ).run()
    reviewer = review_assignment.reviewer
    assert run
    assert review_assignment.is_complete
    assert review_assignment.decision == "withdrawn"

    assert Message.objects.count() == 1

    if send_reviewer_notification:
        assert len(mail.outbox) == 1  # email has been sent to reviewer
        assert mail.outbox[0].to == [review_assignment.reviewer.email]
        assert Message.objects.filter(recipients__pk=reviewer.pk).count() == 1
        assert Message.objects.filter(recipients__isnull=True).count() == 0
    else:
        # no email has been sent, but the Message still has the reviewer as recipient
        assert len(mail.outbox) == 0
        assert Message.objects.filter(recipients__pk=eo_user.pk).count() == 1
        assert Message.objects.filter(recipients__isnull=True).count() == 0
    # Reminders are modified
    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(review_assignment),
        object_id=review_assignment.pk,
        code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(journal_code=fake_request.journal.code).keys(),
    ).exists()
    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(review_assignment),
        object_id=review_assignment.pk,
        code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
            journal_code=fake_request.journal.code
        ).keys(),
    ).exists()
    assert Reminder.objects.filter(
        code__in=EditorShouldSelectReviewerReminderManager.get_reminders(journal_code=fake_request.journal.code).keys()
    ).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("extra_assignment_state", ["declined", "accepted", "completed", "pending"])
def test_deassign_reviewer_existing_assignment(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: WorkflowReviewAssignment,
    review_form: review_models.ReviewForm,
    normal_user: JCOMProfile,
    eo_user: Account,
    extra_assignment_state: bool,
):
    """
    When reviewer is deassigned created reminders depend on existing assignments.
    """
    # extra assignment in
    extra_assignment = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=normal_user,
        assigned_article=assigned_article,
    )
    if extra_assignment_state == "declined":
        EvaluateReview(
            assignment=extra_assignment,
            reviewer=extra_assignment.reviewer,
            editor=extra_assignment.editor,
            request=fake_request,
            form_data={"reviewer_decision": "0", "accept_gdpr": True, "additional_comments": "Additional comments"},
            token="",
        ).run()
    elif extra_assignment_state == "accepted":
        EvaluateReview(
            assignment=extra_assignment,
            reviewer=extra_assignment.reviewer,
            editor=extra_assignment.editor,
            request=fake_request,
            form_data={
                "reviewer_decision": "1",
                "accept_gdpr": True,
                "additional_comments": "Additional comments",
                "date_due": localtime(now()).date() + datetime.timedelta(days=21),
            },
            token="",
        ).run()
    elif extra_assignment_state == "completed":
        report_form = get_report_form(fake_request.journal.code)
        rf = report_form(
            data=jcom_report_form_data,
            review_assignment=extra_assignment,
            request=fake_request,
            journal=fake_request.journal,
            submit_final=True,
        )
        assert rf.is_valid()
        SubmitReview(
            assignment=extra_assignment,
            submit_final=True,
            form=rf,
            request=fake_request,
        ).run()
    # reset messages from article fixture processing
    Message.objects.all().delete()
    review_assignment.refresh_from_db()
    mail.outbox = []
    run = DeselectReviewer(
        assignment=review_assignment,
        actor=review_assignment.editor,
        request=fake_request,
        send_reviewer_notification=False,  # ⇦ don't send the email!
        form_data={"notification_subject": "subject", "notification_body": "body"},
    ).run()

    assert run
    assert review_assignment.is_complete
    assert review_assignment.decision == "withdrawn"

    assert Message.objects.count() == 1
    assert Message.objects.filter(recipients__pk=eo_user.pk).count() == 1
    assert Message.objects.filter(recipients__isnull=True).count() == 0
    assert len(mail.outbox) == 0  # no email has been sent
    # Reminders are modified
    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(review_assignment),
        object_id=review_assignment.pk,
        code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(journal_code=fake_request.journal.code).keys(),
    ).exists()
    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(review_assignment),
        object_id=review_assignment.pk,
        code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
            journal_code=fake_request.journal.code
        ).keys(),
    ).exists()
    if extra_assignment_state == "declined":
        assert Reminder.objects.filter(
            code__in=EditorShouldSelectReviewerReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys()
        ).exists()
    else:
        assert not Reminder.objects.filter(
            code__in=EditorShouldSelectReviewerReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys()
        ).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("approved_assignment", [True, False])
def test_deassign_reviewer_no_editor(
    fake_request: HttpRequest,
    assigned_article: submission_models.Article,
    review_assignment: WorkflowReviewAssignment,
    editors: List[JCOMProfile],
    approved_assignment: bool,
):
    """
    If editor is not assigned to the article action is rejected.
    """
    if approved_assignment:
        EvaluateReview(
            assignment=review_assignment,
            reviewer=review_assignment.reviewer,
            editor=review_assignment.editor,
            request=fake_request,
            form_data={
                "reviewer_decision": "1",
                "accept_gdpr": True,
                "additional_comments": "Additional comments",
                "date_due": localtime(now()).date() + datetime.timedelta(days=21),
            },
            token="",
        ).run()
    # reset messages from article fixture processing
    Message.objects.all().delete()
    mail.outbox = []
    with pytest.raises(ValueError):
        DeselectReviewer(
            assignment=review_assignment,
            actor=editors[0],
            request=fake_request,
            send_reviewer_notification=True,
            form_data={"notification_subject": "subject", "notification_body": "body"},
        ).run()
    review_assignment.refresh_from_db()
    assert not review_assignment.is_complete
    # Reminders are not modified
    if approved_assignment:
        assert Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(review_assignment),
            object_id=review_assignment.pk,
            code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
        ).exists()
    else:
        assert Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(review_assignment),
            object_id=review_assignment.pk,
            code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
        ).exists()
    assert not Reminder.objects.filter(
        code__in=EditorShouldSelectReviewerReminderManager.get_reminders(journal_code=fake_request.journal.code).keys()
    ).exists()


@pytest.mark.django_db
def test_assign_different_editor(
    assigned_article: Article,
    normal_user: JCOMProfile,
    eo_user: Account,
    fake_request: HttpRequest,
    create_jcom_user: Callable,
    review_form,
):
    """
    Assigned editor can be changed by EO.

    When switching editor, RA and reminders are updated silently to the new editor.
    """
    normal_user.add_account_role("section-editor", assigned_article.journal)
    current_editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    form_data = {
        "selected_editor": normal_user.pk,
        "state": assigned_article.articleworkflow.state,
        "note_for_past_editor": "custom deassign message",
        "note_for_new_editor": "custom assign message",
    }
    reviewer1 = create_jcom_user("reviewer1")
    reviewer2 = create_jcom_user("reviewer2")
    accepted_ra = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer1,
        assigned_article=assigned_article,
    )
    EvaluateReview(
        assignment=accepted_ra,
        reviewer=accepted_ra.reviewer,
        editor=accepted_ra.editor,
        request=fake_request,
        form_data={
            "reviewer_decision": "1",
            "accept_gdpr": True,
            "additional_comments": "Additional comments",
            "date_due": localtime(now()).date() + datetime.timedelta(days=21),
        },
        token="",
    ).run()
    pending_ra = _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer2,
        assigned_article=assigned_article,
    )
    assert accepted_ra.editor == current_editor
    assert pending_ra.editor == current_editor
    editors = Account.objects.get_editors_with_keywords(assigned_article, current_editor)
    assert current_editor not in editors
    assert normal_user.janeway_account in editors
    assert (
        Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(accepted_ra),
            object_id=accepted_ra.pk,
            code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
        ).count()
        == 2
    )
    assert (
        Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(pending_ra),
            object_id=pending_ra.pk,
            code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
        ).count()
        == 3
    )
    form = SupervisorAssignEditorForm(
        data=form_data,
        user=eo_user,
        request=fake_request,
        instance=assigned_article.articleworkflow,
        selectable_editors=editors,
    )
    form.is_valid()
    form.save()
    assigned_article.refresh_from_db()
    assignment = WjsEditorAssignment.objects.get_current(assigned_article.articleworkflow)
    assert assignment.editor == normal_user.janeway_account
    accepted_ra.refresh_from_db()
    pending_ra.refresh_from_db()
    assert accepted_ra.editor == normal_user.janeway_account
    assert pending_ra.editor == normal_user.janeway_account

    def assert_reminder_recipient(filtered_reminders, count, check_body=True):
        assert filtered_reminders.count() == count
        if check_body:
            for reminder in filtered_reminders:
                assert reminder.recipient.full_name() in reminder.message_body

    assert_reminder_recipient(
        Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(accepted_ra),
            object_id=accepted_ra.pk,
            code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
            recipient=normal_user,
        ),
        1,
    )
    assert_reminder_recipient(
        Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(accepted_ra),
            object_id=accepted_ra.pk,
            code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
            recipient=reviewer1,
        ),
        1,
        False,
    )
    assert_reminder_recipient(
        Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(pending_ra),
            object_id=pending_ra.pk,
            code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
            actor=normal_user,
        ),
        2,
        False,
    )
    assert_reminder_recipient(
        Reminder.objects.filter(
            content_type=ContentType.objects.get_for_model(pending_ra),
            object_id=pending_ra.pk,
            code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
                journal_code=fake_request.journal.code
            ).keys(),
            recipient=normal_user,
        ),
        1,
    )

    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(accepted_ra),
        object_id=accepted_ra.pk,
        code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(journal_code=fake_request.journal.code).keys(),
        recipient=current_editor,
    ).exists()
    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(accepted_ra),
        object_id=accepted_ra.pk,
        code__in=ReviewerShouldWriteReviewReminderManager.get_reminders(journal_code=fake_request.journal.code).keys(),
        actor=current_editor,
    ).exists()

    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(pending_ra),
        object_id=pending_ra.pk,
        code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
            journal_code=fake_request.journal.code
        ).keys(),
        recipient=current_editor,
    ).exists()
    assert not Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(pending_ra),
        object_id=pending_ra.pk,
        code__in=ReviewerShouldEvaluateAssignmentReminderManager.get_reminders(
            journal_code=fake_request.journal.code
        ).keys(),
        actor=current_editor,
    ).exists()
    assert Message.objects.count() == 6
    # messages 1-4 are generated from the data setup part of the test
    removed_editor_msg = Message.objects.order_by("pk")[4]
    assert list(removed_editor_msg.recipients.all()) == [current_editor]
    editor_unassignment_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="subject_unassign_editor",
        journal=assigned_article.journal,
        request=fake_request,
        context={
            "article": assigned_article,
        },
        template_is_setting=True,
    )
    assert removed_editor_msg.subject == editor_unassignment_subject
    assert removed_editor_msg.read_by_eo
    assert removed_editor_msg.recipients.all().count() == 1
    assert MessageRecipients.objects.get(message=removed_editor_msg, recipient=current_editor).read

    assigned_editor_msg = Message.objects.order_by("pk")[5]
    assert list(assigned_editor_msg.recipients.all()) == [normal_user.janeway_account]
    editor_assignment_subject = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="editor_assignment_manual_subject",
        journal=assigned_article.journal,
        request=fake_request,
        context={},
        template_is_setting=True,
    )
    assert assigned_editor_msg.subject == editor_assignment_subject
    assert assigned_editor_msg.read_by_eo
    assert assigned_editor_msg.recipients.all().count() == 1
    assert MessageRecipients.objects.get(message=assigned_editor_msg, recipient=normal_user.janeway_account).read


@pytest.mark.django_db
def test_assign_new_editor(
    article: Article, normal_user: JCOMProfile, eo_user: Account, fake_request: HttpRequest, review_settings
):
    """Editor can be assigned by EO to an article without prior assignees."""
    normal_user.add_account_role("section-editor", article.journal)
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    article.articleworkflow.save()
    form_data = {
        "selected_editor": normal_user.pk,
        "state": article.articleworkflow.state,
        "note_for_new_editor": "test note",
    }
    editors = Account.objects.get_editors_with_keywords(article)
    assert normal_user.janeway_account in editors
    # TODO: refactor SupervisorAssignEditorForm to use the given "user"
    #       instead of the "request.user"
    fake_request.user = eo_user.janeway_account
    form = SupervisorAssignEditorForm(
        data=form_data,
        user=eo_user,
        request=fake_request,
        instance=article.articleworkflow,
        selectable_editors=editors,
    )
    form.is_valid()
    form.save()
    article.refresh_from_db()
    assignment = WjsEditorAssignment.objects.get_current(article.articleworkflow)
    assert assignment.editor == normal_user.janeway_account
    assert Message.objects.count() == 1
    msg = Message.objects.first()
    assert list(msg.recipients.all()) == [normal_user.janeway_account]
    message_subject = render_template_from_setting(
        setting_group_name="wjs_review",
        setting_name="editor_assignment_manual_subject",
        journal=article.journal,
        request=fake_request,
        context={},
        template_is_setting=True,
    )
    assert msg.subject == message_subject
    assert msg.read_by_eo
    assert msg.recipients.all().count() == 1
    assert MessageRecipients.objects.get(message=msg, recipient=normal_user.janeway_account).read
    assert msg.actor == eo_user.janeway_account


@pytest.mark.django_db
def test_open_appeal(rejected_article: Article, normal_user: JCOMProfile, eo_user: Account, fake_request: HttpRequest):
    """EO opens an appeal."""
    assert Message.objects.all().count() == 0
    normal_user.add_account_role("section-editor", rejected_article.journal)
    appeal_revision_days = get_setting(
        setting_group_name="wjs_review",
        setting_name="default_author_appeal_revision_days",
        journal=rejected_article.journal,
    ).process_value()
    date_due = localtime(now()).date() + datetime.timedelta(days=appeal_revision_days)
    form_data = {
        "editor": normal_user.pk,
        "state": rejected_article.articleworkflow.state,
    }
    fake_request.user = eo_user
    form = OpenAppealForm(
        data=form_data,
        request=fake_request,
        instance=rejected_article.articleworkflow,
    )
    rejected_article.authors.add(normal_user.janeway_account)
    assert normal_user.janeway_account not in form.fields["editor"].queryset
    rejected_article.authors.remove(normal_user.janeway_account)
    form.is_valid()
    form.save()
    rejected_article.refresh_from_db()
    assert rejected_article.articleworkflow.state == ArticleWorkflow.ReviewStates.UNDER_APPEAL
    assignment = WjsEditorAssignment.objects.get_current(rejected_article.articleworkflow)
    revision_request = EditorRevisionRequest.objects.filter(article=rejected_article).last()
    assert assignment.editor == normal_user.janeway_account
    assert revision_request.editor == eo_user.janeway_account
    assert revision_request.date_due == date_due
    assert Message.objects.all().count() == 1
    message = Message.objects.first()
    assert message.read_by_eo is True


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fixture_article",
    [
        "article",
        "assigned_article",
        "assigned_article_with_reviewer",
        "accepted_article",
        "ready_for_typesetter_article",
        "assigned_to_typesetter_article",
        "stage_proofing_article",
        "rfp_article",
        "under_appeal_article",
    ],
)
def test_author_or_owner_withdraws_preprint(
    fixture_article,
    request,
    fake_request: HttpRequest,
    review_settings,
    create_jcom_user,
):
    """Check if author or owner can Withdraw manuscript in different scenarios."""
    new_owner = create_jcom_user("new_owner")
    this_article = request.getfixturevalue(fixture_article)
    incomplete_submission = this_article.articleworkflow.state == ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION
    under_appeal_state = this_article.articleworkflow.state == ArticleWorkflow.ReviewStates.UNDER_APPEAL
    this_article.owner = new_owner.janeway_account
    # FIXME when the article fixtures *all* have the right type in the owner and correspondence_author fields (Account)
    if hasattr(this_article.correspondence_author, "janeway_account"):
        this_article.correspondence_author = this_article.correspondence_author.janeway_account
    this_article.save()
    this_article.refresh_from_db()
    assert type(this_article.owner) is type(this_article.correspondence_author)
    assert this_article.owner != this_article.correspondence_author
    # only assigned_article assigned_article_with_reviewer fixtures have reminders
    if fixture_article in ("assigned_article", "assigned_article_with_reviewer"):
        assert Reminder.objects.all().exists()
    for request_user in [this_article.owner, this_article.correspondence_author]:
        fake_request.user = request_user
        form_data = {
            "notification_body": "Test body",
        }

        # Save the current state to reset it at the end of the loop, for the correspondence_author
        # It's not the cleanest way to "reuse" (for the correspondence_author) the same article after the modification
        # during the owner loop
        previous_state = this_article.articleworkflow.state
        form = WithdrawPreprintForm(
            data=form_data,
            request=fake_request,
            instance=this_article.articleworkflow,
            initial={"notification_subject": "Test subject"},
        )

        form.is_valid()
        form.save()
        this_article.refresh_from_db()
        if incomplete_submission:
            assert WjsEditorAssignment.objects.get_all(this_article).count() == 0
        else:
            assert WjsEditorAssignment.objects.get_all(this_article).count() == 1
        if under_appeal_state:
            assert this_article.articleworkflow.state == ArticleWorkflow.ReviewStates.REJECTED
        else:
            assert this_article.articleworkflow.state == ArticleWorkflow.ReviewStates.WITHDRAWN

        for assignment in this_article.reviewassignment_set.all():
            assert assignment.is_complete

        # No reminder survives the article withdrawal
        # We are testing a simplified case here, as we should filter on the reminder linked to the related objects
        # of the article. but as we only have 1 article, it's redundant and simplify test code a lot
        assert not Reminder.objects.all().exists()

        if under_appeal_state:
            assert this_article.stage == STAGE_REJECTED
        else:
            assert this_article.stage == STAGE_ARCHIVED

        # Reset the state like it was before the withdrawal, to "reset" the ArticleWorkflow, ready for the second loop
        this_article.articleworkflow.state = previous_state
        this_article.articleworkflow.save()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fixture_article,num_mail_expected",
    [
        ("article", 1),
        ("assigned_article", 1),
        ("accepted_article", 2),
        ("ready_for_typesetter_article", 2),
        ("assigned_to_typesetter_article", 3),
        ("stage_proofing_article", 3),
        ("rfp_article", 5),
        ("under_appeal_article", 1),
    ],
)
def test_withdraw_preprint_press_notification(
    fixture_article,
    num_mail_expected: int,
    request,
    fake_request: HttpRequest,
    review_settings,
):
    article = request.getfixturevalue(fixture_article)
    fake_request.user = article.correspondence_author

    context = {
        "article": article,
        "authors_string": article.articleworkflow.article_authors_string,
    }
    press_message_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="article_withdrawn_press_subject",
        journal=article.journal,
        request=fake_request,
        context=context,
    )
    press_message_body = render_template_from_setting(
        setting_group_name="email",
        setting_name="article_withdrawn_press_body",
        journal=article.journal,
        request=fake_request,
        context=context,
    )
    press_message_body_text = html2text.html2text(press_message_body)

    supervisor_message_subject = "Test subject"
    form_data = {
        "notification_body": "Test body",
    }

    form = WithdrawPreprintForm(
        data=form_data,
        request=fake_request,
        instance=article.articleworkflow,
        initial={"notification_subject": supervisor_message_subject},
    )
    form.is_valid()
    form.save()

    # notifications sent: supervisor
    if num_mail_expected == 1:
        assert len(mail.outbox) == 1
        assert supervisor_message_subject in mail.outbox[0].subject

    # notifications sent: supervisor, press
    elif num_mail_expected == 2:
        assert len(mail.outbox) == 2
        assert supervisor_message_subject in mail.outbox[0].subject
        assert mail.outbox[1].subject == press_message_subject
        assert mail.outbox[1].body == press_message_body_text

    # notifications sent: supervisor, typesetter, press
    elif num_mail_expected == 3:
        assert len(mail.outbox) == 3
        assert supervisor_message_subject in mail.outbox[0].subject
        assert mail.outbox[2].subject == press_message_subject
        assert mail.outbox[2].body == press_message_body_text

    # notifications sent: 2 to typesetter (rfp_article), supervisor, typesetter, press
    elif num_mail_expected == 5:
        assert len(mail.outbox) == 5
        assert supervisor_message_subject in mail.outbox[2].subject
        assert mail.outbox[4].subject == press_message_subject
        assert mail.outbox[4].body == press_message_body_text


@pytest.mark.django_db
def test_author_submits_after_appeal(under_appeal_article: Article, fake_request: HttpRequest):
    """An author can submit a new version after an appeal."""
    fake_request.user = under_appeal_article.correspondence_author

    assignment = WjsEditorAssignment.objects.get_current(article=under_appeal_article)

    # Setup the RevisionStorage (mimics the wjs_submission revision flow); the author's
    # data is collected in the step-forms before AuthorHandleRevision is run.
    revision_start_view = RevisionStartConfirmView()
    revision_start_view._init_revision_flow(article_id=under_appeal_article.pk)

    rs = RevisionStorage.objects.get(article=under_appeal_article)
    rs.data.update(
        {
            "comments_editor": "author_note",
            "submission_requirements": True,
        },
    )
    rs.save()

    service = AuthorHandleRevision(
        request=fake_request,
        article=under_appeal_article,
    )
    service.run()
    under_appeal_article.refresh_from_db()
    assert under_appeal_article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    content_type = ContentType.objects.get_for_model(under_appeal_article)

    # We expect only one message to the editor and it is author-read by EO and editord
    messages = Message.objects.filter(
        content_type=content_type,
        object_id=under_appeal_article.pk,
        recipients=assignment.editor,
    )
    assert messages.count() == 1
    message = messages.get()
    assert "has appealed against rejection" in message.body
    assert message.read_by_eo
    assert message.recipients.count() == 1
    assert MessageRecipients.objects.filter(
        message=message,
        recipient=assignment.editor,
        read=True,
    ).exists()


@pytest.mark.django_db
def test_write_new_note(
    article: Article,
    normal_user: JCOMProfile,
    eo_user: Account,
):
    """Notes are created setting a specific flag when initializing the form."""
    form = MessageForm(
        actor=normal_user.janeway_account,
        target=article,
        initial={"recipients": [normal_user]},
        note=True,
        data={
            "actor": normal_user.janeway_account,
            "subject": "subject",
            "body": "body",
        },
    )
    assert form.is_valid()
    msg = form.save()
    assert msg.message_type == Message.MessageTypes.NOTE


@pytest.mark.django_db
def test_write_edit_note(
    article: Article,
    normal_user: JCOMProfile,
    jcom_user: JCOMProfile,
    eo_user: Account,
):
    """
    On editing notes, the original actor is not updated.

    This is especially relevant for EO notes because they are shared, but it's a general behavior.
    """
    form = MessageForm(
        actor=normal_user.janeway_account,
        target=article,
        initial={"recipients": [normal_user]},
        note=True,
        data={
            "actor": normal_user.janeway_account,
            "subject": "subject",
            "body": "body",
        },
    )
    assert form.is_valid()
    msg = form.save()
    assert msg.message_type == Message.MessageTypes.NOTE
    assert msg.actor == normal_user.janeway_account
    assert msg.subject == "subject"
    assert msg.body == "body"

    form = MessageForm(
        actor=jcom_user.janeway_account,
        target=article,
        initial={"recipients": [normal_user]},
        note=True,
        instance=msg,
        data={
            "actor": normal_user.janeway_account,
            "subject": "subject2",
            "body": "body2",
        },
    )
    assert form.is_valid()
    msg = form.save()
    assert msg.actor == normal_user.janeway_account
    assert msg.subject == "subject2"
    assert msg.body == "body2"


@pytest.mark.django_db
def test_last_user_note(
    article: Article,
    normal_user: JCOMProfile,
    section_editor: JCOMProfile,
    eo_user: Account,
    create_note: Callable,
    create_user_message: Callable,
    fake_request,
):
    """last_user_note templatetag only returns notes ignoring messages."""
    note = create_note(
        actor=normal_user.janeway_account,
        target=article,
        subject="normal_user note",
        body="body",
    )
    editor_note = create_note(
        actor=section_editor.janeway_account,
        target=article,
        subject="section_editor note",
        body="body",
    )
    create_user_message(
        actor=normal_user.janeway_account,
        target=article,
        subject="subject",
        body="body",
        recipients=[eo_user],
        message_type=Message.MessageTypes.USER,
    )
    create_user_message(
        actor=normal_user.janeway_account,
        target=article,
        subject="subject",
        body="body",
        recipients=[eo_user],
        message_type=Message.MessageTypes.SYSTEM,
    )
    create_user_message(
        actor=normal_user.janeway_account,
        target=article,
        subject="subject",
        body="body",
        recipients=[eo_user],
        message_type=Message.MessageTypes.NOTE,
    )
    fake_request.user = normal_user.janeway_account
    context = {
        "request": fake_request,
    }
    assert last_user_note(context, article) == note
    assert last_user_note(context, article, normal_user.janeway_account) == note
    assert not last_user_note(context, article, eo_user)

    fake_request.user = section_editor.janeway_account
    context = {
        "request": fake_request,
    }
    assert last_user_note(context, article) == editor_note
    assert last_user_note(context, article, section_editor.janeway_account) == editor_note
    assert not last_user_note(context, article, eo_user)


@pytest.mark.django_db
def test_last_eo_note(
    article: Article,
    normal_user: JCOMProfile,
    section_editor: JCOMProfile,
    eo_user: Account,
    create_note: Callable,
    create_user_message: Callable,
):
    """last_eo_note templatetag only returns eo notes ignoring messages and other user messages."""
    create_note(
        actor=normal_user.janeway_account,
        target=article,
        subject="normal_user note",
        body="body",
    )
    create_note(
        actor=section_editor.janeway_account,
        target=article,
        subject="section_editor note",
        body="body",
    )
    eo_note = create_note(
        actor=eo_user,
        target=article,
        subject="eo_user note",
        body="body",
    )
    create_user_message(
        actor=normal_user.janeway_account,
        target=article,
        subject="subject",
        body="body",
        recipients=[eo_user],
        message_type=Message.MessageTypes.USER,
    )
    create_user_message(
        actor=normal_user.janeway_account,
        target=article,
        subject="subject",
        body="body",
        recipients=[eo_user],
        message_type=Message.MessageTypes.SYSTEM,
    )
    create_user_message(
        actor=normal_user.janeway_account,
        target=article,
        subject="subject",
        body="body",
        recipients=[eo_user],
        message_type=Message.MessageTypes.NOTE,
    )
    assert last_eo_note(article) == eo_note


@pytest.mark.parametrize(
    ("all_kwds", "article_kwds", "good_ones", "bad_ones"),
    [
        (
            ["a, b", "a", "b", "c"],
            ["a, b", "a", "b", "c"],
            {"a, b", "c"},
            {"a", "b"},
        ),
        (
            ["a, b", "a", "b", "c"],
            ["a", "b", "c"],
            {"a, b", "c"},
            {"a", "b"},
        ),
        (  # Article 1484
            [
                "Informal learning",
                "Science education",
                "Bridging research, practice and teaching",
                "Diversity, equity, inclusion and accessibility in science communication",
                "Policy-making, communication and governance of science",
                "Professionalism, professional development and teaching in science communication",
                "Professionalism, professional development and training in science communication",
                "Science and technology, art and literature",
                # Erroneously split kwds:
                "Bridging research",
                "practice and teaching",
                "Diversity",
                "equity",
                "inclusion and accessibility in science communication",
                "Policy-making",
                "communication and governance of science",
                "Professionalism",
                "professional development and teaching in science communication",
                "professional development and training in science communication",
                "Science and technology",
                "art and literature",
            ],
            [
                "Informal learning",
                "Science education",
                "Diversity",
                "equity",
                "inclusion and accessibility in science communication",
            ],
            {
                "Informal learning",
                "Science education",
                "Diversity, equity, inclusion and accessibility in science communication",
            },
            {
                "Diversity",
                "equity",
                "inclusion and accessibility in science communication",
            },
        ),
    ],
)
@pytest.mark.django_db
def test_reunite_divided_kwds(
    all_kwds: list[str],
    article_kwds: list[str],
    good_ones: set[str],
    bad_ones: set[str],
):
    """Test reunite_divided_kwds."""
    assert not Keyword.objects.exists()
    for word in all_kwds:
        Keyword.objects.create(word=word)

    good, bad = reunite_divided_kwds(Keyword.objects.filter(word__in=article_kwds))

    good_kwds = set(Keyword.objects.filter(id__in=good).values_list("word", flat=True))
    assert good_kwds == good_ones

    bad_kwds = set(Keyword.objects.filter(id__in=bad).values_list("word", flat=True))
    assert bad_kwds == bad_ones


@pytest.mark.django_db
def test_metadata_from_tex_posts_the_tex_file_as_text_plain(article: submission_models.Article):
    """JA's /api/v2/texdata refuses any upload that is not a *.tex file sent as text/plain (jcomassistant !79)."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    response = requests.models.Response()
    response.status_code = 200
    response._content = b'{"title": "A title"}'
    tex_source = BytesIO(b"\\documentclass{article}")

    with (
        patch.object(MetadataFromTeX, "_get_source_file", return_value=tex_source),
        patch.object(requests, "post", return_value=response) as mocked_post,
    ):
        data = texdata.get_raw_data()

    assert data == {"title": "A title"}, "The metadata should be returned"
    assert mocked_post.call_args.kwargs["files"]["file"] == (
        f"{article.journal.code}_{article.pk}.tex",
        tex_source,
        "text/plain",
    ), "The TeX file must be named *.tex and sent as text/plain"


@pytest.mark.django_db
def test_sync_forms_enrichment(
    article_with_keywords: Article,
):
    """
    Document assumptions and basic working of the sync forms.

    The sync forms pre-process the data received from JA (via MetadataFromTeX), and expect an
    article to have at least
    - some authors
    - some kwds
    - an abstract

    """
    article = article_with_keywords
    author = article.owner
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "language": "eng",
        "abstract": "a\nb",
        "keywords": list(article.keywords.all().values_list("word", flat=True)),
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": author.orcid,
            },
        ],
    }

    form_titleabstract = SyncTitleAbstractForm(texdata, data={"action": "sync_titleabstract"})
    assert form_titleabstract.tex_abstract == "a b"

    mapper = AuthorsMapper(texdata)
    # Interesting fact: the system does not fail even if the authors are not ordered
    #                   but, of course, the order is not guaranteed
    assert set(
        mapper.authors_db.values_list("author_id", flat=True),
    ) == set(
        article.author_accounts.all().values_list("id", flat=True),
    ), "The author records of the paper (and not its accounts) are the DB side of the mapping"
    # The TeX lists only one of the two authors of this article
    assert len(mapper.errors_db) == 1
    assert "TeX and DB authors list differ" in str(mapper.errors_db[0])
    assert len(mapper.authors_map) == 1
    assert mapper.authors_map[0].account_id == author.pk
    assert mapper.authors_map[0].is_sure_match
    assert not mapper.authors_map[0].similar_accounts
    assert not mapper.authors_map[0].must_be_created
    # ...so the other author of the paper must be taken care of
    assert len(mapper.orphan_authors) == 1
    assert mapper.orphan_authors[0].account_id != author.pk
    # One TeX author, surely mapped onto one account: one choice only, and it is selected
    form_authors = SyncAuthorsForm(mapper)
    assert len(form_authors.sections) == 1
    assert len(form_authors.sections[0].rows) == 1
    assert form_authors.fields["author_0"].initial == str(author.pk)

    form_keywords = SyncKeywordsForm(texdata, data={"action": "sync_keywords"})
    assert list(
        form_keywords.kwds_db.values_list("id", flat=True),
    ) == list(
        form_keywords.kwds_db_raw.values_list("id", flat=True),
    )
    assert list(
        form_keywords.kwds_db.values_list("id", flat=True),
    ) == list(
        form_keywords.kwds_tex.values_list("id", flat=True),
    )
    assert list(
        form_keywords.kwds_db.values_list("id", flat=True),
    ) == list(
        article.keywords.all().values_list("id", flat=True),
    )


@pytest.mark.django_db
def test_sync_texdb_keyword_order_lang(
    article_with_keywords: Article,
):
    """Sync keywords order with translation."""
    article = article_with_keywords

    # this fixture-article has a co-author...
    assert article.author_accounts.count() == 2
    # ...and three kwds
    assert article.keywords.count() == 3

    # we want to change only the spa (es) translation of kwds
    article.language = "spa"
    article.save()

    # we insert keywords spa translations
    kwds = article.keywords.all()
    for k in kwds:
        k.word_es = f"ES - {k.word}"
        k.save()

    # list with keywords in mixed order
    new_kwds_mixed_order = [kwds[2].word_es, kwds[0].word_es, kwds[1].word_es]
    author = article.owner
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "language": "spa",
        "title": article.title,
        "abstract": article.abstract,
        # we set keywords in mixed order
        "keywords": new_kwds_mixed_order,
        # set owner data for authors to have a consistent
        # mocked data (not updated in this test)
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": author.orcid,
            },
        ],
    }
    form = SyncKeywordsForm(texdata, data={"action": "sync_keywords"})
    form.sync()
    article.refresh_from_db()
    assert article.keywords.all().count() == 3
    # verify that the update has kept the tex keywords order
    for i, key in enumerate(article.keywords.all()):
        assert key.word_es == new_kwds_mixed_order[i]


@pytest.mark.django_db
def test_sync_texdb(
    article_with_keywords: Article,
):
    """Sync title, abstract, kwds and authors. Simplest cases."""
    article = article_with_keywords
    article.title = "old title"
    article.abstract = "old abstract"
    article.save()

    # this fixture-article has a co-author...
    assert article.author_accounts.count() == 2
    # ...and three kwds
    assert article.keywords.count() == 3

    author = article.owner
    new_keyword = article.journal.keywords.first()
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "language": "eng",
        "title": "new title",
        "abstract": "new abstract",
        # We are going to keep only one kwd:
        "keywords": [new_keyword.word],
        # The authors are not synchronized in one go (see test_sync_texdb_authors):
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": author.orcid,
            },
        ],
    }
    form = SyncTitleAbstractForm(texdata, data={"action": "sync_titleabstract"})
    form.sync()
    article.refresh_from_db()
    assert article.title == "new title"
    assert article.abstract == "new abstract"

    form = SyncKeywordsForm(texdata, data={"action": "sync_keywords"})
    form.sync()
    article.refresh_from_db()
    assert set(article.keywords.all().values_list("id", flat=True)) == {new_keyword.pk}


def _texdata_two_authors(article, author):
    """Return TeX data with two authors: the paper's owner and someone unknown to the DB."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": "",
                # Not in the TeX data (jmeta schema v3): if JA sends them, they must be ignored.
                "biography": "TeX biography",
                "socials_handle": "@texhandle",
            },
            {
                "fullname": "Nobody Knows Jr.",
                "first_name": "Nobody",
                "surname": "Knows",
                "suffix": "Jr.",
                "email": "nobody@example.com",
                "orcid": "",
            },
        ],
    }
    return texdata


@pytest.mark.django_db
def test_sync_texdb_authors(
    review_settings,
    article_with_keywords: Article,
    eo_user: JCOMProfile,
):
    """Delete the author records that the TeX does not know, then rebuild them from the TeX."""
    article = article_with_keywords
    author = article.owner
    coauthor = article.author_accounts.exclude(id=author.id).get()
    texdata = _texdata_two_authors(article, author)

    mapper = AuthorsMapper(texdata)
    # The owner is surely mapped (by email), the other TeX author is unknown to the DB, so the
    # co-author of the paper must be taken care of.
    assert [orphan.account_id for orphan in mapper.orphan_authors] == [coauthor.pk]
    assert [tex_author.email for tex_author in mapper.unmatched_tex_authors] == ["nobody@example.com"]

    # As long as there is an author to take care of, the author records cannot be rebuilt
    sync_data = {"action": "sync_authors", "author_0": str(author.pk), "author_1": "new"}
    form_authors = SyncAuthorsForm(mapper, data=sync_data)
    assert not form_authors.can_sync()
    assert form_authors.should_sync(), "The author records do not agree with the TeX source"
    with pytest.raises(ValidationError):
        form_authors.sync()

    # The co-author is not an author of this paper: drop its author record
    coauthor_record = submission_models.FrozenAuthor.objects.get(article=article, author=coauthor)
    form_delete = DeleteAuthorRecordForm(
        mapper,
        data={"action": "delete_author_record", "author_record_id": coauthor_record.pk},
    )
    assert form_delete.sync().last_name == coauthor.last_name
    assert coauthor not in article.author_accounts.all(), "The co-author is not an author anymore"

    # Now the author records can be rebuilt from the TeX source
    mapper = AuthorsMapper(texdata)
    assert mapper.orphan_authors == []
    form_authors = SyncAuthorsForm(mapper, data=sync_data)
    assert form_authors.can_sync()
    mail.outbox.clear()
    form_authors.sync()

    frozen_authors = list(article.frozen_authors())
    assert [frozen_author.order for frozen_author in frozen_authors] == [0, 1], "The TeX order is kept"
    assert [frozen_author.last_name for frozen_author in frozen_authors] == [author.last_name, "Knows"]
    assert frozen_authors[0].author == author, "The mapped author record is linked to its account"
    assert frozen_authors[0].frozen_biography in ("", None), "The biography is not synchronized"
    assert frozen_authors[1].author is None, 'The "new" author record is not linked to any account'
    assert frozen_authors[1].name_suffix == "Jr.", "The suffix recognized in the TeX name is kept"
    assert not SyncAuthorsForm(
        AuthorsMapper(texdata),
    ).should_sync(), "The author records now agree with the TeX source"

    # The new co-author, that has no account, has been notified at the email of the TeX source...
    assert [message.to for message in mail.outbox] == [["nobody@example.com"]]
    assert not Account.objects.filter(email="nobody@example.com").exists(), "No account has been created"
    # ...and the notification has been logged as a (read) message to the EO, so that it is not
    # "generic", i.e. visible to anybody who can see the messages of the paper
    notification = Message.objects.latest("created")
    assert list(notification.recipients.all()) == [eo_user.janeway_account]
    assert notification.messagerecipients_set.get().read
    assert notification.read_by_eo
    assert "Nobody Knows Jr." in notification.body, "The notification names the new co-author"

    # Rebuilding the author records again does not notify the same co-author twice
    mail.outbox.clear()
    SyncAuthorsForm(AuthorsMapper(texdata), data=sync_data).sync()
    assert mail.outbox == [], "Nobody is a new co-author anymore"
    author.refresh_from_db()
    assert author.twitter != "@texhandle", "The socials handle is not synchronized"


@pytest.mark.django_db
def test_sync_texdb_authors_correspondence(
    article_with_keywords: Article,
):
    """Map an author of the paper onto the email of a TeX author, to make the match sure."""
    article = article_with_keywords
    author = article.owner
    coauthor = article.author_accounts.exclude(id=author.id).get()
    texdata = _texdata_two_authors(article, author)
    mapper = AuthorsMapper(texdata)

    coauthor_record = submission_models.FrozenAuthor.objects.get(article=article, author=coauthor)
    form_correspondence = CreateCorrespondenceForm(
        mapper,
        data={
            "action": "create_correspondence",
            "author_record_id": coauthor_record.pk,
            "email": "nobody@example.com",
        },
    )
    correspondence = form_correspondence.sync()
    assert correspondence.account == coauthor
    assert correspondence.email == "nobody@example.com"
    assert correspondence.source == "tex"
    assert correspondence.user_cod == 1, "The user_cod is the order of the author in the TeX source"
    assert correspondence.notes == article.articleworkflow.preprint_id

    # The second TeX author is now surely mapped onto the co-author: nothing left to take care of
    mapper = AuthorsMapper(texdata)
    assert mapper.orphan_authors == []
    assert mapper.authors_map[1].account_id == coauthor.pk
    assert mapper.authors_map[1].is_sure_match

    form_authors = SyncAuthorsForm(
        mapper,
        data={"action": "sync_authors", "author_0": str(author.pk), "author_1": str(coauthor.pk)},
    )
    assert form_authors.can_sync()
    form_authors.sync()
    frozen_authors = list(article.frozen_authors())
    assert [frozen_author.author for frozen_author in frozen_authors] == [author, coauthor]
    assert [frozen_author.last_name for frozen_author in frozen_authors] == [author.last_name, "Knows"]


@pytest.mark.django_db
def test_sync_texdb_authors_orphan_without_account(
    article_with_keywords: Article,
):
    """An author record with no account that the TeX does not know must be taken care of, too."""
    article = article_with_keywords
    author = article.owner
    coauthor = article.author_accounts.exclude(id=author.id).get()
    submission_models.FrozenAuthor.objects.filter(article=article, author=coauthor).delete()
    # An author record with no account, e.g. one created by a previous sync of an unknown TeX author
    unlinked_record = submission_models.FrozenAuthor.objects.create(
        article=article,
        author=None,
        order=9,
        first_name="Nobody",
        last_name="Knows",
        frozen_email="nobody@example.com",
    )
    # The TeX knows only the owner of the paper
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": "",
            },
        ],
    }

    mapper = AuthorsMapper(texdata)
    orphan = mapper.orphan_authors[0]
    assert [record.pk for record in mapper.orphan_authors] == [unlinked_record.pk], "The record has no counterpart"
    assert orphan.account_id is None
    assert not SyncAuthorsForm(mapper).can_sync(), "The author records cannot be rebuilt until it is dealt with"
    assert not CreateCorrespondenceForm(
        mapper,
        author_record=orphan,
    ).is_usable, "There is no account to map onto a TeX email: the record can only be deleted"

    DeleteAuthorRecordForm(
        mapper,
        data={"action": "delete_author_record", "author_record_id": unlinked_record.pk},
    ).sync()
    assert AuthorsMapper(texdata).orphan_authors == []


@pytest.mark.django_db
def test_sync_texdb_authors_candidate_orcid(
    review_settings,
    article_with_keywords: Article,
    create_jcom_user: Callable,
):
    """Refuse a candidate whose orcid contradicts the TeX one."""
    article = article_with_keywords
    author = article.owner
    coauthor = article.author_accounts.exclude(id=author.id).get()
    # Get rid of the author that the TeX does not know, or the sync would be refused for that
    submission_models.FrozenAuthor.objects.filter(article=article, author=coauthor).delete()

    # Two accounts with the same name: the TeX author can only be matched by name, so they are
    # both just candidates.
    homonym_with_orcid = create_jcom_user("jane_one").janeway_account
    homonym_with_orcid.first_name, homonym_with_orcid.last_name = "Jane", "Doe"
    homonym_with_orcid.orcid = "0000-0001-1825-0097"
    homonym_with_orcid.save()
    homonym_without_orcid = create_jcom_user("jane_two").janeway_account
    homonym_without_orcid.first_name, homonym_without_orcid.last_name = "Jane", "Doe"
    homonym_without_orcid.orcid = ""
    homonym_without_orcid.save()

    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": "",
            },
            {
                "fullname": "Jane Doe",
                "first_name": "Jane",
                "surname": "Doe",
                "email": "jane@example.com",
                "orcid": "0000-0002-1825-0097",
            },
        ],
    }
    mapper = AuthorsMapper(texdata)
    assert mapper.orphan_authors == []
    assert not mapper.authors_map[1].is_sure_match, "The TeX author is matched by name only"
    assert len(mapper.authors_map[1].similar_accounts) == 2

    # The candidate that declares another orcid is marked, and it cannot be selected
    form_authors = SyncAuthorsForm(mapper)
    conflicting_rows = [row for row in form_authors.sections[1].rows if row.orcid_conflict]
    assert [row.db_author.pk for row in conflicting_rows] == [homonym_with_orcid.pk]
    assert form_authors.fields["author_1"].widget.disabled_values == frozenset({str(homonym_with_orcid.pk)})
    assert "disabled" in str(conflicting_rows[0].radio), "The radio of that candidate is disabled"

    # The candidate declares another orcid: this is the wrong account
    form_authors = SyncAuthorsForm(
        mapper,
        data={
            "action": "sync_authors",
            "author_0": str(author.pk),
            "author_1": str(homonym_with_orcid.pk),
        },
    )
    with pytest.raises(ValidationError, match="orcid"):
        form_authors.sync()

    # The other candidate has no orcid, so there is nothing contradicting the TeX
    form_authors = SyncAuthorsForm(
        mapper,
        data={
            "action": "sync_authors",
            "author_0": str(author.pk),
            "author_1": str(homonym_without_orcid.pk),
        },
    )
    mail.outbox.clear()
    form_authors.sync()
    frozen_authors = list(article.frozen_authors())
    assert [frozen_author.author for frozen_author in frozen_authors] == [author, homonym_without_orcid]

    # The chosen account was not an author of this paper: it is a new co-author, and it is notified
    # as usual, i.e. as a recipient of the message
    assert [message.to for message in mail.outbox] == [[homonym_without_orcid.email]]
    notification = Message.objects.latest("created")
    assert list(notification.recipients.all()) == [homonym_without_orcid]
    assert notification.read_by_eo

    # Linking a candidate also maps it onto the TeX email, so that the next sync knows it for sure
    correspondence = Correspondence.objects.get(account=homonym_without_orcid, source="tex")
    assert correspondence.email == "jane@example.com"
    assert correspondence.user_cod == 1
    assert correspondence.notes == article.articleworkflow.preprint_id
    assert AuthorsMapper(texdata).authors_map[1].is_sure_match, "The TeX author is now surely mapped"


@pytest.mark.django_db
def test_sync_texdb_authors_sure_match_orcid(
    article_with_keywords: Article,
):
    """Refuse a sure match that declares another orcid, and do not let it be selected."""
    article = article_with_keywords
    author = article.owner
    coauthor = article.author_accounts.exclude(id=author.id).get()
    # Get rid of the author that the TeX does not know, or the sync would be refused for that
    submission_models.FrozenAuthor.objects.filter(article=article, author=coauthor).delete()
    author.orcid = "0000-0001-1825-0097"
    author.save()

    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                # The email makes this a sure match, but the orcid contradicts the account
                "email": author.email,
                "orcid": "0000-0002-1825-0097",
            },
        ],
    }
    mapper = AuthorsMapper(texdata)
    assert mapper.authors_map[0].is_sure_match

    form_authors = SyncAuthorsForm(mapper)
    row = form_authors.sections[0].rows[0]
    assert row.orcid_conflict, "The orcid of the account is marked as contradicting the TeX one"
    assert form_authors.fields["author_0"].widget.disabled_values == frozenset({str(author.pk)})
    assert "disabled" in str(row.radio), "The only choice of this TeX author cannot be selected"

    # ...so the update is refused, even though nothing can be selected
    with pytest.raises(ValidationError, match="orcid"):
        SyncAuthorsForm(mapper, data={"action": "sync_authors"}).sync()


@pytest.mark.django_db
def test_sync_texdb_authors_template(
    article_with_keywords: Article,
):
    """Display one section per TeX author, plus the section of the authors to take care of."""
    article = article_with_keywords
    author = article.owner
    coauthor = article.author_accounts.exclude(id=author.id).get()
    author.biography = "DB biography"
    author.twitter = "@dbhandle"
    author.save()
    texdata = _texdata_two_authors(article, author)
    mapper = AuthorsMapper(texdata)
    rendered = render_to_string(
        "wjs_review/sync_texdb/authors.html",
        {
            "form_authors": SyncAuthorsForm(mapper),
            "orphan_author_rows": [
                OrphanAuthorRow(
                    author_record=orphan,
                    delete_form=DeleteAuthorRecordForm(mapper, author_record=orphan),
                    correspondence_form=CreateCorrespondenceForm(mapper, author_record=orphan),
                )
                for orphan in mapper.orphan_authors
            ],
            "authors_errors_db": mapper.errors_db,
            "authors_errors_tex": mapper.errors_tex,
            "update_label": "Update",
        },
    )
    assert "TeX and DB authors list differ" in rendered, "The two authors lists differ"
    coauthor_record = submission_models.FrozenAuthor.objects.get(article=article, author=coauthor)
    assert f'value="{coauthor_record.pk}"' in rendered, "The record of the co-author must be taken care of"
    assert "nobody@example.com" in rendered, "Its correspondence can use the unmatched TeX email"
    for not_displayed in ("TeX biography", "@texhandle", "DB biography", "@dbhandle", "Biography", "Socials"):
        assert not_displayed not in rendered, f"Biography and socials handle are not displayed ({not_displayed})"
    assert 'name="author_0"' in rendered, "Each TeX author has its own radio group"
    assert "A new frozen author will be created" in rendered, "The unknown TeX author gets a new record"
    assert (
        rendered.count("bi-envelope-plus") == 1
    ), "Only the unknown TeX author would add (and notify) a new co-author"
    assert "disabled" in rendered, "Updating is not possible while there are authors to take care of"


def _render_sync_authors(mapper: AuthorsMapper) -> str:
    """Render the authors block of the Sync TeX/DB page (without orphans, whose forms are not needed)."""
    return render_to_string(
        "wjs_review/sync_texdb/authors.html",
        {
            "form_authors": SyncAuthorsForm(mapper),
            "orphan_author_rows": [],
            "authors_errors_db": mapper.errors_db,
            "authors_errors_tex": mapper.errors_tex,
            "update_label": "Update",
        },
    )


@pytest.mark.django_db
def test_sync_texdb_authors_template_record_differences(
    article_with_keywords: Article,
):
    """Display the values of the author records that the TeX source would change."""
    article = article_with_keywords
    author = article.owner
    author.orcid = "0000-0002-1825-0097"
    author.save()
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": author.orcid,
            },
        ],
    }
    # A record linked to the account, that does not freeze email and orcid (they fall back onto the
    # account, so they look like the TeX ones), plus a record that the TeX source does not have.
    record = submission_models.FrozenAuthor.objects.get(article=article, author=author)
    record.first_name = author.first_name
    record.last_name = author.last_name
    record.name_suffix = ""
    record.frozen_email = ""
    record.frozen_orcid = ""
    record.order = 0
    record.save()
    coauthor_record = submission_models.FrozenAuthor.objects.get(article=article, author__isnull=False, order__gt=0)
    coauthor_record.author = None
    coauthor_record.frozen_email = author.email
    coauthor_record.save()
    assert record.email == author.email, "The record falls back onto the email of the account"

    mapper = AuthorsMapper(texdata)
    assert mapper.orphan_authors == [], "Both records are known to the TeX source"
    form_authors = SyncAuthorsForm(mapper)
    assert form_authors.should_sync(), "Email and orcid are not frozen onto the record"
    current_record = form_authors.sections[0].current_record
    assert current_record.frozen_author == record, "The TeX author is compared with the record at its position"
    assert current_record.differing_fields == {"email", "orcid"}, "Only email and orcid differ"
    assert form_authors.extra_records == [coauthor_record], "The record beyond the TeX authors is dropped"

    rendered = _render_sync_authors(mapper)
    assert 'class="current-record"' in rendered, "The record that the update would change is displayed"
    assert rendered.count("(empty)") == 2, "The empty email and orcid of the record are highlighted"
    assert "Update will drop these ones" in rendered, "The extra record is displayed"
    assert "disabled" not in rendered, "The records can be updated"

    form_authors = SyncAuthorsForm(mapper, data={"action": "sync_authors", "author_0": str(author.pk)})
    form_authors.sync()
    record = article.frozen_authors().get()
    assert (record.frozen_email, record.frozen_orcid) == (author.email, author.orcid), "TeX values are frozen"
    mapper = AuthorsMapper(texdata)
    assert not SyncAuthorsForm(mapper).should_sync(), "The author records now agree with the TeX source"
    rendered = _render_sync_authors(mapper)
    assert 'class="current-record"' not in rendered, "A record that agrees with the TeX source is not displayed"
    assert "disabled" in rendered, "There is nothing to update"


@pytest.mark.django_db
def test_sync_texdb_lang(
    article_with_keywords: Article,
):
    """Sync title, abstract only for article language translation."""
    article = article_with_keywords

    # this fixture-article has a co-author...
    assert article.author_accounts.count() == 2
    # ...and three kwds
    assert article.keywords.count() == 3

    # we want to change only the spa (es) translation of title and abstract
    article.language = "spa"

    # title and abstract values
    title_es = "title spanish"
    abstract_es = "abstract spanish"

    title_en = "title english"
    abstract_en = "abstract english"

    # set initial values
    article.title = title_es
    article.abstract = abstract_es

    article.title_en = title_en
    article.abstract_en = abstract_en

    article.title_es = title_es
    article.abstract_es = abstract_es

    # We are not testing keywords sync here, but it is still
    # necessary to have also spa (es) keywords translations otherwise
    # the service does not find the mock tex keyword in the db
    for k in article.keywords.all():
        k.word_es = k.word
        k.save()
    article.save()

    # new values
    new_title_es = "new title spanish"
    new_abstract_es = "new abstract spanish"

    author = article.owner
    new_keyword = article.journal.keywords.first()
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "language": "spa",
        "title": new_title_es,
        "abstract": new_abstract_es,
        "keywords": [new_keyword.word],
        "authors_data": [
            {
                "fullname": author.full_name(),
                "first_name": author.first_name,
                "surname": author.last_name,
                "email": author.email,
                "orcid": author.orcid,
            },
        ],
    }
    form = SyncTitleAbstractForm(texdata, data={"action": "sync_titleabstract"})
    form.sync()
    article.refresh_from_db()
    lang = pycountry.languages.get(alpha_3=article.language).alpha_2
    with translation.override(lang):
        # not changed
        assert article.title_en == title_en
        assert article.abstract_en == abstract_en
        # changed
        assert article.title == article.title_es == new_title_es
        assert article.abstract == article.abstract_es == new_abstract_es


def _tex_collaboration(name: str) -> dict:
    """Return a collaboration as described by the TeX data."""
    return {"name": name, "short": "", "email": "spokesperson@example.com"}


@pytest.mark.django_db
def test_sync_texdb_collaborations(
    article: Article,
):
    """Sync the collaborations attached to an article: match on the name, relation from the TeX type."""
    cms = Collaboration.objects.create(name="CMS collaboration")
    atlas = Collaboration.objects.create(name="ATLAS collaboration")
    # This one is attached to the article, but not present in the TeX: it must be detached.
    belle = Collaboration.objects.create(name="Belle II collaboration")
    ArticleCollaboration.objects.create(article=article, collaboration=belle, order=0)
    ArticleCollaboration.objects.create(
        article=article,
        collaboration=cms,
        order=1,
        relation=CollaborationRelation.BY,
    )

    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        # The match on the name ignores case and surrounding spaces.
        "collaborations": [_tex_collaboration(" cms collaboration "), _tex_collaboration("ATLAS collaboration")],
        "collaboration_list_mode": "forthe",
    }
    form = SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"})
    assert [item.collaboration for item in form.collaborations_tex] == [cms, atlas]
    assert form.relation_tex == CollaborationRelation.ON_BEHALF_OF
    assert form.should_sync()
    form.sync()

    links = list(ArticleCollaboration.objects.filter(article=article).order_by("order"))
    assert [link.collaboration for link in links] == [cms, atlas]
    # The relation from the TeX applies to all the collaborations (also to the already attached one).
    assert [link.relation for link in links] == [CollaborationRelation.ON_BEHALF_OF] * 2
    # Nothing more to do now.
    assert not SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"}).should_sync()

    # Any other collaborations type maps to "by".
    texdata.data["collaboration_list_mode"] = "regular"
    form = SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"})
    assert form.relation_tex == CollaborationRelation.BY
    # Same collaborations, but a different relation: still out of sync.
    assert form.should_sync()
    form.sync()
    links = list(ArticleCollaboration.objects.filter(article=article).order_by("order"))
    assert [link.relation for link in links] == [CollaborationRelation.BY] * 2

    # A collaboration that exists only in the TeX blocks the sync: it must be created by hand.
    texdata.data = {"collaborations": [_tex_collaboration("LHCb collaboration")], "collaboration_list_mode": "forthe"}
    form = SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"})
    assert form.collaborations_tex[0].collaboration is None
    assert not form.is_valid()
    with pytest.raises(ValueError, match="No matching collaboration"):
        form.sync()

    # A missing TeX key blocks the sync...
    for texdata.data in (
        {"collaborations": [_tex_collaboration("CMS collaboration")]},
        {"collaboration_list_mode": "forthe"},
        {"collaborations": [_tex_collaboration("CMS collaboration")], "collaboration_list_mode": None},
        {},
    ):
        form = SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"})
        assert not form.is_valid()
        with pytest.raises(ValueError, match="Please check"):
            form.sync()

    # ...as does an unexpected shape (e.g. the old list of names)...
    for texdata.data in (
        {"collaborations": ["CMS collaboration"], "collaboration_list_mode": "forthe"},
        {"collaborations": [{"short": "CMS"}], "collaboration_list_mode": "forthe"},
        {"collaborations": [_tex_collaboration("CMS collaboration")], "collaboration_list_mode": ["forthe"]},
    ):
        form = SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"})
        assert not form.is_valid(), f"Form should not validate with {texdata.data}"
        with pytest.raises(ValueError, match="Unexpected"):
            form.sync()

    # ...but an empty collaborations list is fine: syncing detaches all of them.
    texdata.data = {"collaborations": [], "collaboration_list_mode": ""}
    form = SyncCollaborationsForm(texdata, data={"action": "sync_collaborations"})
    assert form.collaborations_tex == []
    assert form.should_sync()
    form.sync()
    assert not ArticleCollaboration.objects.filter(article=article).exists()


@pytest.mark.parametrize(
    "tex_data,error_field",
    (
        # Missing keys are never equated to empty statements.
        ({"das": {"type": "", "text": ""}}, "cas"),
        ({"cas": {"type": "", "text": ""}}, "das"),
        # Old (flat) shape.
        ({"cas": "no", "das": {"type": "", "text": ""}}, "cas"),
        # Partial dict.
        ({"cas": {"type": "", "text": ""}, "das": {"type": "no"}}, "das"),
        # Declaration unknown to the DB.
        ({"cas": {"type": "unknown-type", "text": "Ask me."}, "das": {"type": "", "text": ""}}, "cas"),
        # Declared as "url", but no URL in the text.
        ({"cas": {"type": "", "text": ""}, "das": {"type": "url", "text": "Somewhere."}}, "das"),
        # Declared as "other", but no statement text.
        ({"cas": {"type": "other", "text": ""}, "das": {"type": "", "text": ""}}, "cas"),
    ),
)
@pytest.mark.django_db
def test_sync_texdb_casdas_invalid(article: Article, tex_data: dict, error_field: str):
    """SyncCasDasForm does not validate when the TeX cas/das are missing, malformed or unknown."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = tex_data
    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert not form.is_valid(), f"Form should not validate with {tex_data}"
    assert list(form.errors) == [error_field], f"Unexpected errors {form.errors}"


@pytest.mark.django_db
def test_sync_texdb_casdas(article: Article):
    """SyncCasDasForm extracts the declarations and the URL from the TeX statements and saves them."""
    submission_data = article.submission_data
    submission_data.cas = ArticleSubmission.CasDeclaration.NO
    submission_data.das = ArticleSubmission.DasDeclaration.URL
    submission_data.das_text = "https://old.example.org/data"
    submission_data.save()
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "cas": {"type": "url", "text": "Code available at https://github.com/example/repo."},
        "das": {"type": "esm", "text": "Data in the supplementary material."},
    }

    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert form.tex_cas_url == "https://github.com/example/repo", "Trailing punctuation should be dropped"
    assert form.tex_das_url == "", "URL should be extracted only for 'url' declarations"
    assert form.should_sync(), "TeX and DB differ"
    assert form.das_text_will_be_cleared, "The DB DAS text is not in the TeX"
    assert not form.cas_text_will_be_cleared, "There is no DB CAS text to clear"

    form.sync()
    submission_data.refresh_from_db()
    assert submission_data.cas == "url", "CAS should be taken from the TeX"
    assert submission_data.cas_text == "https://github.com/example/repo", "CAS text should be the URL from the TeX"
    assert submission_data.das == "esm", "DAS should be taken from the TeX"
    assert submission_data.das_text == "", "DAS text should be cleared"

    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert not form.should_sync(), "TeX and DB should be in sync after the sync"


@pytest.mark.django_db
def test_sync_texdb_casdas_other(article: Article):
    """SyncCasDasForm persists the free text when the declaration is 'other', and clears it otherwise."""
    submission_data = article.submission_data
    submission_data.cas = ""
    submission_data.cas_text = ""
    submission_data.das = ""
    submission_data.das_text = ""
    submission_data.save()
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "cas": {"type": "other", "text": "Code available upon reasonable request."},
        "das": {"type": "other", "text": "Data available upon reasonable request."},
    }

    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert form.should_sync(), "TeX and DB differ"

    form.sync()
    submission_data.refresh_from_db()
    assert submission_data.cas == "other"
    assert submission_data.cas_text == "Code available upon reasonable request."
    assert submission_data.das == "other"
    assert submission_data.das_text == "Data available upon reasonable request."

    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert not form.should_sync(), "TeX and DB should be in sync after the sync"

    # Switching away from "other" clears the stored free text.
    texdata.data = {
        "cas": {"type": "no", "text": ""},
        "das": {"type": "no", "text": ""},
    }
    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert form.should_sync(), "TeX and DB differ"
    form.sync()
    submission_data.refresh_from_db()
    assert submission_data.cas == "no"
    assert submission_data.cas_text == "", "The free text must be cleared once the type is no longer 'other'"
    assert submission_data.das == "no"
    assert submission_data.das_text == "", "The free text must be cleared once the type is no longer 'other'"


@pytest.mark.django_db
def test_sync_texdb_casdas_other_incidental_text_does_not_trigger_sync(article: Article):
    """
    A non-'other' statement with incidental TeX text must not be compared/persisted as the free text.

    Regression guard: ``tex_cas_text``/``tex_das_text`` hold the raw TeX text regardless of the
    declared type (kept for display); only the normalized ``*_to_store`` value, which is empty
    unless the type is "other", must drive ``should_sync()``/``sync()``.
    """
    submission_data = article.submission_data
    submission_data.cas = ArticleSubmission.CasDeclaration.NO
    submission_data.cas_text = ""
    submission_data.save()
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "cas": {"type": "no", "text": "Some incidental remark that is not a statement."},
        "das": {"type": "", "text": ""},
    }

    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert not form.should_sync(), "An incidental text on a non-'other' statement must not count as out of sync"


@pytest.mark.django_db
def test_sync_texdb_casdas_href(article: Article):
    """An \\href in the statement text is purified as "text (url)": the URL is extracted from the parentheses."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "cas": {"type": "", "text": ""},
        "das": {"type": "url", "text": "Data on Zenodo (https://zenodo.org/record/000000)."},
    }
    form = SyncCasDasForm(texdata, data={"action": "sync_casdas"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert form.tex_das_url == "https://zenodo.org/record/000000", "URL should not include the parentheses"


@pytest.mark.django_db
def test_sync_texdb_license(article: Article):
    """SyncLicenseForm reads the license from rights.licence_code and refuses missing/unknown ones."""
    # A short name not used by the licenses of the journal fixture (the mapping is on the slugified short name).
    test_licence = submission_models.Licence.objects.create(
        journal=article.journal, name="Test License 9.0", short_name="TEST 9.0", url="https://example.org"
    )
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {"rights": {"licence_code": "test-90", "licence_extra": "", "licence_text": "..."}}
    form = SyncLicenseForm(texdata, data={"action": "sync_license"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert form.tex_license == test_licence, "The TeX license should match the slugified short name"
    form.sync()
    article.refresh_from_db()
    assert article.license == test_licence, "The license should be taken from the TeX"

    for data, error in (
        ({}, "Missing"),
        ({"licence": "cc-by-40"}, "Missing"),
        ({"rights": {"copyright_code": "authors"}}, "Missing"),
        ({"rights": {"licence_code": "no-such-licence"}}, "Unknown"),
    ):
        texdata.data = data
        form = SyncLicenseForm(texdata, data={"action": "sync_license"})
        assert not form.is_valid(), f"Form should not validate with {data}"
        assert error in form.errors["license"][0], f"Unexpected errors {form.errors} for {data}"


@pytest.mark.django_db
def test_sync_texdb_rights(article: Article):
    """SyncRightsForm reads the copyright from rights.copyright_code and refuses missing/empty ones."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "rights": {"copyright_code": "authors", "copyright_extra": "", "copyright_text": "© The Author(s)."}
    }
    article.rights = "Authors"
    article.save()
    form = SyncRightsForm(texdata, data={"action": "sync_rights"})
    assert form.is_valid(), f"Unexpected errors {form.errors}"
    assert form.should_sync(), "A DB value not in the DB form is out of sync"
    assert form.fields["rights"].help_text == "TeX: authors vs DB: Authors"
    assert form["rights"].value() == "© Authors", "The field shows the text, without the wrapping <p>"
    assert "<p>" not in str(form["rights"]), "The rendered field does not show the wrapping <p>"
    form.sync()
    article.refresh_from_db()
    assert article.rights == "<p>© Authors</p>", "The known copyright codes are saved in the DB form"

    form = SyncRightsForm(texdata, data={"action": "sync_rights"})
    assert not form.should_sync(), "The TeX code and its DB form are in sync"
    assert form.fields["rights"].help_text == "TeX: authors vs DB: authors", "The DB value maps onto the TeX code"

    for code, db_rights in (("oa-cern", "<p>© CERN</p>"), ("sissa", "<p>© Sissa</p>")):
        texdata.data = {"rights": {"copyright_code": code}}
        form = SyncRightsForm(texdata, data={"action": "sync_rights"})
        assert form.is_valid(), f"Unexpected errors {form.errors} for {code}"
        form.sync()
        article.refresh_from_db()
        assert article.rights == db_rights, f"The copyright code {code} is saved in the DB form"
        form = SyncRightsForm(texdata, data={"action": "sync_rights"})
        assert form.fields["rights"].help_text == f"TeX: {code} vs DB: {code}", "The DB value maps onto the TeX code"

    for data, error in (
        ({}, "Missing"),
        ({"copyright": "authors"}, "Missing"),
        ({"rights": {"licence_code": "cc-by-40"}}, "Missing"),
        ({"rights": {"copyright_code": ""}}, "must have some value"),
        ({"rights": {"copyright_code": "open-access"}}, "Unknown copyright code open-access"),
    ):
        texdata.data = data
        form = SyncRightsForm(texdata, data={"action": "sync_rights"})
        assert not form.is_valid(), f"Form should not validate with {data}"
        assert error in form.errors["rights"][0], f"Unexpected errors {form.errors} for {data}"


@pytest.mark.django_db
def test_sync_texdb_fundings(article: Article):
    """SyncFundingsForm translates the TeX funders onto the DB fundings."""
    SubmissionArticleFunding.objects.create(
        article=article,
        name="European Research Council",
        # An older form of the same DOI: it must not make TeX and DB look out of sync.
        fundref_id="http://dx.doi.org/10.13039/501100000781",
        funding_id="ERC-2021-STG",
        funding_statement="",
        country="Belgium",
    )
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "funders": [
            {"name": "European Research Council", "doi": "10.13039/501100000781", "grant": "ERC-2021-STG", "note": ""},
        ],
    }
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    assert form.fundings_tex == [
        {
            "name": "European Research Council",
            "fundref_id": "https://doi.org/10.13039/501100000781",
            "funding_id": "ERC-2021-STG",
            "funding_statement": "",
            "country": None,
            "name_warning": "",
        },
    ], "The TeX funders should be translated onto the DB keys"
    assert not form.should_sync(), "Different URIs of the same fundref DOI are the same funder"

    texdata.data["funders"].append({"name": "Some Foundation", "doi": "", "grant": "42", "note": "Thanks!"})
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    assert form.should_sync(), "TeX has one more funder"
    crossref_funder = RegistryFunder(
        "Crossref", "European Research Council", ("European Research Council",), "Belgium"
    )
    with patch.object(SyncFundingsForm, "_get_crossref_funder", return_value=crossref_funder):
        form.sync()
    assert [funding["country"] for funding in form.fundings_tex] == [
        "Belgium",
        "",
    ], "The country should come from Crossref (empty without a fundref id)"
    fundings = set(
        SubmissionArticleFunding.objects.filter(article=article).values_list(
            "name", "fundref_id", "funding_id", "funding_statement", "country"
        ),
    )
    assert fundings == {
        ("European Research Council", "https://doi.org/10.13039/501100000781", "ERC-2021-STG", "", "Belgium"),
        ("Some Foundation", "", "42", "Thanks!", ""),
    }, "The DB fundings should be replaced with the TeX ones, as SubmissionArticleFunding"
    assert article.funders.count() == 2, "No plain ArticleFunding should be left behind"

    for data in (
        {},
        {"fundings": []},
        {"funders": None},
        {"funders": [{"name": "Some Foundation", "grant": "42"}]},
    ):
        texdata.data = data
        form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
        assert not form.is_valid(), f"Form should not validate with {data}"
        with pytest.raises(ValueError, match="funders"):
            form.sync()
    assert article.funders.count() == 2, "Nothing should be deleted when the TeX data is broken"


@pytest.mark.django_db
def test_sync_texdb_fundings_plain_articlefunding(article: Article):
    """Plain ArticleFunding (created by earlier syncs) are out of sync and are replaced by SubmissionArticleFunding."""
    submission_models.ArticleFunding.objects.create(
        article=article,
        name="European Research Council",
        fundref_id="https://dx.doi.org/10.13039/501100000781",
        funding_id="ERC-2021-STG",
        funding_statement="",
    )
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "funders": [
            {"name": "European Research Council", "doi": "10.13039/501100000781", "grant": "ERC-2021-STG", "note": ""},
        ],
    }
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    assert form.fundings_db[0]["country"] is None, "A plain ArticleFunding has no country"
    assert form.should_sync(), "A plain ArticleFunding is not shown in the article page: it must be synced again"
    crossref_funder = RegistryFunder(
        "Crossref", "European Research Council", ("European Research Council",), "Belgium"
    )
    with patch.object(SyncFundingsForm, "_get_crossref_funder", return_value=crossref_funder):
        form.sync()
    assert list(SubmissionArticleFunding.objects.filter(article=article).values_list("name", "country")) == [
        ("European Research Council", "Belgium"),
    ], "The plain ArticleFunding should be replaced by a SubmissionArticleFunding"
    assert article.funders.count() == 1, "The plain ArticleFunding should be deleted"

    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    assert not form.should_sync(), "TeX and DB should be in sync after the sync"


@pytest.mark.django_db
def test_sync_texdb_fundings_no_country_warning(article: Article):
    """The TeX funders without a country from Crossref are flagged with a warning."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "funders": [
            {"name": "European Research Council", "doi": "10.13039/501100000781", "grant": "", "note": ""},
            {"name": "Some Foundation", "doi": "10.13039/000000000000", "grant": "", "note": ""},
        ],
    }
    crossref_funders = {
        "https://doi.org/10.13039/501100000781": RegistryFunder(
            "Crossref", "European Research Council", ("European Research Council",), "Belgium"
        ),
        "https://doi.org/10.13039/000000000000": RegistryFunder(
            "Crossref", "Some Foundation", ("Some Foundation",), ""
        ),
    }
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    with patch.object(SyncFundingsForm, "_get_crossref_funder", side_effect=crossref_funders.get):
        context = form.get_form_context_data()
    assert [funding["country"] for funding in context["fundings_tex"]] == ["Belgium", ""], "Unexpected countries"
    html = render_to_string("wjs_review/sync_texdb/fundings.html", context)
    assert "- Belgium" in html, "The Crossref country should be shown"
    assert html.count("bi-exclamation-triangle") == 1, "Only the funder without a country should be flagged"


@pytest.mark.django_db
def test_sync_texdb_fundings_all_checked(article: Article):
    """All the TeX funders are checked (and get a country) even if some fail: the problems are reported together."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "funders": [
            {"name": "German Research Foundation", "doi": "018mejw64", "grant": "", "note": ""},
            # A ROR id with a wrong checksum.
            {"name": "Some Foundation", "doi": "018mejw65", "grant": "", "note": ""},
            # A DOI, but not a funder DOI.
            {"name": "Another Foundation", "doi": "10.1234/abc", "grant": "", "note": ""},
            {"name": "Unknown Funder", "doi": "10.13039/000000000000", "grant": "", "note": ""},
            {"name": "European Research Council", "doi": "10.13039/501100000781", "grant": "", "note": ""},
        ],
    }
    crossref_funders = {
        "https://doi.org/10.13039/501100000781": RegistryFunder(
            "Crossref", "European Research Council", ("European Research Council",), "Belgium"
        )
    }
    dfg = RegistryFunder(
        "ROR",
        "Deutsche Forschungsgemeinschaft",
        ("DFG", "Deutsche Forschungsgemeinschaft", "German Research Foundation"),
        "Germany",
    )
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    assert [funding["fundref_id"] for funding in form.fundings_tex] == [
        "https://ror.org/018mejw64",
        "018mejw65",
        "https://doi.org/10.1234/abc",
        "https://doi.org/10.13039/000000000000",
        "https://doi.org/10.13039/501100000781",
    ], "Valid funder ids should be turned into URIs"
    with (
        patch.object(SyncFundingsForm, "_get_crossref_funder", side_effect=crossref_funders.get) as crossref,
        patch.object(SyncFundingsForm, "_get_ror_funder", return_value=dfg) as ror,
    ):
        assert not form.is_valid(), "Form should not validate"
    assert crossref.call_count == 2, "Crossref should be queried for every funder DOI"
    assert ror.call_count == 1, "ROR should be queried for every valid ROR id"
    errors = form.non_field_errors()
    assert len(errors) == 3, f"All the problems should be reported: {errors}"
    assert "'018mejw65' is neither a DOI nor a valid ROR id!" in errors
    assert "'https://doi.org/10.1234/abc' is not a Crossref funder DOI (10.13039/...)!" in errors
    assert "Could not verify funder id 'https://doi.org/10.13039/000000000000' on Crossref!" in errors
    assert [funding["country"] for funding in form.fundings_tex] == [
        "Germany",
        "",
        "",
        "",
        "Belgium",
    ], "Every funder should be looked up, also those after a failing one"


@pytest.mark.django_db
def test_sync_texdb_fundings_name_mismatch_is_a_warning(article: Article):
    """A name that does not match the registry (ROR or Crossref) is only a warning: the TeX name is saved."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {
        "funders": [
            {
                "name": "German Federal Ministry of Education and Research (BMBF)",
                "doi": "04pz7b180",
                "grant": "",
                "note": "",
            },
        ],
    }
    bmftr = RegistryFunder(
        "ROR",
        "Bundesministerium für Forschung, Technologie und Raumfahrt",
        ("Bundesministerium für Forschung, Technologie und Raumfahrt", "BMFTR"),
        "Germany",
    )
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    with patch.object(SyncFundingsForm, "_get_ror_funder", return_value=bmftr):
        context = form.get_form_context_data()
    assert form.is_valid(), f"A ROR name mismatch should not be an error: {form.errors}"
    warning = context["fundings_tex"][0]["name_warning"]
    assert "but ROR says 'Bundesministerium für Forschung, Technologie und Raumfahrt'" in warning, warning
    html = render_to_string("wjs_review/sync_texdb/fundings.html", context)
    assert "tex-name-warning" in html, "The name warning should be shown"

    form.sync()
    assert list(
        SubmissionArticleFunding.objects.filter(article=article).values_list("name", "fundref_id", "country")
    ) == [
        ("German Federal Ministry of Education and Research (BMBF)", "https://ror.org/04pz7b180", "Germany"),
    ], "The TeX name should be saved, with the ROR URI and country"

    texdata.data = {
        "funders": [{"name": "ERC", "doi": "10.13039/501100000781", "grant": "", "note": ""}],
    }
    erc = RegistryFunder("Crossref", "European Research Council", ("European Research Council",), "Belgium")
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    with patch.object(SyncFundingsForm, "_get_crossref_funder", return_value=erc):
        assert form.is_valid(), f"A Crossref name mismatch should not be an error: {form.errors}"
    assert (
        form.fundings_tex[0]["name_warning"]
        == "Name mismatch: TeX says 'ERC' but Crossref says 'European Research Council'!"
    ), "A Crossref name mismatch should be a warning"
    form.sync()
    assert list(
        SubmissionArticleFunding.objects.filter(article=article).values_list("name", "fundref_id", "country")
    ) == [
        ("ERC", "https://doi.org/10.13039/501100000781", "Belgium"),
    ], "The TeX name should be saved, with the DOI URI and the Crossref country"


@pytest.mark.parametrize(
    "tex_id,uri",
    (
        ("", ""),
        ("10.13039/501100000781", "https://doi.org/10.13039/501100000781"),
        ("https://doi.org/10.13039/501100000781", "https://doi.org/10.13039/501100000781"),
        ("http://dx.doi.org/10.13039/501100000781", "https://doi.org/10.13039/501100000781"),
        ("https://dx.doi.org/10.13039/501100000781", "https://doi.org/10.13039/501100000781"),
        ("018mejw64", "https://ror.org/018mejw64"),
        ("https://ror.org/018mejw64", "https://ror.org/018mejw64"),
        ("018MEJW64", "https://ror.org/018mejw64"),
        # Invalid ROR ids (checksum, letters not in Crockford base32, length) are kept as they are.
        ("018mejw65", "018mejw65"),
        ("018mejl64", "018mejl64"),
        ("018mejw6", "018mejw6"),
    ),
)
def test_sync_texdb_fundings_funder_id_to_uri(tex_id: str, uri: str):
    """The TeX funder ids are stored as URIs: DOIs as DOI URIs, ROR ids as ror.org URIs."""
    assert SyncFundingsForm._funder_id_to_uri(tex_id) == uri, f"Unexpected URI for {tex_id!r}"


def test_sync_texdb_fundings_same_funder_different_uris():
    """Different URI forms of the same DOI or ROR id identify the same funder."""
    registry_id = SyncFundingsForm._registry_id
    assert registry_id("https://dx.doi.org/10.13039/501100000781") == registry_id(
        "https://doi.org/10.13039/501100000781"
    ), "Same DOI"
    assert registry_id("https://ror.org/018mejw64") == registry_id("http://ror.org/018mejw64"), "Same ROR id"
    assert registry_id("https://ror.org/018mejw64") != registry_id("https://ror.org/04pz7b180"), "Different ROR ids"


@pytest.mark.django_db
def test_sync_texdb_fundings_registry_records(article: Article):
    """The registry funders are read from the Crossref and ROR (v2) records."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    texdata.data = {"funders": []}
    form = SyncFundingsForm(texdata, data={"action": "sync_fundings"})
    ror_record = {
        "id": "https://ror.org/018mejw64",
        "names": [
            {"value": "DFG", "types": ["acronym"]},
            {"value": "Deutsche Forschungsgemeinschaft", "types": ["ror_display", "label"]},
            {"value": "German Research Foundation", "types": ["label"]},
        ],
        "locations": [{"geonames_details": {"country_name": "Germany"}}],
    }
    with patch.object(SyncFundingsForm, "_get_json", return_value=ror_record) as get_json:
        funder = form._get_ror_funder("https://ror.org/018mejw64")
    get_json.assert_called_once_with("https://api.ror.org/v2/organizations/018mejw64")
    assert funder == RegistryFunder(
        "ROR",
        "Deutsche Forschungsgemeinschaft",
        ("DFG", "Deutsche Forschungsgemeinschaft", "German Research Foundation"),
        "Germany",
    ), "Unexpected ROR funder"

    crossref_record = {"message": {"name": "Deutsche Forschungsgemeinschaft", "location": "Germany"}}
    with patch.object(SyncFundingsForm, "_get_json", return_value=crossref_record) as get_json:
        funder = form._get_crossref_funder("https://doi.org/10.13039/501100001659")
    get_json.assert_called_once_with("https://api.crossref.org/funders/501100001659")
    assert funder == RegistryFunder(
        "Crossref", "Deutsche Forschungsgemeinschaft", ("Deutsche Forschungsgemeinschaft",), "Germany"
    ), "Unexpected Crossref funder"

    with patch.object(SyncFundingsForm, "_get_json", return_value=None):
        assert form._get_ror_funder("https://ror.org/018mejw64") is None, "An unreachable record is not a funder"
        assert form._get_crossref_funder("https://doi.org/10.13039/501100001659") is None, "Idem"


@pytest.mark.parametrize(
    "status_code,is_partial",
    (
        (200, False),
        (206, True),
    ),
)
@pytest.mark.django_db
def test_metadata_from_tex_status(article: Article, status_code: int, is_partial: bool):
    """MetadataFromTeX accepts the partial metadata of jcomassistant (206), and takes note of it."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    with (
        patch.object(MetadataFromTeX, "_get_source_file", return_value=BytesIO(b"")),
        patch("plugins.wjs_review.synctex.logic.requests.post") as post,
    ):
        post.return_value.status_code = status_code
        post.return_value.json.return_value = {"title": "A title"}
        assert texdata.get_raw_data() == {"title": "A title"}, "The metadata should be returned"
    assert texdata.is_partial == is_partial, f"Unexpected is_partial for status {status_code}"


@pytest.mark.django_db
def test_metadata_from_tex_status_error(article: Article):
    """MetadataFromTeX refuses any jcomassistant reply but 200 and 206."""
    texdata = MetadataFromTeX(workflow=article.articleworkflow)
    with (
        patch.object(MetadataFromTeX, "_get_source_file", return_value=BytesIO(b"")),
        patch("plugins.wjs_review.synctex.logic.requests.post") as post,
    ):
        post.return_value.status_code = 400
        with pytest.raises(requests.exceptions.HTTPError, match="400"):
            texdata.get_raw_data()


def _sync_texdb_view(article: Article, method: str) -> SyncTeXDB:
    """Return a SyncTeXDB view for the given article, set up for a request with the given method."""
    request = getattr(RequestFactory(), method.lower())("/")
    request._messages = CookieStorage(request)
    view = SyncTeXDB()
    view.setup(request, pk=article.articleworkflow.pk)
    view.object = article.articleworkflow
    return view


@pytest.mark.parametrize(
    "method,is_partial,warned",
    (
        ("GET", False, False),
        ("GET", True, True),
        # A POST redirects to the page itself, that shows the warning again.
        ("POST", True, False),
    ),
)
@pytest.mark.django_db
def test_sync_texdb_partial_warning(article: Article, method: str, is_partial: bool, warned: bool):
    """Warn when jcomassistant could extract only some of the metadata."""
    view = _sync_texdb_view(article, method)

    def get_raw_data(texdata):
        texdata.is_partial = is_partial
        return {"schema_version": 3}

    with patch.object(MetadataFromTeX, "get_raw_data", get_raw_data):
        view.get_texdata()
    warnings = [str(message) for message in view.request._messages]
    assert any("only some of the metadata" in warning for warning in warnings) == warned, f"Unexpected {warnings}"


@pytest.mark.parametrize(
    "method,data,warned",
    (
        ("GET", {"schema_version": 3}, False),
        ("GET", {"schema_version": 2}, True),
        ("GET", {"schema_version": "3"}, True),
        ("GET", {}, True),
        # A POST redirects to the page itself, that shows the warning again.
        ("POST", {"schema_version": 2}, False),
    ),
)
@pytest.mark.django_db
def test_sync_texdb_schema_version_warning(article: Article, method: str, data: dict, warned: bool):
    """Warn when the metadata extracted from the TeX have a schema version that the sync forms do not know."""
    view = _sync_texdb_view(article, method)
    with patch.object(MetadataFromTeX, "get_raw_data", return_value=data):
        view.get_texdata()
    warnings = [str(message) for message in view.request._messages]
    assert any("schema version" in warning for warning in warnings) == warned, f"Unexpected {warnings}"


@pytest.mark.django_db
def test_typesetting_rounds_and_assignments_with_files(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """Test creating TypesettingRounds and TypesettingAssignments with zip files containing tex content."""
    # Create a typesetter user
    typesetter = create_jcom_user("typesetter")
    typesetter.add_account_role("typesetter", article.journal)

    # Create 3 TypesettingRounds and the relativeTypesettingAssignments
    rounds = []
    for i in range(1, 4):
        round_obj = TypesettingRound.objects.create(
            article=article,
            round_number=i,
        )
        rounds.append(round_obj)

    assignments = []
    for round_obj in rounds:
        assignment = TypesettingAssignment.objects.create(
            round=round_obj,
            typesetter=typesetter.janeway_account,
            accepted=timezone.now(),
            due=timezone.now() + timezone.timedelta(days=7),
        )
        assignments.append(assignment)

    # Create zip files with tex content
    tex_file_name = f"{article.journal.code}_{article.id}.tex"
    # First assignment, tex file contains "A"
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as temp_zip1:
        with zipfile.ZipFile(temp_zip1, "w") as zip_file:
            zip_file.writestr(tex_file_name, "A")
        temp_zip1.flush()

        django_file1 = File(BytesIO(Path(temp_zip1.name).read_bytes()), name="file_a.zip")
        file_obj1 = save_file_to_article(django_file1, article, typesetter.janeway_account, label="Source files A")
        Path(temp_zip1.name).unlink()
    assignments[0].files_to_typeset.add(file_obj1)

    # Second assignment, the file contains "B"
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as temp_zip2:
        with zipfile.ZipFile(temp_zip2, "w") as zip_file:
            zip_file.writestr(tex_file_name, "B")
        temp_zip2.flush()

        django_file2 = File(BytesIO(Path(temp_zip2.name).read_bytes()), name="file_b.zip")
        file_obj2 = save_file_to_article(django_file2, article, typesetter.janeway_account, label="Source files B")
        Path(temp_zip2.name).unlink()
    assignments[1].files_to_typeset.add(file_obj2)

    # Verify the setup
    assert TypesettingRound.objects.filter(article=article).count() == 3
    assert TypesettingAssignment.objects.filter(round__article=article).count() == 3
    assert assignments[0].files_to_typeset.count() == 1
    assert assignments[1].files_to_typeset.count() == 1
    assert assignments[2].files_to_typeset.count() == 0

    service = MetadataFromTeX(article.articleworkflow)
    tex_file = service._get_source_file()  # noqa: SLF001
    assert tex_file.read() == b"B"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "tex_review_setting, author_review, review_file, author_review_tex, should_be_valid",
    [
        # Scenario: Only TeX allowed → must provide LaTeX review
        ("tex", None, None, "LaTeX review", True),  # valid: LaTeX review provided
        ("tex", "Some review", None, None, False),  # invalid: only rich text provided
        ("tex", None, "file.pdf", None, False),  # invalid: only file provided
        # Scenario: Only text allowed → must provide rich text or review file
        ("text", "Some review", None, None, True),  # valid: rich text review provided
        ("text", None, "file.pdf", None, True),  # valid: review file provided
        ("text", None, None, None, False),  # invalid: nothing provided
        ("text", None, None, "LaTeX review", False),  # invalid: LaTeX review provided, not allowed
        # Scenario: Both TeX and text allowed → any combination of valid fields accepted
        ("tex+text", None, None, None, False),  # invalid: nothing provided
        ("tex+text", "Some review", None, None, True),  # valid: rich text review provided
        ("tex+text", None, "file.pdf", None, True),  # valid: review file provided
        ("tex+text", None, None, "LaTeX review", True),  # valid: LaTeX review provided
    ],
)
def test_rich_text_or_tex_validation(
    review_assignment,
    fake_request,
    tex_review_setting,
    author_review,
    review_file,
    author_review_tex,
    should_be_valid,
):
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="reviewer_report_type",
        journal=review_assignment.article.journal,
        value=tex_review_setting,
    )

    data = jcom_report_form_data.copy()
    data["review_choice"] = "tex" if tex_review_setting in ("tex", "tex+text") else "rich_text"

    if author_review is not None:
        data["author_review"] = author_review
    else:
        data.pop("author_review", None)

    if author_review_tex is not None:
        data["author_review_tex"] = author_review_tex
    else:
        data.pop("author_review_tex", None)

    files = {}
    if review_file is not None:
        files["review_file"] = SimpleUploadedFile(review_file, b"dummy content")

    report_form = get_report_form(fake_request.journal.code)
    form = report_form(
        data=data,
        files=files,
        review_assignment=review_assignment,
        submit_final=True,
        request=fake_request,
        journal=fake_request.journal,
    )

    assert form.is_valid() == should_be_valid


@pytest.mark.parametrize("special_request", ("some message", ""))
@pytest.mark.django_db
def test_submission_special_request(
    article: Article,
    review_settings,
    special_request: str,
):
    """
    On a first submission, a notification is sent to EO whenever a special request is set.

    There is nothing to diff against on a first submission, so `modified` is derived from
    whether a special request is present at all, mirroring CompleteSubmission.run().
    """
    article.submission_data.special_request = special_request
    article.submission_data.save()
    Message.objects.all().delete()
    events_logic.Events.raise_event(
        SubmissionEvent.ON_ACCESS_MODE_SELECTION,
        article=article,
        submission_data=article.submission_data,
        modified=bool(special_request),
    )
    if special_request:
        assert Message.objects.all().count() == 1
        message = Message.objects.all().get()
        assert "Access mode" in message.subject
        assert special_request in message.body
        assert list(message.recipients.all()) == [get_eo_user(article)]
        assert message.actor == article.correspondence_author.janeway_account
    else:
        assert not Message.objects.all().exists()


@pytest.mark.parametrize(
    "special_request,modified",
    (("some message", True), ("some message", False), ("", True), ("", False)),
)
@pytest.mark.django_db
def test_submission_special_request_revision_status(
    article: Article, review_settings, special_request: str, modified: bool
):
    """
    A notification is sent to EO for a revision's special request only if it is new.

    Both a special request being present *and* `modified` being True are required: an
    unchanged special request must not re-trigger the notification on every revision
    it survives untouched.
    """
    article.submission_data.special_request = special_request
    article.submission_data.save()
    Message.objects.all().delete()
    events_logic.Events.raise_event(
        SubmissionEvent.ON_ACCESS_MODE_SELECTION,
        article=article,
        submission_data=article.submission_data,
        modified=modified,
    )
    if special_request and modified:
        assert Message.objects.all().count() == 1
        message = Message.objects.all().get()
        assert "Access mode" in message.subject
        if special_request:
            assert special_request in message.body
        assert list(message.recipients.all()) == [get_eo_user(article)]
        assert message.actor == article.correspondence_author.janeway_account
    else:
        assert not Message.objects.all().exists()


@pytest.mark.django_db
def test_populate_revision_step6_cas_das_text(editor_revision: EditorRevisionRequest):
    """PopulateRevisionStep6 copies the single cas_text/das_text field back to the article."""
    from core.models import File as CoreFile  # noqa: PLC0415

    article = editor_revision.article
    revision_storage = RevisionStorage.objects.create(
        article=article,
        revision_flow_type=RevisionStorage.RevisionFlowType.FULL,
        data={
            "cas": ArticleSubmission.CasDeclaration.OTHER,
            "cas_text": "some code statement",
            "das": ArticleSubmission.DasDeclaration.OTHER,
            "das_text": "some data statement",
            "manuscript_files": CoreFile.objects.create(original_filename="new_manuscript.pdf").pk,
            "source_files": CoreFile.objects.create(original_filename="new_source.tex").pk,
            "data_figure_files": [],
            "supplementary_files": [],
        },
    )

    PopulateRevisionStep6(
        article=article,
        revision=editor_revision,
        revision_storage=revision_storage,
    ).run()

    assert article.submission_data.cas_text == "some code statement"
    assert article.submission_data.das_text == "some data statement"


@pytest.mark.parametrize("access_mode_changed", [True, False])
@pytest.mark.django_db
def test_populate_revision_step7_access_mode_overrides(
    editor_revision: EditorRevisionRequest,
    review_settings,
    access_mode_changed: bool,
):
    """
    License and rights overrides are dropped only if the revision changes the access mode.

    When the access mode is recalculated (e.g. the affiliation changed), licence and copyright follow the new access
    mode; otherwise the overrides (e.g. set by the EO) are preserved.
    """
    from plugins.wjs_submission.models import AccessMode  # noqa: PLC0415

    article = editor_revision.article
    current = AccessMode.objects.create(code="current-mode", name="Current")
    new = AccessMode.objects.create(code="new-mode", name="New")
    article.submission_data.access_mode = current
    article.submission_data.license_override = True
    article.submission_data.rights_override = True
    article.submission_data.save()
    revision_storage = RevisionStorage.objects.create(
        article=article,
        revision_flow_type=RevisionStorage.RevisionFlowType.FULL,
        data={"access_mode": (new if access_mode_changed else current).pk},
    )

    PopulateRevisionStep7(
        article=article,
        revision=editor_revision,
        revision_storage=revision_storage,
    ).run()

    assert article.submission_data.license_override is not access_mode_changed
    assert article.submission_data.rights_override is not access_mode_changed


@pytest.mark.parametrize(
    "storage_special_request,existing_special_request,expect_notification",
    (
        # empty revision_storage special_request: step is a no-op, nothing is notified
        ("", "some message", False),
        ("", "", False),
        # populated revision_storage special_request, equal to the article's current one:
        # nothing actually changed, so EO must not be re-notified on every revision that
        # merely resubmits the same special request (regression: it used to be, see #3083)
        ("some message", "some message", False),
        # populated revision_storage special_request, different from the article's current one
        ("some message", "a different message", True),
        ("some message", "", True),
    ),
)
@pytest.mark.django_db
def test_populate_revision_step7_special_request(
    editor_revision: EditorRevisionRequest,
    review_settings,
    storage_special_request: str,
    existing_special_request: str,
    expect_notification: bool,
):
    """
    PopulateRevisionStep7 copies the special request from the revision storage to the article.

    A notification to EO is triggered (via ON_ACCESS_MODE_SELECTION) only when the revision
    storage carries a special request that actually differs from the article's current one;
    resubmitting the same special request unchanged updates nothing and notifies no one.
    """
    article = editor_revision.article
    article.submission_data.special_request = existing_special_request
    article.submission_data.save()

    revision_storage = RevisionStorage.objects.create(
        article=article,
        revision_flow_type=RevisionStorage.RevisionFlowType.FULL,
        data={"special_request": storage_special_request},
    )
    Message.objects.all().delete()

    PopulateRevisionStep7(
        article=article,
        revision=editor_revision,
        revision_storage=revision_storage,
    ).run()
    # PopulateRevisionStep7 only mutates the in-memory instance; persisting it is the caller's
    # responsibility (see AuthorHandleRevision._store_data), so do it here too before reloading.
    article.submission_data.save()
    article.submission_data.refresh_from_db()

    if not storage_special_request:
        # Nothing submitted in the revision: the article's special request is untouched and no
        # notification is sent, regardless of what was there before.
        assert article.submission_data.special_request == existing_special_request
        assert not Message.objects.all().exists()
        return

    # A populated special request is always copied over, whether or not it actually changed.
    assert article.submission_data.special_request == storage_special_request

    if not expect_notification:
        assert not Message.objects.all().exists()
        return

    assert Message.objects.all().count() == 1
    message = Message.objects.all().get()
    assert "Access mode" in message.subject
    assert storage_special_request in message.body
    assert list(message.recipients.all()) == [get_eo_user(article)]
    assert message.actor.pk == article.correspondence_author.pk


@pytest.mark.parametrize("has_old_affiliation", (True, False))
@pytest.mark.django_db
def test_affiliation_changed_in_revision_notification(
    editor_revision: EditorRevisionRequest,
    review_settings,
    has_old_affiliation: bool,
):
    """The notification sends EO an unread system message reporting the old and the new affiliation."""
    article = editor_revision.article
    old_author = article.correspondence_author
    old_affiliation = (
        ControlledAffiliation.objects.create(account=old_author, department="Old Dept")
        if has_old_affiliation
        else None
    )
    new_affiliation = ControlledAffiliation.objects.create(account=old_author, department="New Dept")
    article.submission_data.affiliation = new_affiliation
    article.submission_data.save()
    Message.objects.all().delete()

    AffiliationChangedInRevisionNotification(
        article=article,
        old_affiliation=old_affiliation,
        old_correspondence_author=old_author,
    ).run()

    message = Message.objects.get()
    assert "Corresponding author affiliation changed in revision" in message.subject, message.subject
    assert f"{article.journal.code}-{article.pk}" in message.subject, message.subject
    assert len(message.subject) < 111, "subject must fit Message.subject max_length"
    assert "New Dept" in message.body, message.body
    expected_previous = "Old Dept" if has_old_affiliation else "Previous: none"
    assert expected_previous in message.body, message.body
    assert list(message.recipients.all()) == [get_eo_user(article)], "EO must be the only recipient"
    assert not message.read_by_eo, "EO must see the message as unread"
    assert message.verbosity == Message.MessageVerbosity.FULL, "message must go to timeline and email"
    assert message.actor == get_system_user(), "message must come from the system, not the author"


@pytest.mark.parametrize(
    ("case", "is_iop", "expect_message"),
    (
        ("same_author_new_affiliation", True, True),
        ("author_changed", True, True),
        ("old_none", True, True),
        ("unchanged", True, False),
        ("missing", True, False),
        ("same_author_new_affiliation", False, False),
    ),
)
@pytest.mark.django_db
def test_populate_revision_step4_affiliation_change_notification(
    editor_revision: EditorRevisionRequest,
    review_settings,
    create_jcom_user: Callable,
    monkeypatch,
    case: str,
    is_iop: bool,
    expect_message: bool,
):
    """PopulateRevisionStep4 notifies EO only when an IoP paper's affiliation actually changes."""
    article = editor_revision.article
    old_author = article.correspondence_author
    other_author = create_jcom_user("other-author").janeway_account
    old_affiliation = ControlledAffiliation.objects.create(account=old_author, department="Old Dept")
    old_author_new_affiliation = ControlledAffiliation.objects.create(account=old_author, department="New Dept")
    other_author_affiliation = ControlledAffiliation.objects.create(account=other_author, department="Other Dept")
    monkeypatch.setattr(wjs_submission_settings, "IOP_JOURNALS", [article.journal.code] if is_iop else [])

    article_affiliation, storage_data = {
        "same_author_new_affiliation": (old_affiliation, {"affiliation_pk": old_author_new_affiliation.pk}),
        "author_changed": (
            old_affiliation,
            {"correspondence_author": other_author.pk, "affiliation_pk": other_author_affiliation.pk},
        ),
        "old_none": (None, {"affiliation_pk": old_author_new_affiliation.pk}),
        "unchanged": (old_affiliation, {"affiliation_pk": old_affiliation.pk}),
        "missing": (old_affiliation, {"affiliation_pk": None}),
    }[case]
    article.submission_data.affiliation = article_affiliation
    article.submission_data.save()
    revision_storage = RevisionStorage.objects.create(
        article=article,
        revision_flow_type=RevisionStorage.RevisionFlowType.FULL,
        data=storage_data,
    )
    Message.objects.all().delete()

    PopulateRevisionStep4(article=article, revision=editor_revision, revision_storage=revision_storage).run()
    # PopulateRevisionStep4 only mutates the in-memory instance; persist it as AuthorHandleRevision._store_data does.
    article.submission_data.save()
    article.submission_data.refresh_from_db()

    expected_affiliation_pk = storage_data["affiliation_pk"] or article_affiliation.pk
    assert article.submission_data.affiliation_id == expected_affiliation_pk, "affiliation must follow the revision"
    assert Message.objects.count() == (1 if expect_message else 0), list(Message.objects.values_list("subject"))
    if not expect_message:
        return
    message = Message.objects.get()
    assert list(message.recipients.all()) == [get_eo_user(article)], "EO must be the only recipient"
    assert not message.read_by_eo, "EO must see the message as unread"
    if case == "author_changed":
        assert old_author.full_name() in message.body, message.body
        assert other_author.full_name() in message.body, message.body
        assert "Other Dept" in message.body, message.body


@pytest.mark.parametrize(
    (
        "reviewer_report_type",  # what the journal allows
        "review_choice",  # what the reviewer choose
        "author_review_tex",  # value of the latex-review field
        "form_has_errors",
        "expected",
    ),
    [
        ("tex", "tex", "something", False, True),
        ("tex", "tex", "", True, False),
        # ===
        # The following combinations are not a real possibility
        # because the form machinery does not allow the reviewer
        # to choose an option that the journal does not provide
        # (e.g. choosing "rich_text" if the journal only provides "tex");
        # in any case, the values are good and the test would succeed if run.
        # skip: ("tex", "rich_text", "something", False, True),
        # skip: ("tex", "rich_text", "", True, False),
        # skip: ("text", "tex", "something", True, True),
        # skip: ("text", "tex", "", True, False),
        # skip: ("text", "rich_text", "something", True, False),
        # skip: ("text", "rich_text", "", True, False),
        # ===
        ("tex+text", "tex", "something", False, True),
        ("tex+text", "tex", "", True, False),
        ("tex+text", "rich_text", "something", False, False),
        ("tex+text", "rich_text", "", True, False),
    ],
)
@pytest.mark.django_db
def test_review_report_needs_latex_compilation(
    article: Article,
    reviewer: JCOMProfile,
    reviewer_report_type: str,
    review_choice: str,
    author_review_tex: str,
    form_has_errors: bool,
    expected: bool,
):
    """Test (and document) how we decide if a just-submitted review needs latex compilation."""

    # TBD: manually creating the only used setting, in order to reduce setup time
    settinggroup, _ = SettingGroup.objects.get_or_create(name="wjs_review")
    setting, _ = Setting.objects.get_or_create(name="reviewer_report_type", group=settinggroup)
    settingvalue, _ = SettingValue.objects.get_or_create(setting=setting, value=reviewer_report_type)
    settingvalue.value = reviewer_report_type
    settingvalue.save()

    data = {
        "conflict_of_interest": "no",
        "editor_cover_letter": "anything",
        "author_review_tex": author_review_tex,
    }
    if review_choice:
        data["review_choice"] = review_choice

    report_form = BaseReportForm(data=data)
    print(report_form.errors)
    if form_has_errors:
        assert bool(report_form.errors)
    else:
        assert report_form.is_valid()
        assert ReviewSubmit._needs_latex_compilation(report_form) is expected
