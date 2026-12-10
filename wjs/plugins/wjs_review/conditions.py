"""ArticleActions and ReviewAssignmentAction conditions.

A condition function should tell if the condition is true by returning an explanatory string. This string can be shown
to the user and should describe the situation. The idea here is to tell the user why the article / assignment requires
attention.
"""

import datetime
from typing import Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from journal.models import Issue, Journal
from plugins.wjs_submission.correction.links import article_children
from plugins.wjs_submission.correction.logic import ADDENDUM, ERRATUM
from submission.models import REVIEW_ACCESSIBLE_STAGES, Article
from typesetting.models import GalleyProofing, TypesettingAssignment

from wjs.jcom_profile.permissions import has_eo_role
from wjs.jcom_profile.settings_helpers import get_journal_language_choices
from wjs.jcom_profile.utils import get_eo_user

from . import permissions
from .logic import (
    states_when_article_is_considered_archived_with_under_appeal,
    states_when_correction_must_be_ignored,
)
from .models import (
    ArticleWorkflow,
    EditorDecision,
    EditorRevisionRequest,
    Message,
    Reminder,
    WjsEditorAssignment,
    WorkflowReviewAssignment,
)

Account = get_user_model()


def sent_or_disabled_and_due(sent: Q, due: Q) -> Q:
    """Match reminders sent per ``sent``, or disabled and due per ``due``.

    Late attention conditions use the last reminder of a sequence as a proxy for "enough time has elapsed". A
    reminder disabled before being sent never gets a ``date_sent``, so its ``date_due`` (the day it would have
    been sent) stands in for it: ``due`` must express the same threshold as ``sent`` (wjs/specs#2215).
    """
    return sent | (Q(disabled=True) & due)


def reviewer_is_late(article: Article, for_editor: bool = False) -> str:
    """Tell if a reviewer is late for the current article.

    For editor: fires when REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_3 or
    REVIEWER_SHOULD_WRITE_REVIEW_2 has been sent (at or before now).
    For EO/director: same reminders but must have been sent at least 5 days ago.
    A disabled (never sent) reminder counts from its due date, with the same thresholds.

    Only assignments with date_due in the past are considered.
    """
    now_ = timezone.now()
    time_threshold = now_ if for_editor else now_ - datetime.timedelta(days=5)

    reminder_checks = [
        (
            Reminder.ReminderCodes.REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_3,
            "Reviewer has not yet answered the invitation",
        ),
        (Reminder.ReminderCodes.REVIEWER_SHOULD_WRITE_REVIEW_2, "Reviewer is late"),
    ]

    review_round = article.current_review_round_object()
    review_assignments = (
        WorkflowReviewAssignment.objects.by_current_round(article=article, review_round=review_round)
        .filter(date_due__lt=timezone.localtime(now_).date())
        .pending()
    )

    for code, message in reminder_checks:
        if any(
            assignment.all_reminders()
            .filter(
                sent_or_disabled_and_due(
                    Q(date_sent__lte=time_threshold),
                    Q(date_due__lte=timezone.localtime(time_threshold).date()),
                ),
                code=code,
            )
            .exists()
            for assignment in review_assignments
        ):
            return message
    return ""


def editor_is_late(article: Article) -> str:
    """Tell if an editor is late for the current article.

    Fires when EDITOR_SHOULD_MAKE_DECISION_3 has been sent (or, if disabled, was due) more than 3 days ago.
    Only articles in review are considered.
    """
    if article.stage not in REVIEW_ACCESSIBLE_STAGES:
        return ""

    try:
        assignment = WjsEditorAssignment.objects.get_current(article)
    except WjsEditorAssignment.DoesNotExist:
        return ""
    if not assignment:
        return ""

    cut_off_date = timezone.localtime(timezone.now()).date() - datetime.timedelta(days=3)
    if Reminder.objects.filter(
        sent_or_disabled_and_due(Q(date_sent__date__lt=cut_off_date), Q(date_due__lt=cut_off_date)),
        code=Reminder.ReminderCodes.EDITOR_SHOULD_MAKE_DECISION_3,
        object_id=assignment.pk,
        content_type=ContentType.objects.get_for_model(assignment),
    ).exists():
        return "Editor has not yet taken a decision"
    return ""


def always(*args, **kwargs) -> str:
    """Return True 🙂."""
    return "Please check."


def review_done(assignment: WorkflowReviewAssignment, user: Account) -> str:
    """Tell if the assignement has been accepted and completed.

    Warning: assignment.is_complete is True also for declined reviews.
    Here I consider as "done" only assignments accepted and completed.
    """
    if assignment.date_accepted and assignment.is_complete and assignment.decision != "withdrawn":
        return "The review is ready."
    else:
        return ""


def review_not_done(assignment: WorkflowReviewAssignment, user: Account) -> str:
    """Tell if this review is not done.

    Something not-done is:
    - not accepted and not declined
    - accepted but not complete
    - withdrawn

    This is useful to filter-out actions such as "editor deselects reviewer", since it is not correct to deselect
    done-reviews and there is no gain in deselecting declined reviews.

    """
    if assignment.date_accepted and assignment.is_complete:
        return ""
    if assignment.date_declined:
        return ""
    if assignment.decision == "withdrawn":
        return ""
    return "Review pending."


def review_not_done_and_user_not_reviewer(assignment: WorkflowReviewAssignment, user: Account) -> str:
    """Tell if this review is not done and the editor is not the reviewer."""
    return review_not_done(assignment, user) and not assignment.reviewer == user


def no_tech_revision_request(workflow: ArticleWorkflow, user: Account) -> str:
    """Tell if there is no technical revision request."""
    if not EditorRevisionRequest.objects.filter(
        article_id=workflow.article_id,
        type=ArticleWorkflow.Decisions.TECHNICAL_REVISION,
        date_completed__isnull=True,
    ).exists():
        return "No pending technical revision request."
    return ""


def review_accepted_not_completed(assignment: WorkflowReviewAssignment, user: Account) -> str:
    """Tell if this review is not done but accepted."""
    if assignment.date_accepted and not assignment.is_complete:
        return "Review accepted but not completed."
    return ""


def review_not_accepted(assignment: WorkflowReviewAssignment, user: Account) -> str:
    """Tell if this review assignment has not been accepted."""
    if not assignment.date_accepted and not assignment.date_declined:
        return "Review acceptance pending."
    return ""


def needs_assignment(article: Article) -> str:
    """Tell if the editor should select some reviewer.

    An article needs an assignment when
    - there are not "done" assignments
    - there are not "open" assignments

    In this situation the editor should take some action: usually select
    reviewer, but also take decision or decline assignment...

    See also below `needs_assignment_all_editorreminders_sent()`
    """
    # We cannot use Article.active_reviews or comleted_reviews because they take into account all review rounds, not
    # only the current one.
    # TODO: might be able to optimize (include the review_round in the where clause below)
    review_round = article.current_review_round_object()
    assignments = WorkflowReviewAssignment.objects.valid(article, review_round)
    if not assignments.exists():
        return "Review process should start/restart"
    else:
        return ""


def needs_assignment_all_editorreminders_sent(article: Article) -> str:
    """Tell if the paper needs a review assignment (EO/director escalated view).

    Fires when EDITOR_SHOULD_SELECT_REVIEWER_3 has been sent (or, if disabled, was due) at least 5 days ago
    and no valid review assignments exist.
    """
    review_round = article.current_review_round_object()
    review_assignments = WorkflowReviewAssignment.objects.valid(article, review_round)
    if review_assignments.exists():
        return ""

    try:
        editor_assignment = WjsEditorAssignment.objects.get_current(article)
    except WjsEditorAssignment.DoesNotExist:
        return ""
    if not editor_assignment:
        return ""

    cut_off = timezone.now() - datetime.timedelta(days=5)
    last_reminder_sent = Reminder.objects.filter(
        sent_or_disabled_and_due(
            Q(date_sent__date__lte=cut_off),
            Q(date_due__lte=timezone.localtime(cut_off).date()),
        ),
        code=Reminder.ReminderCodes.EDITOR_SHOULD_SELECT_REVIEWER_3.value,
        object_id=editor_assignment.id,
        content_type=ContentType.objects.get_for_model(WjsEditorAssignment),
    )
    if last_reminder_sent.exists():
        return "Review process not yet started/restarted"
    return ""


def all_assignments_completed(article: Article) -> str:
    """Tell if the editor should take a decision.

    A paper is ready for an evaluation if
    - all accepted assignments are complete
    - there is at least one complete assignment

    In this situation the editor should take decision.
    """
    # TODO: review this condition. Do we need the editor to look at the paper as soon as there is one completed
    # assignment?
    review_round = article.current_review_round_object()
    assignments = WorkflowReviewAssignment.objects.by_current_round(
        article=article, review_round=review_round
    ).completed()
    pending_assignments = WorkflowReviewAssignment.objects.by_current_round(
        article=article, review_round=review_round
    ).pending()
    if assignments.exists() and not pending_assignments.exists():
        return "Review(s) completed. Decision should be made"
    else:
        return ""


def _has_unread_message(article: Article, recipient: Account) -> bool:
    messages = Message.objects.filter(
        content_type=ContentType.objects.get_for_model(Article),
        object_id=article.id,
    ).exclude(
        message_type=Message.MessageTypes.NOTE,
    )

    if has_eo_role(recipient):
        # for EO people, "unread" means
        # - unread-msgs to the user
        # - unread-msgs to the EO system user
        # - any msg to any user not yet read-by-eo
        filters = Q(
            Q(read_by_eo=False)
            | Q(
                messagerecipients__read=False,
                messagerecipients__recipient__in=[get_eo_user(article), recipient],
            ),
        )
    else:
        filters = Q(messagerecipients__read=False, messagerecipients__recipient=recipient)

    return messages.filter(filters).exists()


def has_unread_message(article: Article, recipient: Account) -> str:
    """Tell if the recipient has any unread message for the current article."""
    if _has_unread_message(article, recipient):
        return "You have unread messages"
    return ""


def one_review_assignment_late(article: Article) -> str:
    """Tell if the article has one "late" review_assignment."""
    # TODO: review this condition. Is this too invasive?
    review_round = article.current_review_round_object()
    now = timezone.now()
    late_assignments = WorkflowReviewAssignment.objects.by_current_round(
        article=article, review_round=review_round
    ).filter(
        date_due__lt=timezone.localtime(now).date(),
        is_complete=False,
        date_declined__isnull=True,
    )
    if late_assignments.exists():
        return "There is a late review assignment."
    else:
        return ""


def editor_as_reviewer_is_late(article: Article) -> str:
    """Tell if the article has the editor as reviewer and the editor is "late" with the review."""
    try:
        editor_assignment = WjsEditorAssignment.objects.get_current(article)
    except WjsEditorAssignment.DoesNotExist:
        return ""
    if editor_assignment:
        editor = editor_assignment.editor
    else:
        return ""
    review_round = article.current_review_round_object()
    now = timezone.now()
    late_assignments = WorkflowReviewAssignment.objects.by_current_round(
        article=article, review_round=review_round
    ).filter(
        date_due__lt=timezone.localtime(now).date(), is_complete=False, date_declined__isnull=True, reviewer=editor
    )
    if late_assignments.exists():
        return "Your review is overdue"
    else:
        return ""


def user_can_be_assigned_as_reviewer(workflow: ArticleWorkflow, user: Account) -> str:
    """Tell if the user is already set as reviewer of the current round."""
    article = workflow.article
    review_round = article.current_review_round_object()
    has_reviews = WorkflowReviewAssignment.objects.filter(review_round=review_round, reviewer=user).exists()
    if has_reviews:
        return ""
    else:
        return "The editor has already been assigned as reviewer."


def any_reviewer_is_late_after_reminder(article: Article) -> str:
    """Tell if reviewers stayed inactive even after extended waiting period (editor view).

    Fires when REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_3 or REVIEWER_SHOULD_WRITE_REVIEW_2
    has been sent (or, if disabled, was due) more than WJS_REMINDER_LATE_AFTER days ago for a pending,
    overdue assignment.
    """
    watched_reminders = (
        Reminder.ReminderCodes.REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_3.value,
        Reminder.ReminderCodes.REVIEWER_SHOULD_WRITE_REVIEW_2.value,
    )
    cut_off_date = timezone.localtime(timezone.now()).date() - timezone.timedelta(
        days=settings.WJS_REMINDER_LATE_AFTER,
    )

    review_round = article.current_review_round_object()
    pending_review_assignments = (
        WorkflowReviewAssignment.objects.by_current_round(article=article, review_round=review_round)
        .filter(date_due__lt=timezone.localtime(timezone.now()).date())
        .pending()
    )
    expired_reminders = Reminder.objects.filter(
        sent_or_disabled_and_due(Q(date_sent__date__lt=cut_off_date), Q(date_due__lt=cut_off_date)),
        code__in=watched_reminders,
        object_id__in=pending_review_assignments.values_list("pk", flat=True),
        content_type=ContentType.objects.get_for_model(WorkflowReviewAssignment),
    )

    if expired_reminders.exists():
        return "Reviewer does not respond. Please take action"
    return ""


def author_revision_is_late(article: Article) -> str:
    """Tell if the author is late in submitting a revision.

    This is meant for the author.
    """
    late_revision_request = EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_due__lt=timezone.localtime(timezone.now()).date(),
        date_completed__isnull=True,
        type__in=(
            ArticleWorkflow.Decisions.MAJOR_REVISION,
            ArticleWorkflow.Decisions.MINOR_REVISION,
        ),
    )
    if late_revision_request.exists():
        expected = late_revision_request.first().date_due
        days_late = (timezone.localtime(timezone.now()).date() - expected).days
        return f"The revision request is {days_late} days late (was expected by {expected})"
    else:
        return ""


def author_revision_is_late_all_reminders_sent(article: Article, late_after_days: int = 1) -> str:
    """Tell if the author is late in submitting a revision (editor/EO view).

    Fires when the post-due-date reminder (MAJOR_REVISION_2 or MINOR_REVISION_2)
    was sent (or, if disabled, was due) more than late_after_days days ago.
    Editor: late_after_days=1. EO: late_after_days=2.
    """
    late_revision_request = EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_due__lt=timezone.localtime(timezone.now()).date(),
        date_completed__isnull=True,
        type__in=(
            ArticleWorkflow.Decisions.MAJOR_REVISION,
            ArticleWorkflow.Decisions.MINOR_REVISION,
        ),
    )
    if revision_request := late_revision_request.first():
        watched_reminders = (
            {Reminder.ReminderCodes.AUTHOR_SHOULD_SUBMIT_MAJOR_REVISION_2}
            if revision_request.type == ArticleWorkflow.Decisions.MAJOR_REVISION
            else {Reminder.ReminderCodes.AUTHOR_SHOULD_SUBMIT_MINOR_REVISION_2}
        )
        cut_off_date = timezone.localtime(timezone.now()).date() - timezone.timedelta(days=late_after_days)
        expired_reminders = Reminder.objects.filter(
            sent_or_disabled_and_due(Q(date_sent__date__lt=cut_off_date), Q(date_due__lt=cut_off_date)),
            code__in=watched_reminders,
            object_id=revision_request.id,
            content_type=ContentType.objects.get_for_model(revision_request),
        )
        if expired_reminders.exists():
            expected = revision_request.date_due
            days_late = (timezone.localtime(timezone.now()).date() - expected).days
            return f"Revision is {days_late} days late. Pls consider reminding author"

    return ""


def author_technicalrevision_is_late(article: Article) -> str:
    """Tell if the author is late in submitting a technical revision.

    This is meant for the author.
    """
    late_revision_request = EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_due__lt=timezone.localtime(timezone.now()).date(),
        date_completed__isnull=True,
        type__in=(ArticleWorkflow.Decisions.TECHNICAL_REVISION,),
    )
    if late_revision_request.exists():
        return "Editor allowed metadata update. Please take action"
    else:
        return ""


def author_technicalrevision_is_late_all_reminders_sent(article: Article, late_after_days: int = 1) -> str:
    """Tell if the author is late in submitting a technical revision (editor/EO view).

    Fires when AUTHOR_SHOULD_SUBMIT_TECHNICAL_REVISION_2 was sent (or, if disabled,
    was due) more than late_after_days days ago.
    Editor: late_after_days=1. EO: late_after_days=2.
    """
    late_revision_request = EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_due__lt=timezone.localtime(timezone.now()).date(),
        date_completed__isnull=True,
        type__in=(ArticleWorkflow.Decisions.TECHNICAL_REVISION,),
    )
    if revision_request := late_revision_request.first():
        cut_off_date = timezone.localtime(timezone.now()).date() - timezone.timedelta(days=late_after_days)
        expired_reminders = Reminder.objects.filter(
            sent_or_disabled_and_due(Q(date_sent__date__lt=cut_off_date), Q(date_due__lt=cut_off_date)),
            code__in={Reminder.ReminderCodes.AUTHOR_SHOULD_SUBMIT_TECHNICAL_REVISION_2},
            object_id=revision_request.id,
            content_type=ContentType.objects.get_for_model(revision_request),
        )
        if expired_reminders.exists():
            return "Author has not updated metadata"
    return ""


def author_appealsubmission_is_late(article: Article) -> str:
    """Tell if the author is late in submission an appeal."""
    late_revision_request = EditorRevisionRequest.objects.filter(
        article_id=article.id,
        date_due__lt=timezone.localtime(timezone.now()).date(),
        date_completed__isnull=True,
        type=ArticleWorkflow.Decisions.OPEN_APPEAL,
    )
    if late_revision_request.exists():
        expected = late_revision_request.first().date_due
        days_late = (timezone.localtime(timezone.now()).date() - expected).days
        # Warning: used by both author and EO, but EO appends ". Withdraw?" to this string
        # To be fixed in specs#1029
        return f"Appeal is {days_late} days late"
    else:
        return ""


def pending_revision_request(workflow: ArticleWorkflow, user: Account) -> Optional[EditorRevisionRequest]:
    """Return any pending minor/major revision if the user is author or the editor of the article."""
    if not permissions.is_article_author(workflow, user) and not permissions.is_article_editor(workflow, user):
        return None
    pending_revision_requests = EditorRevisionRequest.objects.filter(
        article_id=workflow.article_id,
        date_completed__isnull=True,
        type__in=[
            ArticleWorkflow.Decisions.MAJOR_REVISION,
            ArticleWorkflow.Decisions.MINOR_REVISION,
            ArticleWorkflow.Decisions.OPEN_APPEAL,
        ],
    ).order_by()
    if pending_revision_requests.exists():
        return pending_revision_requests.last()


def state_hidden_from_user(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Tell if the real state of the article must be hidden from the user.

    New submissions held for the EO check (PAPER_MIGHT_HAVE_ISSUES, wjs/specs#3186) are shown as "Submitted" to
    everyone but staff/EO and directors.

    :param workflow: The article workflow.
    :type workflow: ArticleWorkflow

    :param user: The user looking at the article.
    :type user: Account

    :return: True if the user must see the neutral "Submitted" state instead of the real one.
    :rtype: bool
    """
    if workflow.state != ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES:
        return False
    return not permissions.has_admin_or_any_director_role_by_article(workflow, user)


def is_appeal_available(workflow: ArticleWorkflow, user: Account) -> str:
    """Check if appeal is available on the current workflow."""
    if not permissions.has_admin_role_by_article(workflow, user):
        return ""
    already_appealed = EditorDecision.objects.filter(
        workflow=workflow, decision=ArticleWorkflow.Decisions.OPEN_APPEAL
    ).exists()
    if not already_appealed:
        return "You can appeal the decision."
    else:
        return ""


def pending_edit_metadata_request(workflow: ArticleWorkflow, user: Account) -> Optional[EditorRevisionRequest]:
    """Tell if the author or the article editor have any pending technical revision."""
    if not permissions.is_article_author(workflow, user) and not permissions.is_article_editor(workflow, user):
        return None
    pending_revision_requests = EditorRevisionRequest.objects.filter(
        article_id=workflow.article_id,
        date_completed__isnull=True,
        type=ArticleWorkflow.Decisions.TECHNICAL_REVISION,
    ).order_by()
    if pending_revision_requests.exists():
        return pending_revision_requests.last()


def reviewer_acceptdecline_is_late(article: Article) -> str:
    """Tell if the reviewer is late with evaluating (accepte/decline) the review request."""
    review_round = article.current_review_round_object()
    now = timezone.now()
    late_assignments = WorkflowReviewAssignment.objects.by_current_round(
        article=article, review_round=review_round
    ).filter(
        date_due__lt=timezone.localtime(now).date(),
        is_complete=False,
        date_accepted__isnull=True,
        date_declined__isnull=True,
    )
    if late_assignments.exists():
        return "Invite to be accepted/declined"
    else:
        return ""


def reviewer_report_is_late(article: Article) -> str:
    """Tell if the reviewer is late with the review."""
    # The business logic should prevent having active review assignments for past review rounds (when a revision is
    # asked, pending/unfinished assignments are withdrawn). The filter on the round should thus be superfluous.
    review_round = article.current_review_round_object()
    now = timezone.now()
    late_assignments = WorkflowReviewAssignment.objects.by_current_round(
        article=article, review_round=review_round
    ).filter(
        date_due__lt=timezone.localtime(now).date(),
        is_complete=False,
        date_accepted__isnull=False,
        date_declined__isnull=True,
    )
    if late_assignments.exists():
        return "Review is overdue"
    else:
        return ""


def _days(days: int) -> str:
    """Return "1 day" / "N days"."""
    return f"{days} day{'' if days == 1 else 's'}"


def is_typesetter_late(assignment: TypesettingAssignment, for_typesetter: bool = False) -> str:
    """Tell if the typesetter is late with the assignment.

    The typesetter is late from the day after the due date (specs#3264): since ``due`` is set to the assignment
    date + ``TYPESETTING_ASSIGNMENT_DEFAULT_DUE_DAYS``, the AC starts on the last action + 4 days.

    With for_typesetter=True the message addresses the typesetter directly
    (the AC is shown to the typesetter themselves).
    """
    if not assignment or not assignment.due:
        return ""
    today = timezone.localdate()
    if today > assignment.due:
        days = (today - assignment.due).days
        days_late = f"{_days(days)} late"
        if for_typesetter:
            return f"You are {days_late}"
        return f"Typesetter is {days_late}"
    else:
        return ""


def is_author_proofing_late(assignment: GalleyProofing) -> str:
    """Tell if the author is late with the proofing assignment.

    As for :py:func:`is_typesetter_late`, the author is late from the day after the due date (specs#3264).
    ``due`` is a datetime (production stores the local midnight of the due day): compare local dates.
    """
    if not assignment or not assignment.due:
        return ""
    due = timezone.localtime(assignment.due).date()
    today = timezone.localdate()
    if today > due:
        return (
            f"Proofing is late by {_days((today - due).days)}."
            f" Was expected by {due.strftime('%F')}."
            " Please contact the author."
        )
    else:
        return ""


SUBMISSION_CHECK_OVERDUE_HOURS = 36
"""Hours after submission after which a paper held for the EO check is flagged as overdue (wjs/specs#3186)."""


def submission_check_is_overdue(article: Article) -> str:
    """Tell if a new submission held for the EO check has been waiting for too long.

    The paper should be checked within about 48 hours; the EO is warned from 36 hours after the submission.
    Time-based ACs are evaluated nightly, so the warning appears at the first nightly run after that mark.
    """
    if not article.date_submitted:
        return ""
    elapsed = timezone.now() - article.date_submitted
    if elapsed >= datetime.timedelta(hours=SUBMISSION_CHECK_OVERDUE_HOURS):
        hours = int(elapsed.total_seconds() // 3600)
        return f"Submission check overdue: submitted {hours} hours ago"
    return ""


def can_edit_permissions_by_assignment(assignment: WorkflowReviewAssignment, user: Account) -> str:
    """
    Tell if the user can edit permissions on the workflow.

    Permission is only available:
    - current article editor
    - director
    - EO

    :param assignment: The WorkflowReviewAssignment to check access to.
    :type assignment: WorkflowReviewAssignment
    :param user: The user to check access for.
    :type user: Account
    :return: True if the user can edit permission, False otherwise.
    :rtype: bool
    """
    if (
        assignment.article.editorassignment_set.filter(editor=user).exists()
        or permissions.has_director_role_by_article(assignment.article.articleworkflow, user)
        or permissions.has_eo_role_by_article(assignment.article.articleworkflow, user)
    ):
        return "You can edit permissions."
    else:
        return ""


def can_edit_permissions(workflow: ArticleWorkflow, user: Account) -> str:
    """
    Tell if the user can edit permissions on the workflow.

    Permission is only available:
    - current article editor
    - director
    - EO

    :param workflow: The workflow to check access to.
    :type workflow: ArticleWorkflow
    :param user: The user to check access for.
    :type user: Account
    :return: True if the user can edit permission, False otherwise.
    :rtype: bool
    """
    if (
        workflow.article.editorassignment_set.filter(editor=user).exists()
        or permissions.has_director_role_by_article(workflow.article.articleworkflow, user)
        or permissions.has_eo_role_by_article(workflow.article.articleworkflow, user)
    ):
        return "You can edit permissions."
    else:
        return ""


def journal_has_english_language(journal: Journal) -> bool:
    """
    Check if journal has english language in its available languages.

    :param journal: The journal to check access to.
    :type journal: Journal
    :return True if the journal has english language, False otherwise.
    :rtype: bool
    """
    journal_languages = get_journal_language_choices(journal)
    return "en" in [lang[0] for lang in journal_languages]


def journal_requires_english_content(journal: Journal) -> bool:
    """
    Check if journal requires english content.

    :param journal: The journal to check access to.
    :type journal: Journal
    :return True if the journal has english language, False otherwise.
    :rtype: bool
    """
    return journal.code in settings.WJS_JOURNALS_WITH_ENGLISH_CONTENT


def journal_requires_social_media_files(journal: Journal) -> bool:
    """Check if journal requires social media files (short description + image)."""
    return journal.code in settings.WJS_JOURNALS_WITH_SOCIAL_MEDIA_FILES


def journal_requires_publisher_confirmation(workflow: ArticleWorkflow, user: Account) -> bool:
    """Check if the article's journal needs the publisher's green light before publication."""
    return workflow.requires_publisher_confirmation()


def corresponding_author_affiliation_is_incomplete(article) -> bool:
    """
    Return whether the corresponding author's exported affiliation is missing inst/city/country.

    Settled (IOP feedback): IOP requires these three fields non-empty for the corresponding
    author specifically -- an empty value means their team has to populate it manually from the
    reference PDF. ``ControlledAffiliation.organization`` is nullable (and even when set,
    ``Organization.location`` can itself be unset), so this isn't guaranteed by the data model;
    this check exists so a gap surfaces as an EO message instead of an incomplete export.
    """
    # Local import: the mappers import the models, which import this module (specs#3496).
    from .metadata_export.mappers import map_affiliation

    if article.correspondence_author_id is None:
        return True
    frozen_author = article.frozenauthor_set.filter(author_id=article.correspondence_author_id).first()
    if frozen_author is None:
        return True
    affiliation = map_affiliation(frozen_author, article)
    return not (affiliation.institution and affiliation.city and affiliation.country)


RESEND_PRODUCTION_ZIP_STATES = (
    ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER,
    ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED,
    ArticleWorkflow.ReviewStates.PROOFREADING,
)
"""Workflow states where the EO can resend a failed production zip (wjs/specs#3450)."""


def production_zip_resend_blocker(workflow: ArticleWorkflow) -> Optional[str]:
    """Return why the production zip cannot be resent to the publisher, or None if it can.

    Single source of truth for both the resend action visibility and ``ResendProductionXMLToPublisher``, so the
    button is never shown for a resend that would be refused.
    """
    # Local import: ac_service imports this module.
    from . import ac_service

    if workflow.state not in RESEND_PRODUCTION_ZIP_STATES:
        return _("The production zip cannot be resent in the current state of the article.")
    if settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS.get(workflow.article.journal.code) is None:
        return _("This journal does not send the production zip to a publisher.")
    if not ac_service.production_export_send_failed(workflow.article):
        return _("There is no failed delivery to the publisher to retry.")
    if corresponding_author_affiliation_is_incomplete(workflow.article):
        return _("The affiliation of the corresponding author is incomplete: the publisher would get it empty.")
    return None


def can_resend_production_zip(workflow: ArticleWorkflow, user: Account) -> bool:
    """Check if the production zip can be resent to the publisher after a failed delivery."""
    return production_zip_resend_blocker(workflow) is None


def article_in_special_issue(workflow: ArticleWorkflow) -> bool:
    """
    Check if the article is in a special issue.

    :param workflow: The workflow to check issue on.
    :type workflow: ArticleWorkflow
    :return True if the article is in a special issue, False otherwise.
    :rtype: bool
    """
    try:
        return workflow.article.primary_issue.issue_type.code == "collection"
    except AttributeError:
        return False


def issue_published_batch(issue: Issue) -> bool:
    """
    Check if the issue is published in batch mode.

    :param issue: The workflow to check issue on.
    :type issue: Issue
    :return True if the article is in a special issue, False otherwise.
    :rtype: bool
    """
    try:
        return issue.issueparameters.batch_publish
    except AttributeError:
        return False


def article_is_published_piecemeal(workflow: ArticleWorkflow) -> bool:
    """
    Check if the article is in an issue for which articles are published piecemeal.

    :param workflow: The workflow to check issue on.
    :type workflow: ArticleWorkflow
    :return True if the article is in a special issue, False otherwise.
    :rtype: bool
    """
    return not issue_published_batch(workflow.article.primary_issue)


def needs_extra_files(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Tell if the article needs extra files.

    Article needs extra files if:
    - journal is flagged as needing social media files
    - article is in an issue published piecemeal

    :param workflow: The workflow to check access to.
    :type workflow: ArticleWorkflow
    :param user: The user requesting the information. Not used but required by the condition function signature.
    :type user: Account
    :return True if the article needs extra files, False otherwise.
    :rtype: bool
    """
    return journal_requires_social_media_files(workflow.article.journal) and article_is_published_piecemeal(workflow)


def needs_article_data_for_social_media_without_translation(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Tell if the article needs social media data (short description and image) but no translations.

    Article needs social media data without translations if:
    - journal is flagged as needing social media files
    - journal does not need english language extra content
    - article is in an issue published piecemeal

    :param workflow: The workflow to check access to.
    :type workflow: ArticleWorkflow
    :param user: The user requesting the information. Not used but required by the condition function signature.
    :type user: Account
    :return True if the article needs social media data without translations, False otherwise.
    :rtype: bool
    """
    return (
        journal_requires_social_media_files(workflow.article.journal)
        and not journal_requires_english_content(workflow.article.journal)
        and article_is_published_piecemeal(workflow)
    )


def needs_article_data_for_social_media_and_translations(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Tell if the article needs social media data (short description and image) and translations.

    Article needs social media data and translations if:
    - journal is flagged as needing social media files
    - journal needs english language extra content
    - article is in an issue published piecemeal

    :param workflow: The workflow to check access to.
    :type workflow: ArticleWorkflow
    :param user: The user requesting the information. Not used but required by the condition function signature.
    :type user: Account
    :return True if the article needs social media data and translations, False otherwise.
    :rtype: bool
    """
    return (
        journal_requires_social_media_files(workflow.article.journal)
        and journal_requires_english_content(workflow.article.journal)
        and article_is_published_piecemeal(workflow)
    )


def can_withdraw_preprint(workflow: ArticleWorkflow, user: Account) -> bool:
    """Return True if the preprint can be withdrawn."""
    state_condition = workflow.state not in states_when_article_is_considered_archived_with_under_appeal
    return state_condition


def can_add_erratum(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Determine if an erratum can be added to the workflow.

    Evaluates whether an erratum exists for the given article in the
    workflow and returns a boolean value indicating if an erratum
    can be added.

    :param workflow: The article workflow containing the article data.
    :type workflow: ArticleWorkflow
    :param user: The account information of the user making the request.
    :type user: Account
    :return: True if no erratum exists for the article, otherwise False.
    :rtype: bool
    """
    children = article_children(workflow.article, relationships=[ERRATUM])

    return not children.exclude(articleworkflow__state__in=states_when_correction_must_be_ignored).exists()


def can_add_addendum(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Determine if an addendum can be added to the given article workflow.

    This function checks if any child articles of the specified type
    (ADDENDUM) already exist for the article associated with the provided
    workflow. If no such child articles exist, the addendum can be added.

    :param workflow: The article workflow to evaluate.
    :type workflow: ArticleWorkflow
    :param user: The account making the request to add the addendum.
    :type user: Account
    :return: True if an addendum can be added, False otherwise.
    :rtype: bool
    """
    children = article_children(workflow.article, relationships=[ADDENDUM])

    return not children.exclude(articleworkflow__state__in=states_when_correction_must_be_ignored).exists()
