"""Tags and filters specific for Articles.

For generic tags and filters, see module wjs_review.

"""

import warnings
from datetime import datetime
from typing import Optional

from django import template
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db.models import Case, IntegerField, OuterRef, QuerySet, When
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from journal.models import ArticleOrdering, Issue
from submission.models import Article
from typesetting.models import GalleyProofing, TypesettingAssignment, TypesettingRound

from wjs.jcom_profile.constants import EO_GROUP

from .. import conditions
from ..models import (
    ArticleWorkflow,
    EditorRevisionRequest,
    Message,
    WjsEditorAssignment,
    WjsSection,
    WorkflowReviewAssignment,
)

register = template.Library()

Account = get_user_model()


@register.simple_tag()
def latest_completed_revision(article):
    return article.revisionrequest_set.filter(date_completed__isnull=False).order_by("-date_requested").first()


@register.simple_tag()
def review_assignments_of_current_round(article):
    """Return all review assignments of the current round.

    Useful in the editor (and other) main page.
    """
    current_round = article.current_review_round_object()

    return (
        WorkflowReviewAssignment.objects.valid(
            article=article,
            review_round=current_round,
        )
        .annotate(
            ordering_score=Case(
                When(date_complete__isnull=False, then=0),
                When(date_accepted__isnull=False, then=1),
                default=2,
                output_field=IntegerField(),
            )
        )
        .order_by("-ordering_score", "-date_requested")
    )


@register.simple_tag(takes_context=True)
def last_user_note(context, target, user=None):
    """Return the last note that a user wrote for himself.

    Useful in the pending eo listing main page.
    """
    if not user:
        user = context["request"].user

    personal_notes = Message.objects.filter(
        content_type=ContentType.objects.get_for_model(target),
        object_id=target.pk,
        actor=user,
        recipients=user,
        message_type=Message.MessageTypes.NOTE,
    ).order_by("-created")
    return personal_notes.first() or ""


@register.simple_tag()
def last_eo_note(target):
    """Return the last note that any EO wrote on a paper.

    Useful in the EO main page.
    """
    eo_notes = Message.objects.filter(
        content_type=ContentType.objects.get_for_model(target),
        object_id=target.pk,
        actor__groups__name=EO_GROUP,
        message_type=Message.MessageTypes.NOTE,
    ).order_by("-created")
    return eo_notes.first() or ""


@register.filter
def article_current_editor(article):
    """
    Return the current editor and the days elapsed since the last relevant action.
    """
    reference_date = None
    editor = None
    try:
        submitted_revision = EditorRevisionRequest.objects.filter(article=article).latest("date_completed")
        reference_date = submitted_revision.date_completed
    except EditorRevisionRequest.DoesNotExist:
        pass
    try:
        editor_assignment = WjsEditorAssignment.objects.get_current(article)
        editor = editor_assignment.editor
        if not reference_date or editor_assignment.assigned > reference_date:
            reference_date = editor_assignment.assigned
    except WjsEditorAssignment.DoesNotExist:
        pass
    if not reference_date:
        reference_date = article.date_submitted
    if not editor:
        editor = _("Not assigned")

    return {
        "editor": editor,
        "days_elapsed": (timezone.now() - reference_date).days if reference_date else "",
    }


@register.filter
def article_current_typesetter(article: Article, unfiltered: bool = False) -> TypesettingAssignment | None:
    """
    Return the current typesetter.

    Call as `{% with typesetter=article|article_current_typesetter %}` to get the current typesetter.

    Use `{% with typesetter=article|article_current_typesetter:True %}` to filter across all typesetting rounds.

    :param article: The article to get the typesetter for.
    :type article: Article
    :param unfiltered: If True, get the latest assignment irrespective of its stage (this is mostly useful for
        published rs where there is not active typesetting round).
    :type unfiltered: bool
    :return: The typesetter of the latest typesetting assignment.
    :rtype: TypesettingAssignment
    """
    try:
        if unfiltered:
            return TypesettingAssignment.objects.filter(round__article=article).latest("assigned").typesetter
        else:
            return TypesettingAssignment.active_objects.filter(round__article=article).latest("assigned").typesetter
    except TypesettingAssignment.DoesNotExist:
        return None


@register.filter
def user_is_coauthor(article: Article, user: Account) -> Optional[bool]:
    """
    Check if user is coauthor of the article.

    If return value is None, it means that the user is not authenticated.
    """
    if user.is_authenticated:
        return article.user_is_author(user) and article.correspondence_author != user
    return None


@register.filter
def user_is_corresponding_author(article: Article, user: Account) -> Optional[bool]:
    """
    Check if user is corresponding author of the article.

    If return value is None, it means that the user is not authenticated.
    """
    if user.is_authenticated:
        return article.user_is_author(user) and article.correspondence_author == user
    return None


@register.simple_tag()
def article_css_classes(workflow: ArticleWorkflow, user: Optional[Account] = None) -> dict[str, str]:
    """Return a string of classes for an article div.

    When ``user`` is given, the state class follows what the user may see (see
    :py:func:`conditions.state_hidden_from_user`).
    """
    if user is not None and conditions.state_hidden_from_user(workflow, user):
        state_css = f"color-state-{ArticleWorkflow.ReviewStates.SUBMITTED.value}"
    else:
        state_css = f"color-state-{workflow.state_value}"
    revision_flow_type = f"color-revision-type-{workflow.revision_flow_type}"
    section_css = f"color-section-{slugify(workflow.article.section.name_en)}" if workflow.article.section else ""
    publishable_css = "bg-success" if workflow.production_flag_no_checks_needed else "bg-danger"
    return {
        "state_css": state_css,
        "revision_flow_type_css": revision_flow_type,
        "section_css": section_css,
        "publishable_css": publishable_css,
    }


@register.filter
def versioned_number(article: Article) -> str:
    """Return the versioned number of the article."""
    if typesetting_round := TypesettingRound.objects.filter(article=article).first():
        return f"{article.pk}/v{typesetting_round.round_number}"
    if article.current_review_round():
        return f"{article.pk}/v{article.current_review_round()}"
    return article.pk


@register.filter
def upcoming_deadline(article: Article) -> Optional[datetime]:
    """Return the upcoming author deadline for an article."""
    if typesetting_round := TypesettingRound.objects.filter(article=article).first():
        try:
            return (
                GalleyProofing.active_objects.filter(
                    proofreader=article.correspondence_author, round=typesetting_round
                )
                .latest("due")
                .due
            )
        except GalleyProofing.DoesNotExist:
            pass
    if review_round := article.current_review_round_object():
        try:
            return (
                EditorRevisionRequest.objects.filter(review_round=review_round, article=article)
                .latest("date_due")
                .date_due
            )
        except EditorRevisionRequest.DoesNotExist:
            pass


@register.filter
def article_completed_review_by_user(article: Article, user: Account) -> Optional[WorkflowReviewAssignment]:
    """Get completed review assignment if user is reviewer of the last review round of the article."""
    try:
        return (
            # Removed date_declined__isnull=True because for declined assignment we have date_complete__isnull=True
            WorkflowReviewAssignment.objects.filter(
                article=article,
                reviewer=user,
                date_complete__isnull=False,
            )
            .not_withdrawn()
            .latest("date_complete")
        )
    except WorkflowReviewAssignment.DoesNotExist:
        pass


@register.filter
def article_pending_review_by_user(article: Article, user: Account) -> Optional[WorkflowReviewAssignment]:
    """Get pending review assignment if user is reviewer of the last review round of the article."""
    try:
        return WorkflowReviewAssignment.objects.filter(
            article=article, reviewer=user, date_complete__isnull=True, date_declined__isnull=True
        ).latest("date_requested")
    except WorkflowReviewAssignment.DoesNotExist:
        pass


@register.simple_tag()
def get_ordered_articles(issue: Issue) -> QuerySet[Article]:
    """Return a list of articles ordered by their order in the issue."""
    if issue.issue_type.code != "collection":
        return issue.articles.order_by("-date_published")
    q = issue.articles.annotate(
        order=ArticleOrdering.objects.filter(issue=issue, article=OuterRef("pk")).values_list("order", flat=True)
    )
    return q.order_by("-date_published", "order")


@register.inclusion_tag("wjs_review/templatetags/sections_info.html", takes_context=True)
def wjs_section_information(context, default_section=None):
    """Return the section information."""
    warnings.warn(
        "wjs_section_information is deprecated, it is replaced by " "wjs.jcom_profile.hooks.wjs_section_information",
        DeprecationWarning,
        stacklevel=2,
    )
    request = context["request"]
    sections = WjsSection.objects.filter(journal=request.journal)
    return {"sections": sections, "default_section": int(default_section) if default_section else 0}
