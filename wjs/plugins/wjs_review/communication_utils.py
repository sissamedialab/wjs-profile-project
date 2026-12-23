"""
Utility functions related to the communication system.

Keeping here also anything that we might want to test easily 🙂.
"""

import dataclasses
import datetime
from typing import Optional, Union

import html2text
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.db.models import Exists, OuterRef, Q, QuerySet
from journal.models import Journal
from review import models as review_models
from submission.models import Article
from utils.logger import get_logger
from utils.management.commands.test_fire_event import create_fake_request
from utils.setting_handler import get_setting

from wjs.jcom_profile import constants
from wjs.jcom_profile.constants import EO_GROUP
from wjs.jcom_profile.permissions import (
    has_director_role,
    has_eo_role,
    has_typesetter_role,
)
from wjs.jcom_profile.utils import get_eo_user, render_template_from_setting

from . import permissions
from .models import ArticleWorkflow, Message, MessageRecipients, Reminder
from .role_cache import CURRENT_REVIEWER_ROLE, get_or_refresh_role_cache_entry

Account = get_user_model()
logger = get_logger(__name__)

MESSAGE_TYPE_ICONS = {
    Message.MessageTypes.SYSTEM: "bi-gear-fill",
    Message.MessageTypes.HIJACK: "bi-person-gear",
    Message.MessageTypes.NOTE: "bi-pencil-fill",
    Message.MessageTypes.USER: "bi-chat-square-text",
    None: "bi-funnel-fill",
}


@dataclasses.dataclass
class UnregisteredRecipient:
    """
    Stand-in for the recipient of a notification that has no Account.

    The notification machinery needs an email address to send the notification to and, in order to render
    the header of the email, to know whether the recipient may see the list of the authors of the paper
    (see Message._get_header_context): it cannot answer the latter with the usual permissions functions,
    because they query the DB with the recipient, and this recipient does not exist in the DB.

    Message.recipients can only point to accounts, so such a recipient is not stored on the message: it
    receives the email, but it does not appear among the recipients of the message.
    """

    email: str
    full_name: str = ""
    may_see_authors: bool = False

    def __str__(self):
        """Show the name (or, lacking that, the email) of this recipient."""
        return self.full_name or self.email


def _user_has_eo_group(user: Account) -> bool:
    """Return whether user belongs to EO group, memoizing result on the user instance."""
    cached = getattr(user, "_wjs_is_eo_user", None)
    if cached is not None:
        return cached

    prefetched_groups = getattr(user, "_prefetched_objects_cache", {}).get("groups")
    if prefetched_groups is not None:
        value = any(group.name == constants.EO_GROUP for group in prefetched_groups)
    else:
        value = user.groups.filter(name=constants.EO_GROUP).exists()
    user._wjs_is_eo_user = value
    return value


def get_messages_related_to_me(
    user: Account, article: Article | None = None, journal: Journal | None = None
) -> QuerySet[Message]:
    """Return a queryset of messages that can be of interest to the given user.

    Visibility depends on the user's role:

    - EO / superusers: all messages, plus notes written by EO members;
    - directors: all messages but notes, plus their own notes; papers they authored are excluded
      unless they are actor / recipient;
    - everybody else: messages they wrote or received.

    On top of that, everybody sees "generic" messages (without recipients) and users with the typesetter
    role on the journal (even if not assigned to the paper) also see notes written by EO members; for a
    director who is also a typesetter, this wins over the authored papers exclusion (only for EO notes).
    """
    content_type = ContentType.objects.get_for_model(Article)

    # Track read status: this query is used to annotate messages as read (if recipient and mark as read) or
    # actor/sender (and in this case the read status is implied)
    _filter = MessageRecipients.objects.filter(
        Q(
            message_id=OuterRef("id"),
            recipient=user,
            read=True,
        )
        |
        # Messages written are considered "read"
        # This is useful in the timeline sidebar to easily mute/unmute messages by their "read" status
        Q(
            message_id=OuterRef("id"),
            message__actor=user,
        ),
    )

    if article:
        # Get messages for this article...
        by_article = Q(Q(content_type=content_type) & Q(object_id=article.pk))
        journal = article.journal
    elif journal:
        # Get messages linked to all article objects in the ...
        journal_articles = Article.objects.filter(journal=journal).values_list("id", flat=True)
        by_article = Q(Q(content_type=content_type) & Q(object_id__in=journal_articles))
    else:
        msg = "get_messages_related_to_me requires either an article object or journal."
        logger.error(msg, stack_info=True)
        raise RuntimeError(msg)

    # Exists subqueries that replace M2M joins (no fan-out, no distinct() needed).
    # has_recipient: True if the current user is a recipient of this message
    # has_any_recipient: True if this message has any recipient at all (used for "generic" messages)
    has_recipient = Exists(MessageRecipients.objects.filter(message_id=OuterRef("pk"), recipient=user))
    has_any_recipient = Exists(MessageRecipients.objects.filter(message_id=OuterRef("pk")))

    excluded = None
    # Use a subquery instead of Q(actor__groups__name=EO_GROUP) to avoid a JOIN that would cause fan-out
    eo_users = Account.objects.filter(groups__name=EO_GROUP)
    # EO notes: notes created by any member of the EO group
    eo_notes = Q(message_type=Message.MessageTypes.NOTE) & Q(actor__in=eo_users)
    is_eo_or_staff = user.is_superuser or has_eo_role(user)
    # Typesetters (role-based, not only the one assigned to the paper) also see the EO notes (wjs/specs#3491).
    # EO/staff already see the EO notes: skip the role query for them.
    sees_eo_notes_as_typesetter = not is_eo_or_staff and has_typesetter_role(journal, user)
    if is_eo_or_staff:
        # EO/staff have access to all the messages (excluding the generic users notes) + EO personal notes
        by_current_user = eo_notes | Q(
            # - All non notes messages (pk__gt=0 is used to have an always true condition)
            ~Q(message_type=Message.MessageTypes.NOTE)
            & Q(pk__gt=0),
        )
    elif has_director_role(journal=journal, user=user):
        # Director have access to all the messages (excluding the generic users notes) + my personal notes
        by_current_user = Q(
            # - Personal notes
            Q(message_type=Message.MessageTypes.NOTE)
            & Q(actor=user),
        ) | Q(
            # - All non notes messages (pk__gt=0 is used to have an always true condition)
            ~Q(message_type=Message.MessageTypes.NOTE)
            & Q(pk__gt=0),
        )
        # for directors we want to exclude papers for which they are an author (unless they are actor / recipient)
        # (frozen author or correspondence author; keep in sync with ArticleWorkflowQuerySet.exclude_authored_by)
        authored_articles = Article.objects.filter(
            Q(frozenauthor__author=user) | Q(correspondence_author=user)
        ).values_list("pk", flat=True)
        # We must use a negative Q syntax + filter (applied last at the end of the function) because using
        # exclude function creates wrong queries: we must then use a filter and NOT query
        # _has_recipient annotation avoids the M2M JOIN on recipients
        authored_by_director = (
            # Exclude all the authored articles
            Q(content_type=content_type)
            & Q(object_id__in=authored_articles)
            # Unless the director is recipient / actor
            & ~Q(actor=user)
            & ~Q(_has_recipient=True)
        )
        if sees_eo_notes_as_typesetter:
            # Unless it's an EO note and the director is also a typesetter: the typesetter rule wins (wjs/specs#3491)
            authored_by_director &= ~eo_notes
        excluded = ~authored_by_director
    else:
        # if they have some relation with me
        # _has_recipient annotation avoids the M2M JOIN on recipients
        by_current_user = Q(actor=user) | Q(_has_recipient=True)
    if sees_eo_notes_as_typesetter:
        # Added on top of the role branch above, so that e.g. a director-typesetter sees both.
        by_current_user |= eo_notes
    # if they are "generic" messages (no recipients at all)
    generic_message = Q(_has_any_recipient=False)
    messages = (
        Message.objects.annotate(
            _has_recipient=has_recipient,
            _has_any_recipient=has_any_recipient,
        )
        .filter(by_article & Q(by_current_user | generic_message))
        # Hijack notifications are not shown in the timeline as they are a duplicate of the original message
        .exclude(message_type=Message.MessageTypes.HIJACK)
        .annotate(read=Exists(_filter))
        .order_by("-created")
    )
    if excluded:
        # exclusion must be applied last to simplify the ORM work when building the query
        messages = messages.filter(excluded)
    # select_related/prefetch_related eliminate N+1 queries during rendering
    return messages.select_related("actor", "content_type").prefetch_related("recipients", "attachments", "target")


def get_system_user(journal: Journal | None = None) -> Account:
    """Return the system user / technical account (wjs-support)."""
    email = get_setting("general", "support_email", journal=journal).value
    try:
        account = Account.objects.get(email=email)
    except Account.DoesNotExist as e:
        logger.error(
            "Cannot find system user wjs-suppor. Did the email change?"
            f' Ensure that the "WJS Support" (staff) accoung has the correct email ({email})"',
        )
        raise e
    return account


def get_director_user(obj: Union[Article, Journal]) -> Account:
    """Return the director of the journal."""
    journal = getattr(obj, "journal", obj)
    directors = Account.objects.filter(
        accountrole__role__slug=constants.DIRECTOR_ROLE,
        accountrole__journal=journal,
    )
    # NB: chaining filter() on a multi-valued relation creates a new join on AccountRole, so the journal condition
    # must be repeated here, otherwise a main director of _another_ journal would match
    main_directors = directors.filter(
        accountrole__role__slug=constants.DIRECTOR_MAIN_ROLE,
        accountrole__journal=journal,
    )
    if directors.count() == 1:
        return directors.first()
    elif directors.count() > 1:
        if main_directors.count() > 1:
            logger.error(
                f"Journal {journal.code} has {main_directors.count()} main directors!"
                " Picking a random one, this can have unintended consequences..."
                " Please enroll only one director (manager -> roles -> director-main -> view enrolled users)",
            )
            return main_directors.first()
        elif main_directors.count() == 1:
            return main_directors.first()
        else:
            logger.error(
                f"Journal {journal.code} has no main director, but multiple directors!"
                " Picking a random one, this can have unintended consequences..."
                " With multiple directors, please enroll at most one main director "
                " (manager -> roles -> director-main -> view enrolled users)",
            )
            return directors.order_by("id").first()
    else:
        logger.error(
            f"Journal {journal.code} has no directors!"
            " Using the EO system user and hoping for the best..."
            " Please enrol one director (manager -> enrol users)",
        )
        return get_eo_user(obj)


def log_operation(
    message_subject: str,
    message_body: str = "",
    article: Article | None = None,
    journal: Journal | None = None,
    actor: Account | None = None,
    hijacking_actor: Account | None = None,
    notify_actor: bool = False,
    recipients: list[Account] | None = None,
    unregistered_recipients: list[UnregisteredRecipient] | None = None,
    message_type: Message.MessageTypes = Message.MessageTypes.SYSTEM,
    verbosity: Message.MessageVerbosity = Message.MessageVerbosity.FULL,
    flag_as_read: bool = False,
    flag_as_read_by_eo: bool = False,
) -> Message:
    """
    Create a Message to log something. Send out notifications as needed.

    :param article: the article to which the message refers
    :param message_subject: the subject of the message
    :param message_body: the body of the message
    :param actor: the actor of the message
    :param hijacking_actor: the hijacker of the message
    :param notify_actor: whether to notify the actor
    :param recipients: the recipients of the message
    :param unregistered_recipients: recipients that have no Account (see UnregisteredRecipient): they are
    notified by email, but they are not stored among the recipients of the message
    :param message_type: the type of the message
    :param flag_as_read: whether to flag the message as read for all recipients
    :param flag_as_read_by_eo: whether to flag the message as read by eo

    :return: the created message
    :rtype: Message
    """
    # safeguards to provide improved error messages due to incompatible argument change
    if article and isinstance(article, Article):
        content_type = ContentType.objects.get_for_model(article)
        journal = article.journal
        eo_user = get_eo_user(article)
        object_id = article.pk
    elif journal and isinstance(journal, Journal):
        content_type = ContentType.objects.get_for_model(journal)
        eo_user = get_eo_user(journal)
        object_id = journal.pk
    else:
        raise ValueError("Either article or journal must be provided - Verify compatibility with updated signature")
    if not actor:
        actor = get_system_user(journal=journal)
        notify_actor = False

    message = Message.objects.create(
        actor=actor,
        subject=message_subject,
        body=message_body,
        message_type=message_type,
        verbosity=verbosity,
        content_type=content_type,
        object_id=object_id,
        hijacking_actor=hijacking_actor,
        read_by_eo=flag_as_read_by_eo,
    )
    if recipients:
        message.recipients.set(recipients)
    if flag_as_read:
        MessageRecipients.objects.filter(message=message).update(read=True)
    # Message to self are considered read
    MessageRecipients.objects.filter(message=message, recipient=actor).update(read=True)
    # Message to eo_user are considered read
    MessageRecipients.objects.filter(message=message, recipient=eo_user).update(read=True)

    # -- Materialized AC updates --
    # The recipients that are left with an unread message get HAS_UNREAD_MESSAGE.
    # NB: local import to break the circular dependency
    # communication_utils -> ac_service -> conditions -> logic -> communication_utils
    from . import ac_service

    ac_service.sync_unread_message_acs_for_message(message)

    message.emit_notification(unregistered_recipients=unregistered_recipients)
    if notify_actor and hijacking_actor:
        fake_request = create_fake_request(user=None, journal=article.journal)
        hijack_subject = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="hijack_notification_subject",
            journal=journal,
            request=fake_request,
            context={"original_subject": message_subject, "original_body": message_body, "hijacker": hijacking_actor},
            template_is_setting=True,
        )
        hijack_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="hijack_notification_body",
            journal=journal,
            request=fake_request,
            context={"original_subject": message_subject, "original_body": message_body, "hijacker": hijacking_actor},
            template_is_setting=True,
        )
        log_operation(
            message_subject=hijack_subject,
            message_body=hijack_body,
            article=article,
            journal=journal,
            recipients=[actor],
            verbosity=Message.MessageVerbosity.FULL,
            message_type=Message.MessageTypes.HIJACK,
            flag_as_read=True,
            flag_as_read_by_eo=True,
        )
    return message


def sender_signature_role(workflow: ArticleWorkflow, user: Account) -> str:
    """
    Return the role words that sign a message sent by ``user`` about the paper of ``workflow``.

    The roles are checked in this order (the first match wins): EO ("Editorial Office"), current editor-in-charge
    ("Editor-in-charge"), main director, other director. Directors sign as "Director" when the journal's
    ``directors_sign_as_director`` setting is true; otherwise the main director signs as "Editor-in-chief" and the
    other directors as "Deputy Editor". Anyone else gets an empty string.

    Used by both the "write a message" signature and the ``editor_assignment_manual_body`` setting
    (``sender_role_label``), so that they always agree.
    """
    if permissions.has_eo_role_by_article(workflow, user):
        return "Editorial Office"
    # NB: we generally use the "section-editor" role, not Janeway's all-mighty "editor" role.
    if permissions.is_article_editor(workflow, user):
        return "Editor-in-charge"
    is_main_director = permissions.has_main_director_role_by_article(workflow, user)
    if not is_main_director and not permissions.has_director_role_by_article(workflow, user):
        return ""
    if get_setting("wjs_review", "directors_sign_as_director", workflow.article.journal).processed_value:
        return "Director"
    return "Editor-in-chief" if is_main_director else "Deputy Editor"


def role_for_article(  # noqa: PLR0911
    article: Article,
    user: Account,
    *,
    message_recipient_style: bool = False,
) -> str:
    """
    Return a role slug that describes the role of the given user on the article.

    It is possible for a user to have more than one role on one article, this function imposes a sort of "hierarchy" of
    the roles and returns the most "appropriate".
    """
    if _user_has_eo_group(user):
        # No need to return the role of EO if it's used in a message-recipients list
        return "" if message_recipient_style else constants.EO_GROUP

    role = get_or_refresh_role_cache_entry(article=article, user=user)

    if role in (constants.REVIEWER_ROLE, CURRENT_REVIEWER_ROLE):
        if message_recipient_style:
            return constants.REVIEWER_ROLE if role == CURRENT_REVIEWER_ROLE else f"past {constants.REVIEWER_ROLE}"
        return constants.REVIEWER_ROLE

    return role


def update_date_send_reminders(assignment: review_models.ReviewAssignment, new_assignment_date_due: datetime.datetime):
    """Update reminders' sending date when the assignment due date changes.

    As per specs#620:
    - If new due date - old due date (Δt) > clemency time
      - all reminders are marked as not sent and their send date is updated by Δt
    - If new due date - old due date (Δt) <= clemency time
      - all non sent reminders send date is updated by Δt
      - all sent reminder are unchanged
    """
    # The business-logic ensures that all reminders that I have reated to this assignment are "good"
    # reminders. I.e. there is no need to distinguish between REEA and REWR reminders (using, for instance, the
    # assignment.date_accepted). I only need to tweak the date_due of all.

    # TODO: can I turn this in to an SQL "UPDATE"?
    reminders = Reminder.objects.filter(
        content_type=ContentType.objects.get_for_model(assignment),
        object_id=assignment.id,
    )
    date_due = assignment.date_due if isinstance(assignment.date_due, datetime.date) else assignment.date_due.date()
    delta = new_assignment_date_due - date_due
    for reminder in reminders:
        if delta.days > reminder.clemency_days:
            reminder.date_sent = None
            reminder.date_due += delta
            reminder.save()
        else:
            if reminder.date_sent:
                continue
            else:
                reminder.date_due += delta
                reminder.save()


def should_notify_actor():
    """Tell if we should notify the actor of the message."""
    from core.middleware import GlobalRequestMiddleware

    request = GlobalRequestMiddleware.get_current_request()
    try:
        return not request.session.get("silent_hijack", False)
    except AttributeError:
        # session might not be available in tests / non sync code, in this case we don't want notifications anyway
        return False


def group_messages_by_version(
    article: Article, messages: QuerySet[Message], filters: Optional[dict[str, str]] = None
) -> dict[str, list[Message]]:
    """
    Group messages by version.

    Version is determined by the date of the review round or typesetting round that the message is related to.

    :param article: the article to which the messages refer
    :type article: Article
    :param messages: the messages to group
    :type messages: QuerySet[Message]
    :param filters: filters to apply to the messages
    :type filters: dict[str, str]
    :return: a dictionary where keys are review or typesetting rounds and values are lists of messages.
        All existing versions are included, even if there are no messages related to them.
    :rtype: dict[str, list[Message]]
    """
    if filters:
        for filter_key, filter_value in filters.items():
            if filter_value:
                messages = messages.filter(**{filter_key: filter_value})
    review_rounds = article.reviewround_set.all().order_by("-date_started")
    typesetting_rounds = article.typesettinground_set.all().order_by("-date_created")
    # Create a cumulative list of dates at which each review and typesetting round has stated and order them
    cutoff_dates = {
        **{tr.date_created: tr for tr in typesetting_rounds},
        **{rr.date_started: rr for rr in review_rounds},
    }
    # when a paper is newly submitted and there is no review-round yet, we return an "unset" version
    # (the template knows how to process this)
    if not cutoff_dates:
        return {"unset": list(messages)}
    # Prepare a data structure to accomodate messages grouped by review-date
    timeline = {cutoff_dates[d]: [] for d in list(cutoff_dates.keys())}

    # Scan through the ordered messages. Accumulate them under the current date (head) until they become older than it.
    # Then move to the next younger date and accumulate the messages under that one.
    dates = iter(sorted(cutoff_dates.keys(), reverse=True))  # NB: dates are sorted: newest first
    try:
        head = next(dates)
        for message in messages.order_by("-created"):  # NB: sort messages also: newset first
            if message.created >= head:
                timeline[cutoff_dates[head]].append(message)
            else:
                try:
                    head = next(dates)
                except StopIteration:
                    logger.debug(f"Message {message.pk} ({message.created}) is older that oldest round ({head})")
                timeline[cutoff_dates[head]].append(message)
    except StopIteration:
        pass

    return timeline


def notify_async_event(
    message_subject: str,
    message_body: str,
    recipients: list[Account],
    article: Article,
):
    """
    Send an email to notify some event related to an async task.

    Mainly used for galley generation.

    The subject is prefixed with the preprint ID, so that the recipient can tell the papers apart (see specs#3531).
    """
    if not recipients:
        logger.error(f'Notification of async event ("{message_subject}") with recipients! Setting EO and proceeding.')
        recipients = [get_eo_user(article)]

    send_mail(
        subject=f"[{article.articleworkflow.preprint_id}] {message_subject}",
        message=html2text.html2text(message_body),
        html_message=message_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[recipient.email for recipient in recipients],
        fail_silently=False,
    )
