"""Generic tags and filters for the wjs_review plugin.

For tags and filters that relate specifically to Articles, see module wjs_articles.

"""

# custom_tags.py in the templatetags directory
import datetime
import json
from typing import Any, Dict, List, Optional, TypedDict, Union

from django import template
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django_fsm import Transition
from journal.models import ArticleOrdering, Issue, Journal
from review.const import EditorialDecisions
from review.models import (
    EditorAssignment,
    ReviewAssignment,
    ReviewRound,
    RevisionRequest,
)
from submission.models import STAGE_PUBLISHED, Article, Section
from typesetting.models import TypesettingRound
from utils import models as janeway_utils_models
from utils.logger import get_logger
from utils.models import LogEntry

from wjs.jcom_profile.constants import role_label
from wjs.jcom_profile.models import StaffKeyword, StaffWorkloadParameters
from wjs.jcom_profile.permissions import has_eo_role
from wjs.jcom_profile.utils import get_eo_user

from .. import ac_service, communication_utils, permissions, states
from ..communication_utils import MESSAGE_TYPE_ICONS
from ..conditions import (
    needs_article_data_for_social_media_without_translation,
    needs_extra_files,
    state_hidden_from_user,
)
from ..custom_types import BootstrapButtonProps, ReviewAssignmentActionConfiguration
from ..logic import (
    states_when_article_is_considered_in_production,
    states_when_article_is_considered_in_review,
    states_when_article_is_considered_in_review_for_eo_and_director,
    states_when_correction_must_be_ignored,
    states_where_article_is_considered_editor_completed,
)
from ..logic__visibility import get_recipient_label
from ..models import (
    ArticleWorkflow,
    EditorDecision,
    EditorRevisionRequest,
    Message,
    MessageThread,
    PastEditorAssignment,
    ProphyAccount,
    Reminder,
    WjsEditorAssignment,
    WorkflowReviewAssignment,
)
from ..prophy import Prophy
from ..states import BaseState

register = template.Library()

Account = get_user_model()

logger = get_logger(__name__)


class AssignmentAndActions(TypedDict):
    """An assignment with its actions."""

    assignment: ReviewAssignment
    actions: List[Any]


@register.simple_tag(takes_context=True)
def get_available_transitions(context: Dict[str, Any], workflow: ArticleWorkflow) -> List[Transition]:
    """Get the available transitions for the given workflow."""
    user = context["request"].user
    return list(workflow.get_available_user_state_transitions(user=user))


@register.filter
def is_available_as_editor(user: Account, journal: Journal) -> bool:
    """
    Check if a user is available as an editor for a journal.

    This function evaluates whether the given user is marked as available
    to serve as an editor for the specified journal. It relies on the
    `is_available_as_editor` method of the user's `jcomprofile`.

    :param user: The account to check for editor availability.
    :type user: Account
    :param journal: The journal to evaluate the user's availability as an editor.
    :type journal: Journal
    :return: True if the user is available as an editor for the journal, False otherwise.
    :rtype: bool
    """
    return user.jcomprofile.is_available_as_editor(journal)


@register.filter
def is_enabled_as_editor(user: Account, journal: Journal) -> bool:
    """
    Check if a user is enabled as an editor for a journal.

    This function evaluates whether the given user has made themselves enabled as editor.
    It relies on the `is_enabled_as_editor` method of the user's `jcomprofile`.
    For the "Permanently disabled" UI label use `is_permanently_disabled_as_editor` instead.

    :param user: The account to check for editor enabling.
    :type user: Account
    :param journal: The journal to evaluate the user's enabling as an editor.
    :type journal: Journal
    :return: True if the user is enabled as an editor for the journal, False otherwise.
    :rtype: bool
    """
    return user.jcomprofile.is_enabled_as_editor(journal)


@register.filter
def is_disabled_by_eo(user: Account, journal: Journal) -> bool:
    """
    Check if the EO has disabled a user as an editor for a journal.

    This is the EO/director-only ``brake_on == -1`` override, separate from (and invisible
    to) the editor's own self-disable checked by `is_enabled_as_editor`.
    For the "Permanently disabled" UI label use `is_permanently_disabled_as_editor` instead.

    :param user: The account to check for EO-level disablement.
    :type user: Account
    :param journal: The journal to evaluate the disablement for.
    :type journal: Journal
    :return: True if the EO has disabled this user as an editor for the journal.
    :rtype: bool
    """
    return user.jcomprofile.is_disabled_by_eo(journal)


@register.filter
def is_permanently_disabled_as_editor(user: Account, journal: Journal) -> bool:
    """
    Check if a user is permanently disabled as an editor for a journal.

    True when the editor disabled themselves or when the EO disabled them.

    :param user: The account to check.
    :type user: Account
    :param journal: The journal to evaluate the disablement for.
    :type journal: Journal
    :return: True if the user is self-disabled or disabled by the EO as an editor for the journal.
    :rtype: bool
    """
    return user.jcomprofile.is_permanently_disabled_as_editor(journal)


@register.filter
def user_vacancy_dates(user: Account, journal: Journal) -> str:
    """
    Format editor vacancy dates for the specified journal if set.

    :param user: The account of the user whose editor vacancy dates need to be formatted.
    :type user: Account
    :param journal: The journal to check for vacancy dates.
    :type journal: Journal
    :return: Formatted vacancy dates or an empty string if not set
    :rtype: str
    """
    return user.jcomprofile.vacancy_dates(journal)


@register.simple_tag(takes_context=True)
def get_article_actions(context: Dict[str, Any], workflow: ArticleWorkflow, tag: Union[str, None] = None) -> List[str]:
    """Get the available actions on an article in the given state."""
    user = context["request"].user
    state_class = BaseState.get_state_class(workflow)
    if state_class is not None and state_class.article_actions is not None:
        return [
            action.as_dict(workflow, user)
            for action in state_class.article_actions
            if action.is_available(workflow, user)
        ]
    else:
        return []


@register.simple_tag(takes_context=True)
def get_article_buttons(context: Dict[str, Any], workflow: ArticleWorkflow, tag: Union[str, None] = None) -> List[str]:
    """Get the available buttons on an article in the given state."""
    user = context["request"].user
    state_class = BaseState.get_state_class(workflow)
    if state_class is not None and state_class.article_buttons is not None:
        return [
            action.as_dict(workflow, user)
            for action in state_class.article_buttons
            if action.is_available(workflow, user)
        ]
    else:
        return []


@register.simple_tag(takes_context=True)
def get_review_assignment_actions(
    context: Dict[str, Any],
    assignment: WorkflowReviewAssignment,
    tag: Union[str, None] = None,
) -> list[ReviewAssignmentActionConfiguration]:
    """Get the available actions on a review assignment."""
    user = context["request"].user
    return assignment.get_actions_for_user(user, tag)


@register.simple_tag(takes_context=True)
def get_review_assignments(
    context: Dict[str, Any],
    review_round: ReviewRound,
    tag: Union[str, None] = None,
) -> List[AssignmentAndActions]:
    """Get the available actions on a review assignement."""
    user = context["request"].user
    state_class = getattr(states, review_round.article.articleworkflow.state)

    # I want to return a list of objects with
    # - assignment
    # - list of actions (possibly empty)
    results = []
    for assignment in review_round.reviewassignment_set.all().order_by("-review_round__round_number"):
        actions = None
        if state_class is not None and state_class.review_assignment_actions is not None:
            actions = [
                action.as_dict(assignment, user)
                for action in state_class.review_assignment_actions
                if action.condition_is_met(assignment, user)
                # TODO: might need: if action.has_permission(workflow, user) and action.tag == tag
            ]
        results.append(AssignmentAndActions(assignment=assignment, actions=actions))

    return results


@register.filter
def get_article_log_entries(article: Article) -> Optional[QuerySet[LogEntry]]:
    """Return a list of log entries."""
    # Taken from journal.views.manage_article_log
    if not article:
        return None
    content_type = ContentType.objects.get_for_model(article)
    log_entries = janeway_utils_models.LogEntry.objects.filter(content_type=content_type, object_id=article.pk)
    return log_entries


@register.filter
def is_production_state(workflow: ArticleWorkflow) -> bool:
    """Return a list of log entries."""
    return workflow.state in states_when_article_is_considered_in_production


@register.simple_tag()
def reviewer_btn_props(
    reviewer: Union[Account, ProphyAccount],
    selected: str,
    workflow: ArticleWorkflow,
) -> BootstrapButtonProps:
    """
    Return the properties for the select reviewer button.

    - value: the reviewer pk if no reviewer is selected or the reviewer is not the selected one
    - css_class: btn-success if the reviewer is the selected one, btn-primary otherwise
    - disabled: True if the reviewer cannot be selecte for some reason
    - disabled_cause: The reason why the button has been disabled
    """
    try:
        selected = int(selected)
    except ValueError:
        selected = None
    current_reviewer = bool(selected and reviewer.pk == selected)
    other_reviewer = bool(selected and reviewer.pk != selected)
    no_reviewer_or_not_matching = not selected or reviewer.pk != selected

    disabled = False
    disabled_cause = ""
    if other_reviewer:
        disabled = True
        disabled_cause = "Another reviewer is being selected"
    elif not reviewer.is_active or not reviewer.is_available_as_reviewer:
        disabled = True
        disabled_cause = "User is not available to review temporarily or permanently"
    elif reviewer.wjs_is_author:
        disabled = True
        disabled_cause = "User is in the preprint author list"
    elif reviewer.wjs_has_currently_completed_review:
        disabled = True
        disabled_cause = "User has already sent a review for this version"
    elif reviewer.wjs_is_active_reviewer:
        disabled = True
        disabled_cause = "User has already been selected as reviewer for this version"

    data: BootstrapButtonProps = {
        "value": json.dumps({"reviewer": reviewer.pk}) if no_reviewer_or_not_matching else "",
        "css_class": "btn-success" if current_reviewer else "btn-primary",
        "disabled": disabled,
        "disabled_cause": disabled_cause,
    }
    return data


@register.simple_tag()
def get_requested_date(user, article):
    review_round = article.current_review_round_object()
    try:
        return ReviewAssignment.objects.get(reviewer=user, review_round=review_round).date_requested
    except ReviewAssignment.DoesNotExist:
        logger.warning(f"Date requested not found for article {article}, round {review_round}")
        return ""


@register.filter()
def get_version_submission_date(article: Article) -> datetime.datetime:
    """
    Return the submission date of the article depending on the current version.

    If current version is 1, return the article submission date, else return the date of the last
    submitted revision request.
    """

    try:
        revision_request = article.completed_revision_requests().latest("date_completed")
        return revision_request.date_completed
    except RevisionRequest.DoesNotExist:
        return article.date_submitted


@register.filter()
def get_status_date_label(article: Article) -> str:
    """
    Return the formatted relevant date for the current article state.
    """
    workflow = article.articleworkflow
    if workflow.state in (ArticleWorkflow.ReviewStates.TO_BE_REVISED,):
        revision_request = article.active_revision_requests().last()
        if revision_request:
            return f"by {revision_request.date_due.strftime('%d-%b')}"
    if workflow.state_value in (ArticleWorkflow.ReviewComputedStates.ASSIGNED_TO_EDITOR.value,):
        assignment = WjsEditorAssignment.objects.filter(
            article=article, review_rounds=article.current_review_round_object()
        ).first()
        if assignment:
            return assignment.assigned.strftime("%d-%b")
    if workflow.state_value in (
        ArticleWorkflow.ReviewComputedStates.RESUBMITTED_MINOR_REVISION,
        ArticleWorkflow.ReviewComputedStates.RESUBMITTED_MAJOR_REVISION,
    ):
        revision_request = (
            EditorRevisionRequest.objects.filter(
                article=article,
                type__in=(
                    EditorialDecisions.MINOR_REVISIONS.value,
                    EditorialDecisions.MAJOR_REVISIONS.value,
                    EditorialDecisions.OPEN_APPEAL.value,
                ),
            )
            .order_by("date_completed")
            .last()
        )
        if revision_request:
            return revision_request.date_completed.strftime("%d-%b")
    if workflow.state in (
        ArticleWorkflow.ReviewStates.REJECTED,
        ArticleWorkflow.ReviewStates.NOT_SUITABLE,
    ):
        return workflow.article.date_declined.strftime("%d-%b-%Y")
    if workflow.state == ArticleWorkflow.ReviewStates.WITHDRAWN:
        return workflow.latest_state_change.strftime("%d-%b-%Y")
    if workflow.state == ArticleWorkflow.ReviewStates.PUBLISHED:
        return workflow.article.date_published.strftime("%d-%b-%Y")
    return ""


@register.filter
def active_revision_request(article: Article) -> Optional[QuerySet[LogEntry]]:
    """Return the active revision request for the given article."""
    return article.active_revision_requests()


@register.filter
def waiting_editor_actions(article: Article) -> bool:
    """Return True if the article is waiting for an editor action."""
    return article.articleworkflow.state_value in (
        ArticleWorkflow.ReviewComputedStates.ASSIGNED_TO_EDITOR,
        ArticleWorkflow.ReviewComputedStates.RESUBMITTED_MINOR_REVISION,
        ArticleWorkflow.ReviewComputedStates.RESUBMITTED_MAJOR_REVISION,
    )


@register.filter
def editor_can_make_decision(article: Article) -> bool:
    """Return True if the article is waiting for an editor action."""
    return article.articleworkflow.state in (ArticleWorkflow.ReviewStates.EDITOR_SELECTED,)


@register.filter
def eo_can_make_decision(article: Article) -> bool:
    """Return True if the EO can make a decision as EO user."""
    return article.articleworkflow.state in (ArticleWorkflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES,)


@register.filter
def waiting_author_actions(article: Article) -> bool:
    """Return True if the article is waiting for an author action."""
    return article.articleworkflow.state_value in (ArticleWorkflow.ReviewStates.TO_BE_REVISED,)


@register.filter
def review_assignment_request_message(assignment: ReviewAssignment):
    """Return the "invitation" message sent by an editor to a reviewer to ask for a review."""
    # These email messages are stored as LogEntries.
    article = assignment.article
    content_type = ContentType.objects.get_for_model(article)
    log_entry = LogEntry.objects.filter(
        content_type=content_type,
        object_id=article.pk,
        actor=assignment.editor,
        types="Review Request",
        is_email=True,
        toaddress__email__in=(assignment.reviewer.email,),
    ).order_by("date")
    return [f"<div>{le} | {le.message_id} | {le.description}</div>" for le in log_entry]


# ---------------------------------------------------------------------------
# Materialized AC display path (#2602):
#     Previously this filter called BaseState.article_requires_attention() which
#     resolved the user's role and evaluated conditions on the fly (N queries per
#     page). Now it looks up from a dict of prefetched AttentionCondition rows
#     (1 query total), keyed by article_id.
#
#     The dict is attached to the workflow queryset by the view via annotation
#     or by a context processor. Only the highest-priority active AC per article
#     is returned (matching the old single-AC display behavior).
#
#     LEGACY: this single-message display is kept until the templates move to
#     article_attention_conditions below, which returns all the active, dismissed and unread
#     ACs of the article (wjs/specs#3272).
# ---------------------------------------------------------------------------


@register.filter
def article_requires_attention_tt(workflow: ArticleWorkflow, user: Account = None):
    """Look up the attention condition from the materialized AC table.

    Prefers a prefetched dict attached to the workflow (set by the view).
    Falls back to a direct query if no prefetched data is available.
    """
    # Try prefetched dict first (set by views that preload ACs)
    user_acs = getattr(workflow, "_prefetched_acs", None)
    if user_acs is not None:
        return user_acs.get(workflow.article_id, "")

    # Fallback: direct query (used when the view hasn't prefetched)
    if user is None:
        return ""

    from ..models import AttentionCondition

    ac = (
        AttentionCondition.objects.active()
        .filter(article=workflow.article)
        .visible_to(user, workflow.article)
        .order_by("priority", "created_at")
        .first()
    )
    return ac.message if ac else ""


@register.filter
def article_attention_conditions(
    workflow: ArticleWorkflow, user: Account = None
) -> ac_service.ArticleAttentionConditions:
    """Return the attention conditions the user can see on the article: active, dismissed and unread.

    Uses the value prefetched by the listing views when present; otherwise queries the article's ACs.
    """
    prefetched = getattr(workflow, "_prefetched_attention_conditions", None)
    if prefetched is not None:
        return prefetched.get(workflow.article_id, ac_service.ArticleAttentionConditions())
    if user is None:
        return ac_service.ArticleAttentionConditions()
    return ac_service.get_article_attention_conditions(workflow.article, user)


@register.filter
def message_type_icon(message: Message) -> str:
    """Return the icon for the message type."""
    return MESSAGE_TYPE_ICONS.get(message.message_type, MESSAGE_TYPE_ICONS[None])


@register.filter
def message_read_by_all(message: Message) -> bool:
    """Return True if the message has been read by all recipients."""
    return message.recipients.filter(messagerecipients__read=False).count() == 0


@register.filter
def message_unread_by_me(message: Message, user: Account) -> bool:
    """
    Return True if the message has not yet been read by the user (and the user is recipient).

    If the reading user has EO role,
    - unread messages to him and
    - unread messages to the system eo user
    - messages not yet read-by-eo
    should be considered unread.
    """
    if has_eo_role(user):
        return (
            not message.read_by_eo
            or message.recipients.filter(
                messagerecipients__read=False,
                messagerecipients__recipient__in=[user.pk, get_eo_user(message.target).id],
            ).exists()
        )
    return message.recipients.filter(
        messagerecipients__read=False,
        messagerecipients__recipient=user.pk,
    ).exists()


@register.filter
def role_for_article_tt(article: Article, user: Account) -> str:
    """Return a role slug that describes the role of the given user on the article."""
    return communication_utils.role_for_article(article, user)


@register.filter
def is_user_article_manager(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is an Editor/Typesetter/Director/EO for the article."""
    return (
        permissions.is_article_editor(article, user)
        or is_user_article_supervisor(article, user)
        or is_user_article_typesetter(article, user)
    )


@register.filter
def is_user_article_editor(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is an Editor for the article."""
    return permissions.is_article_editor(article, user)


@register.filter
def is_user_past_article_editor(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is a past editor of the article."""
    return permissions.is_past_article_editor(article, user)


@register.filter
def is_user_former_article_editor(workflow: ArticleWorkflow, user: Account) -> bool:
    """Return if the user is a past editor (removed on appeal or not) and not a current editor of the article.

    Short-circuits before ``get_editor_type``'s current-editor-type classification (which runs two
    ``EditorDecision`` queries per call): a current ``WjsEditorAssignment`` always makes the user a current
    editor, and otherwise any ``PastEditorAssignment`` (on appeal or not) makes them a former one, provided they
    still have an editor role (:py:func:`permissions.is_past_article_editor`). This mirrors
    ``get_editor_type(...) in (EditorType.PAST, EditorType.REMOVED_FOR_APPEAL)`` exactly.
    """
    if WjsEditorAssignment.objects.get_all(workflow.article).filter(editor=user).exists():
        return False
    return permissions.is_past_article_editor(workflow, user)


@register.filter
def hide_last_submitted(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Return if the "Last submitted" date must be hidden to the user.

    Former editors must not see submissions that happened after their latest removal.
    """
    if not is_user_former_article_editor(workflow, user):
        return False
    latest_unassigned = (
        PastEditorAssignment.objects.for_editor(workflow.article, user)
        .order_by("-date_unassigned")
        .values_list("date_unassigned", flat=True)
        .first()
    )
    return get_version_submission_date(workflow.article) > latest_unassigned


@register.filter
def is_user_director(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is a Director."""
    return permissions.has_director_role_by_article(article, user)


@register.filter
def is_user_article_supervisor(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is the article supervisor Director."""
    return permissions.is_article_supervisor(article, user)


@register.filter
def is_user_article_reviewer(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is a Reviewer for the article."""
    return permissions.is_article_reviewer(article, user)


@register.filter
def is_user_article_author_or_eo(article: ArticleWorkflow, user: Account) -> bool:
    """Return True if user is the corresponding author of the article or is EO."""
    return permissions.is_article_author(article, user) or permissions.has_eo_role_by_article(article, user)


@register.filter
def is_article_production_involved(article: ArticleWorkflow, user: Account) -> bool:
    """
    Return True if user is involved in the production pages (corresponding author of the article, typesetter or EO).
    """
    return (
        permissions.is_article_author(article, user)
        or permissions.is_article_typesetter(article, user)
        or permissions.has_eo_role_by_article(article, user)
    )


@register.filter
def is_user_article_author(article: ArticleWorkflow, user: Account) -> bool:
    """Return True if user is the corresponding author of the article."""
    return permissions.is_article_author(article, user)


@register.filter
def is_user_one_of_the_authors(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is one of the Article's authors."""
    return permissions.is_one_of_the_authors(article, user)


@register.filter
def is_user_typesetter(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is a Typesetter for the article."""
    return permissions.has_typesetter_role_by_article(article, user)


@register.filter
def is_user_article_typesetter(article: ArticleWorkflow, user: Account) -> bool:
    """Returns if user is a Typesetter for the article."""
    return permissions.is_article_typesetter(article, user)


@register.filter
def reviewer_review_assignments(article: ArticleWorkflow, user: Account):
    """
    Returns the list of Review Assignments assigned to the current user.
    """
    return ReviewAssignment.objects.filter(reviewer=user, article=article)


@register.filter
def jwt_token_url(article: Article, user: Account) -> str:
    """return generated jwt_token for article"""
    p = Prophy(article)
    return p.jwt_token_url(user)


@register.filter
def has_prophy_candidates(article: Article) -> bool:
    """True if article has prophy candidates"""
    p = Prophy(article)
    return p.article_has_prophycandidates()


@register.filter
def days_since(date: Union[datetime.datetime, datetime.date]) -> int:
    """Return the number of days elapsed since the given date."""
    return (timezone.now() - date).days


@register.filter
def typesetting_rounds(article: Article, user: Account = None):
    """
    Returns the list of Typesetting Rounds linked to Typesetting Assignments assigned to the current user, if specified
    If no user is specified, returns all Typesetting Rounds for the given article.
    """
    query = TypesettingRound.objects.filter(article=article)
    if user is not None:
        query = query.filter(typesettingassignment__typesetter=user)
    return query


@register.simple_tag
def last_major_revision(article: ArticleWorkflow):
    """Returns Article's last major revision"""
    return EditorDecision.objects.filter(workflow=article, decision=ArticleWorkflow.Decisions.MINOR_REVISION).last()


@register.simple_tag()
def hide_real_name(actor_or_recipient: Account, to: Account, on: Article) -> str:
    """
    Hide/show a message recipient/actor's name.

    The arguments names "to" and "on" allow for a readable template tag, e.g.:
    {% display_recipient recipient to=user on=article %}
    but here we are aliasing "to" and "on" onto something easier to understand in the code
    """
    return get_recipient_label(on.articleworkflow, to, actor_or_recipient)


@register.filter
def should_message_be_forwarded(message):
    """Return True if a message should be forwarded."""
    return (
        message.to_be_forwarded_to
        and not message.children.filter(relation_type=MessageThread.MessageRelation.FORWARD).exists()
    )


@register.simple_tag()
def get_max_workload(editor: Account, journal: Journal) -> int:
    """Get the maximum workload for the given editor and journal."""
    # We don't expect a DoesNotExist, and even less MultipleObjectsReturned, but just in case...
    try:
        eap = StaffWorkloadParameters.objects.get(user=editor, journal=journal)
    except StaffWorkloadParameters.DoesNotExist:
        logger.error(f"Editor {editor} is not correctly setup on {journal.code}")
        return -1
    except StaffWorkloadParameters.MultipleObjectsReturned:
        logger.error(f"Editor {editor} has multiple configurations on {journal.code}. Using first. Please check.")
        eap = StaffWorkloadParameters.objects.filter(user=editor, journal=journal).first()
    return eap.workload


@register.simple_tag()
def get_current_workload(editor: Account, journal: Journal) -> int:
    """Get the current workload (the number of pending editor assignments) for the given editor and journal."""
    editor_assignments = EditorAssignment.objects.filter(
        editor=editor,
        article__journal=journal,
        # To filter pending EditorAssignment objects, filter the ones with the Articleworkflow in these states
        article__articleworkflow__state__in=states_when_article_is_considered_in_review,
    )
    return editor_assignments.count()


@register.simple_tag()
def get_editor_keywords(editor: Account, journal: Journal) -> QuerySet[StaffKeyword]:
    """Get the keywords for the given editor and journal, highest weight first, then by word."""
    # We don't expect a DoesNotExist, and even less MultipleObjectsReturned, but just in case...
    try:
        eap = StaffWorkloadParameters.objects.get(user=editor, journal=journal)
    except StaffWorkloadParameters.DoesNotExist:
        logger.error(f"Editor {editor} is not correctly setup on {journal.code}")
        return StaffKeyword.objects.none()
    except StaffWorkloadParameters.MultipleObjectsReturned:
        logger.error(f"Editor {editor} has multiple configurations on {journal.code}. Using first. Please check.")
        eap = StaffWorkloadParameters.objects.filter(user=editor, journal=journal).first()
    return StaffKeyword.objects.filter(parameters=eap).select_related("keyword").order_by("-weight", "keyword__word")


@register.simple_tag()
def article_order(issue: Issue, section: Section, article: Article) -> int:
    """Return the order of the article in the issue."""
    try:
        return ArticleOrdering.objects.get(article=article, issue=issue, section=section).order
    except ArticleOrdering.DoesNotExist:
        return 0


@register.simple_tag()
def journal_with_language_content(journal: Journal) -> bool:
    """
    Check if journal requires english content.

    :param journal: The journal to check access to.
    :type journal: Journal
    :return True if the journal has english language, False otherwise.
    :rtype: bool
    """
    return journal.code in settings.WJS_JOURNALS_WITH_ENGLISH_CONTENT


@register.simple_tag()
def journal_requires_social_media_files(journal: Journal) -> bool:
    """
    Check if the journal requires social media data (a short description and an image) for its articles.

    :param journal: The journal to check access to.
    :type journal: Journal
    :return True if the journal requires social media files, False otherwise.
    :rtype: bool
    """
    return journal.code in settings.WJS_JOURNALS_WITH_SOCIAL_MEDIA_FILES


@register.simple_tag()
def article_needs_article_data_for_social_media_without_translation(article: Article, user: Account) -> bool:
    """
    Check if article needs social media data (short description and image) but no translations.

    :param article: The article to check presence of extra information to.
    :type article: Article
    :param user: Unused.
    :type user: Account
    :return True if the article needs social media data without translations, False otherwise.
    :rtype: bool
    """
    return needs_article_data_for_social_media_without_translation(article.articleworkflow, user)


@register.simple_tag()
def article_needs_extra_files(article: Article, user: Account) -> bool:
    """
    Check if article needs extra files.

    :param article: The article to check presence of extra files.
    :type article: Article
    :param user: Unused.
    :type user: Account
    :return True if the article needs extra files, False otherwise.
    :rtype: bool
    """
    return needs_extra_files(article.articleworkflow, user)


@register.simple_tag()
def article_has_extra_article_information(article: Article) -> bool:
    """
    Tell if article has all extra information.

    :param article: The article to check presence of extra information to.
    :type article: Article
    :return True if the article has extra information, False otherwise.
    :rtype: bool
    """
    # FIXME: Replace this basic check with condition in https://gitlab.sissamedialab.it/wjs/specs/-/issues/874
    return bool(article.meta_image and article.articleworkflow.social_media_short_description)


@register.simple_tag()
def current_typesetting_assignment(article: Article) -> Optional[TypesettingRound]:
    """Return the current typesetting assignment for the given article."""
    return article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)


@register.simple_tag()
def current_editor_assignment(article: Article) -> Optional[TypesettingRound]:
    """Return the current editor assignment for the given article."""
    return WjsEditorAssignment.objects.filter(
        article=article, review_rounds=article.current_review_round_object()
    ).first()


@register.simple_tag()
def special_issue_paper_pending(issue: Issue) -> int:
    """Return the number of articles still in review in the issue."""
    return issue.articles.filter(
        articleworkflow__state__in=states_when_article_is_considered_in_review_for_eo_and_director
    ).count()


@register.simple_tag()
def special_issue_paper_published(issue: Issue) -> int:
    """Return the number of articles already published in the issue."""
    return issue.articles.filter(articleworkflow__state__in=[ArticleWorkflow.ReviewStates.PUBLISHED]).count()


@register.simple_tag()
def special_issue_paper_others(issue: Issue) -> int:
    """Return the number of articles in non-interesting states in the issue."""
    return issue.articles.count() - special_issue_paper_pending(issue) - special_issue_paper_published(issue)


@register.simple_tag()
def has_review_file(reviews: list[ReviewAssignment]) -> bool:
    """Returns True if there is at least one Review Assigment with a review file"""
    return any(review.review_file for review in reviews)


@register.simple_tag()
def main_role_by_article(article: ArticleWorkflow, user: Account, return_label: bool = True) -> str:
    """
    Return the main role of the user on the article.

    :param article: The article to get the main role for.
    :type article: ArticleWorkflow
    :param user: The user to get the main role for.
    :type user: Account
    :param return_label: Whether to return the label of the role or the role itself.
    :type return_label: bool

    :return: The main role of the user on the article.
    :rtype: str
    """
    role = permissions.main_role_by_article(article, user)
    if return_label:
        return role_label(role)
    return role


@register.simple_tag()
def main_role_by_assignment(assignment: WorkflowReviewAssignment, user: Account, return_label: bool = True) -> str:
    """
    Return the main role of the user on the assignment.

    :param assignment: The assignment to get the main role for.
    :type assignment: WorkflowReviewAssignment
    :param user: The user to get the main role for.
    :type user: Account
    :param return_label: Whether to return the label of the role or the role itself.
    :type return_label: bool

    :return: The main role of the user on the article.
    :rtype: str
    """
    role = permissions.main_role_by_assignment(assignment, user)
    if return_label:
        return role_label(role)
    return role


@register.filter()
def get_role_label(role) -> str:
    """
    Return the label of the role.

    :param role: The role (as constant in `wjs.jcom_profile.constant`) to get the label for.
    :type role: str

    :return: The label of the role.
    :rtype: str
    """
    return role_label(role)


@register.simple_tag(takes_context=True)
def is_current_version(
    context: Dict[str, Any],
    workflow: ArticleWorkflow,
    version: ReviewRound | TypesettingRound,
) -> bool:
    """Tess if the given version (which is not a Version) is the current one.

    This tt is used to identify which version-accordion to collapse/expand.

    When messages are filtered, we want to open all version, so if the filter criteria is present in the request, then
    we just return True every time.

    """
    if "message_type" in context.request.GET:
        return True
    article = version.article
    try:
        latest_typesetting_round = workflow.get_latest_typesetting_assignment(only_completed=False).round
    except AttributeError:
        latest_typesetting_round = None
    if latest_typesetting_round:
        if isinstance(version, ReviewRound):
            return False
        return version.pk == latest_typesetting_round.pk
    else:
        if isinstance(version, ReviewRound):
            return version.pk == article.current_review_round_object().pk
    return False


@register.filter()
def editor_decision_is_final(decision: EditorDecision) -> bool:
    """Return True if the editor decision is a final decision (not open-appeal/technical revision)."""
    return decision.decision not in (
        ArticleWorkflow.Decisions.OPEN_APPEAL,
        ArticleWorkflow.Decisions.TECHNICAL_REVISION,
    )


@register.simple_tag()
def reminder_label(reminder: Reminder) -> str:
    if reminder.disabled:
        return mark_safe(_("<strong>disabled</strong>"))
    elif reminder.date_sent:
        return _(f"sent on {date_format(reminder.date_sent, settings.DATE_FORMAT)}")
    else:
        return _(f"will be sent on {date_format(reminder.date_due, settings.DATE_FORMAT)}")


@register.simple_tag()
def get_final_reviews_in_timeframe(user: Account) -> int:
    """
    Count number of articles assigned to the editor which are in a final decision state in the review process
    in the last year.
    """

    return WjsEditorAssignment.objects.get_final_reviews_in_timeframe(
        user, states_where_article_is_considered_editor_completed, timezone.now() - datetime.timedelta(days=365)
    ).count()


@register.simple_tag()
def get_pending_reviews_in_timeframe(user: Account) -> int:
    """
    Count number of articles assigned to the editor which are not in a final decision state in the review process
    in the last year.
    """

    return WjsEditorAssignment.objects.get_pending_reviews_in_timeframe(
        user, states_where_article_is_considered_editor_completed, timezone.now() - datetime.timedelta(days=365)
    ).count()


@register.filter()
def state_label_for(workflow: ArticleWorkflow, user: Account) -> str:
    """Return the state label of the article as the user may see it (see :py:func:`state_hidden_from_user`)."""
    if state_hidden_from_user(workflow, user):
        return ArticleWorkflow.ReviewStates.SUBMITTED.label
    return workflow.state_label


@register.filter()
def get_final_decision_or_withdrawn_date(workflow: ArticleWorkflow) -> str:
    """Return withdrawn date or the date of the final editor decision."""
    if workflow.state == ArticleWorkflow.ReviewStates.WITHDRAWN:
        return workflow.latest_state_change.strftime("%d-%b")
    if decision := EditorDecision.objects.filter(
        workflow=workflow,
        decision__in=[
            ArticleWorkflow.Decisions.REJECT,
            ArticleWorkflow.Decisions.ACCEPT,
            ArticleWorkflow.Decisions.NOT_SUITABLE,
        ],
    ).last():
        return decision.modified.strftime("%d-%b")
    if workflow.state == ArticleWorkflow.ReviewStates.NOT_SUITABLE:
        # Papers marked not suitable before reaching an editor have no EditorDecision (wjs/specs#3186).
        return workflow.latest_state_change.strftime("%d-%b")
    return ""


@register.simple_tag()
def crossref_article_updates(article: Article, published: bool = True) -> dict:
    """
    Return the editorially-significant relations (errata, addenda, ...) of the given article.

    Hydra stores each relation as "the *to-article* is a relationship of the
    *from-article*": an erratum is the *to-article* of an erratum relation whose
    *from-article* is the paper being corrected.

    The returned dict has two keys:

    - corrected_by: relations whose from_article is the given article, i.e. the
      updates (errata, addenda, ...) that correct *this* paper;
    - update_of: relations whose to_article is the given article, i.e. *this*
      paper is an update of the related from_article.

    Only relations listed in hydra.models.CROSSREF_UPDATES are considered.
    """
    # Imported lazily: hydra is a Janeway plugin, and plugins are not importable
    # while Django is still setting up the app registry.
    try:
        from plugins.hydra.models import (  # noqa: PLC0415
            CROSSREF_UPDATES,
            LinkedArticle,
        )
    except ImportError:
        return {"corrected_by": [], "update_of": []}

    corrected_by = LinkedArticle.objects.filter(
        from_article=article,
        relationship__in=CROSSREF_UPDATES,
    ).select_related("to_article")
    update_of = LinkedArticle.objects.filter(
        to_article=article,
        relationship__in=CROSSREF_UPDATES,
    ).select_related("from_article")
    if published:
        corrected_by = corrected_by.filter(to_article__stage=STAGE_PUBLISHED)
        update_of = update_of.filter(from_article__stage=STAGE_PUBLISHED)
    else:
        corrected_by = corrected_by.exclude(
            to_article__articleworkflow__state__in=states_when_correction_must_be_ignored
        )
        update_of = update_of.exclude(from_article__articleworkflow__state__in=states_when_correction_must_be_ignored)
    return {"corrected_by": corrected_by, "update_of": update_of}
