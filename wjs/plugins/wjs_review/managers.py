import datetime
from typing import TYPE_CHECKING, Iterable, List, Optional, Union

from core.models import Account
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Exists, OuterRef, Q, QuerySet, Subquery
from plugins.wjs_submission.settings import OA_CODE_TA
from review.models import ReviewAssignment, ReviewRound
from submission.models import Article

from wjs.jcom_profile.permissions import has_eo_role
from wjs.jcom_profile.utils import get_eo_user

if TYPE_CHECKING:
    from journal.models import Journal

    from .models import ArticleWorkflow, AutomaticAssignmentAudit, WjsEditorAssignment


class ArticleWorkflowQuerySet(models.QuerySet):
    def exclude_authored_by(self, user: Account) -> "ArticleWorkflowQuerySet":
        """Exclude the workflows of the articles of which the user is an author.

        The user is an author if they are a frozen author or the correspondence author (which is not always a
        frozen author). Keep in sync with the equivalent predicate in
        :py:func:`communication_utils.get_messages_related_to_me`.
        """
        return self.exclude(Q(article__frozenauthor__author=user) | Q(article__correspondence_author=user))

    def accepted_transformative_agreement(self, journal: "Journal") -> "ArticleWorkflowQuerySet":
        """Keep the accepted workflows of the journal whose article has the transformative-agreement access mode.

        These are the "maybe-TA" papers whose data the EO shares with the publisher (wjs/specs#3578).
        """
        from .models import ArticleWorkflow

        return self.filter(
            article__journal=journal,
            state=ArticleWorkflow.ReviewStates.ACCEPTED,
            article__submission_data__access_mode__code=OA_CODE_TA,
        )

    def _active_ac_exists(self, user: Account, journal: "Journal") -> Exists:
        """Return the condition "the user has an active attention condition on the workflow's article".

        It is the rule that highlights a row in the paper lists: an active AC, unread messages included, among the
        ones the user can see (see :py:meth:`AttentionConditionQuerySet.visible_to`). The filter and the annotation
        share it, so they cannot disagree.
        """
        from .models import AttentionCondition

        return Exists(
            AttentionCondition.objects.active().visible_to(user, journal).filter(article_id=OuterRef("article_id"))
        )

    def with_has_ac(self, user: Account, journal: "Journal") -> "ArticleWorkflowQuerySet":
        """Annotate each workflow with ``has_ac``: the user has an active attention condition on its article.

        :param user: the user looking at the list
        :param journal: the journal of the list, to identify the EO system user
        :return: the workflows, each with the boolean ``has_ac``
        """
        return self.annotate(has_ac=self._active_ac_exists(user, journal))

    def requiring_attention(self, user: Account, journal: "Journal") -> "ArticleWorkflowQuerySet":
        """Keep the workflows whose article has an active attention condition visible to the user.

        :param user: the user looking at the list
        :param journal: the journal of the list, to identify the EO system user
        :return: the workflows that require the user's attention
        """
        return self.filter(self._active_ac_exists(user, journal))

    def get_article_with_latest_round(self, mode: str = None) -> QuerySet:
        """
        Returns the queryset annotated with the latest round for each article. The method has four different modes,
        each imposing a condition on the review round. If the condition is not satisfied, the article is filtered out.
        This ensures that the logic is performed only on the last round. (We don't want to retrieve the latest round of
        an article that satisfies the condition, but rather the articles whose latest round satisfies the condition.)

        - "review": round must have a non-null ReviewAssignment
        - "revision": round must have a non-null EditorRevisionRequest
        - "no_revision_no_review": round must have both null ReviewAssignment and  EditorRevisionRequest
        - None: no condition, just the latest round

        """
        latest_round = ReviewRound.objects.filter(article=OuterRef("article_id")).order_by("-round_number")

        qs = self.annotate(
            round_number=Subquery(latest_round.values("round_number")[:1]),
            review_round_id=Subquery(latest_round.values("id")[:1]),
        )

        round_filter_conditions = {
            "review": ReviewRound.objects.filter(reviewassignment__isnull=False),
            "revision": ReviewRound.objects.filter(editorrevisionrequest__isnull=False),
            "no_revision_no_review": ReviewRound.objects.filter(
                reviewassignment__isnull=True, editorrevisionrequest__isnull=True
            ),
        }

        if mode in round_filter_conditions:
            qs = qs.filter(review_round_id__in=round_filter_conditions[mode].values("id"))

        return qs

    def with_completed_review_in_latest_round(self) -> QuerySet:
        """Return ArticleWorkflow with at least a completed (not declined/withdrawn) review in the latest round."""
        completed_reviews = ReviewAssignment.objects.filter(
            review_round_id=OuterRef("review_round_id"),
            is_complete=True,
            date_declined__isnull=True,
        ).exclude(decision="withdrawn")
        return self.get_article_with_latest_round().filter(Exists(completed_reviews))

    def with_unread_messages(
        self,
        user: Account = None,
        *,
        other_users_messages: bool = False,
    ) -> QuerySet:
        """
        Return every unread message the user has visibility on or every unread message whose recipient is the user.

        Also returns ones with read_by_eo=False for EO.
        :param user: the user to filter the unread messages for
        :type user: Account

        :param other_users_messages: filter every message the user has visibility on
        :type other_users_messages: bool

        :return: the queryset with unread messages
        :rtype: QuerySet
        """
        from .models import Message

        messages = Message.objects.filter(
            content_type=ContentType.objects.get_for_model(Article),
        ).exclude(
            message_type=Message.MessageTypes.NOTE,
        )
        filters = Q(messagerecipients__read=False)
        if not other_users_messages:
            filters &= Q(messagerecipients__recipient=user)
        if has_eo_role(user):
            filters |= Q(read_by_eo=False)

        messages = messages.filter(filters)
        return self.filter(article_id__in=Subquery(messages.values_list("object_id", flat=True)))

    def with_pending_reviews(self) -> QuerySet:
        """Return ArticleWorkflow with pending reviewassignment for the latest review round."""
        return self.get_article_with_latest_round("review").filter(article__reviewassignment__is_complete=False)

    def waiting_for_decision(self) -> QuerySet:
        """Return ArticleWorkflow in waiting for decision state."""
        state_filter = Q(state__in=["EditorSelected", "ToBeRevised"])
        with_at_least_one_completed_review = self.get_article_with_latest_round("review").filter(
            Q(article__reviewassignment__is_complete=True, article__reviewassignment__date_declined__isnull=True)
            & ~Q(article__reviewassignment__decision="withdrawn")
        )
        with_pending_reviews = self.with_pending_reviews()
        with_pending_revisions = self.get_article_with_latest_round("revision").filter(
            article__revisionrequest__date_completed__isnull=True
        )

        return with_at_least_one_completed_review.filter(
            state_filter
            & ~Q(id__in=with_pending_reviews.values_list("id", flat=True))
            & ~Q(id__in=with_pending_revisions.values_list("id", flat=True))
        )

    def accepted_between(
        self,
        journal: "Journal",
        since: datetime.datetime,
        until: datetime.datetime,
    ) -> "ArticleWorkflowQuerySet":
        """Return the workflows of the papers of `journal` accepted in the period `(since, until]`.

        The lower bound is excluded because it is the upper bound of the previous accepted papers digest. Only papers
        still in a post-acceptance state are returned: withdrawn papers and papers whose acceptance was rolled back
        keep their `date_accepted`, so the date alone is not enough (refs wjs/specs#1099).
        """
        # Local import: logic imports models, which imports this module.
        from .logic import states_when_article_is_considered_accepted

        return (
            self.filter(
                article__journal=journal,
                article__date_accepted__gt=since,
                article__date_accepted__lte=until,
                state__in=states_when_article_is_considered_accepted,
            )
            .select_related("article", "article__section", "article__journal")
            .order_by("article__date_accepted")
        )

    def submitted_re(self) -> QuerySet:
        """Return ArticleWorkflow with no open review requests and Assigned to Editor state articles, appeal submitted
        and major/minor revisions submitted."""
        only_active_revisions = self.get_article_with_latest_round("no_revision_no_review")
        return only_active_revisions.exclude(state="EditorToBeSelected")


class WjsEditorAssignmentQuerySet(models.QuerySet):
    def get_current(self, article: Union[Article, "ArticleWorkflow"]) -> "WjsEditorAssignment":
        """
        Get the current editor assignment for the given article.

        :param article: the article to get the current editor assignment for
        :type article: Article or ArticleWorkflow

        :return: the current editor assignment
        :rtype: WjsEditorAssignment
        """
        return self.get_all(article=article).latest()

    def get_all(self, article: Union[Article, "ArticleWorkflow"]) -> QuerySet:
        """
        Get all the editor assignments for the given article.

        :param article: the article to get the editor assignments for
        :type article: Article or ArticleWorkflow

        :return: the editor assignments for the given article
        :rtype: QuerySet
        """
        from .models import ArticleWorkflow

        if isinstance(article, ArticleWorkflow):
            article = article.article
        return self.filter(article=article)

    def get_final_reviews_in_timeframe(
        self, user: Account, states_list: List["ArticleWorkflow.ReviewStates"], timeframe: datetime.timedelta
    ) -> QuerySet:
        """
        Get the distinct editor assignments which are in the state_list of the review process
        in the timeframe.
        """

        states = Q(article__articleworkflow__state__in=states_list)
        return self.filter(Q(editor=user) & states & Q(assigned__gte=timeframe)).distinct()

    def get_pending_reviews_in_timeframe(
        self, user: Account, states_list: List["ArticleWorkflow.ReviewStates"], timeframe: datetime.timedelta
    ) -> QuerySet:
        """
        Get the distinct editor assignments which are not in the state_list of the review process
        in the timeframe.
        """

        states = Q(article__articleworkflow__state__in=states_list)
        return self.filter(Q(editor=user) & ~states & Q(assigned__gte=timeframe)).distinct()


class WorkflowReviewAssignmentQuerySet(models.QuerySet):
    """FIXME: Add filter for each method."""

    def by_current_round(self, article: Article, review_round: ReviewRound) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments for the given review round.

        :param article: the article to get the valid review assignments for
        :type article: Article

        :param review_round: review round to get the valid review assignments for
        :type review_round: ReviewRound

        :return: the review assignments for the given article
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.filter(article=article, review_round=review_round)

    def valid(self, article: Article, review_round: ReviewRound) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the valid review assignments for the given article.

        We consider "valid" every assignment where the reviewer provided a report
        or that is still pending.
        I.e. all assignments that have not been declined or withdrawn.

        :param article: the article to get the valid review assignments for
        :type article: Article

        :param review_round: review round to get the valid review assignments for
        :type review_round: ReviewRound

        :return: the valid review assignments for the given article
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.active().by_current_round(article=article, review_round=review_round)

    def not_withdrawn(self) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments that are not withdrawn.

        It does not filter by article / review round, use in conjunction with :py:meth:`by_current_round`.

        :return: review assignments that are not withdrawn
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.exclude(decision="withdrawn")

    def declined_or_withdrawn(self) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments that are either withdrawn or declined.

        It does not filter by article / review round, use in conjunction with :py:meth:`by_current_round`.

        :return: review assignments that are not withdrawn
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.filter(Q(date_declined__isnull=False) | Q(decision="withdrawn"))

    def not_declined_or_withdrawn(self) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments that are not withdrawn or declined.

        It does not filter by article / review round, use in conjunction with :py:meth:`by_current_round`.

        :return: review assignments that are not withdrawn
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.exclude(Q(date_declined__isnull=False) | Q(decision="withdrawn"))

    def active(self) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments that are not completed or with a submitted review report.

        It does not filter by article / review round, use in conjunction with :py:meth:`by_current_round`.

        :return: review assignments that are not withdrawn
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.not_declined_or_withdrawn()

    def pending(self) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments that are not completed and not declined.

        It does not filter by article / review round, use in conjunction with :py:meth:`by_current_round`.

        :return: review assignments that are not withdrawn
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.filter(is_complete=False, date_declined__isnull=True)

    def completed(self) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments that are completed with a submitted review report.

        It does not filter by article / review round, use in conjunction with :py:meth:`by_current_round`.

        :return: review assignments that are not withdrawn
        :rtype: "WorkflowReviewAssignmentQuerySet"
        """
        return self.active().filter(is_complete=True)

    def shareable_files(self, article: Article, review_round: ReviewRound) -> "WorkflowReviewAssignmentQuerySet":
        """
        Return the review assignments of the round whose attachment the editor can share with the author.

        They are the completed, not withdrawn reviews with an attachment, as offered by the editor decision form.

        :param article: the article to get the review assignments for
        :type article: Article
        :param review_round: the review round to get the review assignments for
        :type review_round: ReviewRound
        :return: the review assignments with a shareable attachment
        :rtype: WorkflowReviewAssignmentQuerySet
        """
        return (
            self.by_current_round(article=article, review_round=review_round)
            .completed()
            .exclude(review_file__isnull=True)
        )


class AttentionConditionQuerySet(models.QuerySet):
    def active(self) -> "AttentionConditionQuerySet":
        """
        Return the attention conditions that are still to be dealt with.

        :return: the active attention conditions
        :rtype: "AttentionConditionQuerySet"
        """
        from .models import AttentionCondition

        return self.filter(status=AttentionCondition.Status.ACTIVE)

    def dismissed(self) -> "AttentionConditionQuerySet":
        """
        Return the attention conditions that their user has dismissed.

        :return: the dismissed attention conditions
        :rtype: "AttentionConditionQuerySet"
        """
        from .models import AttentionCondition

        return self.filter(status=AttentionCondition.Status.DISMISSED)

    def displayable(self) -> "AttentionConditionQuerySet":
        """
        Return the attention conditions that can be shown to their user: the active and the dismissed ones.

        :return: the active and dismissed attention conditions
        :rtype: "AttentionConditionQuerySet"
        """
        from .models import AttentionCondition

        return self.filter(status__in=(AttentionCondition.Status.ACTIVE, AttentionCondition.Status.DISMISSED))

    def for_code(self, code: str) -> "AttentionConditionQuerySet":
        """
        Return the attention conditions with the given code.

        :param code: the functional code of the attention condition
        :type code: str
        :return: the attention conditions with that code
        :rtype: "AttentionConditionQuerySet"
        """
        return self.filter(code=code)

    def for_articles(self, article_ids: Iterable[int]) -> "AttentionConditionQuerySet":
        """
        Return the attention conditions of the given articles.

        :param article_ids: the ids of the articles
        :type article_ids: Iterable[int]
        :return: the attention conditions of the articles
        :rtype: "AttentionConditionQuerySet"
        """
        return self.filter(article_id__in=article_ids)

    def by_user_and_relevance(self) -> "AttentionConditionQuerySet":
        """
        Order the attention conditions by user, then by relevance: active, dismissed, resolved, then by priority.

        Used by the page that lists all the ACs of an article grouped per user: the ordering by user comes
        first, so that the rows of one user are contiguous and can be grouped as they are read.

        :return: the attention conditions, ordered by user and relevance
        :rtype: "AttentionConditionQuerySet"
        """
        from .models import AttentionCondition

        by_status = models.Case(
            models.When(status=AttentionCondition.Status.ACTIVE, then=0),
            models.When(status=AttentionCondition.Status.DISMISSED, then=1),
            models.When(status=AttentionCondition.Status.RESOLVED, then=2),
            default=3,
            output_field=models.IntegerField(),
        )
        return self.order_by(
            "user__last_name",
            "user__first_name",
            "user_id",
            by_status,
            "priority",
            "created_at",
        )

    def visible_to(self, user: Account, obj: Optional[Union[Article, "Journal"]]) -> "AttentionConditionQuerySet":
        """
        Return the attention conditions that the given user is entitled to see.

        Everybody sees their own ACs. EO people see also some ACs of the EO system user, which owns every AC
        of the "eo" role (wjs-help#207), of the journal of ``obj``:

        - the unread-messages AC, which belongs to the editorial office as a whole (for EO it depends on the
          article's messages being flagged read_by_eo, not on who the recipient is);
        - any other AC only if they have no displayable row of their own with the same code on the same article.

        The "no displayable own row" condition prevents a duplicate when an EO person also holds a role
        (director, editor, typesetter) that shares the code: the personal row wins.
        EO people may dismiss and restore the EO system user's rows (see ``ac_service.can_toggle_dismissal``).

        :param user: the user looking at the attention conditions
        :type user: Account
        :param obj: the article or the journal the attention conditions refer to, to identify the EO system user;
            when None (e.g. a press-level page, with no journal in the request) only the user's own ACs are returned
        :type obj: Optional[Union[Article, "Journal"]]
        :return: the attention conditions visible to the user
        :rtype: "AttentionConditionQuerySet"
        """
        from .ac_service import HAS_UNREAD_MESSAGE

        if obj is None or not has_eo_role(user):
            return self.filter(user=user)
        own_displayable_row = self.model.objects.displayable().filter(
            article_id=OuterRef("article_id"), code=OuterRef("code"), user=user
        )
        return self.filter(
            Q(user=user)
            | Q(user=get_eo_user(obj)) & (Q(code=HAS_UNREAD_MESSAGE) | ~models.Exists(own_displayable_row))
        )


class PastEditorAssignmentQuerySet(models.QuerySet):
    def for_editor(self, article: Article, editor: Account) -> "QuerySet":
        """
        Get the past assignments of ``editor`` on ``article``.

        This is the single definition of "the user has a past assignment on the article": the editor type, the
        former-editor template filters, the role cache and the visibility checks must all go through it.

        :param article: the article the editor was assigned to
        :type article: Article
        :param editor: the (former) editor
        :type editor: Account

        :return: the editor's past assignments for the article
        :rtype: QuerySet
        """
        return self.filter(article=article, editor=editor)


class AutomaticAssignmentAuditQuerySet(models.QuerySet):
    def for_journal(self, journal: "Journal") -> QuerySet:
        """Return the audit rows for articles of the given journal."""
        return self.filter(article__journal=journal)

    def for_article_id(self, article_id: int) -> QuerySet:
        """Return the audit rows of the given article, newest first, with their candidates."""
        return (
            self.filter(article_id=article_id)
            .select_related("article__articleworkflow", "editor")
            .prefetch_related("candidates__editor")
            .order_by("-created_at", "-pk")
        )

    def for_article_and_editor(self, article: Article, editor: Account) -> QuerySet:
        """Return the audit rows in which ``editor`` was picked for ``article``."""
        return self.filter(article=article, editor=editor)

    def latest_for_article(self, article: Article) -> Optional["AutomaticAssignmentAudit"]:
        """Return the most recent audit row for the given article, or None."""
        return self.filter(article=article).order_by("-created_at", "-pk").first()
