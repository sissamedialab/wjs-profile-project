"""WJS Review and related models."""

import dataclasses
import datetime
from typing import TYPE_CHECKING, Optional, Protocol, Union

import html2text
from core import models as core_models
from core.model_utils import JanewayBleachCharField, JanewayBleachField
from core.models import File
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.db import models
from django.db.models import Case, F, QuerySet, When
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.timezone import localtime, make_aware, make_naive
from django.utils.translation import gettext_lazy as _
from django_fsm import GET_STATE, FSMField, transition
from identifiers.models import Identifier
from journal.models import Journal
from model_utils.models import TimeStampedModel
from plugins.wjs_submission.models import RevisionStorage
from review.const import EditorialDecisions
from review.models import (
    EditorAssignment,
    ReviewAssignment,
    ReviewRound,
    RevisionRequest,
)
from submission.models import STAGE_ARCHIVED, STAGE_REJECTED, Article, Section
from typesetting.models import TypesettingAssignment, TypesettingRound
from utils.logger import get_logger
from utils.setting_handler import get_setting

from wjs.jcom_profile.constants import EO_GROUP, SECTIONS_WITH_LETTERED_EID
from wjs.jcom_profile.models import Correspondence, WjsMiniHTMLFormField
from wjs.jcom_profile.utils import render_template

from . import permissions
from .managers import (
    ArticleWorkflowQuerySet,
    AttentionConditionQuerySet,
    AutomaticAssignmentAuditQuerySet,
    PastEditorAssignmentQuerySet,
    WjsEditorAssignmentQuerySet,
    WorkflowReviewAssignmentQuerySet,
)

if TYPE_CHECKING:
    from .custom_types import (
        ReviewAssignmentActionConfiguration,
        ReviewAssignmentAttentionCondition,
        ReviewAssignmentStatus,
    )

logger = get_logger(__name__)

Account = get_user_model()

# The first piece of the DOIs or our journal's papers identifies the journal.
# The first of our self-published systems to acquire a DOI was PoS, so it gets "1"
MEDIALAB_DOI_JOURNAL_NUMBER = {
    "PoS": "1",
    "JCOM": "2",
    "JCOMAL": "3",
}

# The form of the pubid of each family of journals; the placeholders are filled with the journal code (as-is or
# uppercased) and with the values returned by ArticleWorkflow.collect_publication_data().
PUBID_FORMATS = {
    "JCOM": "{code}_{volume}{issue}_{year}_{eid}",  # JCOM_0102_2026_A01
    "JHEP": "{CODE}{issue}({volume}){eid}",  # JHEP01(2026)003
    "JQuant": "{CODE}{volume}({year}){eid}",  # JQUANT1(2026)002001
}

# Starting from this (publication) year, JCAP pubids and eids have the same form as JQuant's.
JCAP_JQUANT_STYLE_SINCE = 2027


class WjsBleachCharField(JanewayBleachCharField):
    """
    An override of JanewayBleachCharField to use our custom form field.
    """

    def formfield(self, *args, **kwargs):
        defaults = {"form_class": WjsMiniHTMLFormField}
        defaults.update(kwargs)
        return super().formfield(*args, **defaults)


def can_be_set_rfp_wrapper(workflow: "ArticleWorkflow", **kwargs) -> bool:
    """Only wraps the method that tests if a article can transition to READY_FOR_PUBLICATION."""
    return workflow.can_be_set_rfp()


def create_director_reminders(workflow):
    """Create reminders for the director."""
    from .reminders.settings import DirectorShouldAssignEditorReminderManager

    DirectorShouldAssignEditorReminderManager(
        article=workflow.article,
    ).create()


def process_submission(workflow, **kwargs) -> "ArticleWorkflow.ReviewStates":
    """
    Verify and assign a submitted article to an editor.
    """
    from .events.handlers import dispatch_checks

    article = workflow.article
    success = dispatch_checks(article)
    if success is True:
        return workflow.ReviewStates.EDITOR_SELECTED
    elif success is False:
        create_director_reminders(workflow)
        return workflow.ReviewStates.EDITOR_TO_BE_SELECTED
    else:
        return workflow.ReviewStates.PAPER_MIGHT_HAVE_ISSUES


def release_held_submission(workflow, **kwargs) -> "ArticleWorkflow.ReviewStates":
    """
    Assign the editor of a submission released after the EO check (wjs/specs#3186).

    Like :py:func:`process_submission`, without the checks: the journal's assignment rule runs; if no editor is found
    the director reminders are created.
    """
    from .events.assignment import dispatch_assignment

    if dispatch_assignment(article=workflow.article):
        return workflow.ReviewStates.EDITOR_SELECTED
    create_director_reminders(workflow)
    return workflow.ReviewStates.EDITOR_TO_BE_SELECTED


class Version(Protocol):
    round: ReviewRound | TypesettingRound  # noqa
    started_on: Optional[timezone.datetime]
    number: int


@dataclasses.dataclass
class AuthorCoverLetter:
    """
    Represent the cover letter from an author.

    This can be either some text or a file or both.
    These info are saved in different models. See :py:class:`ReviewVersion`.
    """

    text: str
    """
    The text provided by the author as a cover letter.
    """
    file: File | None
    """
    The file provided by the author as a cover letter.
    """
    object: Optional[Union["ArticleWorkflow", "EditorRevisionRequest"]] = None  # noqa
    """
    Object storing cover letter data.

    It's mainly used to check permissions.
    """

    @property
    def has_content(self):
        return bool(self.text or self.file)


@dataclasses.dataclass
class ReviewVersion:
    """
    Collects all the elements related to a version of an article.

    Mostly a convenience class to easily access all the elements related to a version of an article and to clarify
    all the involved elements.
    """

    # FIXME: below I have RUF045 (assignment without annotation in dataclass),
    # but if I add the annotation "str", the I have
    # TypeError: non-default argument 'review_round' follows default argument
    label = _("Version")

    review_round: ReviewRound
    """
    review_round is the defining attribute of a version.
    """
    decisions: list["EditorDecision"]
    """
    A version can contain multiple decisions, because we can have multiple technical review for each round, plus the
    decision at the end of the round.
    """
    revision_requests: list["EditorRevisionRequest"]
    """
    A version can contain multiple revision requests, because we can have multiple technical review for each round,
    plus the decision at the end of the round.
    """
    editor_assignment: Optional["WjsEditorAssignment"]
    """
    Each version has an editor assignment, which is the editor in charge of the round.

    In case of editor changes, we can retrieve past assignments by using :py:attr:`review_round` attribute, as it's not
    likely, we dont' have to store them in the version from the beginning.
    """
    review_assignments: list["WorkflowReviewAssignment"]
    """
    All review assignment for the round.

    While they can be retrieved from the round, it's useful to have them here for quick access.
    """
    latest: bool = False
    """
    Flag to mark the latest version of the article.
    """

    @property
    def round(self) -> ReviewRound:  # noqa: A003
        return self.review_round

    @property
    def started_on(self) -> Optional[timezone.datetime]:
        return self.review_round.date_started

    @property
    def number(self) -> int:
        return self.review_round.round_number

    def assignments_by_stage(self) -> dict["ReviewAssignmentStatus", list["WorkflowReviewAssignment"]]:
        """Group the review assignment of the version by status."""

        from .custom_types import ReviewAssignmentStatus

        stack = {ReviewAssignmentStatus(code=status): [] for status in WorkflowReviewAssignment.statuses.values()}
        for assignment in self.review_assignments:
            stack[assignment.status].append(assignment)
        return stack

    @property
    def cover_letter(self) -> AuthorCoverLetter:
        """Return the author's cover letter.

        If this is the first review version (or current review round is not set),
        the cover letter is taken from the Article, otherwise it's taken from the (Editor)RevisionRequest
        of the round before the current one.

        If the user has no visibility on current review round and we are not in the first round, an empty cover letter
        object is returned.
        """
        if self.previous_round_revision:
            return AuthorCoverLetter(
                text=self.previous_round_revision.author_note,
                file=self.previous_round_revision.cover_letter_file,
                object=self.previous_round_revision,
            )
        # Please note that the "-1" below indicates a "fake" first version
        # for a paper that has not yet got a review-round
        # (see the end of ArticleWorkflow.get_review_versions()).
        elif self.number in {1, -1}:
            return AuthorCoverLetter(
                text=self.review_round.article.comments_editor,
                file=self.review_round.article.submission_data.cover_letter_file,
                object=self.review_round.article.articleworkflow,
            )
        else:
            logger.error(
                f"Unexpected revision state for {self.review_round.article.id}:"
                " no previous round, but not first round either!",
            )
            return AuthorCoverLetter(
                text="",
                file=None,
                object=None,
            )

    @property
    def file_container(self) -> Optional[Union[Article, "EditorRevisionRequest"]]:
        """
        Return the file container for the version.

        The file container is the object that contains the files and notes upon which the current revision round has
        been evaluated.

        If the user has no visibility on current review round we return the article if we are on the first review round
        or on the latest version: in this case we want current files in any case.
        """
        # ERR-1 tracks files of V-1, but latest version does not have associated ERR
        if self.current_round_revision:
            return self.current_round_revision
        elif self.number == 1 or self.latest:
            return self.review_round.article

    def _get_revision_by_round(self, number: int) -> Optional["EditorRevisionRequest"]:
        if self.revision_requests and number:
            requests = [
                request
                for request in self.revision_requests
                if request.review_round.round_number == number
                and request.type
                in {
                    ArticleWorkflow.Decisions.MAJOR_REVISION.value,
                    ArticleWorkflow.Decisions.MINOR_REVISION.value,
                    ArticleWorkflow.Decisions.OPEN_APPEAL.value,
                }
            ]
            return requests[0] if requests else None
        return None

    @cached_property
    def previous_round_revision(self) -> Optional["EditorRevisionRequest"]:
        """
        Return the revision request for the previous round of the version.

        We need the previous revision request as it's the one that contains the files and notes upon which
        the current revision round is being evaluated.

        The previous round revision requests are filtered by type as Major and Minor revision requests are the "final"
        ones, there cannot be technical reviews after one of those and we assume only one of them is present.
        """
        return self._get_revision_by_round(self.number - 1)

    @cached_property
    def current_round_revision(self) -> Optional["EditorRevisionRequest"]:
        """
        Return the revision request for the current round.

        The current round revision requests are filtered by type as Major and Minor revision requests are the "final"
        ones, there cannot be technical reviews after one of those and we assume only one of them is present.
        """
        return self._get_revision_by_round(self.number)

    def final_decision(self) -> Optional["EditorDecision"]:
        """
        Return the final decision of the version.

        The final decision is the one that closes the review round an either terminate the whole review process or
        pass the article back to the author for actions.
        """
        if self.decisions:
            decisions = [
                decision
                for decision in self.decisions
                if decision.decision
                not in {
                    ArticleWorkflow.Decisions.TECHNICAL_REVISION.value,
                    ArticleWorkflow.Decisions.OPEN_APPEAL.value,
                }
            ]
            return decisions[0] if decisions else None
        return None


@dataclasses.dataclass
class TypesettingVersion:
    """
    Collects all the elements related to a typesetting version of an article.

    Mostly a convenience class to easily access all the elements related to a version of an article and to clarify
    all the involved elements.
    """

    label = _("Production version")

    typesetting_round: TypesettingRound
    """
    typesetting_round is the defining attribute of a version.
    """
    assignment: TypesettingAssignment
    """
    Assignment linked to the version
    """
    latest: bool = False
    """
    Flag to mark the latest version of the article.
    """

    @property
    def round(self) -> TypesettingRound:  # noqa: A003
        return self.typesetting_round

    @property
    def started_on(self) -> Optional[timezone.datetime]:
        return self.typesetting_round.date_created

    @property
    def number(self) -> int:
        return self.typesetting_round.round_number

    @property
    def galleyproofing(self):
        return self.typesetting_round.galleyproofing_set.first()

    @property
    def has_proofing_files(self) -> bool:
        if self.galleyproofing:
            return self.galleyproofing.proofed_files.exists() or self.galleyproofing.annotated_files.exists()
        return False

    @property
    def has_proofing_files_or_notes(self) -> bool:
        if self.galleyproofing:
            return (
                self.galleyproofing.notes
                or self.galleyproofing.proofed_files.exists()
                or self.galleyproofing.annotated_files.exists()
            )
        return False

    @property
    def has_typesetter_files(self) -> bool:
        return self.assignment.files_to_typeset.exists()


class ArticleWorkflow(TimeStampedModel):
    class ReviewStates(models.TextChoices):
        EDITOR_TO_BE_SELECTED = "EditorToBeSelected", _("Editor to be selected")
        EDITOR_SELECTED = "EditorSelected", _("Editor selected")
        SUBMITTED = "Submitted", _("Submitted")
        TO_BE_REVISED = "ToBeRevised", _("To be revised")
        WITHDRAWN = "Withdrawn", _("Withdrawn")
        REJECTED = "Rejected", _("Rejected")
        INCOMPLETE_SUBMISSION = "IncompleteSubmission", _("Incomplete submission")
        NOT_SUITABLE = "NotSuitable", _("Not suitable")
        PAPER_HAS_EDITOR_REPORT = "PaperHasEditorReport", _("Paper has editor report")
        ACCEPTED = "Accepted", _("Accepted")
        TYPESETTER_SELECTED = "TypesetterSelected", _("Typesetter selected")
        PAPER_MIGHT_HAVE_ISSUES = "PaperMightHaveIssues", _("Paper might have issues")
        PROOFREADING = "Proofreading", _("Proofreading")
        READY_FOR_TYPESETTER = "ReadyForTypesetter", _("Ready for typesetter")
        PUBLISHED = "Published", _("Published")
        READY_FOR_PUBLICATION = "ReadyForPublication", _("Ready for publication")
        SEND_TO_EDITOR_FOR_CHECK = "SendToEditorForCheck", _("Send to editor for check")
        PUBLICATION_IN_PROGRESS = "PublicationInProgress", _("Publication in progress")
        UNDER_APPEAL = "UnderAppeal", _("Under appeal")

    class Decisions(models.TextChoices):
        """Decisions that can be made by the editor."""

        __empty__ = _("Select one decision")

        ACCEPT = "accept", _("Accept")
        REJECT = "reject", _("Reject")
        MINOR_REVISION = EditorialDecisions.MINOR_REVISIONS.value, _("Minor revision")
        MAJOR_REVISION = EditorialDecisions.MAJOR_REVISIONS.value, _("Major revision")
        TECHNICAL_REVISION = EditorialDecisions.TECHNICAL_REVISIONS.value, _("Change Metadata")
        NOT_SUITABLE = "not_suitable", _("Not suitable")
        REQUIRES_RESUBMISSION = "requires_resubmission", _("Requires resubmission")
        OPEN_APPEAL = EditorialDecisions.OPEN_APPEAL.value, _("Open appeal")

        @classmethod
        def decision_choices(cls):
            return [
                choice
                for choice in cls.choices
                if choice[0] not in [cls.REQUIRES_RESUBMISSION.value, cls.OPEN_APPEAL.value]
            ]

    class GalleysStatus(models.IntegerChoices):
        NOT_TESTED = 1, _("Galleys not tested")
        TEST_FAILED = 2, _("Galleys generation failed")
        TEST_SUCCEEDED = 3, _("Galleys generation succeeded")

    class ReviewComputedStates(models.TextChoices):
        REQUESTED_MINOR_REVISION = "requested_minor_revisions", _("Requested Minor revision")
        REQUESTED_MAJOR_REVISION = "requested_major_revisions", _("Requested Major revision")
        REQUESTED_TECHNICAL_REVISION = "requested_tech_revisions", _("Requested Metadata change")
        WAITING_FOR_DECISION = "waiting_for_decision", _("Waiting for decision")
        IN_REVIEW = "in_review", _("In review")
        RESUBMITTED_MINOR_REVISION = "resubmitted_minor_revisions", _("Resubmitted Minor revision")
        RESUBMITTED_MAJOR_REVISION = "resubmitted_major_revisions", _("Resubmitted Major revision")
        RESUBMITTED_OPEN_APPEAL = "resubmitted_open_appeal", _("Resubmitted Appeal")
        RESUBMITTED_TECHNICAL_REVISION = "resubmitted_tech_revisions", _("Resubmitted Metadata change")
        ASSIGNED_TO_EDITOR = "assigned_to_editor", _("Assigned to Editor")
        TAKEN_IN_CHARGE = "taken_in_charge", _("Taken in charge")
        BACK_TO_TYPESETTER = "back_to_typesetter", _("Back to typesetter")

    article = models.OneToOneField("submission.Article", verbose_name=_("Article"), on_delete=models.CASCADE)
    # author start submission of paper
    state = FSMField(default=ReviewStates.INCOMPLETE_SUBMISSION, choices=ReviewStates.choices, verbose_name=_("State"))
    eo_in_charge = models.ForeignKey(
        Account,
        verbose_name=_("EO in charge"),
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        limit_choices_to={"groups__name": EO_GROUP},
    )
    # Here we store ESM files when then first typesetting assignment is created
    # This allows us to keep an history of the ESM between acceptance and production
    supplementary_files_at_acceptance = models.ManyToManyField(
        "core.SupplementaryFile",
        null=True,
        blank=True,
        related_name="+",
    )

    publication_galleys_source_file = models.ForeignKey(
        "core.File",
        verbose_name=_("Source file of the published galleys, prepared by the system from the last TA source files"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    # production flags
    production_flag_no_queries = models.BooleanField(
        default=False, verbose_name=_("The latest typesetted files contain no queries for the author")
    )
    production_flag_galleys_ok = models.IntegerField(
        choices=GalleysStatus.choices,
        default=GalleysStatus.NOT_TESTED,
        null=False,
        blank=True,
        verbose_name=_("The status of the latest galleys"),
    )
    production_flag_no_checks_needed = models.BooleanField(
        default=False, verbose_name=_("No special check is required on the latest typesetted files")
    )
    production_flag_iop_ready = models.BooleanField(
        default=False,
        verbose_name=_("The publisher confirmed that the paper can be published"),
    )

    latest_state_change = models.DateTimeField(default=timezone.now, null=True, blank=True)
    latex_desc = models.TextField(null=True, blank=True)

    social_media_short_description = models.TextField(_("Short description for social media"), null=True, blank=True)
    last_major_revision = models.DateTimeField(_("Last major revision"), null=True, blank=True)

    objects = ArticleWorkflowQuerySet.as_manager()

    class Meta:
        verbose_name = _("Article workflow")
        verbose_name_plural = _("Article workflows")

    @property
    def legacy_submission(self):
        # very coarse flag, but it's not much important as it's only a temporary solution
        cutoff_date = make_aware(datetime.datetime(2026, 5, 14, 0, 0, 0))
        return self.created < cutoff_date

    @property
    def article_authors(self) -> QuerySet[Account]:
        authors = self.article.author_accounts.all()
        if self.article.correspondence_author:
            authors |= Account.objects.filter(pk=self.article.correspondence_author.pk)
        return authors

    @property
    def article_authors_string(self) -> str:
        authors = []
        correspondence_author = self.article.correspondence_author
        for author in self.article.author_accounts:
            if author == correspondence_author:
                email_address = author.email
                authors.append(f"{author.get_full_name()} ({email_address})")
            else:
                authors.append(f"{author.get_full_name()}")
        authors_string = ", ".join(authors)
        return authors_string

    def __str__(self):
        return self.preprint_id

    @property
    def preprint_id(self):
        return f"{self.article.journal.code}_{self.article_id}"

    @property
    def permission_label(self) -> str:
        return _("Author notes")

    @property
    def url(self):
        """Return the full URL, including domain and scheme."""
        return self.article.journal.site_url(path=self.get_absolute_url())

    def get_absolute_url(self):
        """Return canonical url of the object as per Django convention."""
        return reverse("wjs_article_details", args=[self.pk])

    @cached_property
    def state_value(self) -> Union["ReviewStates", "ReviewComputedStates"]:
        """
        Return the code for the article state.

        The value can be either one of :py:attr:`ReviewComputedStates` or :py:attr:`ReviewStates` depending
         on the states or other factors like the presence of accepted review requests, active reviews, etc.

        While the article is with the typesetter (:py:attr:`ReviewStates.TYPESETTER_SELECTED`), the latest
        typesetting round tells a paper just taken in charge (round 1, or no round at all) from one back to the
        typesetter after the author's corrections or the EO sending it back (round > 1).

        :return: The verbose state label of the article.
        :rtype: Union["ReviewStates", "ReviewComputedStates"
        """
        from .logic import states_when_article_is_considered_working_on

        article = self.article
        if self.state == self.ReviewStates.TYPESETTER_SELECTED:
            latest_round = TypesettingRound.objects.filter(article=article).first()
            if latest_round and latest_round.round_number > 1:
                return self.ReviewComputedStates.BACK_TO_TYPESETTER.value
            return self.ReviewComputedStates.TAKEN_IN_CHARGE.value

        if self.state not in states_when_article_is_considered_working_on:
            return self.state

        waiting_for_revision = article.active_revision_requests().filter(
            editorrevisionrequest__review_round=article.current_review_round_object(),
        )
        completed_revision = article.completed_revision_requests().filter(
            editorrevisionrequest__review_round__round_number=article.current_review_round() - 1,
        )
        submitted_reviews = article.completed_reviews.exclude(decision="withdrawn").filter(
            review_round=article.current_review_round_object(),
        )
        outstanding_reviews = article.active_reviews.filter(
            review_round=article.current_review_round_object(),
        )

        # The order of the following checks is important because the first one that matches will be returned.
        if waiting_for_revision.exists():
            revision = waiting_for_revision.first()
            return self.ReviewComputedStates("requested_" + revision.type).value

        # No pending reviews with at least one submitted review -> Editor must make a decision
        elif not outstanding_reviews.exists() and submitted_reviews.exists():
            return self.ReviewComputedStates.WAITING_FOR_DECISION.value

        # At least one submitted review and one pending reviews (implicit because of the previous clause) ->
        # Article is in review
        elif submitted_reviews.exists():
            return self.ReviewComputedStates.IN_REVIEW.value

        # At least one pending review (and none submitted) -> Article is in review
        elif outstanding_reviews.exists():
            return self.ReviewComputedStates.IN_REVIEW.value

        elif completed_revision.exists():
            # take that last completed revision, because non-last ones could be technical revisions
            revision = completed_revision.last()
            return self.ReviewComputedStates("resubmitted_" + revision.type).value

        else:
            return self.ReviewComputedStates.ASSIGNED_TO_EDITOR.value

    @cached_property
    def state_label(self) -> str:
        """
        Return the verbose state label of the article.

        Label is calculated based on the value of :py:attr:`state_value`.

        :return: label of the state
        :rtype: str
        """
        value = self.state_value
        if value in self.ReviewComputedStates.values:
            return self.ReviewComputedStates(value).label
        if value in self.ReviewStates.values:
            return self.ReviewStates(value).label
        return value

    @property
    def revision_flow_type(self) -> str | None:
        """
        Retrieve the revision flow type from the last completed revision request.

        :return: Revision flow type if available, otherwise None
        :rtype: str | None:
        """
        if self.last_completed_revision_request:
            return self.last_completed_revision_request.revision_flow_type
        return None

    @property
    def revision_flow_label(self) -> str | None:
        """
        Retrieve the display label of the revision flow type for the last completed revision request.

        :return: Display label of the revision flow type, or None if no revision request is completed.
        :rtype: str | None
        """
        if self.last_completed_revision_request:
            return self.last_completed_revision_request.get_revision_flow_type_display()
        return None

    @cached_property
    def last_completed_revision_request(self):
        """
        Retrieve the most recent completed editor revision request for the associated article.

        :return: The most recent completed EditorRevisionRequest instance or None
                 if no completed request exists.
        :rtype: EditorRevisionRequest | None
        :raises EditorRevisionRequest.DoesNotExist: Raised when no completed
                                                     revision request is found.
        """
        try:
            return EditorRevisionRequest.objects.filter(
                article=self.article,
                date_completed__isnull=False,
            ).latest("date_completed")
        except EditorRevisionRequest.DoesNotExist:
            return None

    def pending_revision_request(self):
        """
        Retrieve a pending revision request for the associated article.

        :return: An instance of EditorRevisionRequest if found, or None if no
                 pending request exists.
        :rtype: EditorRevisionRequest or None
        :raises EditorRevisionRequest.DoesNotExist: If the requested object
                does not exist in the database.
        """
        try:
            return EditorRevisionRequest.objects.get(
                article=self.article,
                date_completed__isnull=True,
            )
        except EditorRevisionRequest.DoesNotExist:
            return None

    def get_latest_typesetting_assignment(self, *, only_completed: bool = True) -> TypesettingAssignment | None:
        """
        Return the last (or "current") TA.

        During production, the last TA contains references to the latest sources and galleys.

        :param only_completed: if True, return the last completed TA, otherwise the last one
        :type only_completed: bool

        :return: the last (or "current") TA
        :rtype: TypesettingAssignment
        """
        try:
            ta = TypesettingAssignment.objects.filter(
                round__article_id=self.article.id,
            )
            if only_completed:
                ta = ta.filter(
                    completed__isnull=False,
                )
            return ta.order_by("-round__round_number").first()
        except TypesettingAssignment.DoesNotExist:
            return None

    def can_be_set_rfp(self) -> bool:
        """Test if the article can transition to READY_FOR_PUBLICATION."""
        return (
            self.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
            and self.production_flag_no_checks_needed
            and self.production_flag_no_queries
        )

    def galley_generation_in_progress(self) -> bool:
        """Test if the test-galley generation of the latest uploaded sources has started and not completed yet.

        The flag is NOT_TESTED both while the (asynchronous) generation is running and when it never ran or died
        without reporting (e.g. sources uploaded by an import, or a worker killed by the task timeout). We tell the
        two cases apart by the age of the sources: after WJS_GALLEY_GENERATION_STALE_AFTER_MINUTES we assume that the
        generation is not running anymore, so that the typesetter can upload the sources again.
        """
        if self.production_flag_galleys_ok != ArticleWorkflow.GalleysStatus.NOT_TESTED:
            return False
        typesetting_assignment = self.get_latest_typesetting_assignment(only_completed=False)
        if typesetting_assignment is None:
            return False
        source_file = typesetting_assignment.files_to_typeset.first()
        if source_file is None:
            return False
        stale_after = datetime.timedelta(minutes=settings.WJS_GALLEY_GENERATION_STALE_AFTER_MINUTES)
        return source_file.date_uploaded > timezone.now() - stale_after

    def requires_publisher_confirmation(self) -> bool:
        """Test if the article's journal needs the publisher's green light before publication."""
        return self.article.journal.code in settings.WJS_JOURNALS_REQUIRING_PUBLISHER_CONFIRMATION

    def publisher_confirmation_missing(self) -> bool:
        """Test if publication must wait for the publisher's green light.

        The flag only gates publication: it plays no role in :py:meth:`can_be_set_rfp`.
        """
        return self.requires_publisher_confirmation() and not self.production_flag_iop_ready

    def compute_pubid(self, save_eid: bool = False, publication_data: Optional[dict[str, str]] = None) -> str:
        """
        Compute and return the pubid that the Article would get now.

        The pubid is assembled from the publication data (see collect_publication_data()), in a form that depends on
        the journal (see PUBID_FORMATS). If `publication_data` is given, it is used instead of collecting it anew
        (e.g. to be sure that the pubid agrees with other data computed from the same publication data).

        If `save_eid` is true, the eid is stored as page number (if it isn't already).
        This is useful during publication, but let the computation be free of side-effects otherwise.
        """
        data = publication_data if publication_data is not None else self.collect_publication_data()
        if save_eid:
            self._save_page_numbers(data["eid"])
        return PUBID_FORMATS[data["pubid_format"]].format(
            code=self.article.journal.code,
            CODE=self.article.journal.code.upper(),
            **data,
        )

    def compute_eid(self, save_as_pagenumber: bool = False) -> str:
        """
        Return the Electronic IDentifier as intended by biblatex, which is similar to the concept of page number.

        The form of the eid depends on the journal (see collect_publication_data()).

        If page_numbers has already been set (manually or otherwise), then just use it (see submission.Article).
        """
        eid = self.collect_publication_data()["eid"]
        if save_as_pagenumber:
            self._save_page_numbers(eid)
        return eid

    def _save_page_numbers(self, page_numbers: str):
        """Store the given eid as the article's page numbers, unless they have already been set."""
        if not self.article.page_numbers:
            self.article.page_numbers = page_numbers
            self.article.save()

    def collect_publication_data(self) -> dict[str, str]:
        """
        Return the data that identifies the publication of the article, already padded as the journal requires.

        The returned dictionary has the keys
        - date_published: the publication date in the form "2026-01-31" (today, if the article is not yet published)
        - year: the publication year
        - volume, issue: the article's issue
        - section: the section code (e.g. "A" for articles, "E" for errata), possibly empty
        - eid: the eid, i.e. the article's page numbers (it may include the section code, the issue and a counter)
        - counter: the position of the article among the papers published in the same issue (and section, depending
          on the journal), i.e. 1 + the number of papers already published there; it is the counter in the eid
        - pubid_format: the key in PUBID_FORMATS of the form of the pubid

        If page_numbers has already been set (manually or otherwise), then that is the eid
        (but the counter is always computed).
        """
        # This function would probably be better placed in the Journal model,
        # but since we don't yet have a o2o/wrapper on that model I'm leaving it here.
        #
        # Also, feel free to fail badly.
        # Exceptions should be dealt with upstream.
        func_name = f"_collect_publication_data_{self.article.journal.code}"
        if not hasattr(self, func_name):
            raise NotImplementedError(f"Don't know how to compute publication data for {self.article.journal.code}")

        date_published = self.article.date_published or timezone.now()
        data = {
            "date_published": date_published.strftime("%Y-%m-%d"),
            "year": f"{date_published.year}",
            "section": self._get_section_code(),
        }
        data.update(getattr(self, func_name)(year=date_published.year, section=data["section"]))
        return data

    def _collect_publication_data_JCOM(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """
        Return publication data for pubids similar to JCOM_0102_2026_A01.

        The eid has the form "A01", "C03", ...: it includes info about the paper section and the number of papers
        published in the same section/issue.
        """
        self._require_section_code(section)
        counter = self._count_published_papers_in_same_issue_and_section() + 1
        eid = self.article.page_numbers
        if not eid:
            # Editorials are special:
            # there always is at most one, so they are not E01 E02,
            # but just "E" (without any number)
            if section == "E":
                assert counter == 1, f"Impossible number of editorials ({counter}) for issue of article {self.id}"
                eid = section
            else:
                eid = f"{section}{counter:02d}"
        return {
            "volume": f"{self.article.issue.volume:02d}",
            "issue": f"{int(self.article.issue.issue):02d}",
            "eid": eid,
            "counter": f"{counter:02d}",
            "pubid_format": "JCOM",
        }

    def _collect_publication_data_JCOMAL(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """Return publication data similar to JCOM."""
        return self._collect_publication_data_JCOM(year=year, section=section)

    def _collect_publication_data_JHEP(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """
        Return publication data for pubids similar to JHEP01(2000)003.

        The eid has the form "003": no section code, papers are counted per-issue.
        """
        counter = f"{self._published_papers_in_same_issue().count() + 1:03d}"
        eid = self.article.page_numbers or counter
        return self._jhep_style_publication_data(year=year, eid=eid, counter=counter)

    def _collect_publication_data_JCAP(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """
        Return publication data similar to JHEP (until 2026) or to JQuant (since 2027).

        Until 2026, the eid has the form "003" or, for errata and addenda only, of the form "E01"/"A01":
        "normal" papers are counted per-issue (ignoring errata and addenda),
        while errata and addenda are counted per-issue and per-section.
        """
        if year >= JCAP_JQUANT_STYLE_SINCE:
            return self._collect_publication_data_JQuant(year=year, section=section)

        has_lettered_eid = self.article.section.name in SECTIONS_WITH_LETTERED_EID
        if has_lettered_eid:
            self._require_section_code(section)
        base_qs = self._published_papers_in_same_issue()
        if has_lettered_eid:
            counter = f"{base_qs.filter(section_id=self.article.section.pk).count() + 1:02d}"
            eid = self.article.page_numbers or f"{section}{counter}"
        else:
            counter = f"{base_qs.exclude(section__name__in=SECTIONS_WITH_LETTERED_EID).count() + 1:03d}"
            eid = self.article.page_numbers or counter
        return self._jhep_style_publication_data(year=year, eid=eid, counter=counter)

    def _jhep_style_publication_data(self, year: int, eid: str, counter: str) -> dict[str, str]:
        """Return publication data for pubids in the form JHEP01(2000)003 (i.e. the volume is the year)."""
        volume = f"{self.article.issue.volume:04d}"
        # Sanity check, but don't block:
        if year != int(volume):
            logger.error(
                f"Article {self.article.id} pubid has different volume ({volume}) and publication year ({year})",
            )
        return {
            "volume": volume,
            "issue": f"{int(self.article.issue.issue):02d}",
            "eid": eid,
            "counter": counter,
            "pubid_format": "JHEP",
        }

    def _collect_publication_data_JINST(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """Return publication data similar to JQuant."""
        return self._collect_publication_data_JQuant(year=year, section=section)

    def _collect_publication_data_JSTAT(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """Return publication data similar to JQuant."""
        return self._collect_publication_data_JQuant(year=year, section=section)

    def _collect_publication_data_JQuant(self, year: int, section: str) -> dict[str, str]:  # noqa: N802
        """
        Return publication data for pubids in the form "JQUANT1(2026)002001" (see wjs/specs#3213).

        The parts are:
        - volume (years since journal inception)
        - publication year
        - eid: issue (3 digits) + serial (3 digits)

        The serial counts the papers already published in the same issue, irrespective of their section.
        The how-to-cite is "JQUANT 1 (2026) 002001".

        The eid could also start with the section code (e.g. "E002001" for errata), but for the time being we leave
        it out: it would be too easy for a misconfigured section to leak a wrong code into the pubid.
        The section code is still returned separately (see collect_publication_data()).
        """
        issue = self.article.issue
        issue_number = f"{int(issue.issue):03d}"
        # Sanity check, but don't block:
        if issue.date and issue.date.year != year:
            logger.error(
                f"Article {self.article.id} pubid has different issue year ({issue.date.year})"
                f" and publication year ({year})",
            )
        counter = f"{self._published_papers_in_same_issue().count() + 1:03d}"
        eid = self.article.page_numbers or f"{issue_number}{counter}"
        return {
            "volume": f"{int(issue.volume)}",
            "issue": issue_number,
            "eid": eid,
            "counter": counter,
            "pubid_format": "JQuant",
        }

    def _get_section_code(self) -> str:
        """Return the section code (the letter used in eid and pubid) of the article's section, possibly empty.

        Not all sections have a code (e.g. JQuant's), see _require_section_code() for those that must have one.
        """
        return self.article.section.wjssection.pubid_and_tex_sectioncode or ""

    def _require_section_code(self, section_code: str):
        """Log an error if the article's section is missing a code that the journal needs for eid and pubid."""
        if not section_code:
            logger.error(
                f'Section "{self.article.section}" is missing PUBID code. PUBID will be wrong!'
                "Please correct from the admin interface.",
            )

    def _published_papers_in_same_issue(self) -> QuerySet[Article]:
        """Return the papers of the same issue as this article that have already been published.

        Raise:
          ValueError: if the primary issue is missing.

        """
        if not self.article.primary_issue:
            # Manually raising error to give explanatory message
            raise ValueError(f"Trying to count similar papers but no primary issue set for article {self.article.id}")

        return Article.objects.filter(
            primary_issue_id=self.article.primary_issue.pk,
            # remember that, during publication, the article has already been given a publication date
            # when we reach this point
            date_published__isnull=False,
            articleworkflow__state__in=[
                ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS,
                ArticleWorkflow.ReviewStates.PUBLISHED,
            ],
        )

    def _count_published_papers_in_same_issue_and_section(self) -> int:
        """
        Nomen omen, but reviews are special 😢 (see the code).

        Raise:
          ValueError: if the primary issue is missing,
          or if there is some configuration issue related to sections/article types.

        """
        base_qs = self._published_papers_in_same_issue()
        if self.article.journal.code == "JCOM":
            pesky_sections_names = ["Book Review", "Conference Review"]
            pesky_sections = Section.objects.filter(name__in=pesky_sections_names)
            if pesky_sections.count() != 2:
                raise ValueError(
                    f"Cannot find sections {pesky_sections_names}."
                    "Cannot compute pubid. Please check journal's sections names!",
                )
            if self.article.section in pesky_sections:
                return base_qs.filter(section__in=pesky_sections).count()
        return base_qs.filter(section_id=self.article.section.pk).count()

    def set_pubid(self, publication_data: Optional[dict[str, str]] = None):
        """Create the pubid identifier of the article (see compute_pubid()) and save its eid as page numbers."""
        identifier, created = Identifier.objects.get_or_create(
            id_type="pubid",
            # pubid depends on eid/page_numbers
            # if we have to compute it now, we also save it to maintain coherence
            identifier=self.compute_pubid(save_eid=True, publication_data=publication_data),
            article=self.article,
        )
        if not created:
            logger.error(f"Identifier {identifier} already existed for {self.article.id}")
        return identifier

    # director selects editor
    @transition(
        field=state,
        source=ReviewStates.EDITOR_TO_BE_SELECTED,
        target=ReviewStates.EDITOR_SELECTED,
        permission=permissions.has_editor_role_by_article,
        # TODO: conditions=[],
    )
    def director_selects_editor(self):
        pass

    # ed declines assignment
    @transition(
        field=state,
        source=ReviewStates.EDITOR_SELECTED,
        target=ReviewStates.EDITOR_TO_BE_SELECTED,
        permission=permissions.is_article_editor,
        # TODO: conditions=[],
    )
    def ed_declines_assignment(self):
        pass

    # author submits paper
    @transition(
        field=state,
        source=ReviewStates.INCOMPLETE_SUBMISSION,
        target=ReviewStates.SUBMITTED,
        permission=permissions.has_author_role_by_article,
        # TODO: conditions=[],
    )
    def author_submits_paper(self):
        pass

    # system verifies forgery
    # system detects issues in paper
    # system selects editor - success
    # system selects editor - fail
    # and assigns editor
    @transition(
        field=state,
        source=ReviewStates.SUBMITTED,
        target=GET_STATE(
            process_submission,
            states=[
                ReviewStates.EDITOR_SELECTED,
                ReviewStates.EDITOR_TO_BE_SELECTED,
                ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ],
        ),
        permission=permissions.is_system,
        # TODO: conditions=[],
    )
    def system_process_submission(self):
        pass

    # admin (EO or director) releases a held submission, the editor is selected manually (wjs/specs#3186)
    @transition(
        field=state,
        source=ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
        target=ReviewStates.EDITOR_TO_BE_SELECTED,
        permission=permissions.has_admin_or_any_director_role_by_article,
        # TODO: conditions=[],
    )
    def admin_releases_held_submission_manually(self):
        pass

    # admin (EO or director) releases a held submission, the editor is selected automatically (wjs/specs#3186)
    @transition(
        field=state,
        source=ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
        target=GET_STATE(
            release_held_submission,
            states=[
                ReviewStates.EDITOR_SELECTED,
                ReviewStates.EDITOR_TO_BE_SELECTED,
            ],
        ),
        permission=permissions.has_admin_or_any_director_role_by_article,
    )
    def admin_releases_held_submission_automatically(self):
        pass

    # editor rejects paper
    @transition(
        field=state,
        source=ReviewStates.PAPER_HAS_EDITOR_REPORT,
        target=ReviewStates.REJECTED,
        permission=permissions.is_article_editor,
        # TODO: conditions=[],
    )
    def editor_rejects_paper(self):
        pass

    # editor deems paper not suitable
    @transition(
        field=state,
        source=ReviewStates.PAPER_HAS_EDITOR_REPORT,
        target=ReviewStates.NOT_SUITABLE,
        permission=permissions.is_article_editor,
        # TODO: conditions=[],
    )
    def editor_deems_paper_not_suitable(self):
        pass

    # editor requires a revision
    @transition(
        field=state,
        source=ReviewStates.PAPER_HAS_EDITOR_REPORT,
        target=ReviewStates.TO_BE_REVISED,
        permission=permissions.is_article_editor,
        # TODO: conditions=[],
    )
    def editor_requires_a_revision(self):
        pass

    # editor accepts paper
    @transition(
        field=state,
        source=ReviewStates.PAPER_HAS_EDITOR_REPORT,
        target=ReviewStates.ACCEPTED,
        permission=permissions.is_article_editor,
        # TODO: conditions=[],
    )
    def editor_accepts_paper(self):
        pass

    # editor writes editor report
    @transition(
        field=state,
        source=[ReviewStates.TO_BE_REVISED, ReviewStates.EDITOR_SELECTED],
        target=ReviewStates.PAPER_HAS_EDITOR_REPORT,
        permission=permissions.is_article_editor,
        # TODO: conditions=[],
    )
    def editor_writes_editor_report(self):
        pass

    # admin opens an appeal
    @transition(
        field=state,
        source=ReviewStates.REJECTED,
        target=ReviewStates.UNDER_APPEAL,
        permission=permissions.has_admin_role_by_article,
        # TODO: conditions=[],
    )
    def admin_opens_an_appeal(self):
        pass

    # author submits again
    @transition(
        field=state,
        source=ReviewStates.TO_BE_REVISED,
        target=ReviewStates.EDITOR_SELECTED,
        permission=permissions.has_author_role_by_article,
        # TODO: conditions=[],
    )
    def author_submits_again(self):
        pass

    @transition(
        field=state,
        source=[ReviewStates.UNDER_APPEAL, ReviewStates.REJECTED],
        target=ReviewStates.EDITOR_SELECTED,
        permission=permissions.is_article_author,
        # TODO: conditions=[],
    )
    def author_submits_appeal(self):
        pass

    # admin deems paper not suitable
    @transition(
        field=state,
        source=ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
        target=ReviewStates.NOT_SUITABLE,
        permission=permissions.has_admin_role_by_article,
        # TODO: conditions=[],
    )
    def admin_deems_paper_not_suitable(self):
        pass

    # admin or system requires revision
    @transition(
        field=state,
        source=ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
        target=ReviewStates.INCOMPLETE_SUBMISSION,
        permission=permissions.has_admin_role_by_article,
        # TODO: conditions=[],
    )
    def admin_or_system_requires_revision(self):
        pass

    # editor Select editor
    @transition(
        field=state,
        source=ReviewStates.EDITOR_SELECTED,
        target=ReviewStates.EDITOR_SELECTED,
        permission=permissions.is_article_supervisor,
        # TODO: conditions=[],
    )
    def editor_assign_different_editor(self):
        pass

    # typesetter takes in charge
    @transition(
        field=state,
        source=ReviewStates.READY_FOR_TYPESETTER,
        target=ReviewStates.TYPESETTER_SELECTED,
        permission=permissions.has_typesetter_role_by_article,
        # TODO: conditions=[],
    )
    def typesetter_takes_in_charge(self):
        pass

    # system assigns typesetter
    @transition(
        field=state,
        source=ReviewStates.READY_FOR_TYPESETTER,
        target=ReviewStates.TYPESETTER_SELECTED,
        permission=permissions.is_system,
        # TODO: conditions=[],
    )
    def system_assigns_typesetter(self):
        pass

    # typesetter submits
    @transition(
        field=state,
        source=ReviewStates.TYPESETTER_SELECTED,
        target=ReviewStates.PROOFREADING,
        permission=permissions.has_typesetter_role_by_article,
        # TODO: conditions=[],
    )
    def typesetter_submits(self):
        pass

    # author sends corrections
    @transition(
        field=state,
        source=ReviewStates.PROOFREADING,
        target=ReviewStates.TYPESETTER_SELECTED,
        permission=permissions.has_author_role_by_article,
        # TODO: conditions=[],
    )
    def author_sends_corrections(self):
        pass

    # EO sends back to typ
    @transition(
        field=state,
        source=ReviewStates.READY_FOR_PUBLICATION,
        target=ReviewStates.TYPESETTER_SELECTED,
        permission=permissions.has_eo_role_by_article,
        # TODO: conditions=[],
    )
    def admin_sends_back_to_typ(self):
        pass

    # typesetter deems paper ready for publication
    @transition(
        field=state,
        source=ReviewStates.TYPESETTER_SELECTED,
        target=ReviewStates.READY_FOR_PUBLICATION,
        # TODO: permission=,
        conditions=[can_be_set_rfp_wrapper],
    )
    def typesetter_deems_paper_ready_for_publication(self):
        pass

    # author deems paper ready for publication
    @transition(
        field=state,
        source=ReviewStates.PROOFREADING,
        target=ReviewStates.READY_FOR_PUBLICATION,
        # TODO: permission=,
        conditions=[can_be_set_rfp_wrapper],
    )
    def author_deems_paper_ready_for_publication(self):
        pass

    # typesetter sends to editor for check
    @transition(
        field=state,
        source=ReviewStates.TYPESETTER_SELECTED,
        target=ReviewStates.SEND_TO_EDITOR_FOR_CHECK,
        # TODO: permission=,
        # TODO: conditions=[],
    )
    def typesetter_sends_to_editor_for_check(self):
        pass

    # system verifies production requirements
    @transition(
        field=state,
        source=ReviewStates.ACCEPTED,
        target=ReviewStates.READY_FOR_TYPESETTER,
        permission=permissions.has_eo_role_by_article,
        # TODO: conditions=[],
    )
    def system_verifies_production_requirements(self):
        # Local import to avoid circular import: logic__production imports ArticleWorkflow from
        # this module.
        from .logic__production import SendProductionXMLToPublisher

        SendProductionXMLToPublisher(articleworkflow=self).run()

    @transition(
        field=state,
        source=(
            ReviewStates.EDITOR_TO_BE_SELECTED,
            ReviewStates.EDITOR_SELECTED,
            ReviewStates.SUBMITTED,
            ReviewStates.TO_BE_REVISED,
            ReviewStates.INCOMPLETE_SUBMISSION,
            ReviewStates.PAPER_HAS_EDITOR_REPORT,
            ReviewStates.ACCEPTED,
            ReviewStates.TYPESETTER_SELECTED,
            ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ReviewStates.PROOFREADING,
            ReviewStates.READY_FOR_TYPESETTER,
            ReviewStates.READY_FOR_PUBLICATION,
            ReviewStates.SEND_TO_EDITOR_FOR_CHECK,
            ReviewStates.PUBLICATION_IN_PROGRESS,
        ),
        target=ReviewStates.WITHDRAWN,
        permission=permissions.is_article_author_or_owner,
        # TODO: conditions=[],
    )
    def author_or_owner_withdraws_preprint(self):
        self.article.stage = STAGE_ARCHIVED
        self.article.save()

    @transition(
        field=state,
        source=(
            ReviewStates.EDITOR_TO_BE_SELECTED,
            ReviewStates.EDITOR_SELECTED,
            ReviewStates.SUBMITTED,
            ReviewStates.TO_BE_REVISED,
            ReviewStates.PAPER_HAS_EDITOR_REPORT,
            ReviewStates.PAPER_MIGHT_HAVE_ISSUES,
            ReviewStates.UNDER_APPEAL,
        ),
        target=ReviewStates.REJECTED,
        permission=permissions.is_article_author_or_owner,
        # TODO: conditions=[],
    )
    def author_or_owner_withdraws_preprint_after_a_rejection(self):
        self.article.stage = STAGE_REJECTED
        self.article.save()

    # EO initiates publication
    @transition(
        field=state,
        source=ReviewStates.READY_FOR_PUBLICATION,
        target=ReviewStates.PUBLICATION_IN_PROGRESS,
    )
    def begin_publication(self):
        pass

    # system concludes publication
    @transition(
        field=state,
        source=ReviewStates.PUBLICATION_IN_PROGRESS,
        target=ReviewStates.PUBLISHED,
        # TODO: permission=,
        # TODO: conditions=[],
    )
    def finish_publication(self):
        pass

    def rename_manuscript_files(self):
        # TODO: WRITEME!
        pass

    def rename_source_files(self):
        # TODO: WRITEME!
        pass

    def _get_sorted_review_assignments(self, review_round: ReviewRound) -> QuerySet:
        return (
            WorkflowReviewAssignment.objects.filter(article=self.article, review_round=review_round)
            .annotate(
                sorting_date=Case(
                    When(date_declined__isnull=False, then=F("date_declined")),
                    When(date_complete__isnull=False, then=F("date_complete")),
                    When(date_accepted__isnull=False, then=F("date_accepted")),
                    default=F("date_due"),
                )
            )
            .order_by("-sorting_date")
        )

    @property
    def has_past_rejection(self) -> bool:
        """Return whether the article was ever rejected, i.e. has a REJECT editor decision (in any round)."""
        return EditorDecision.objects.filter(workflow=self, decision=self.Decisions.REJECT).exists()

    def get_review_versions(self, user: Account) -> list[ReviewVersion]:
        """
        Generates the list of version for the current article.

        Versions are checked against the user's permissions to ensure that only the versions the user has rights on are
        returned.

        Versions are returned in inverted order, with the most recent version first.

        Visibility of a round is decided in this order (a round that nobody grants is not returned at all):

        1. appeal editors (:py:attr:`permissions.EditorType.APPEAL`) never get a round holding an ``OPEN_APPEAL``
           decision: this is a **hard-coded, round-level skip**, applied before and independently of any
           :py:class:`PermissionChecker` / :py:class:`PermissionAssignment` evaluation (see the note below);
        2. otherwise the round is granted if the user passes :py:class:`PermissionChecker` on any of the round's
           editor decisions, on any of its review assignments or on its editor assignment, or is the article author,
           or the round is one of the user's :py:class:`PastEditorAssignment` ``review_rounds``.

        .. note::
           The appeal-round skip (1) is deliberately **not** expressed as a permission, so no custom
           :py:class:`PermissionAssignment` (not even an explicit ALLOW) can re-grant that round to an appeal editor.
           It has to be a round-level skip because on an editor change ``_migrate_review_assignments`` moves the
           round's review assignments to the appeal editor, who would otherwise reach the round through them (and
           skipping only the editor-assignment branch is not enough). The functional spec (specs#2903) treats this as
           the more limited, safer option. If a future requirement needs this to be configurable per journal or per
           user, the skip must be reworked to go through the permission machinery (e.g. a DENY-by-default
           :py:class:`PermissionAssignment` for appeal editors on appealed rounds), instead of adding further special
           cases here. See ``docs/superpowers/specs/2026-09-26-appeal-editor-permissions-design.md`` (D4).

        :param user: The user for which the versions are generated.
        :type user: Account
        :return: The list of versions the user has rights on.
        :rtype: list[ReviewVersion]
        """
        from .logic__visibility import PermissionChecker

        # Editor type and past rounds only matter to editors (a past assignment without an editor role grants nothing,
        # see permissions.get_editor_type): skip those queries for everybody else (authors, reviewers, EO, ...).
        editor_type = None
        past_round_ids = set()
        if permissions.has_any_editor_role_by_article(self, user):
            editor_type = permissions.get_editor_type(user, self.article)
            past_round_ids = set(
                PastEditorAssignment.objects.for_editor(self.article, user).values_list("review_rounds", flat=True)
            )
            past_round_ids.discard(None)

        versions = []
        # Counts only the versions actually appended: rounds skipped below must not shift the "latest" flag.
        visible_versions = 0
        for review_round in self.article.reviewround_set.all().order_by("-round_number"):
            decisions = EditorDecision.objects.filter(workflow=self, review_round=review_round).order_by("-created")
            # Appeal editors must not see the rejected round the appeal was opened on (specs#2903).
            # Skipping the whole round is required: review assignments of that round were moved to them.
            # This is intentionally a hard-coded skip, not a permission: custom PermissionAssignments are never
            # evaluated for this round (see the method docstring before changing it).
            is_appealed_round = any(decision.decision == self.Decisions.OPEN_APPEAL for decision in decisions)
            if editor_type == permissions.EditorType.APPEAL and is_appealed_round:
                continue
            review_assignments = self._get_sorted_review_assignments(review_round)
            editor_assigment = WjsEditorAssignment.objects.filter(
                article=self.article, review_rounds=review_round
            ).first()
            # To actually see the version, one must have access to the editor decision (Author, Editor, Typesetter) or
            # to their review assignments (Reviewer)
            has_permission = any(
                PermissionChecker()(
                    self,
                    user,
                    decision,
                    review_round=review_round.round_number,
                    permission_type=PermissionAssignment.PermissionType.NO_NAMES,
                )
                for decision in decisions
            )
            # author has always access to a version, version content depends on permissions on actual objects
            # they should have at least permissions on their own files and editor notes, so they don't have any
            # empty revision
            has_permission = has_permission or permissions.is_article_author(self, user)
            has_permission = has_permission or any(
                PermissionChecker()(
                    self,
                    user,
                    review_assignment,
                    review_round=review_round.round_number,
                    permission_type=PermissionAssignment.PermissionType.NO_NAMES,
                )
                for review_assignment in review_assignments
            )
            if editor_assigment:
                has_permission = has_permission or (
                    PermissionChecker()(
                        self,
                        user,
                        editor_assigment,
                        review_round=review_round.round_number,
                        permission_type=PermissionAssignment.PermissionType.NO_NAMES,
                    )
                )
            # Past editors keep the rounds they handled (PastEditorAssignment.review_rounds)
            has_permission = has_permission or review_round.pk in past_round_ids
            if has_permission:
                revisions = EditorRevisionRequest.objects.filter(
                    article=self.article, review_round=review_round
                ).order_by("-date_requested")
                if review_round.round_number > 1:
                    revisions |= EditorRevisionRequest.objects.filter(
                        article=self.article, review_round__round_number=review_round.round_number - 1
                    )
                version = ReviewVersion(
                    review_round=review_round,
                    latest=visible_versions == 0,
                    decisions=list(decisions),
                    revision_requests=list(revisions),
                    editor_assignment=editor_assigment,
                    review_assignments=list(review_assignments),
                )
                versions.append(version)
                visible_versions += 1
        else:
            # Add a "fake" version for the initial submission
            version = ReviewVersion(
                review_round=ReviewRound(round_number=-1, article=self.article),
                latest=visible_versions == 0,
                decisions=[],
                revision_requests=[],
                editor_assignment=None,
                review_assignments=[],
            )
            versions.append(version)

        return versions

    def get_production_versions(self, user: Account) -> list[TypesettingVersion]:
        """
        Generate the list of typesetting version for the current article.

        Versions are checked against the user's roles to ensure that only the versions the user has rights on are
        returned.

        :param user: The user for which the versions are generated.
        :type user: Account
        :return: The list of versions the user has rights on.
        :rtype: list[TypesettingVersion]
        """
        rounds = []
        versions = []
        if permissions.is_article_author(self.article.articleworkflow, user):
            rounds = self.article.typesettinground_set.all().order_by("-round_number")
        elif permissions.is_article_supervisor(self.article.articleworkflow, user):
            rounds = self.article.typesettinground_set.all().order_by("-round_number")
        elif permissions.is_article_editor(self.article.articleworkflow, user):
            rounds = self.article.typesettinground_set.all().order_by("-round_number")
        elif permissions.is_article_typesetter(self.article.articleworkflow, user):
            rounds = self.article.typesettinground_set.filter(typesettingassignment__typesetter=user).order_by(
                "-round_number"
            )
        for index, typesetting_round in enumerate(rounds):
            version = TypesettingVersion(
                typesetting_round=typesetting_round,
                latest=index == 0,
                assignment=typesetting_round.typesettingassignment,
            )
            versions.append(version)
        return versions


class EditorDecision(TimeStampedModel):
    workflow = models.ForeignKey(
        ArticleWorkflow,
        verbose_name=_("Article workflow"),
        on_delete=models.PROTECT,
        related_name="decisions",
    )
    editor = models.ForeignKey(
        Account, verbose_name=_("Editor"), on_delete=models.PROTECT, related_name="editor_decisions"
    )
    review_round = models.ForeignKey("review.ReviewRound", verbose_name=_("Review round"), on_delete=models.PROTECT)
    decision = models.CharField(max_length=255, choices=ArticleWorkflow.Decisions.choices)
    decision_editor_report = models.TextField(blank=True, null=True)
    decision_editor_report_pdf = models.ForeignKey(
        "core.File",
        verbose_name=_("Editor report in PDF"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="editor_report_pdf_files",
    )

    class Meta:
        verbose_name = _("Editor decision")
        verbose_name_plural = _("Editor decisions")
        unique_together = ("workflow", "review_round", "decision")

    def __str__(self):
        return f"{self.decision} (Article {self.workflow.article.id}-{self.review_round.round_number})"

    def get_editor_assignment(self):
        return WjsEditorAssignment.objects.get(
            article=self.workflow.article,
            review_rounds=self.review_round,
        )

    @property
    def permission_label(self) -> str:
        return _(f"Editor {self.editor}'s report")

    @property
    def permission_subject(self) -> Account:
        """Return the subject of the custom permission."""
        return self.editor


class Message(TimeStampedModel):
    """A generic message.

    Could be:
    - a workflow action (paper submitted, revision requested,...)
    - a communication (editor assigns paper, author inquires,...)
    - a note (an EO note, an editor note,...)

    This is very similar to utils.LogEntry, but a list of recipients of the message is added, so that messages can be
    filtered by recipient.

    """

    SPLIT_MARKER = "[...]"

    class MessageTypes(models.TextChoices):
        SYSTEM = "System log message", _("A system message")
        HIJACK = "User hijacked action log message", _("A hijacking notification message")
        NOTE = "User note", _("Notes to self")
        USER = "User message", _("User direct message")

    class MessageVerbosity(models.TextChoices):
        """Message "verbosity".

        Specify if the target of the message is the timeline, an email or both (default).
        """

        FULL = "Full", _("Full message content is sent by email")
        TIMELINE = "Timeline", _("Timeline only, no email sent")
        EMAIL = "Email", _("Email only, not recorded in timeline")

    actor = models.ForeignKey(
        Account,
        verbose_name=_("from"),
        on_delete=models.DO_NOTHING,
        related_name="authored_messages",
        help_text="The author of the message (for system message, use wjs-support account)",
        null=False,
    )
    hijacking_actor = models.ForeignKey(
        Account,
        verbose_name=_("hijacker"),
        on_delete=models.DO_NOTHING,
        related_name="authored_messages_as_hijacker",
        help_text="The real author of the message (if actor has been hijacked)",
        null=True,
        blank=True,
    )
    recipients = models.ManyToManyField(
        verbose_name=_("recipients"),
        to=Account,
        through="MessageRecipients",
        related_name="received_messages",
    )
    to_be_forwarded_to = models.ForeignKey(
        Account,
        verbose_name=_("final recipient"),
        on_delete=models.DO_NOTHING,
        related_name="pre_moderation_messages",
        help_text="The final recipient that this message was intended for",
        null=True,
        blank=True,
    )
    subject = models.TextField(
        verbose_name=_("subject"),
        blank=True,
        default="",
        max_length=111,
        help_text="A short description of the message or the subject of the email.",
    )
    body = WjsBleachCharField(
        verbose_name=_("body"),
        blank=True,
        default="",
        help_text="The content of the message.",
    )
    message_type = models.TextField(
        verbose_name=_("Type"),
        choices=MessageTypes.choices,
        default=MessageTypes.SYSTEM,
        help_text=_("Define the message source / scope"),
        db_index=True,
    )
    verbosity = models.TextField(
        verbose_name=_("Verbosity"),
        choices=MessageVerbosity.choices,
        default=MessageVerbosity.FULL,
        help_text=_("Define the message verbosity: ie: the amount of content sent my email / set in the timeline"),
    )
    # Do we want to manage very detailed ACLs?
    # :START:
    # nope   acl = models.TextField(
    # nope       default="111",
    # nope       verbose_name="Access Control List",
    # nope       help_text="1 means visible, 0 means not-visible. The position indicates editor, reviewer, author",
    # nope   )
    #        :OR:
    # nope   visible = models.BooleanField(default=True)
    # nope   by_who = models.ForeignKey(Account, on_delete=models.CASCADE)
    #        :OR:
    # with the "through" model (see below)
    # :END:

    # A message should have a "target", i.e. it should be related either to an Article (e.g. communications between
    # editor and reviewer, EO and editor,...) or to a Journal (e.g. communications between editor and director).
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        null=False,
    )
    object_id = models.PositiveIntegerField(blank=False, null=False, db_index=True)
    target = GenericForeignKey(
        "content_type",
        "object_id",
    )

    # A message could be related to other messages
    # (mainly used for forwarded messages - e.g. typ-to-au)
    related_messages = models.ManyToManyField(
        verbose_name=_("Related messages"),
        to="Message",
        through="MessageThread",
        related_name="children_messages",
    )

    # Attachments
    attachments = models.ManyToManyField(
        verbose_name=_("Attachments"),
        to=core_models.File,
        null=True,
        blank=True,
    )
    read_by_eo = models.BooleanField(
        verbose_name=_("Read by EO"),
        default=False,
    )
    # number of chars to show in a "VERBINE" message
    verbine_lenght = 111

    class Meta:
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
            models.Index(fields=["created"]),
        ]

    def __str__(self):
        # Including recipients here may give max-recursion error if recipients.add is called before self is saved in DB
        # Was `return ... '; '.join([str(x) for x in self.recipients.all()])`
        return f"{self.actor} {self.notification_line}"

    @property
    def date(self) -> datetime.date:
        """Return the date object of the message creation datetime."""
        return make_naive(self.created).date()

    @property
    def notification_line(self):
        """Return a string suitable to be shown in a notification."""
        return self.subject if self.subject else self.body[: Message.verbine_lenght]

    @staticmethod
    def strip_split_marker(text: str) -> str:
        """Remove every split marker from the given text."""
        return text.replace(Message.SPLIT_MARKER, "")

    @property
    def display_body(self) -> str:
        """
        Return the body to be shown on the site.

        For system messages the split marker only tells where the email teaser ends (see :py:meth:`render_message`):
        the site shows the full text, so the marker is removed. Other message types are shown verbatim.
        """
        if self.message_type == Message.MessageTypes.SYSTEM:
            return self.strip_split_marker(self.body)
        return self.body

    def get_url(self, recipient: Account) -> str:
        """Return the URL to be embedded in the notification email for the given recipient."""

        if self.content_type.model_class() == Journal:
            return reverse("wjs_my_messages")

        assert self.content_type.model_class() == Article
        # TODO: hmmm... recipient not used at the moment...
        return self.target.url

    def get_absolute_url(self):
        """Return the URL to the message."""
        if self.content_type.model_class() == Article:
            return f"{reverse('wjs_article_messages', args=[self.target.articleworkflow.pk])}#message-item-{self.pk}"
        if self.content_type.model_class() == Journal:
            return f"{reverse('wjs_messages_overview')}#message-item-{self.pk}"

    @property
    def journal(self) -> Journal:
        if isinstance(self.target, Article):
            return self.target.journal
        return self.target

    @property
    def subject_prefix(self) -> str:
        """Get a prefix string for the notification subject (e.g. [JCOM])."""
        if isinstance(self.target, Article):
            return f"[{self.journal.code}] {self.target.section} {self.target.pk}"
        else:
            return f"[{self.journal.code}]"

    def render_subject(self, recipient: Account) -> str:
        notification_subject = self.subject if self.subject else self.body[:20].replace("\n", " ")
        notification_subject = f"{self.subject_prefix} {notification_subject}"
        return notification_subject

    def _get_header_context(self, recipient: Account) -> dict:
        """Return the context for the header template."""
        from wjs.jcom_profile.utils import get_eo_user

        message_url = self.get_absolute_url()
        message_url = self.journal.site_url(message_url)
        context = {
            "message": self,
            "recipient": recipient,
            "system": self.message_type == Message.MessageTypes.SYSTEM,
            "message_url": message_url,
            "code": self.journal.code,
            "eo_user": get_eo_user(self.journal),
        }
        if isinstance(self.target, Article):
            workflow = self.target.articleworkflow
            status_url = self.journal.site_url(workflow.get_absolute_url())
            reply_url = self.journal.site_url(
                reverse("wjs_message_reply", kwargs={"pk": workflow.pk, "original_message_pk": self.pk})
            )
            if isinstance(recipient, Account):
                show_authors = permissions.is_article_manager(
                    workflow, recipient
                ) or permissions.is_one_of_the_authors(workflow, recipient)
            else:
                # The recipient has no account (see communication_utils.UnregisteredRecipient): it cannot be
                # used in the permissions queries above (they query the DB with it), so it tells for itself.
                show_authors = recipient.may_see_authors
            context["article"] = self.target
            context["show_authors"] = show_authors
            context["status_url"] = status_url
            context["reply_url"] = reply_url
        return context

    def _render_read_more(self, recipient: Account) -> str:
        """Render the "read more" link for the given recipient."""
        context = self._get_header_context(recipient)
        return render_to_string("wjs_review/write_message/elements/read_more.html", context)

    def _render_header(self, recipient: Account) -> str:
        """Render the header for the given recipient."""
        if isinstance(self.target, Article):
            context = self._get_header_context(recipient)
            return render_to_string("wjs_review/write_message/elements/header.html", context)
        return ""

    def _render_footer(self, recipient: Account) -> str:
        """Render the header for the given recipient."""
        context = self._get_header_context(recipient)
        return render_to_string("wjs_review/write_message/elements/footer.html", context)

    def render_message(self, recipient: Account) -> dict[str, str]:
        """Render the message content for the given recipient."""
        notification_body = self.body
        if self.message_type == Message.MessageTypes.SYSTEM and self.SPLIT_MARKER in notification_body:
            notification_body, __, __ = notification_body.partition(self.SPLIT_MARKER)
            notification_body = f"{notification_body} {self._render_read_more(recipient)}"

        header = self._render_header(recipient)
        footer = self._render_footer(recipient)

        notification_body = f"{header}{notification_body}{footer}"

        notification_body_text = html2text.html2text(notification_body)

        return {
            "html": notification_body,
            "text": notification_body_text,
        }

    def emit_notification(self, from_email: str | None = None, unregistered_recipients: list | None = None):
        """
        Send a notification.

        :param from_email: if it's None, the email from the setting general/from_address is used
        (which might be different from django setting DEFAULT_FROM_EMAIL).

        :param unregistered_recipients: notify also these recipients, that have no Account (see
        communication_utils.UnregisteredRecipient). Since Message.recipients can only point to
        accounts, they receive the email but they are not recipients of the message.

        """
        if getattr(settings, "NO_NOTIFICATION", None):
            return

        if self.verbosity == Message.MessageVerbosity.TIMELINE:
            return
        if self.message_type == Message.MessageTypes.NOTE:
            return

        if not from_email:
            from_email = get_setting("general", "from_address", self.journal).processed_value

        for recipient in [*self.recipients.all(), *(unregistered_recipients or [])]:
            body = self.render_message(recipient)
            subject = self.render_subject(recipient)
            send_mail(
                subject,
                body["text"],
                # TODO: use fake "no-reply": the mailbox should be real, but with an autoresponder
                from_email,
                [recipient.email],
                fail_silently=False,
                html_message=body["html"],
            )


class MessageRecipients(models.Model):
    """The m2m relation between a message and its recipients."""

    message = models.ForeignKey(Message, on_delete=models.CASCADE)
    recipient = models.ForeignKey(Account, on_delete=models.CASCADE)

    read = models.BooleanField(
        default=False,
        help_text="True only if the message has been read by this recipient.",
    )
    # Hmmmm... the following won't work...
    protected = models.BooleanField(
        default=False,
        help_text="When True, the name of this recipient will not be shown.",
    )


class MessageThread(models.Model):
    """Relate two messages."""

    class MessageRelation(models.TextChoices):
        """Describe the relation between two messages."""

        FORWARD = "Forward", _("The child message is a forward of the parent message.")
        REPLY = "Reply", _("The child message is a reply to the parent message.")

    parent_message = models.ForeignKey(Message, related_name="children", on_delete=models.CASCADE)
    child_message = models.ForeignKey(Message, related_name="parents", on_delete=models.CASCADE)
    relation_type = models.CharField(max_length=101, choices=MessageRelation.choices)


class WjsEditorAssignment(EditorAssignment):
    review_rounds = models.ManyToManyField("review.ReviewRound", verbose_name=_("Managed review rounds"), blank=True)
    editor_report_pdf_draft = models.ForeignKey(
        "core.File",
        verbose_name=_("Editor report in PDF draft version"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="editor_report_pdf_files_draft",
    )

    objects = WjsEditorAssignmentQuerySet.as_manager()

    class Meta:
        verbose_name = _("Editor assignment")
        verbose_name_plural = _("Editor assignments")
        get_latest_by = "assigned"


class PastEditorAssignment(models.Model):
    """A record of past editor assignments."""

    class DeclineReasons(models.TextChoices):
        """Reasons that an Editor can select when declining an assignment."""

        EMPTY = "", _("Select a decline reason")
        BUSY_EDITORIAL = "BUSY_EDITORIAL", _("Too busy with other editorial tasks")
        BUSY = "BUSY", _("Too busy in general")
        OUTSIDE_EXPERTISE = "OUTSIDE_EXPERTISE", _("Paper outside my area of expertise")
        NO_REVIEWER = "NO_REVIEWER", _("Unable to find an appropriate reviewer")
        OTHER = "OTHER", _("Other")

    article = models.ForeignKey(
        Article,
        verbose_name=_("Article"),
        on_delete=models.CASCADE,
        related_name="past_editor_assignments",
    )
    editor = models.ForeignKey(Account, verbose_name=_("Editor"), on_delete=models.CASCADE)
    date_assigned = models.DateTimeField(_("Date assigned"))
    date_unassigned = models.DateTimeField(_("Date unassigned"))
    review_rounds = models.ManyToManyField("review.ReviewRound", verbose_name=_("Managed review rounds"), blank=True)
    decline_reason = models.CharField(
        blank=True, null=True, choices=DeclineReasons.choices, verbose_name=_("Decline reason")
    )
    decline_text = models.TextField(blank=True, null=True, verbose_name=_("Decline optional text"))
    on_appeal = models.BooleanField(
        default=False,
        verbose_name=_("Removed on appeal"),
        help_text=_("The editor was removed when the Editorial Office opened an appeal."),
    )

    objects = PastEditorAssignmentQuerySet.as_manager()

    class Meta:
        verbose_name = _("Past editor assignment")
        verbose_name_plural = _("Past editor assignments")


class EditorRevisionRequest(RevisionRequest):
    """Extend Janeway's RevisionRequest model to add review round reference."""

    review_round = models.ForeignKey("review.ReviewRound", verbose_name=_("Review round"), on_delete=models.PROTECT)
    editor_decision = models.OneToOneField(
        EditorDecision,
        verbose_name=_("Editor decision"),
        on_delete=models.PROTECT,
        related_name="revision_request",
    )
    cover_letter_file = models.ForeignKey(
        "core.File",
        verbose_name=_("Cover letter file"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    article_history = models.JSONField(blank=True, null=True, verbose_name=_("Article history"))
    manuscript_files = models.ManyToManyField("core.File", blank=True, related_name="+")
    data_figure_files = models.ManyToManyField("core.File", blank=True, related_name="+")
    supplementary_files = models.ManyToManyField("core.SupplementaryFile", blank=True, related_name="+")
    source_files = models.ManyToManyField(
        "core.File",
        blank=True,
        related_name="+",
    )
    confirm_previous_version = models.BooleanField(default=False, verbose_name=_("Confirm version"))
    # Fields where we store article metadata when author save the metadata draft
    # ie: "Save as draft" button in templates/wjs_review/revision/elements/meta_data.html
    # when author click on "Save metadata"" button, data are stored on the article (but not cleaned from here)
    # fields here keep the same name of the article fields to be able to reuse the same form
    title = models.CharField(max_length=999, blank=True, null=True, verbose_name=_("Title"))
    abstract = JanewayBleachField(blank=True, null=True, verbose_name=_("Abstract"))
    authors_contributions = models.TextField(blank=True, null=True, verbose_name=_("Authors contributions"))
    revision_flow_type = models.CharField(
        _("Revision flow type"), max_length=10, choices=RevisionStorage.RevisionFlowType.choices
    )
    last_major_revision = models.DateTimeField(_("Last major revision"), null=True, blank=True)

    class Meta:
        ordering = ("date_requested",)

    @property
    def permission_label(self) -> str:
        return _(f"Editor {self.editor}'s report")

    @property
    def permission_subject(self) -> Account:
        """Return the subject of the custom permission."""
        return self.editor

    @property
    def has_changed_manuscript_files(self) -> bool:
        """Return True if the files have been changed."""
        original_files = set(self.article.manuscript_files.all().values_list("pk", flat=True))
        updated_files = set(self.manuscript_files.all().values_list("pk", flat=True))
        return original_files != updated_files


class WorkflowReviewAssignment(ReviewAssignment):
    """
    Extend Janeway's ReviewAssignment model to add author cover letter permissions.

    This model will usually be accessed by using its reference in ReviewAssignment:

    - `review_assignment.workflowreviewassignment.author_note_file`
    - `review_assignment.workflowreviewassignment.author_note_text`

    because in most cases we are going to use janeway's views and templates as a base where the original model is used.

    This is not a big deal as we don't have performance concerns in these templates.
    """

    #  Quando si aggiungono nuovi campi modificare il metodo AssignToReviewer._assign_reviewer per evitare di ottenere
    #  errori nel salvataggio.
    report_form_answers = models.JSONField(default=dict, verbose_name=_("Report form answers"))
    tex_report_pdf = models.ForeignKey(
        "core.File",
        verbose_name=_("Tex report PDF file"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tex_report_files",
    )
    editor_invite_message = models.ForeignKey(
        Message,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="editor_invite_messages",
        verbose_name=_("Editor invite message"),
    )
    objects = WorkflowReviewAssignmentQuerySet.as_manager()
    shared_report = models.BooleanField(default=False, verbose_name=_("Shared report"))

    # Map janeway's statuses to an ordered dict to map to our own statuses
    statuses = {
        "wait": "wait",
        "accept": "accept",
        "complete": "complete",
        "declined": "declined",
        "withdrawn": "declined",
    }

    @property
    def permission_label(self) -> str:
        return _(f"Reviewer {self.reviewer}'s report")

    @property
    def permission_subject(self) -> Account:
        """Return the subject of the custom permission."""
        return self.reviewer

    @property
    def previous_review_round(self) -> Optional[ReviewRound]:
        """Return the previous review round."""
        if self.review_round.round_number < 2:
            return None
        return ReviewRound.objects.filter(
            article=self.article,
            round_number=self.review_round.round_number - 1,
        ).first()

    @property
    def status(self) -> "ReviewAssignmentStatus":
        from .custom_types import ReviewAssignmentStatus

        status = super().status
        return ReviewAssignmentStatus(
            self.statuses.get(status["code"], status["code"]),
        )

    def get_actions_for_user(self, user: Account, tag: str) -> list["ReviewAssignmentActionConfiguration"]:
        from .states import BaseState

        state_class = BaseState.get_state_class(self.article.articleworkflow)
        if state_class and state_class.review_assignment_actions:
            return [
                action.as_dict(self, user)
                for action in state_class.review_assignment_actions
                if action.is_available(self, user, tag)
            ]

    def is_file_shared_with_author(self) -> bool:
        """
        Tell if the article's author can see this review's attachment.

        It is the same check the article page makes before showing the attachment to the author
        (``details/elements/review_file_download.html``): the ``shared_report`` flag and the author's secondary
        permission on the review.
        """
        from .logic__visibility import PermissionChecker

        return self.shared_report and PermissionChecker()(
            self.article.articleworkflow,
            self.article.correspondence_author,
            self,
            permission_type=PermissionAssignment.BinaryPermissionType.ALL,
            review_round=self.review_round.round_number,
            secondary_permission=True,
        )

    def unsent_reminders(self) -> QuerySet["Reminder"]:
        return Reminder.objects.filter(
            object_id=self.pk,
            content_type=ContentType.objects.get_for_model(self),
            date_sent__isnull=True,
        ).order_by("date_due")

    def all_reminders(self) -> QuerySet["Reminder"]:
        return Reminder.objects.filter(
            object_id=self.pk,
            content_type=ContentType.objects.get_for_model(self),
        ).order_by("date_due")

    @property
    def attention_condition(self) -> Optional["ReviewAssignmentAttentionCondition"]:
        """Provide details if the review assignment needs attention by the staff."""
        from .custom_types import ReviewAssignmentAttentionCondition

        if self.is_complete:
            return

        if self.date_due < timezone.localtime(timezone.now()).date():
            return ReviewAssignmentAttentionCondition(
                code="late",
                message=_("No feedback after %s day(s).")
                % (timezone.localtime(timezone.now()).date() - self.date_due).days,
                style="border border-danger",
                icon_value='<span class="ra-condition-icon"><i class="bi bi-clock-fill"></i></span>',
            )
        if self.date_accepted and not self.is_complete:
            return ReviewAssignmentAttentionCondition(
                code="pending",
                message=_("Review due date: %s") % date_format(self.date_due, settings.DATE_FORMAT),
            )

    @property
    def version(self) -> list["ReviewVersion"]:
        """
        Return a "reconstructed" version of the review assignment.

        If a previous review round is available, the version will include the decisions and revision requests
        linked to the previous review round itself (because we need the previous round data to get a version context.

        The review version should be marked as "latest" if it's related to the current review round.

        :return: A list of one version linked to the review assignment.
        :rtype: list[ReviewVersion]
        """
        if self.previous_review_round:
            return [
                ReviewVersion(
                    review_round=self.review_round,
                    latest=self.review_round == self.article.current_review_round_object(),
                    decisions=self.previous_review_round.editordecision_set.all(),
                    revision_requests=self.previous_review_round.editorrevisionrequest_set.all(),
                    editor_assignment=None,
                    review_assignments=[self],
                )
            ]
        return [
            ReviewVersion(
                review_round=self.review_round,
                latest=self.review_round == self.article.current_review_round_object(),
                decisions=[],
                revision_requests=[],
                editor_assignment=None,
                review_assignments=[self],
            )
        ]


class ProphyAccount(models.Model):
    """PROPHY Management Models"""

    author_id = models.IntegerField(unique=True)

    affiliation = models.CharField(max_length=1000, null=True, blank=True, verbose_name=_("Institution"))
    articles_count = models.IntegerField(blank=True, null=True)
    authors_groups = models.CharField(blank=True, null=True, max_length=1000)
    citations_count = models.IntegerField(blank=True, null=True)
    email = models.EmailField(unique=True, null=True, verbose_name=_("Email"))
    h_index = models.IntegerField(blank=True, null=True)
    name = models.CharField(
        max_length=900,
        null=True,
        blank=False,
        verbose_name=_("Full name"),
    )
    first_name = models.CharField(max_length=300, null=True, blank=False, verbose_name=_("First name"))
    middle_name = models.CharField(max_length=300, null=True, blank=True, verbose_name=_("Middle name"))
    last_name = models.CharField(max_length=300, null=True, blank=False, verbose_name=_("Last name"))
    suffix = models.CharField(
        max_length=300,
        null=True,
        blank=True,
        help_text=_("Name suffix eg. jr"),
    )
    orcid = models.CharField(max_length=40, null=True, blank=True, verbose_name=_("ORCiD"))
    url = models.CharField(max_length=300, null=True, blank=True, verbose_name="Prophy author url")
    correspondence = models.ForeignKey(Correspondence, null=True, blank=True, on_delete=models.CASCADE)


class ProphyCandidate(models.Model):
    prophy_account = models.ForeignKey(ProphyAccount, on_delete=models.CASCADE)
    article = models.ForeignKey(Article, on_delete=models.CASCADE)
    score = models.FloatField(
        null=True,
        blank=False,
        verbose_name=_("Prophy score"),
    )
    prophy_manuscript_id = models.IntegerField(blank=True, null=True)


class PermissionAssignment(TimeStampedModel):
    class PermissionType(models.TextChoices):
        """Full set of permissions."""

        ALL = "all", _("visible (identity revealed)")
        NO_NAMES = "no_names", _("visible (identity NOT revealed)")
        DENY = "deny", _("not visibile")

    class BinaryPermissionType(models.TextChoices):
        """Subset of PermissionType for basic allow / deny check."""

        ALL = "all", _("visible")
        DENY = "deny", _("not visibile")

    class CustomLabelPermissionType(models.TextChoices):
        """
        Permission types with customisable labels.

        This set of choices must only be used to define UserPermissionsForm.permission.choices when labels must be
        customised to include name/role of the person the permission subject (ie: the person whose data the permission
        grant/deny control).
        """

        ALL = "all", _("visible ({}’s identity revealed)")
        NO_NAMES = "no_names", _("visible ({}’s identity NOT revealed)")
        DENY = "deny", _("not visibile")

    user = models.ForeignKey(Account, verbose_name=_("User"), on_delete=models.CASCADE)
    content_type = models.ForeignKey(
        ContentType,
        verbose_name=_("Content type"),
        on_delete=models.CASCADE,
        null=False,
    )
    object_id = models.PositiveIntegerField(
        verbose_name=_("Object ID"),
        blank=False,
        null=False,
    )
    target = GenericForeignKey(
        "content_type",
        "object_id",
    )
    permission = models.CharField(
        _("Permission set"),
        max_length=255,
        blank=False,
        default=PermissionType.NO_NAMES,
        choices=PermissionType.choices,
    )
    permission_secondary = models.CharField(
        _("Extra permission set"),
        help_text=_("Used to assign permissions to parts of the objects (eg: cover letter etc)"),
        max_length=255,
        blank=False,
        default=BinaryPermissionType.DENY,
        choices=BinaryPermissionType.choices,
    )

    class Meta:
        unique_together = ("user", "content_type", "object_id")
        verbose_name = _("Permission assignment")
        verbose_name_plural = _("Permission assignments")

    def __str__(self):
        return f"{self.user} - {self.content_type.model} - {self.permission}"

    def match_permission(self, permission_type: PermissionType) -> bool:
        """
        Check if the current permission matches the requested permission type.

        If the current permission is set to deny, the function will return False bypassing the check of the
        requested permission because the user has no permission anyway.
        If the current permission is set to all, the function will return True bypassing the check of the
        requested permission because the user has all permission.
        If requested permission is empty, the function will return True for any value of the current permission except
        for deny.

        :param permission_type:
        :type permission_type: PermissionAssignment.PermissionType
        :return: requested permission matches the current permission
        :rtype: bool
        """
        if self.permission == PermissionAssignment.PermissionType.DENY.value:
            return False
        if self.permission == PermissionAssignment.PermissionType.ALL.value:
            return True
        return self.permission == permission_type.value or permission_type.value == ""

    def match_secondary_permission(self, permission_type: PermissionType) -> bool:
        """
        Check if the current secondary permission matches the requested permission type.

        Secondary permission is used to assign permissions to parts of the objects:

        - Article: Article.comments_for_editors
        - EditorRevisionRequest: EditorRevisionRequest.author_note,

        :param permission_type:
        :type permission_type: PermissionAssignment.PermissionType
        :return: requested permission matches the current permission
        :rtype: bool
        """
        if self.permission_secondary == PermissionAssignment.PermissionType.DENY.value:
            return False
        if self.permission_secondary == PermissionAssignment.PermissionType.ALL.value:
            return True
        return self.permission_secondary == permission_type.value or permission_type.value == ""


class Reminder(models.Model):
    """A message sent to someone to remind him that some due date has elapsed."""

    class ReminderCodes(models.TextChoices):
        # specs#618
        REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_1 = "REEA1", _("Reviewer should evaluate assignment")
        REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_2 = "REEA2", _("Reviewer should evaluate assignment")
        REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_3 = "REEA3", _("Reviewer should evaluate assignment")
        REVIEWER_SHOULD_WRITE_REVIEW_1 = "REWR1", _("Reviewer should write review")
        REVIEWER_SHOULD_WRITE_REVIEW_2 = "REWR2", _("Reviewer should write review")
        # specs#619
        EDITOR_SHOULD_SELECT_REVIEWER_1 = "EDSR1", _("Editor should select reviewer")
        EDITOR_SHOULD_SELECT_REVIEWER_2 = "EDSR2", _("Editor should select reviewer")
        EDITOR_SHOULD_SELECT_REVIEWER_3 = "EDSR3", _("Editor should select reviewer")
        EDITOR_SHOULD_MAKE_DECISION_1 = "EDMD1", _("Editor should make decision")
        EDITOR_SHOULD_MAKE_DECISION_2 = "EDMD2", _("Editor should make decision")
        EDITOR_SHOULD_MAKE_DECISION_3 = "EDMD3", _("Editor should make decision")
        # specs#635
        AUTHOR_SHOULD_SUBMIT_MAJOR_REVISION_1 = "AUMJR1", _("Author should submit major revision")
        AUTHOR_SHOULD_SUBMIT_MAJOR_REVISION_2 = "AUMJR2", _("Author should submit major revision")
        AUTHOR_SHOULD_SUBMIT_MINOR_REVISION_1 = "AUMIR1", _("Author should submit minor revision")
        AUTHOR_SHOULD_SUBMIT_MINOR_REVISION_2 = "AUMIR2", _("Author should submit minor revision")
        AUTHOR_SHOULD_SUBMIT_TECHNICAL_REVISION_1 = "AUTCR1", _("Author should submit technical revision")
        AUTHOR_SHOULD_SUBMIT_TECHNICAL_REVISION_2 = "AUTCR2", _("Author should submit technical revision")
        DIRECTOR_SHOULD_ASSIGN_EDITOR_1 = "DIRASED1", _("Director should assign editor")
        DIRECTOR_SHOULD_ASSIGN_EDITOR_2 = "DIRASED2", _("Director should assign editor")

    class ReminderClasses(models.TextChoices):
        # specs#618
        REVIEWER_SHOULD_EVALUATE_ASSIGNMENT = "REEA", _("Reviewer should evaluate assignment")
        REVIEWER_SHOULD_WRITE_REVIEW = "REWR", _("Reviewer should write review")
        # specs#619
        EDITOR_SHOULD_SELECT_REVIEWER = "EDSR", _("Editor should select reviewer")
        EDITOR_SHOULD_MAKE_DECISION = "EDMD", _("Editor should make decision")
        # specs#635
        AUTHOR_SHOULD_SUBMIT_REVISION = "AUM", _("Author should submit revision")
        AUTHOR_SHOULD_SUBMIT_TECHNICAL_REVISION = "AUTCR", _("Author should submit technical revision")
        DIRECTOR_SHOULD_ASSIGN_EDITOR = "DIRASED", _("Director should assign editor")

    code = models.CharField(
        _("Reminder code"),
        max_length=10,
        choices=ReminderCodes.choices,
    )
    date_created = models.DateTimeField(_("Date of creation"), auto_now_add=True)
    date_due = models.DateField(_("Date due"), help_text="The date when the reminder should be sent")
    date_sent = models.DateTimeField(
        _("Date sent"), null=True, blank=True, help_text="The date when the reminder was sent"
    )
    disabled = models.BooleanField(_("Disabled"), default=False)
    clemency_days = models.IntegerField(_("Clemency dats"), default=0)

    # The "target" of a reminder can be something like a ReviewAssigment (for reminders to reviewers), an
    # WjsEditorAssignment (for reminders to editors), but also just an Article (e.g. for reminders to EO related to
    # articles with no editor assigned).
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        null=True,
    )
    object_id = models.PositiveIntegerField(
        null=True,
    )
    target = GenericForeignKey(
        "content_type",
        "object_id",
    )

    recipient = models.ForeignKey(
        Account, verbose_name=_("Recipient"), on_delete=models.CASCADE, related_name="reminders_that_i_receive"
    )
    # TODO: it's ok to drop a reminder if the recipient disappears, but the actor might be different...
    # Does the business logic prevent this problem?
    # E.g. to delete the editor, one should first re-assign the article and manage the reviewassignments anyway...
    actor = models.ForeignKey(
        Account, verbose_name=_("Actor"), on_delete=models.CASCADE, related_name="reminders_that_i_send"
    )
    hide_actor_name = models.BooleanField(
        verbose_name=_("Hide actor name"),
        default=True,
        help_text=_("Hide the name of the actor in the message body / subject / From-header"),
    )

    # Subject and body are taken from .settings.reminders.
    # That dictionary should contain the template that will be rendered to create the reminder message.
    # The message is rendered when the reminder is created. This should allow for the editing of existing reminders.
    message_subject = models.TextField(_("Message subject"))
    message_body = models.TextField(_("Message body"))

    class Meta:
        verbose_name = _("Reminder")
        verbose_name_plural = _("Reminders")
        app_label = "wjs_review"

    def __str__(self):
        return self.code

    def get_from_email(self) -> str:
        """
        Compute the "From:" header for the actor email.

        Name must be hidden if the user cannot see the actor name.

        The email is always the same, but the name part changes.
        E.g.
        From: Matteo Gamboz <no-reply@jcom.sissa.it>
        """
        # Reminder: get_setting() with journal=None returns the default value for that setting
        # and the default value for "from_address" is sound
        article = self.get_related_article()
        journal = article.journal if article else None
        email_part = get_setting("general", "from_address", journal).processed_value

        # The one who "sees" the From header is the recipient, and the name being seen is the actor's.
        # NB: Reminder.actor is the sender, while can_see_other_user_name's `actor` is the viewer!
        if article and not permissions.can_see_other_user_name(
            instance=article.articleworkflow,
            actor=self.recipient,
            target=self.actor,
        ):
            return email_part
        name_part = self.actor.full_name()
        return f"{name_part} <{email_part}>"

    def get_related_article(self) -> Article | None:
        """Try to find the article that this reminder is related to."""
        if article := getattr(self.target, "article", None):
            return article
        if isinstance(self.target, Article):
            return self.target
        return None

    @property
    def reminder_level(self):
        """Return the order of the reminder among the same classes."""
        return self.code[-1]

    @property
    def display_body(self) -> str:
        """
        Return the message body to be shown on the site.

        Reminders are sent as system messages, so the split marker is removed as in :py:attr:`Message.display_body`.
        """
        return Message.strip_split_marker(self.message_body)

    def render_subject(self) -> str:
        """Render the reminder message subject."""
        return render_template(self.message_subject, {"reminder": self, "article": self.get_related_article()})

    def render_body(self) -> str:
        """Render the reminder message body."""
        return render_template(self.message_body, {"reminder": self, "article": self.get_related_article()})

    def update_due_date(self, journal: Journal):
        """
        Update the reminder due date according to the target due date.

        The new due date is recalculated as if the reminder was freshly created
        (eg: the reminder due date is ignored and we just calculate the new one from the target object due date).

        In case the reminder has already been sent, the due date is updated only if the difference between the
        new date and the sen date is larger than clemency days to avoid spamming the user.

        :param: journal: Current journal.
        :type: journal: Journal
        """
        from .reminders.settings import ReminderManager

        setting = ReminderManager.get_settings(self)
        new_date = setting.get_date_due(self.target, journal)
        date_changed = False
        if self.date_sent:
            if isinstance(new_date, datetime.datetime):
                new_date = localtime(new_date).date()
            if new_date - localtime(self.date_sent).date() > datetime.timedelta(days=self.clemency_days):
                self.date_sent = None
                self.date_due = new_date
                date_changed = True
        else:
            self.date_due = new_date
            date_changed = True
        if date_changed:
            self.message_subject = setting.get_rendered_subject(self.target)
            self.message_body = setting.get_rendered_body(self.target)
        self.save()

    def update_recipient(self, account: Account):
        """
        Update the recipient and re-render the message subject and body based on the current target's settings.

        This function sets a new recipient for the instance and retrieves the
        corresponding subject and body templates using the given settings. The
        retrieved subject and body are then applied to the instance and saved.

        :param: account: User to set as new recipient.
        :type: account: Account
        """
        from .reminders.settings import ReminderManager

        self.recipient = account
        setting = ReminderManager.get_settings(self)
        subject = setting.get_rendered_subject(self.target)
        body = setting.get_rendered_body(self.target)
        self.message_body = body
        self.message_subject = subject
        self.save()

    def update_actor(self, account: Account):
        """
        Update the actor and re-render the message subject and body based on the current target's settings.

        This function sets a new actor for the instance and retrieves the
        corresponding subject and body templates using the given settings. The
        retrieved subject and body are then applied to the instance and saved.

        :param: account: User to set as new actor.
        :type: account: Account
        """
        from .reminders.settings import ReminderManager

        self.actor = account
        setting = ReminderManager.get_settings(self)
        subject = setting.get_rendered_subject(self.target)
        body = setting.get_rendered_body(self.target)
        self.message_body = body
        self.message_subject = subject
        self.save()

    def create_message(self) -> Message:
        """
        Create a new message object for the reminder.

        This method constructs a `Message` object by collecting relevant data such as the actor,
        subject, body, verbosity, type, and other metadata. It determines the related article for
        the reminder and attaches its metadata to the message. If the related article cannot be
        retrieved, an exception is raised. The method ensures the creation of the `Message` without
        triggering any notifications.

        :raises: ValueError: If the related article for the reminder cannot be identified.
        :return: A `Message` object containing the constructed data for the reminder.
        :rtype: Message
        """
        from .reminders.settings import ReminderManager  # noqa: PLC0415

        reminder_article = self.get_related_article()
        if reminder_article is None:
            msg = f"Unknown article for reminder {self.id} ({self.code})"
            raise ValueError(msg)
        setting = ReminderManager.get_settings(self)

        # This is very similar to log_operation, but we do not want to
        # emit any notification just yet!
        return Message(
            actor=self.actor,
            subject=self.message_subject,
            body=self.message_body,
            verbosity=Message.MessageVerbosity.FULL,
            message_type=Message.MessageTypes.SYSTEM,
            content_type=ContentType.objects.get_for_model(reminder_article),
            object_id=reminder_article.id,
            read_by_eo=setting.flag_as_read_by_eo,
        )


class AttentionCondition(models.Model):
    """Materialized attention condition for an article-user pair.

    This model implements the materialized AC architecture described in:
      - 260211-SISSA-Analyse-a-different-approach-to-attention-conditions.md
      - 260318-SISSA-Specifications-for-attention-conditions.md
      - 260401-SISSA-Optimize-attention-conditions-DRAFT.md

    ACs are pre-computed and stored here rather than computed on the fly.
    The unique_together on (article, user, code) provides a stable
    deduplication key. The (user, status) index is the hot path for
    "give me all active ACs for the current user".

    Future extensions anticipated by the design:
      - New Issue 2: EO-configurable AC parameters
      - New Issue 7: Manual per-paper custom alerts (source=MANUAL)
    """

    class SourceType(models.TextChoices):
        AUTOMATIC = "automatic", _("Automatic")
        MANUAL = "manual", _("Manual")

    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        DISMISSED = "dismissed", _("Dismissed")
        RESOLVED = "resolved", _("Resolved")
        EXPIRED = "expired", _("Expired")
        SUPPRESSED = "suppressed", _("Suppressed")

    article = models.ForeignKey(
        Article,
        on_delete=models.CASCADE,
        related_name="attention_conditions",
    )
    user = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="attention_conditions",
    )
    code = models.CharField(
        max_length=64,
        help_text=_("Stable functional code identifying the condition type."),
    )
    source = models.CharField(
        max_length=16,
        choices=SourceType.choices,
        default=SourceType.AUTOMATIC,
    )
    message = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text=_("Human-readable description shown to the user."),
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    dismissed_by = models.ForeignKey(
        Account,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text=_("Who dismissed the attention condition, while it is dismissed."),
    )
    priority = models.IntegerField(
        default=99,
        help_text=_(
            "Display priority: lower number = higher priority. "
            "Derived from the original check order in "
            "article_requires_{role}_attention methods."
        ),
    )

    valid_from = models.DateTimeField(
        default=timezone.now,
        help_text=_("When this AC becomes visible."),
    )
    valid_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When this AC expires (null = never)."),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = AttentionConditionQuerySet.as_manager()

    class Meta:
        verbose_name = _("Attention condition")
        verbose_name_plural = _("Attention conditions")
        unique_together = ("article", "user", "code")
        indexes = [
            models.Index(fields=["user", "status"], name="ac_user_status_idx"),
            models.Index(fields=["article", "status"], name="ac_article_status_idx"),
        ]
        ordering = ["priority", "created_at"]

    def __str__(self) -> str:
        return f"AC[{self.code}] for {self.user} on article {self.article_id}: {self.message[:50]}"


class LatexPreamble(models.Model):
    """Templates to generate 'preambolo automatico' to be included in files to typeset"""

    journal = models.ForeignKey(Journal, on_delete=models.CASCADE)
    preamble = models.TextField(null=False, blank=False)
    report_preamble = models.TextField(
        null=False,
        blank=False,
        help_text=_(
            "LaTeX preamble prepended to reviewers and "
            "editors reports. Please note that it "
            "should end with \\begin{document}."
        ),
    )

    class Meta:
        verbose_name = _("LaTeX preamble")


class WjsSection(Section):
    """A wrapper to the the "Section" model that keeps some WJS-only data."""

    section = models.OneToOneField(Section, on_delete=models.CASCADE, primary_key=True, parent_link=True)
    # Obsolete! DOIs should not depend on the the article's section.
    # We are keeping the field until we are sure that it won't be used for any future journal.
    doi_sectioncode = models.CharField(max_length=2, null=True, blank=True)
    pubid_and_tex_sectioncode = models.CharField(max_length=1, null=True, blank=True)
    description = JanewayBleachField(blank=True, default="")

    class Meta:
        verbose_name = _("WJS Section")


class BlacklistedAuthorEmail(models.Model):
    """A globally blacklisted author email.

    EO can maintain a list of emails of authors that require attention
    when they appear in a submission's author list. This is a global list
    (not journal-specific): it is mainly used to monitor authors who have
    committed misconduct in the past and should be monitored across all
    journals.

    The optional `note` field allows the EO to record why the author was
    blacklisted; this note is included in the attention condition message
    so it is visible to the EO when reviewing the flagged submission.
    """

    email = models.EmailField(
        unique=True,
        help_text=_("The email address of the blacklisted author."),
    )
    note = models.TextField(
        blank=True,
        default="",
        help_text=_("Optional note explaining why this author is blacklisted."),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["email"]
        verbose_name = _("Blacklisted author email")
        verbose_name_plural = _("Blacklisted author emails")

    def __str__(self) -> str:  # noqa: PLR6301
        return self.email


class AutomaticAssignmentAudit(models.Model):
    """
    Why a given editor was picked, captured at decision time: by the automatic assignment, or by a supervisor on
    the "Select new editor" page (``manual`` algorithm, storing the default algorithm's calculation shown there).

    Append-only log, deliberately not linked to WjsEditorAssignment: that row is hard-deleted on
    deassignment/reassignment, which is exactly when the audit history is most useful.
    ``workload_available``/``workload_cap`` hold whichever workload metric actually ran (monthly, ``brake_on``-aware
    cap from ``annotate_workload_availability`` on the default path, keyword match or not; open-articles metric on
    the special-issue/JCOM paths; the chosen candidate's figures for manual selections).
    ``workload_available_30d`` holds the trailing-30-day availability that breaks ranking ties on the
    default path (empty elsewhere).
    ``keyword_score`` is the chosen editor's weighted keyword coverage (0-1) on the default path; empty elsewhere.
    """

    class Algorithms(models.TextChoices):
        DEFAULT = "default", _("Default")
        DEFAULT_SPECIAL_ISSUE = "default_special_issue", _("Default (special issue)")
        JCOM = "jcom", _("JCOM")
        MANUAL = "manual", _("Manual selection")

    article = models.ForeignKey(
        "submission.Article",
        verbose_name=_("Article"),
        on_delete=models.CASCADE,
        related_name="automatic_assignment_audits",
    )
    editor = models.ForeignKey(
        Account,
        verbose_name=_("Editor"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)
    algorithm = models.CharField(_("Algorithm"), max_length=32, choices=Algorithms.choices)
    matched_by_keyword = models.BooleanField(_("Matched by keyword"), default=False)
    matching_keywords_count = models.PositiveIntegerField(_("Matching keywords count"), null=True, blank=True)
    max_matching_keyword_weight = models.PositiveIntegerField(_("Max matching keyword weight"), null=True, blank=True)
    workload_available = models.IntegerField(_("Available workload"), null=True, blank=True)
    workload_cap = models.IntegerField(_("Workload cap"), null=True, blank=True)
    workload_available_30d = models.IntegerField(_("Available workload (last 30 days)"), null=True, blank=True)
    keyword_score = models.FloatField(_("Keyword score"), null=True, blank=True)

    objects = AutomaticAssignmentAuditQuerySet.as_manager()

    class Meta:
        verbose_name = _("Automatic assignment audit")
        verbose_name_plural = _("Automatic assignment audits")
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return f"{self.article_id} → {self.editor_id} ({self.get_algorithm_display()})"

    @property
    def is_manual(self) -> bool:
        """Return True when the editor was picked by hand rather than by the automatic algorithm."""
        return self.algorithm == self.Algorithms.MANUAL


class AutomaticAssignmentCandidate(models.Model):
    """
    How one editor sharing a keyword with the article fared in an automatic assignment.

    Snapshot taken by the default algorithm right before assigning, so the audit page can explain the pick with
    the values the algorithm actually saw, not today's. ``position`` keeps the explanation order: the selected
    editor first, then the ranked editors, then the excluded ones.
    ``shared_keywords`` is a list of ``{"word", "article_weight", "editor_weight"}`` dicts.
    """

    audit = models.ForeignKey(
        AutomaticAssignmentAudit,
        verbose_name=_("Audit"),
        on_delete=models.CASCADE,
        related_name="candidates",
    )
    editor = models.ForeignKey(
        Account,
        verbose_name=_("Editor"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    position = models.PositiveIntegerField(_("Position"))
    rank = models.PositiveIntegerField(_("Rank"), null=True, blank=True)
    selected = models.BooleanField(_("Selected"), default=False)
    reason = models.CharField(_("Reason"), max_length=128)
    keyword_score = models.FloatField(_("Keyword score"), null=True, blank=True)
    matching_keywords_count = models.PositiveIntegerField(_("Matching keywords count"), default=0)
    shared_keywords = models.JSONField(_("Shared keywords"), default=list, blank=True)
    monthly_workload = models.IntegerField(_("Available workload"), null=True, blank=True)
    workload_30d = models.IntegerField(_("Available workload (last 30 days)"), null=True, blank=True)
    workload_cap = models.IntegerField(_("Workload cap"), null=True, blank=True)

    class Meta:
        verbose_name = _("Automatic assignment candidate")
        verbose_name_plural = _("Automatic assignment candidates")
        ordering = ["audit", "position"]

    def __str__(self) -> str:
        return f"{self.audit_id} #{self.position}: {self.editor_id} ({self.reason})"

    @property
    def shared_keywords_display(self) -> str:
        """Format the shared keywords as "<word> (article <w_A>, editor <w_E>)", "; "-separated."""
        return "; ".join(
            f"{keyword['word']} (article "
            f"{'—' if keyword['article_weight'] is None else keyword['article_weight']}, "
            f"editor {keyword['editor_weight']})"
            for keyword in self.shared_keywords
        )
