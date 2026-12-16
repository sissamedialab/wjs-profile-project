"""Workflow states for the review process and their actions.


Materialized Attention Conditions (#2602):
    The on-the-fly AC dispatcher (BaseState.article_requires_attention) and all
    article_requires_{role}_attention methods have been removed. ACs are now
    pre-computed and stored in the AttentionCondition DB table.

    State classes themselves are preserved: they still define article_actions
    and other state-specific behavior unrelated to ACs.

    For the replacement, see:
      - ac_service.py: AC service API and ACStateEvaluator
      - conditions.py: refactored condition functions (decoupled from reminders)
      - logic.py / logic__production.py: explicit ac_service calls at DML points
      - rebuild_attention_conditions: daily recomputation management command

    See also:
      - 260318-SISSA-Specifications-for-attention-conditions.md
      - 260401-SISSA-Optimize-attention-conditions-DRAFT.md

"""

# TODO: verify if these state classes can be used as choices for django-fsm workflow

import dataclasses
import urllib
from typing import Callable, Optional, Type

from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils.translation import gettext as _
from faker.utils.text import slugify
from plugins.wjs_submission.correction.links import article_children
from plugins.wjs_submission.correction.logic import ADDENDUM, ERRATUM
from review.models import ReviewAssignment
from typesetting.models import GalleyProofing

from . import conditions, permissions
from .models import ArticleWorkflow, can_be_set_rfp_wrapper

Account = get_user_model()


def get_url_with_last_editor_revision_request_pk(
    action: "ArticleAction",
    workflow: "ArticleWorkflow",
    user: Account,
) -> str:
    """
    Given the ArticleAction and ArticleWorkflow, reverse the url of the ArticleAction.view_name but
    using the EditorRevisionRequest's pk.
    """

    latest_revision_request = (
        workflow.article.revisionrequest_set.filter(
            article=workflow.article,
        )
        .order_by(
            "date_requested",
        )
        .last()
    )
    if not latest_revision_request:
        return "#"
    latest_editor_revision_request = latest_revision_request.editorrevisionrequest
    url = reverse(action.view_name, kwargs={"pk": latest_editor_revision_request.id})
    if action.querystring_params is not None:
        url += "?"
        url += urllib.parse.urlencode(action.querystring_params)
    return url


def get_url_with_typesetting_assignment_pk(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
    """From ArticleAction and ArticleWorkflow retrieve the action url with typesetting assignment pk."""
    typesetting_assignment = workflow.get_latest_typesetting_assignment(only_completed=False)
    url = reverse(action.view_name, kwargs={"pk": typesetting_assignment.pk})
    if action.querystring_params is not None:
        url += "?"
        url = f"{url}?{urllib.parse.urlencode(action.querystring_params)}"
    return url


def get_url_with_galleyproofing_pk(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
    """From ArticleAction and ArticleWorkflow retrieve the action url with galleyproofing pk."""
    galleyproofing = (
        GalleyProofing.objects.filter(
            round__article=workflow.article,
        )
        .order_by("round__round_number")
        .last()
    )
    url = reverse(action.view_name, kwargs={"pk": galleyproofing.pk})
    if action.querystring_params is not None:
        url += "?"
        url = f"{url}?{urllib.parse.urlencode(action.querystring_params)}"
    return url


def get_reviewer_permission_edit_url(
    action: "ReviewAssignmentAction",
    assignment: ReviewAssignment,
    user: Account,
) -> str:
    """Return the URL of the view to customize the permissions of the review assignment reviewer."""
    url = reverse(
        action.view_name,
        kwargs={
            "user_id": assignment.reviewer.pk,
            "pk": assignment.article.articleworkflow.pk,
        },
    )
    if action.querystring_params is not None:
        url += "?"
        url += urllib.parse.urlencode(action.querystring_params)
    return url


def get_review_url(action: "ReviewAssignmentAction", assignment: ReviewAssignment, user: Account) -> str:
    """
    Return the URL of the view that shows the review assignment details.

    URL is selected according to the review assignment state.
    """

    if assignment.is_complete and assignment.decision == "withdrawn":
        return reverse("wjs_review_end", kwargs={"assignment_id": assignment.pk})
    elif assignment.date_accepted and assignment.is_complete:
        return reverse("wjs_review_end", kwargs={"assignment_id": assignment.pk})
    elif assignment.date_accepted:
        return reverse("wjs_review_review", kwargs={"assignment_id": assignment.pk})
    elif assignment.date_declined:
        return reverse("wjs_declined_review", kwargs={"assignment_id": assignment.pk})
    else:
        return reverse("wjs_evaluate_review", kwargs={"assignment_id": assignment.pk})


def get_review_url_with_code(action: "ReviewAssignmentAction", assignment: ReviewAssignment, user: Account) -> str:
    """Return the URL of the view that shows the review assignment details."""
    url = get_review_url(action, assignment, user)
    return f"{url}?code={assignment.access_code}"


def get_do_revision_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str | None:
    """
    Generate the URL for performing a revision action depending on the workflow's journal configuration.

    Use wjs-submission revision or legacy revision according to WJS_USE_WJS_SUBMISSION.

    :param action: The action associated with the article.
    :type action: ArticleAction
    :param workflow: The workflow object handling article progression.
    :type workflow: ArticleWorkflow
    :param user: The user performing the revision action.
    :type user: Account
    :return: The URL for the revision action.
    :rtype: str
    :raises KeyError: If the journal code is not found in the settings configuration.
    :raises AttributeError: If the article object or related attributes are not properly defined.
    """
    if settings.WJS_USE_WJS_SUBMISSION.get(workflow.article.journal.code, settings.WJS_USE_WJS_SUBMISSION[None]):
        return reverse(
            "wjs_submission_revision_full",
            kwargs={"article_id": workflow.article_id},
        )
    else:
        revision_request = conditions.pending_revision_request(workflow, user)
        if revision_request:
            return reverse(
                "do_revisions",
                kwargs={"article_id": workflow.article_id, "revision_id": revision_request.pk},
            )


def get_confirm_version_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str | None:
    """
    Generate the URL for performing a confirm revision action depending on the workflow's journal configuration.

    Use wjs-submission revision or legacy revision according to WJS_USE_WJS_SUBMISSION.

    :param action: The article action that requires confirmation
    :type action: ArticleAction
    :param workflow: The article workflow containing the article details and states
    :type workflow: ArticleWorkflow
    :param user: The account of the user making the request
    :type user: Account
    :return: The URL for confirmation of the article version
    :rtype: str
    :raises KeyError: If settings configuration keys are missing
    :raises AttributeError: If required attributes are not found in workflow or article objects
    """
    if settings.WJS_USE_WJS_SUBMISSION.get(workflow.article.journal.code, settings.WJS_USE_WJS_SUBMISSION[None]):
        return reverse(
            "wjs_submission_revision_confirm",
            kwargs={"article_id": workflow.article_id},
        )
    else:
        revision_request = conditions.pending_revision_request(workflow, user)
        if revision_request:
            return reverse(
                "confirm_version",
                kwargs={"article_id": workflow.article_id, "revision_id": revision_request.pk},
            )


def get_edit_metadata_revision_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str | None:
    """
    Generate the URL for performing a change metadata action depending on the workflow's journal configuration.

    Use wjs-submission revision or legacy revision according to WJS_USE_WJS_SUBMISSION.

    :param action: The article action that requires confirmation
    :type action: ArticleAction
    :param workflow: The article workflow containing the article details and states
    :type workflow: ArticleWorkflow
    :param user: The account of the user making the request
    :type user: Account
    :return: The URL for confirmation of the article version
    :rtype: str
    :raises KeyError: If settings configuration keys are missing
    :raises AttributeError: If required attributes are not found in workflow or article objects
    """
    if settings.WJS_USE_WJS_SUBMISSION.get(workflow.article.journal.code, settings.WJS_USE_WJS_SUBMISSION[None]):
        return reverse(
            "wjs_submission_revision_metadata",
            kwargs={"article_id": workflow.article_id},
        )
    else:
        revision_request = conditions.pending_edit_metadata_request(workflow, user)
        if revision_request:
            return reverse(
                "do_revisions",
                kwargs={"article_id": workflow.article_id, "revision_id": revision_request.pk},
            )


def get_article_issue_tracker_url(workflow: ArticleWorkflow, repo: str) -> str:
    """Get the issue tracker url for the given article and repo."""
    article = workflow.article
    repo_url = settings.ISSUE_TRACKER_URLS.get(repo)
    paper_id = f"{article.journal.code}_{article.pk}"
    return f"{repo_url}new?issue[title]={paper_id} - {article.title}&issue[description]=[{paper_id}]({workflow.url})"


def get_article_pk_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
    from django.urls import NoReverseMatch

    try:
        url = reverse(
            action.view_name,
            kwargs={
                "article_id": workflow.article.pk,
            },
        )
    except NoReverseMatch:
        try:
            url = reverse(
                action.view_name,
                kwargs={
                    "pk": workflow.article.pk,
                },
            )
        except NoReverseMatch:
            url = reverse(
                action.view_name,
                kwargs={
                    "object_id": workflow.article.pk,
                },
            )
    if action.querystring_params is not None:
        return f"{url}?{urllib.parse.urlencode(action.querystring_params)}"
    return url


def get_resume_submission_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
    if settings.WJS_USE_WJS_SUBMISSION.get(workflow.article.journal.code, settings.WJS_USE_WJS_SUBMISSION[None]):
        view_name = "wjs_submission_continue"
        url = reverse(
            view_name,
            kwargs={
                "article_id": workflow.article.pk,
            },
        )
    else:
        # If above resolution fails, it means the new submission is not available and we revert to the old one
        view_name = "submit_info"
        url = reverse(
            view_name,
            kwargs={
                "article_id": workflow.article.pk,
            },
        )
    if action.querystring_params is not None:
        url += "?"
        url += urllib.parse.urlencode(action.querystring_params)
    return url


def get_identifier_id_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
    """
    Generate a URL with the identifier type set to "id".

    This function constructs a URL based on the given action, workflow, and user. The
    URL includes the identifier type as "id" and utilizes the primary key of the article
    contained within the workflow.

    :param action: The action instance that contains view information.
    :type action: ArticleAction
    :param workflow: The workflow instance that contains article information.
    :type workflow: ArticleWorkflow
    :param user: The user for whom the URL is generated.
    :type user: Account
    :return: The generated URL as a string.
    :rtype: str
    """
    url = reverse(
        action.view_name,
        kwargs={
            "identifier_type": "id",
            "identifier": workflow.article.pk,
        },
    )
    return url


def get_doi_url_by_correction(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
    """
    Generate a URL with the identifier type set to "id", linking to the correction page.

    This function determines the appropriate article ID from the given workflow
    and generates a URL based on the action's view name, article ID, and other
    parameters. If the given workflow has child articles, it selects the first
    child's ID; otherwise, it uses the main article's ID.

    :param action: The ArticleAction instance providing the view name for the URL.
    :type action: ArticleAction
    :param workflow: The ArticleWorkflow instance containing the article data.
    :type workflow: ArticleWorkflow
    :param user: The account of the user initiating the URL generation.
    :type user: Account
    :return: A string representing the correction URL for the specified action
             and article.
    :rtype: str
    """
    if child := article_children(workflow.article, relationships=[ADDENDUM, ERRATUM]).first():
        doi_url = child.get_doi_url()
    else:
        doi_url = workflow.article.get_doi_url()
    if doi_url:
        return doi_url
    else:
        return get_identifier_id_url(action, workflow, user)


def get_publishable_label(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return the label for a button that would change the flag.

    The label describes the action that would be done, not the state of the article.
    """
    if workflow.production_flag_no_checks_needed:
        return _("Mark as Unpublishable")
    return _("Mark as publishable")


def get_publishable_confirm_text(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return the confirmation text for the button that toggles the paper publishable/unpublishable."""
    if workflow.production_flag_no_checks_needed:
        return _("Are you sure you want to mark the paper as unpublishable?")
    return _("Are you sure you want to mark the paper as publishable?")


def get_publisher_confirmed_label(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return the label for the button that toggles the publisher's confirmation.

    The label describes the action that would be done, not the state of the article.
    """
    if workflow.production_flag_iop_ready:
        return _("Revoke publisher confirmation")
    return _("Publisher confirmed paper is publishable")


def get_publisher_confirmed_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return the URL that sets the publisher's confirmation to the opposite of its current value."""
    url = reverse("wjs_set_publisher_confirmed", kwargs={"pk": workflow.id})
    return f"{url}?confirmed={0 if workflow.production_flag_iop_ready else 1}"


def get_publisher_confirmed_confirm_text(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return the confirmation text for the button that toggles the publisher's confirmation."""
    if workflow.production_flag_iop_ready:
        return _("Are you sure you want to revoke the publisher confirmation? The paper will not be publishable.")
    return _("Are you sure the publisher confirmed that this paper can be published?")


def cannot_be_set_rfp_or_galleys_not_present(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return true if the article can be set ready for publication."""
    return not can_be_set_rfp_wrapper(workflow) or galleys_cannot_be_tested(action, workflow, user)


def galleys_cannot_be_tested(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return true if the files needed to generate the latest galleys are missing."""
    typesetting_assignment = workflow.get_latest_typesetting_assignment(only_completed=False)
    return not typesetting_assignment.files_to_typeset.exists()


def galley_generation_in_progress(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return true if the galley generation test started and is not completed yet."""
    return workflow.galley_generation_in_progress()


def publisher_confirmation_missing(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account):
    """Return true if the publication must wait for the publisher's green light."""
    return workflow.publisher_confirmation_missing()


@dataclasses.dataclass
class ArticleButton:
    """An action that can be done on an Article."""

    name: str
    label: str
    view_name: str = ""
    permission: Optional[Callable] = None
    tag: str = None
    order: int = 0
    tooltip: str = None
    querystring_params: dict = None
    disabled: Optional[Callable] = None
    # Shown on hover when the button is disabled (a disabled button itself cannot be hovered).
    disabled_cause: str = ""
    custom_get_url: Optional[Callable] = None
    custom_get_label: Optional[Callable] = None
    condition: Optional[Callable] = None
    button_class: str = "btn-outline-secondary"
    target: str = "_self"

    def as_dict(self, workflow: "ArticleWorkflow", user: Account):
        """Return parameters needed to build the action button."""
        return {
            "name": self.name,
            "slug": slugify(self.name),
            "label": self.custom_get_label(self, workflow, user) if self.custom_get_label else self.label,
            "tooltip": self.tooltip,
            "url": self.get_url(workflow, user),
            "tag": self.tag,
            "disabled": self.disabled(self, workflow, user) if self.disabled else None,
            "disabled_cause": self.disabled_cause,
            "id": id(self),
            "button_class": self.button_class,
            "target": self.target,
        }

    def get_url(self, workflow: "ArticleWorkflow", user: Account) -> str:
        """Return the URL of the view that is the entry point to manage the action."""
        if self.custom_get_url:
            return self.custom_get_url(self, workflow, user)
        if self.view_name == "WRITEME!" or self.view_name == "":
            return "#"
        url = reverse(self.view_name, kwargs={"pk": workflow.id})
        if self.querystring_params is not None:
            url += "?"
            url += urllib.parse.urlencode(self.querystring_params)
        return url

    def is_available(self, workflow: "ArticleWorkflow", user: Account) -> bool:
        """Return true if permission and condition are both met."""
        return self._has_permission(workflow, user) and self._condition_is_met(workflow, user)

    def _condition_is_met(self, workflow: "ArticleWorkflow", user: Account) -> bool:
        """Return true if the action has condition and it evauates to true.

        If there is no condition, the action is considered available.
        """
        if self.condition is None:
            return True
        return self.condition(workflow=workflow, user=user)

    def _has_permission(self, workflow: "ArticleWorkflow", user: Account) -> bool:
        """Return true if the user has permission to run this action, given the current status of the article."""
        if self.permission is None:
            return True
        return self.permission(workflow, user)


@dataclasses.dataclass
class ArticleAction(ArticleButton):
    """An action that can be done on an Article."""

    # see templates/wjs_review/details/elements/actions_button.html to see what the attributes are for 🙂
    is_htmx: bool = False
    is_modal: bool = False
    is_post: bool = False
    confirm: Optional[str] = ""
    custom_get_confirm: Optional[Callable] = None
    button_class: str = ""

    # TODO: refactor in ArticleAction(BaseAction) ReviewAssignmentAction(BaseAction)?
    # TODO: do we still need tag? let's keep it...

    def __post_init__(self):
        if self.is_modal:
            self.is_htmx = True

    def as_dict(self, workflow: "ArticleWorkflow", user: Account):
        """Return parameters needed to build the action button."""
        dict_data = super().as_dict(workflow, user)
        dict_data.update(
            {
                "is_htmx": self.is_htmx,
                "is_modal": self.is_modal,
                "is_post": self.is_post,
                "confirm": self.custom_get_confirm(self, workflow, user) if self.custom_get_confirm else self.confirm,
            }
        )
        return dict_data


# EO records the publisher's green light (wjs/specs#2914). Shared by every production state where it can be toggled.
# TODO: we need to evaluate if we want to extend the pattern of defining actions separately from state:
# Once decided this should be moved away.
PUBLISHER_CONFIRMED_ACTION = ArticleAction(
    permission=permissions.has_eo_role_by_article,
    condition=conditions.journal_requires_publisher_confirmation,
    name="toggle publisher confirmed flag",
    label="Publisher confirmed paper is publishable",
    view_name="wjs_set_publisher_confirmed",
    custom_get_url=get_publisher_confirmed_url,
    custom_get_label=get_publisher_confirmed_label,
    custom_get_confirm=get_publisher_confirmed_confirm_text,
    is_post=True,
)

# EO resends the production zip after a failed delivery to the publisher (wjs/specs#3450). Shown only while the
# PRODUCTION_EXPORT_SEND_FAILED attention condition still applies and the resend would be accepted
# (same check as ResendProductionXMLToPublisher). Keep the states listing this action in sync with
# conditions.RESEND_PRODUCTION_ZIP_STATES.
RESEND_PRODUCTION_ZIP_ACTION = ArticleAction(
    permission=permissions.has_eo_role_by_article,
    condition=conditions.can_resend_production_zip,
    name="resend production zip to publisher",
    label=_("Resend to publisher"),
    view_name="wjs-resend-production-zip",
    confirm=_("Resend the production zip to the publisher?"),
    is_post=True,
)


@dataclasses.dataclass
class ReviewAssignmentAction:
    """An action that can be done on an ReviewAssignment."""

    name: str
    label: str
    view_name: str
    condition: Optional[Callable] = None
    tag: str = None
    order: int = 0
    tooltip: str = None
    is_htmx: bool = False
    is_modal: bool = False
    is_post: bool = False
    querystring_params: dict = None
    custom_get_url: Optional[Callable] = None
    permission: Optional[Callable] = None
    assignment_permission: Optional[Callable] = None
    confirm: str = ""
    button_class: str = "btn-outline-primary"

    def __post_init__(self):
        if self.is_modal:
            self.is_htmx = True

    def as_dict(self, assignment: "ReviewAssignment", user: Account):
        """Return parameters needed to build the action button."""
        return {
            "assignment": assignment,
            "slug": slugify(self.name),
            "name": self.name,
            "label": self.label,
            "tooltip": self.tooltip,
            "url": self.get_url(assignment, user),
            "is_htmx": self.is_htmx,
            "is_modal": self.is_modal,
            "is_post": self.is_post,
            "confirm": self.confirm,
            "button_class": self.button_class,
            "id": id(self),
        }

    def get_url(self, assignment: "ReviewAssignment", user: Account) -> str:
        """Return the URL of the view that is the entry point to manage the action."""
        if self.custom_get_url:
            return self.custom_get_url(self, assignment, user)
        if self.view_name == "WRITEME!" or self.view_name == "":
            return "#"
        url = reverse(self.view_name, kwargs={"pk": assignment.id})
        if self.querystring_params is not None:
            url += "?"
            url += urllib.parse.urlencode(self.querystring_params)
        return url

    def is_available(self, assignment: "ReviewAssignment", user: Account, tag: str) -> bool:
        """
        Check if the action is available for the user on the given Review assignment.

        :param assignment: the review assignment to check
        :type assignment: ReviewAssignment
        :param user: the current user to check for availability
        :type user: Account
        :param tag: tag (currently unused because not required by the designs) to filter actions in different contexts
        :type tag: str
        :return: True if the action is available
        :rtype: bool
        """
        return self._has_permission(assignment, user) and self._condition_is_met(assignment, user)

    def _condition_is_met(self, assignment: "ReviewAssignment", user: Account) -> bool:
        """
        Check if the review assignment meets the condition checked by :py:attr:`condition` callable.

        It's not meant to check user permissions (see :py:meth:`_has_permission`).

        If :py:attr:`condition` is not set, it defaults to True.

        :param assignment: the review assignment to check
        :type assignment: ReviewAssignment
        :param user: the current user used to match the conditions critera
        :type user: Account
        :return: True if the condition is met
        :rtype: bool
        """
        if self.condition is None:
            return True
        return self.condition(assignment, user)

    def _has_permission(self, assignment: "ReviewAssignment", user: Account) -> bool:
        """
        Check if the user has permission to run this action according to the current status of the article.

        If :py:attr:`permission` is not set, it defaults to True.

        :param assignment: the review assignment to check
        :type assignment: ReviewAssignment
        :param user: the current user to check for permissions
        :type user: Account
        :return: True if the user has permission to run this action
        :rtype: bool
        """
        if self.permission is None and self.assignment_permission is None:
            return True
        if self.assignment_permission:
            return self.assignment_permission(assignment, user)
        else:
            return self.permission(assignment.article.articleworkflow, user)


# Actions organized by states
class BaseState:
    article_actions = (
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="assign eo",
            label="Assign / Reassign EO in charge",
            view_name="wjs_assign_eo",
            is_modal=True,
        ),
        ArticleAction(
            permission=permissions.is_article_author_or_owner,
            name="Withdraw manuscript",
            label="Withdraw manuscript",
            view_name="wjs_author_withdraw_preprint",
            condition=conditions.can_withdraw_preprint,
        ),
    )
    article_buttons = (
        ArticleButton(
            name="add note",
            tooltip="Add a personale node",
            label='Add a note <i class="bi bi-pencil"></i>',
            view_name="wjs_message_note",
            button_class="btn-outline-primary",
        ),
        ArticleButton(
            name="write message",
            tooltip="Send message to a user involved in the article",
            label='Write a message <i class="bi bi-chat-square-text"></i>',
            view_name="wjs_message_write",
        ),
        ArticleButton(
            permission=permissions.is_article_supervisor,
            name="check message",
            tooltip="Send message to a user involved in the article",
            label='Check reminders plan <i class="bi bi-chat-square-text"></i>',
            view_name="wjs_article_reminders",
        ),
        ArticleButton(
            permission=permissions.has_eo_role_by_article,
            name="check attention conditions",
            tooltip="See all the attention conditions of this paper, per user",
            label='Check attention conditions <i class="bi bi-exclamation-diamond"></i>',
            view_name="wjs-article-attention-conditions",
        ),
        ArticleButton(
            permission=permissions.has_eo_role_by_article,
            name="article manager",
            tooltip="Go to Janeway's Manager",
            label="Manage",
            view_name="manage_archive_article",
            target="_blank",
            custom_get_url=get_article_pk_url,
        ),
        ArticleButton(
            permission=permissions.has_eo_role_by_article,
            name="django admin",
            tooltip="Go to Django admin interface",
            label="Admin",
            view_name="admin:submission_article_change",
            target="_blank",
            custom_get_url=get_article_pk_url,
        ),
        ArticleButton(
            permission=permissions.has_eo_role_by_article,
            name="open issue",
            tooltip="Open Issue",
            label='Open Issue <i class="bi bi-box-arrow-up-right"></i>',
            view_name="custom",
            target="_blank",
            custom_get_url=lambda action, workflow, user: get_article_issue_tracker_url(workflow, repo="wjs-help"),
        ),
    )
    review_assignment_actions = (
        ReviewAssignmentAction(
            assignment_permission=permissions.is_assignment_reviewer_only,
            condition=conditions.review_done,
            name="read review",
            label="Read Review",
            view_name="",
            custom_get_url=get_review_url,
        ),
        ReviewAssignmentAction(
            permission=permissions.is_article_manager,
            condition=conditions.review_done,
            name="read review",
            label="Read Review",
            view_name="",
            custom_get_url=get_review_url,
        ),
    )

    @classmethod
    def get_state_class(cls, workflow: ArticleWorkflow) -> Type["BaseState"]:
        return globals()[workflow.state]

    @classmethod
    def get_action_by_name(cls, name: str) -> Optional[ArticleAction]:
        for action in cls.article_actions:
            if action.name == name:
                return action
        return None

    @classmethod
    def article_requires_attention(cls, *, article, user):
        """Return the highest-priority active AC message for (article, user).

        Delegates to the materialized AttentionCondition table. EO users see
        also some ACs of the EO system user (see AttentionConditionQuerySet.visible_to).
        Returns empty string if no active AC exists.
        """
        from .models import AttentionCondition

        ac = (
            AttentionCondition.objects.active()
            .filter(article=article)
            .visible_to(user, article)
            .order_by("priority", "created_at")
            .first()
        )
        return ac.message if ac else ""

    @classmethod
    def article_requires_eo_attention(cls, article, user=None):
        """Return the highest-priority active AC for EO users on the article.

        If *user* is provided, returns ACs for that specific user only.
        Otherwise returns ACs for all EO users (first match by priority).
        """
        from .models import AttentionCondition

        qs = AttentionCondition.objects.active().filter(article=article)
        if user is not None:
            qs = qs.visible_to(user, article)

        ac = qs.order_by("priority", "created_at").first()
        return ac.message if ac else ""


class EditorToBeSelected(BaseState):
    """Editor to be selected."""

    article_actions = BaseState.article_actions + (
        ArticleAction(
            permission=permissions.is_article_supervisor,
            name="select editor",
            label="Select new Editor",
            view_name="wjs_assign_editor",
        ),
    )


class EditorSelected(BaseState):
    """Editor selected"""

    article_actions = (
        ArticleAction(
            permission=permissions.is_article_editor,
            name="assigns reviewer",
            label="Select/confirm a reviewer",
            view_name="wjs_select_reviewer",
        ),
        ArticleAction(
            condition=conditions.user_can_be_assigned_as_reviewer,
            permission=permissions.is_article_editor,
            name="assigns self as reviewer",
            label="I will review",
            tooltip="Assign myself as reviewer",
            view_name="wjs_editor_assigns_themselves_as_reviewer",
            is_modal=True,
        ),
        ArticleAction(
            permission=permissions.is_article_supervisor,
            name="select editor",
            label="Select new Editor",
            view_name="wjs_assign_editor",
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            name="declines assignment",
            label="Decline Assignment",
            view_name="wjs_unassign_assignment",
            is_modal=True,
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            name="accepts",
            label="Accept",
            view_name="wjs_article_decision",
            querystring_params={"decision": "accept"},
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            name="rejects",
            label="Reject",
            view_name="wjs_article_decision",
            querystring_params={"decision": "reject"},
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            name="deems not suitable",
            label="Not suitable for this journal",
            view_name="wjs_article_decision",
            querystring_params={"decision": "not_suitable"},
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            name="request major revision",
            label="Request Major revision",
            view_name="wjs_article_decision",
            querystring_params={"decision": ArticleWorkflow.Decisions.MAJOR_REVISION},
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            name="request minor revision",
            label="Request Minor revision",
            view_name="wjs_article_decision",
            querystring_params={"decision": ArticleWorkflow.Decisions.MINOR_REVISION},
        ),
        ArticleAction(
            permission=permissions.is_article_editor,
            condition=conditions.no_tech_revision_request,
            name="request technical revision",
            label="Allow metadata change",
            view_name="wjs_article_decision",
            querystring_params={"decision": ArticleWorkflow.Decisions.TECHNICAL_REVISION},
        ),
    ) + BaseState.article_actions

    review_assignment_actions = BaseState.review_assignment_actions + (
        ReviewAssignmentAction(
            assignment_permission=permissions.is_assignment_reviewer,
            condition=conditions.review_not_accepted,
            name="accept / decline",
            label="Accept / Decline",
            view_name="",
            custom_get_url=get_review_url,
        ),
        ReviewAssignmentAction(
            assignment_permission=permissions.is_assignment_reviewer,
            condition=conditions.review_not_done,
            name="upload review",
            label="Upload review",
            view_name="",
            custom_get_url=get_review_url,
        ),
        ReviewAssignmentAction(
            assignment_permission=permissions.is_assignment_reviewer,
            condition=conditions.review_accepted_not_completed,
            name="postpone reviewer due date",
            label="Change due date",
            view_name="wjs_postpone_reviewer_due_date_by_reviewer",
            is_modal=True,
        ),
        ReviewAssignmentAction(
            permission=permissions.is_article_editor_or_eo,
            condition=conditions.review_not_done_and_user_not_reviewer,
            name="postpone reviewer due date",
            label="Change due date",
            view_name="wjs_postpone_reviewer_due_date",
            is_modal=True,
        ),
        ReviewAssignmentAction(
            assignment_permission=permissions.is_assignment_reviewer,
            condition=conditions.review_accepted_not_completed,
            name="decline review",
            label="Decline Review",
            view_name="wjs_reviewer_decline_review",
            is_modal=True,
        ),
        ReviewAssignmentAction(
            permission=permissions.is_article_editor_or_eo,
            condition=conditions.review_not_done,
            name="disable reminders",
            label="Disable reminders",
            view_name="wjs_reminders_per_assignment",
        ),
        ReviewAssignmentAction(
            assignment_permission=permissions.is_assignment_pure_editor_or_eo,
            condition=conditions.review_not_done,
            name="editor deselect reviewer",
            label="Deselect reviewer",
            view_name="wjs_deselect_reviewer",
        ),
        ReviewAssignmentAction(
            assignment_permission=permissions.can_see_reviewer_name,
            condition=conditions.review_not_done,
            name="set visibility",
            label='Set visibility rights <i class="bi bi-sliders"></i>',
            view_name="wjs_assign_permission",
            custom_get_url=get_reviewer_permission_edit_url,
            button_class="btn-outline-secondary",
        ),
    )


class Submitted(BaseState):
    """Submitted"""


class Withdrawn(BaseState):
    """Withdrawn"""


class IncompleteSubmission(BaseState):
    """Incomplete submission"""

    article_actions = (
        ArticleAction(
            permission=permissions.is_article_author_or_owner,
            name="resume incomplete submission",
            label="Resume incomplete submission",
            view_name="wjs_submission_continue",  # unused, kept for compatibility
            custom_get_url=get_resume_submission_url,
        ),
    ) + BaseState.article_actions


class NotSuitable(BaseState):
    """Not suitable"""


class PaperHasEditorReport(BaseState):
    """Paper has editor report"""


class Accepted(BaseState):
    """Accepted"""

    article_actions = (
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="eo confirms production ready",
            label="Confirm production readiness",
            view_name="wjs_eo_confirm_production_ready",
            is_post=True,
        ),
    ) + BaseState.article_actions


class ToBeRevised(BaseState):
    """To be revised"""

    article_actions = (
        ArticleAction(
            condition=conditions.pending_revision_request,
            permission=permissions.is_article_editor,
            name="postpone author revision deadline",
            label="Change revision due date",
            view_name="wjs_postpone_revision_request",
            custom_get_url=get_url_with_last_editor_revision_request_pk,
            is_modal=True,
        ),
        ArticleAction(
            condition=conditions.pending_edit_metadata_request,
            permission=permissions.is_article_editor,
            name="postpone author edit metadata deadline",
            label="Change update metadata due date",
            view_name="wjs_postpone_revision_request",
            custom_get_url=get_url_with_last_editor_revision_request_pk,
            is_modal=True,
        ),
        ArticleAction(
            condition=conditions.pending_revision_request,
            permission=permissions.is_article_author,
            name="submits new version",
            label="Submit revision",
            view_name="wjs_submission_revision_full",  # unused, kept for compatibility
            custom_get_url=get_do_revision_url,
        ),
        ArticleAction(
            condition=conditions.pending_revision_request,
            permission=permissions.is_article_author,
            name="confirms previous manuscript",
            label="Confirm previous version",
            view_name="wjs_submission_revision_confirm",  # unused, kept for compatibility
            custom_get_url=get_confirm_version_url,
        ),
        ArticleAction(
            condition=conditions.pending_edit_metadata_request,
            permission=permissions.is_article_author,
            name="edit metadata",
            label="Update metadata",
            view_name="wjs_submission_revision_metadata",  # unused, kept for compatibility
            custom_get_url=get_edit_metadata_revision_url,
        ),
    ) + BaseState.article_actions


class Rejected(BaseState):
    """Rejected"""

    article_actions = (
        ArticleAction(
            permission=conditions.is_appeal_available,
            name="admin opens an appeal",
            label="Open Appeal",
            view_name="wjs_open_appeal",
            is_modal=True,
        ),
    ) + BaseState.article_actions


class UnderAppeal(BaseState):
    """Under appeal after rejection"""

    article_actions = (
        ArticleAction(
            permission=permissions.is_article_author,
            name="author submits appeal",
            label="Submit revision",
            view_name="wjs_submission_revision_full",  # unused, kept for compatibility
            custom_get_url=get_do_revision_url,
        ),
        ArticleAction(
            condition=conditions.pending_revision_request,
            permission=permissions.is_article_author,
            name="confirms previous manuscript",
            label="Confirm previous version",
            view_name="wjs_submission_revision_confirm",  # unused, kept for compatibility
            custom_get_url=get_confirm_version_url,
        ),
    ) + BaseState.article_actions


def _get_release_held_submission_url(mode: str) -> Callable:
    """Return a ``custom_get_url`` callable for the release action in the given mode (wjs/specs#3186)."""

    def get_url(action: "ArticleAction", workflow: "ArticleWorkflow", user: Account) -> str:
        return reverse("wjs_release_held_submission", kwargs={"pk": workflow.id, "mode": mode})

    return get_url


class PaperMightHaveIssues(BaseState):
    """Paper might have issues.

    This state is for paper blocked by some automatic check between submission and assignment.

    It's EO task to decide how to handle them (assigning either automatically or manually to an
    editor, or block as not suitable).

    Example usage: block of IoP papers on first submission
    "Requires resubmission" is not offered: its flow for held papers is not defined yet (wjs/specs#3389).
    """

    article_actions = (
        ArticleAction(
            permission=permissions.has_admin_or_any_director_role_by_article,
            name="release held submission auto",
            label="Release – assign editor automatically",
            custom_get_url=_get_release_held_submission_url("auto"),
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.has_admin_or_any_director_role_by_article,
            name="release held submission manual",
            label="Release – select editor manually",
            custom_get_url=_get_release_held_submission_url("manual"),
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.has_admin_role_by_article,
            name="deems not suitable",
            label="Mark as not suitable",
            view_name="wjs_article_admin_decision",
            querystring_params={"decision": ArticleWorkflow.Decisions.NOT_SUITABLE},
        ),
    ) + BaseState.article_actions


class ReadyForTypesetter(BaseState):
    """
    Ready for typesetter
    """

    article_actions = (
        ArticleAction(
            permission=permissions.has_typesetter_role_by_article,
            name="typ takes in charge",
            label="Take in charge",
            view_name="wjs_typ_take_in_charge",
            is_post=True,
        ),
        PUBLISHER_CONFIRMED_ACTION,
        RESEND_PRODUCTION_ZIP_ACTION,
    ) + BaseState.article_actions
    article_buttons = (
        ArticleButton(
            permission=permissions.is_article_typesetter,
            name="open rogna",
            tooltip="Open Rogna",
            label='Open Rogna <i class="bi bi-box-arrow-up-right"></i>',
            target="_blank",
            custom_get_url=lambda action, workflow, user: get_article_issue_tracker_url(workflow, repo="rogne"),
        ),
    ) + BaseState.article_buttons


class TypesetterSelected(BaseState):
    """
    Typesetter selected
    """

    article_actions = (
        ArticleAction(
            permission=permissions.is_article_typesetter,
            name="uploads sources",  # this pairs with the one above ⮵
            label="Upload typeset preprint",
            view_name="wjs_typesetter_upload_files",
            custom_get_url=get_url_with_typesetting_assignment_pk,
            disabled=galley_generation_in_progress,
            is_modal=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter_or_eo,
            name="CRUD attachments",
            label="Manage supplementary material",
            view_name="wjs_article_esm_files",
            is_modal=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter,
            name="toggle paper non-publishable flag",
            label="Mark Unpublishable",
            view_name="wjs_toggle_publishable",
            custom_get_label=get_publishable_label,
            custom_get_confirm=get_publishable_confirm_text,
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter,
            name="Send for proofreading",
            label="Send for proofreading",
            view_name="wjs_ready_for_proofreading",
            custom_get_url=get_url_with_typesetting_assignment_pk,
            disabled=galley_generation_in_progress,
            confirm=_("Send typeset paper to author for proofreading?"),
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter,
            name="Open Gitlab issue",
            label="Open Gitlab issue",
            view_name="WRITEME!",
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter_and_paper_can_go_rfp,
            name="typesetter_deems_paper_ready_for_publication",
            label="Paper is ready for publication",
            view_name="wjs_review_rfp",
            disabled=cannot_be_set_rfp_or_galleys_not_present,
            confirm=_("Are you sure you want to set the paper ready for publication?"),
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter_or_eo,
            name="draft_article_page",
            label="View HTML",
            view_name="wjs_draft_article_page",
        ),
        ArticleAction(
            permission=permissions.is_article_author,
            name="author_add_extra_information",
            label="Send short description and image for social media",
            view_name="wjs_article_additional_info",
            condition=conditions.needs_article_data_for_social_media_without_translation,
        ),
        ArticleAction(
            permission=permissions.is_article_author,
            name="author_add_extra_information",
            label="Send translations and info for social media",
            view_name="wjs_article_translate_info",
            condition=conditions.needs_article_data_for_social_media_and_translations,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter_or_eo,
            name="sync tex and db",
            label="Sync TeX and DB",
            view_name="wjs_sync_tex_db",
        ),
        PUBLISHER_CONFIRMED_ACTION,
        RESEND_PRODUCTION_ZIP_ACTION,
    ) + BaseState.article_actions
    article_buttons = (
        ArticleButton(
            permission=permissions.is_article_typesetter,
            name="write author",
            tooltip="Write to author",
            label='Write to author <i class="bi bi-chat-square-text"></i>',
            view_name="wjs_message_write_to_auwm",
        ),
        ArticleButton(
            permission=permissions.is_article_author,
            name="write typesetter",
            tooltip="Write to typesetter",
            label='Write to typesetter <i class="bi bi-chat-square-text"></i>',
            view_name="wjs_message_write_to_typ",
        ),
        ArticleButton(
            permission=permissions.is_article_typesetter,
            name="open rogna",
            tooltip="Open Rogna",
            label='Open Rogna <i class="bi bi-box-arrow-up-right"></i>',
            target="_blank",
            custom_get_url=lambda action, workflow, user: get_article_issue_tracker_url(workflow, repo="rogne"),
        ),
    ) + BaseState.article_buttons
    review_assignment_actions = BaseState.review_assignment_actions + (
        ReviewAssignmentAction(
            permission=permissions.is_article_manager,
            condition=conditions.review_done,
            name="read review",
            label="Read Review",
            view_name="",
            custom_get_url=get_review_url,
        ),
    )


class Proofreading(BaseState):
    """
    Proofreading.

    In this state, the author to review the typesetted galleys and
    send corrections back to the typesetter.
    """

    article_actions = (
        ArticleAction(
            permission=permissions.is_article_author,
            name="author_sends_corrections",
            label="Send corrections/reply to queries",
            view_name="wjs_list_annotated_files",
            custom_get_url=get_url_with_galleyproofing_pk,
        ),
        ArticleAction(
            permission=permissions.is_article_author,
            name="author_add_extra_information",
            label="Send short description and image for social media",
            view_name="wjs_article_additional_info",
            condition=conditions.needs_article_data_for_social_media_without_translation,
        ),
        ArticleAction(
            permission=permissions.is_article_author,
            name="author_add_extra_information",
            label="Send translations and info for social media",
            view_name="wjs_article_translate_info",
            condition=conditions.needs_article_data_for_social_media_and_translations,
        ),
        ArticleAction(
            permission=permissions.is_article_author_and_paper_can_go_rfp,
            name="author_deems_paper_ready_for_publication",
            label="Paper is ready for publication",
            view_name="wjs_review_rfp",
            condition=can_be_set_rfp_wrapper,
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter,
            name="toggle paper non-publishable flag",
            label="Mark Unpublishable",
            view_name="wjs_toggle_publishable",
            custom_get_label=get_publishable_label,
            custom_get_confirm=get_publishable_confirm_text,
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.is_article_typesetter_or_eo,
            name="draft_article_page",
            label="View HTML",
            view_name="wjs_draft_article_page",
        ),
        PUBLISHER_CONFIRMED_ACTION,
        RESEND_PRODUCTION_ZIP_ACTION,
    ) + BaseState.article_actions
    article_buttons = (
        ArticleButton(
            permission=permissions.is_article_typesetter,
            name="write author",
            tooltip="Write to author",
            label='Write to author <i class="bi bi-chat-square-text"></i>',
            view_name="wjs_message_write_to_auwm",
        ),
        ArticleButton(
            permission=permissions.is_article_author,
            name="write typesetter",
            tooltip="Write to typesetter",
            label='Write to typesetter <i class="bi bi-chat-square-text"></i>',
            view_name="wjs_message_write_to_typ",
        ),
        ArticleButton(
            permission=permissions.is_article_typesetter,
            name="open rogna",
            tooltip="Open Rogna",
            label='Open Rogna <i class="bi bi-box-arrow-up-right"></i>',
            target="_blank",
            custom_get_url=lambda action, workflow, user: get_article_issue_tracker_url(workflow, repo="rogne"),
        ),
    ) + BaseState.article_buttons


class ReadyForPublication(BaseState):
    """
    Ready for publication
    """

    article_actions = (
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="begin publication",
            label="Publish",
            tooltip="Begin the publication process",
            view_name="wjs_review_begin_publication",
            disabled=publisher_confirmation_missing,
            disabled_cause=(
                "Waiting for the publisher confirmation: "
                'use the "Publisher confirmed paper is publishable" action first.'
            ),
            confirm=_("Are you sure you want to start the publication process?"),
            is_post=True,
        ),
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="simulate pubid",
            label="Simulate pubid",
            tooltip="Show the pubid and how-to-cite that the paper would get if published now (nothing is saved)",
            view_name="wjs-simulate-pubid",
            is_modal=True,
        ),
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="Send paper back to Typesetter",
            label="Send paper back to Typesetter",
            tooltip="Ask the typesetter for some changes...",
            view_name="wjs_send_back_to_typ",
        ),
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="sync tex and db",
            label="Sync TeX and DB",
            view_name="wjs_sync_tex_db",
        ),
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="draft_article_page",
            label="View HTML",
            view_name="wjs_draft_article_page",
        ),
        PUBLISHER_CONFIRMED_ACTION,
    ) + BaseState.article_actions


class PublicationInProgress(BaseState):
    """
    Publication in progress
    """

    article_actions = (
        ArticleAction(
            permission=permissions.has_eo_role_by_article,
            name="finish publication",
            label="Finish publication",
            tooltip="Retry the publication process",
            view_name="wjs_review_finish_publication",
            confirm=_("Are you sure you want to retry the publication process?"),
            is_post=True,
        ),
    ) + BaseState.article_actions


class SendToEditorForCheck(BaseState):
    """
    Send to editor for check
    """


class Published(BaseState):
    """Published"""

    article_actions = (
        ArticleAction(
            permission=permissions.is_article_author,
            name="janeway_published_version",
            label="Go to published version",
            view_name="article_view",
            custom_get_url=get_doi_url_by_correction,
        ),
        ArticleAction(
            permission=permissions.is_one_of_the_authors,
            name="submit erratum",
            label="Submit erratum",
            view_name="wjs_correction_start",
            custom_get_url=lambda action, workflow, user: reverse(
                "wjs_correction_start",
                kwargs={"article_id": workflow.article.id, "relationship": "erratum"},
            ),
            condition=conditions.can_add_erratum,
        ),
        ArticleAction(
            permission=permissions.is_one_of_the_authors,
            name="submit addendum",
            label="Submit addendum",
            view_name="wjs_correction_start",
            custom_get_url=lambda action, workflow, user: reverse(
                "wjs_correction_start",
                kwargs={"article_id": workflow.article.id, "relationship": "addendum"},
            ),
            condition=conditions.can_add_addendum,
        ),
    )
    article_buttons = (
        ArticleButton(
            permission=permissions.has_eo_role_by_article,
            name="open pp",
            tooltip="Open PP issue",
            label='Open PP issue <i class="bi bi-box-arrow-up-right"></i>',
            target="_blank",
            custom_get_url=lambda action, workflow, user: get_article_issue_tracker_url(
                workflow, repo="post-production"
            ),
        ),
    ) + BaseState.article_buttons
