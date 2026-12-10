from typing import Optional

from core.models import Account
from django import template
from django.db import models

from .. import conditions, permissions
from ..custom_types import (
    AllowedBinaryPermissionType,
    AllowedPermissionType,
    ButtonSize,
)
from ..logic__visibility import PermissionChecker
from ..models import ArticleWorkflow, AutomaticAssignmentAudit

register = template.Library()


@register.inclusion_tag(takes_context=True, filename="wjs_review/base/elements/hijack.html")
def hijack_button(context: dict, user: Account, size: ButtonSize = "small") -> dict:
    """
    Render a hijack button to impersonate the user.

    .. block:: html

        {% hijack_button user=<target-user> %}

    :param context: The context to render the hijack button.
    :type context: dict
    :param user: The user to impersonate.
    :type user: Account
    :param size: The size of the button.
    :type size: ButtonSize
    :return: Context to render the hijack button.
    :rtype: dict
    """
    sizes = {
        "small": "btn-sm",
        "medium": "",
        "large": "btn-lg",
    }
    context["target_user"] = user
    context["display_classes"] = f"btn-warning {sizes[size]}"
    return context


@register.simple_tag(takes_context=True)
def user_has_access_to(
    context: dict,
    workflow: ArticleWorkflow,
    user: Account,
    target: models.Model,
    permission_type: AllowedPermissionType | AllowedBinaryPermissionType,
    review_round: Optional[int] = None,
    secondary_permission: bool = False,
) -> bool:
    """
    Check if the user has access to the given attribute of the workflow.

    It must be used in the templates before any block containing models linked to the article subject to review.

    .. block:: html

        {% for review in round.reviewassignment_set.all %}
            {% user_has_access_to workflow=workflow user=user target=review permission_type=PermissionType.ALL review_round=round.round_number as all_access %}     # noqa
            {% user_has_access_to workflow=workflow user=user target=review permission_type=PermissionType.NO_NAMES review_round=round.round_number as no_names %}  # noqa
            {% if no_names %}
                <div class="card-body">
                    Assignment {{ assignment.id }}{% if all_access %} to {{ assignment.reviewer }}{% endif %}.
                </div>
            {% endif %}
        {% endfor %}

    :param workflow: The workflow to check access to.
    :type workflow: ArticleWorkflow
    :param user: The user to check access for.
    :type user: Account
    :param target: The object we are checking permission one.
    :type target: Model
    :param permission_type: The permission set to check access for.
    :type permission_type: PermissionAssignment.PermissionType
    :param review_round: Review round number to check access for. If 0 current review round is used,
        if None review round check is not used.
    :type review_round: Optional[int]
    :param secondary_permission: If True, check for secondary permission.
    :type secondary_permission: bool
    :return: True if the user has access, False otherwise.
    :rtype: bool
    """

    if user.is_anonymous:
        return False
    return PermissionChecker()(
        workflow,
        user,
        target,
        permission_type=permission_type,
        review_round=review_round,
        secondary_permission=secondary_permission,
    )


@register.simple_tag(takes_context=True)
def user_can_set_permission(
    context: dict,
    workflow: ArticleWorkflow,
    user: Account,
) -> bool:
    """
    Check if the user can edit permissions on the workflow.

    Permission is only available:

    - current article editor
    - director
    - EO

    .. block:: html

        {% user_can_set_permission workflow user as can_set_permission %}
        {% if can_set_permission %}<button>Set permission</button>{% endif %}

    :param workflow: The workflow to check access to.
    :type workflow: ArticleWorkflow
    :param user: The user to check access for.
    :type user: Account
    :return: True if the user can edit permission, False otherwise.
    :rtype: bool
    """

    return bool(conditions.can_edit_permissions(workflow, user))


@register.simple_tag(takes_context=True)
def user_can_view_assignment_audit(
    context: dict,
    workflow: ArticleWorkflow,
    user: Account,
    editor: Optional[Account],
) -> bool:
    """
    Check if the user can open the assignment audit for the article's current editor.

    The audit pages are only for EO and directors, and the link is only worth showing (the page would be a 404
    otherwise) when an audit round, automatic or manual selection, picked this very editor for the article.

    .. block:: html

        {% user_can_view_assignment_audit workflow user editor as can_view_audit %}
        {% if can_view_audit %}<a href="...">Audit</a>{% endif %}

    :param workflow: The workflow whose article is checked.
    :type workflow: ArticleWorkflow
    :param user: The user to check access for.
    :type user: Account
    :param editor: The article's current editor, if any.
    :type editor: Optional[Account]
    :return: True if the user can see the link to the audit, False otherwise.
    :rtype: bool
    """
    return bool(
        editor
        and permissions.has_eo_or_director_role_by_article(workflow, user)
        and AutomaticAssignmentAudit.objects.for_article_and_editor(workflow.article, editor).exists()
    )


@register.simple_tag
def user_is_director_author(workflow: ArticleWorkflow, user: Account) -> bool:
    """
    Check if the user is a director who is also an author of the article (and so must not see its editor).

    .. block:: html

        {% user_is_director_author workflow request.user as hide_editor %}
        {% if not hide_editor %}{{ editor }}{% endif %}

    :param workflow: The workflow whose article is checked.
    :type workflow: ArticleWorkflow
    :param user: The user to check.
    :type user: Account
    :return: True if the user is a (non EO) director and an author of the article, False otherwise.
    :rtype: bool
    """
    return permissions.is_director_and_author(workflow, user)
