"""Tests related to the communication system."""

import datetime
from collections.abc import Callable
from io import BytesIO, StringIO
from typing import Optional

import freezegun
import html2text
import pytest
from core import files as core_files
from core.middleware import GlobalRequestMiddleware
from django.contrib.auth import get_user_model, login
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files import File as DjangoFile
from django.core.handlers.base import BaseHandler
from django.http import HttpRequest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localtime, now
from hijack.middleware import HijackUserMiddleware
from journal.models import Journal
from plugins.wjs_review import views
from plugins.wjs_review.forms import MessageForm, SupervisorAssignEditorForm
from plugins.wjs_review.logic import (
    BLOCKED_MESSAGING_STATES,
    AssignToReviewer,
    AuthorHandleRevisionObsolete,
    HandleDecision,
    HandleMessage,
)
from plugins.wjs_review.models import (
    ArticleWorkflow,
    EditorRevisionRequest,
    Message,
    MessageRecipients,
    PastEditorAssignment,
    WjsEditorAssignment,
)
from plugins.wjs_review.views import ArticleMessages
from review import models as review_models
from review.const import ReviewerDecisions
from submission.models import Article
from utils import setting_handler

from wjs.jcom_profile import constants
from wjs.jcom_profile.models import JCOMProfile
from wjs.jcom_profile.permissions import get_hijacker, has_director_role, has_eo_role
from wjs.jcom_profile.utils import get_eo_user

from ..communication_utils import (
    get_director_user,
    get_messages_related_to_me,
    log_operation,
    role_for_article,
    sender_signature_role,
    should_notify_actor,
)
from . import conftest
from .conftest import _assign_article
from .test_helpers import _create_review_assignment

Account = get_user_model()


@pytest.mark.django_db
def test_user_sees_article_generic_messages(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """Test that a user sees a message that has no recipients, even if the user is not the actor."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.id,
    )
    assert msg.recipients.count() == 0
    messages = get_messages_related_to_me(tuvok, article)
    assert messages.count() == 1
    assert messages.first() == msg


@pytest.mark.django_db
def test_view_includes_messages_to_eo(
    article: Article,
    eo_user: JCOMProfile,
    fake_request: HttpRequest,
    author: JCOMProfile,
    normal_user: JCOMProfile,
    eo_group: Group,
):
    """Test that the ArticleMessages view collects messages for EO.

    Remember that
    - messages to the EO can be written by everyone (e.g. by the author of a paper)
    - messages to the EO have the EO system-user as recipient: it's not a "real" person!
    - any normal person with the EO group should be able to see messages to the EO system-user.
    """
    msg = Message.objects.create(
        actor=author,
        subject="Ciaone",
        body="Ciaone grosso",
        message_type=Message.MessageTypes.USER,
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(eo_user)

    view = ArticleMessages()
    view.kwargs = {"pk": article.articleworkflow.pk}
    view.args = []
    # NB: the eo_user is the "system" EO user,
    # while normal_user is a real person witht the EO group
    normal_user.groups.add(eo_group)
    fake_request.user = normal_user
    view.request = fake_request
    view.load_initial(request=fake_request)

    # The list of messages should contain the message for the EO
    messages = view.get_queryset()
    assert messages.count() == 1
    assert messages.get().actor == author.janeway_account

    # There should be only one recipient for that message, and it should be the EO user
    recipients = messages.get().recipients.all()
    assert recipients.count() == 1
    assert recipients.get() == eo_user.janeway_account

    # Sanity check
    assert eo_user != normal_user


@pytest.mark.django_db
def test_toggling_read_by_eo_also_toggles_eo_recipient_read_flag(
    article: Article,
    eo_user: JCOMProfile,
    author: JCOMProfile,
    normal_user: JCOMProfile,
    eo_group: Group,
    client: Client,
):
    """
    Test that read-by-eo and EO-recipient read flags are in sync.

    When read-by-eo is toggled, if the EO system-user is among the message recipients, that recipient "read" flag
    should also be toggled.

    """
    msg = Message.objects.create(
        actor=author,
        subject="Ciaone",
        body="Ciaone grosso",
        message_type=Message.MessageTypes.USER,
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(eo_user)
    assert (
        MessageRecipients.objects.get(
            message=msg,
            recipient=eo_user,
        ).read
        is False
    )

    url = reverse("wjs_message_toggle_read_by_eo", kwargs={"message_id": msg.pk})
    normal_user.groups.add(eo_group)
    client.force_login(normal_user)
    # toggle to on...
    client.post(
        url,
        data={
            # Remember that the form is istantiated with a prefix!
            f"toggle-eo-{msg.pk}-read_by_eo": "on",
        },
    )
    msg.refresh_from_db()
    assert msg.read_by_eo is True
    assert (
        MessageRecipients.objects.get(
            message=msg,
            recipient=eo_user,
        ).read
        is True
    )
    # ...and toggle to off
    client.post(url, data={})
    msg.refresh_from_db()
    assert msg.read_by_eo is False
    assert (
        MessageRecipients.objects.get(
            message=msg,
            recipient=eo_user,
        ).read
        is False
    )


@pytest.mark.parametrize(
    "message_type,sent",
    (
        (Message.MessageTypes.SYSTEM, True),
        (Message.MessageTypes.USER, True),
        (Message.MessageTypes.NOTE, False),
    ),
)
@pytest.mark.django_db
def test_emit_message_email_by_types(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    message_type,
    sent,
    eo_group: Group,
):
    """Test email emitted from a message of different types contains full generated subject if sent."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
        message_type=message_type,
    )
    msg.recipients.add(tuvok)
    msg.emit_notification()
    if sent:
        email = mail.outbox[0]
        assert email.subject.startswith(f"[{article.journal.code}] ")
        assert str(article.pk) in email.subject
        assert str(article.section) in email.subject
    else:
        assert len(mail.outbox) == 0


@pytest.mark.parametrize(
    "message_verbosity,sent",
    (
        (Message.MessageVerbosity.FULL, True),
        (Message.MessageVerbosity.TIMELINE, False),
        (Message.MessageVerbosity.EMAIL, True),
    ),
)
@pytest.mark.django_db
def test_emit_message_email_by_verbosity(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    message_verbosity,
    sent,
    eo_group: Group,
):
    """Test email emitted from a message of different verbosity contains full generated subject if sent."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
        verbosity=message_verbosity,
    )
    msg.recipients.add(tuvok)
    msg.emit_notification()
    if sent:
        email = mail.outbox[0]
        assert email.subject.startswith(f"[{article.journal.code}] ")
        assert str(article.pk) in email.subject
        assert str(article.section) in email.subject
    else:
        assert len(mail.outbox) == 0


@pytest.mark.parametrize("has_marker", (True, False))
@pytest.mark.django_db
def test_emit_message_email_reduced(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    has_marker: bool,
    eo_group: Group,
):
    """Test email message is truncated on marker depending on message content."""

    msg1 = "<p>First paragraph</p>"
    msg2 = "<p>Second paragraph</p>"
    if has_marker:
        msg = f"{msg1}{Message.SPLIT_MARKER}{msg2}"
    else:
        msg = f"{msg1}{msg2}"

    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body=msg,
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(tuvok)
    msg.emit_notification()
    email = mail.outbox[0]
    html_body = email.alternatives[0][0]
    workflow = article.articleworkflow
    workflow_url = article.journal.site_url(workflow.get_absolute_url())
    if has_marker:
        assert "read more" in html_body
        assert "read more" in email.body
        assert msg1 in html_body
        assert msg2 not in html_body
        assert html2text.html2text(msg1) in email.body
        assert html2text.html2text(msg2) not in email.body
        assert Message.SPLIT_MARKER not in html_body
        # Split marker is preserved in Django Message instance body
        assert Message.SPLIT_MARKER in msg.body
        assert workflow_url in html_body.replace("\n", "")
        assert workflow_url in email.body.replace("\n", "")
        assert f"message-item-{msg.pk}" in html_body
        assert f"message-item-{msg.pk}" in email.body
        assert reverse("wjs_article_messages", kwargs={"pk": article.articleworkflow.pk}) in html_body.replace(
            "\n", ""
        )
        assert reverse("wjs_article_messages", kwargs={"pk": article.articleworkflow.pk}) in email.body.replace(
            "\n", ""
        )
    else:
        assert "Read more" not in html_body
        assert "Read more" not in email.body
        assert msg1 in html_body
        assert msg2 in html_body
        assert html2text.html2text(f"{msg1}{msg2}") in email.body
        assert Message.SPLIT_MARKER not in html_body
        assert Message.SPLIT_MARKER not in msg.body
        # Link to the article status page
        assert workflow_url in html_body.replace("\n", "")
        assert workflow_url in email.body.replace("\n", "")
        assert f"message-item-{msg.pk}" not in html_body
        assert f"message-item-{msg.pk}" not in email.body
        assert reverse("wjs_article_messages", kwargs={"pk": article.articleworkflow.pk}) not in html_body.replace(
            "\n", ""
        )
        assert reverse("wjs_article_messages", kwargs={"pk": article.articleworkflow.pk}) not in email.body.replace(
            "\n", ""
        )


@pytest.mark.django_db
def test_emit_message_email_with_several_markers(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    eo_group: Group,
):
    """Test email message is truncated on the first marker when the body contains more than one."""
    msg1 = "<p>First paragraph</p>"
    msg2 = "<p>Second paragraph</p>"
    msg3 = "<p>Third paragraph</p>"
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body=f"{msg1}{Message.SPLIT_MARKER}{msg2}{Message.SPLIT_MARKER}{msg3}",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(tuvok)
    msg.emit_notification()
    assert len(mail.outbox) == 1, "One email must be sent"
    html_body = mail.outbox[0].alternatives[0][0]
    assert msg1 in html_body, "The teaser must contain the text before the first marker"
    assert "read more" in html_body, "The teaser must link to the full message"
    assert msg2 not in html_body, "The teaser must stop at the first marker"
    assert msg3 not in html_body, "The teaser must stop at the first marker"
    assert Message.SPLIT_MARKER not in html_body, "No marker must be left in the email"


@pytest.mark.parametrize(
    "body,expected",
    (
        ("<p>Thank you for submitting [...] the paper.</p>", "<p>Thank you for submitting  the paper.</p>"),
        (
            "<p>as soon as possible [...].</p><p>more [...]<br>end</p>",
            "<p>as soon as possible .</p><p>more <br>end</p>",
        ),
        ("<p>No marker</p>", "<p>No marker</p>"),
        ("[...]", ""),
        ("", ""),
    ),
)
def test_strip_split_marker(body: str, expected: str):
    """Test that every split marker is removed from a text, and nothing else."""
    assert Message.strip_split_marker(body) == expected, "Every split marker must be removed, nothing else"


@pytest.mark.parametrize(
    "message_type,marker_kept",
    (
        (Message.MessageTypes.SYSTEM, False),
        (Message.MessageTypes.USER, True),
        (Message.MessageTypes.NOTE, True),
        (Message.MessageTypes.HIJACK, True),
    ),
)
def test_message_display_body_strips_marker_only_for_system(message_type: str, marker_kept: bool):
    """Test that the body shown on the site hides the split marker of system messages only."""
    msg = Message(body=f"<p>before</p>{Message.SPLIT_MARKER}<p>after</p>", message_type=message_type)
    assert "<p>before</p>" in msg.display_body, "The full text must be shown"
    assert "<p>after</p>" in msg.display_body, "The full text must be shown"
    assert (Message.SPLIT_MARKER in msg.display_body) is marker_kept, "Marker stripped only for system messages"


@pytest.mark.parametrize(
    "message_type", (Message.MessageTypes.SYSTEM, Message.MessageTypes.USER, Message.MessageTypes.HIJACK)
)
@pytest.mark.django_db
def test_emit_message_email_header_has_reply_link(
    review_settings,
    assigned_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    message_type,
):
    msg1 = "<p>First paragraph</p>"

    chakotay = create_jcom_user("Chakotay")
    recipient = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body=msg1,
        content_type=ContentType.objects.get_for_model(assigned_article),
        object_id=assigned_article.pk,
        message_type=message_type,
    )
    msg.recipients.add(recipient)
    assert len(mail.outbox) == 0
    msg.emit_notification()
    assert len(mail.outbox) == 1
    email = mail.outbox[0]
    html_body = email.alternatives[0][0]
    assert msg.message_type == message_type
    assert "Go to web page" in html_body
    assert "Go to web page" in email.body
    if message_type != Message.MessageTypes.SYSTEM:
        assert "Reply" in html_body
        assert "Reply" in email.body
        assert 'href=""' not in html_body
        assert "&nbsp;" in html_body
    else:
        assert "Reply" not in html_body
        assert "Reply" not in email.body
        assert "&nbsp;" not in html_body


@pytest.mark.parametrize("can_see_names", (True, False))
@pytest.mark.django_db
def test_emit_message_email_header_footer(
    review_settings,
    assigned_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    can_see_names: bool,
):
    """Test email message contains header / footer."""

    msg1 = "<p>First paragraph</p>"

    chakotay = create_jcom_user("Chakotay")
    if can_see_names:
        assignment = WjsEditorAssignment.objects.get_current(assigned_article)
        recipient = assignment.editor
    else:
        recipient = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body=msg1,
        content_type=ContentType.objects.get_for_model(assigned_article),
        object_id=assigned_article.pk,
    )
    msg.recipients.add(recipient)
    msg.emit_notification()
    email = mail.outbox[0]
    html_body = email.alternatives[0][0]
    journal = assigned_article.journal
    workflow = assigned_article.articleworkflow
    assert "Go to web page" in html_body
    assert "Go to web page" in email.body
    assert msg1 in html_body
    assert html2text.html2text(msg1) in email.body
    assert journal.site_url(workflow.get_absolute_url()) in html_body
    # text body can be split in multiple lines by text wrapping
    assert journal.site_url(workflow.get_absolute_url()) in email.body.replace("\n", "")
    assert str(assigned_article.section) in html_body
    assert str(assigned_article.section) in email.body
    assert str(assigned_article.pk) in html_body
    assert str(assigned_article.pk) in email.body
    assert assigned_article.title in html_body
    assert assigned_article.title in email.body
    for author in assigned_article.articleauthororder_set.all():
        if can_see_names:
            assert author.full_name() in html_body
            assert author.full_name() in email.body
        else:
            assert author.full_name() not in html_body
            assert author.full_name() not in email.body


@pytest.mark.django_db
def test_user_sees_authored_messages(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """Test that a user sees messages authored by him (i.e. the user is the actor)."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.id,
    )
    msg.recipients.add(tuvok)
    assert msg.recipients.count() == 1
    assert msg.recipients.first() != chakotay
    messages = get_messages_related_to_me(chakotay, article)
    assert messages.count() == 1
    assert messages.first() == msg


@pytest.mark.django_db
def test_user_create_personal_note(
    assigned_article: Article,
):
    """User can create a note."""
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    url = reverse("wjs_message_note", kwargs={"pk": assigned_article.articleworkflow.pk})
    client = Client()
    client.force_login(editor)
    response = client.post(
        url,
        data={
            "subject": "subject",
            "body": "body",
            "actor": editor.pk,
            "content_type": ContentType.objects.get_for_model(assigned_article).id,
            "object_id": assigned_article.pk,
            "message_type": Message.MessageTypes.NOTE,
        },
    )
    assert response.status_code == 302
    assert Message.objects.count() == 1
    msg = Message.objects.first()
    assert msg.actor == editor
    assert msg.subject == "subject"
    assert msg.body == "body"
    assert msg.message_type == Message.MessageTypes.NOTE


@freezegun.freeze_time("2023-01-04T00:34:00+01:00")
@pytest.mark.django_db
def test_user_sees_recipientee_messages(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """Test that a user sees messages destined to him (i.e. the user is one of the recipients)."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.id,
    )
    msg.recipients.add(tuvok)
    assert msg.recipients.count() == 1
    assert msg.recipients.first() != chakotay
    assert msg.date == datetime.date(2023, 1, 4)
    messages = get_messages_related_to_me(tuvok, article)
    assert messages.count() == 1
    assert messages.first() == msg


@pytest.mark.django_db
def test_messages_to_eo_always_read(
    article: Article,
    create_jcom_user: Callable[[str | None], JCOMProfile],
    eo_user: JCOMProfile,
):
    """
    A message sent to EO has the messagerecipient read flag set to the same of read-by-eo.

    Note that this test only verifies that the Message created by the write-message form
    has read and read-by-eo coherent, without any assumption on their value.
    """
    # Check "system" messages that use the log_operation() function:
    chakotay = create_jcom_user("Chakotay")
    msg = log_operation(
        article=article,
        message_subject="Test message",
        message_body="Test message",
        actor=chakotay,
        recipients=[eo_user.janeway_account],
    )
    assert msg.messagerecipients_set.first().read is True

    # Check "manual" messages that are created by the user via the "write message" form
    message = Message.objects.create(
        actor=chakotay,
        subject="Test message bis",
        body="Test message body bis",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.id,
    )
    message.recipients.add(eo_user)
    form = MessageForm(
        instance=message,
        data={
            "subject": "Some subject",
            "body": "Some body",
            "recipients": [str(eo_user.pk)],
        },
        # These are provided by the view:
        actor=chakotay,
        target=article,
        note=False,
        hide_recipients=False,
        current_note=False,
    )
    form.is_valid()
    saved_message = form.save()
    assert saved_message.pk == message.pk
    assert MessageRecipients.objects.get(message=saved_message, recipient=eo_user).read is saved_message.read_by_eo


@pytest.mark.django_db
def test_director_sees_all_journal_messages_and_attachments(
    article: Article,
    submitted_articles: list[Article],
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director: JCOMProfile,
    client,
):
    """Test that a director sees all messages related to the journal they are director of."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    assert Message.objects.count() == 0

    msg1 = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg1.recipients.add(tuvok)
    attachment_file1 = _add_attachment(msg1, chakotay, article)
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": msg1.id, "attachment_id": attachment_file1.id},
    )
    client.force_login(director)
    response = client.get(url)
    assert response.status_code == 200

    msg2 = Message.objects.create(
        actor=tuvok,
        subject="",
        body="EHILAAAAA",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg2.recipients.add(chakotay)
    attachment_file2 = _add_attachment(msg2, tuvok, article)
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": msg2.id, "attachment_id": attachment_file2.id},
    )
    client.force_login(director)
    response = client.get(url)
    assert response.status_code == 200

    # For completeness, here we create a message with no recipient:
    # these are messages visible by anyone;
    # we will test that the director does see it.
    Message.objects.create(
        actor=tuvok,
        subject="",
        body="EHILAAAAA",
        content_type=ContentType.objects.get_for_model(submitted_articles[0]),
        object_id=submitted_articles[0].pk,
    )
    msg2.recipients.add(chakotay)
    submitted_articles[1].authors.add(director)
    msg3 = Message.objects.create(
        actor=tuvok,
        subject="",
        body="EHILAAAAA",
        content_type=ContentType.objects.get_for_model(submitted_articles[1]),
        object_id=submitted_articles[1].pk,
    )
    msg3.recipients.add(chakotay)
    attachment_file3 = _add_attachment(msg3, tuvok, submitted_articles[1])
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": msg3.id, "attachment_id": attachment_file3.id},
    )
    client.force_login(director)
    response = client.get(url)
    # Director is also the author so can't download the attachment
    assert response.status_code == 403

    msg_as_author = Message.objects.create(
        actor=tuvok,
        subject="",
        body="EHILAAAAA",
        content_type=ContentType.objects.get_for_model(submitted_articles[1]),
        object_id=submitted_articles[1].pk,
    )
    msg_as_author.recipients.add(director)
    attachment_file_as_author = _add_attachment(msg_as_author, tuvok, submitted_articles[1])
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": msg_as_author.id, "attachment_id": attachment_file_as_author.id},
    )
    client.force_login(director)
    response = client.get(url)
    # Director is also recipient so can download the attachment even if is author
    assert response.status_code == 200

    assert msg1.recipients.count() == 1
    assert msg1.recipients.first() != chakotay
    assert msg1.actor != director
    assert msg1.recipients.first() != director

    assert msg2.recipients.count() == 1
    assert msg2.recipients.first() != tuvok
    assert msg2.actor != director
    assert msg2.recipients.first() != director
    # filtered by article
    messages = get_messages_related_to_me(director, article)
    assert messages.count() == 2
    # all messages - excluding the ones involving the article for which the director is author
    messages = get_messages_related_to_me(director, journal=article.journal)
    assert messages.count() == 4


@pytest.mark.django_db
def test_director_sees_only_his_journal_messages(
    article: Article,
    director: JCOMProfile,
    eo_user: JCOMProfile,
    article_factory: Callable,
):
    """Test that a director sees all messages related to the journal they are director of."""
    article_j2 = article_factory(owner=article.owner, correspondence_author=article.correspondence_author)
    journal_2 = article_j2.journal
    journal_1 = article.journal
    assert journal_2 != journal_1

    assert has_director_role(journal_1, director)
    assert not has_director_role(journal_2, director)

    assert Message.objects.count() == 0
    msg1 = Message.objects.create(
        actor=article.owner,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg1.recipients.add(eo_user)

    msg2 = Message.objects.create(
        actor=article_j2.owner,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article_j2),
        object_id=article_j2.pk,
    )
    msg2.recipients.add(eo_user)

    assert get_messages_related_to_me(director, journal=journal_1).count() == 1
    assert get_messages_related_to_me(director, journal=journal_2).count() == 0
    assert get_messages_related_to_me(eo_user, journal=journal_1).count() == 1
    assert get_messages_related_to_me(eo_user, journal=journal_2).count() == 1


def _add_attachment(message: Message, actor: Account, article: Article):
    """Attach a small text file to message."""
    attachment_dj = DjangoFile(BytesIO(b"ciao"), "Msg attachment.txt")
    attachment_file = core_files.save_file_to_article(
        attachment_dj,
        article,
        actor,
    )
    attachment_file.label = "Attachment LABEL"
    attachment_file.description = "Long and useless attachment file description"
    attachment_file.save()
    message.attachments.add(attachment_file)
    return attachment_file


def _create_note(actor: Account, article: Article) -> Message:
    """Create a "note to self" written by actor on article."""
    note = Message.objects.create(
        actor=actor,
        subject="",
        body="A note",
        message_type=Message.MessageTypes.NOTE,
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    note.recipients.add(actor)
    return note


@pytest.mark.django_db
def test_typesetter_sees_eo_notes(
    article: Article,
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """A role-based typesetter (not assigned to the paper) sees EO notes, but not other users' notes."""
    eo_note = _create_note(eo_user, article)
    other_note = _create_note(create_jcom_user("Chakotay"), article)

    by_article = get_messages_related_to_me(typesetter, article)
    assert by_article.filter(pk=eo_note.pk).exists()
    assert not by_article.filter(pk=other_note.pk).exists()

    by_journal = get_messages_related_to_me(typesetter, journal=article.journal)
    assert by_journal.filter(pk=eo_note.pk).exists()
    assert not by_journal.filter(pk=other_note.pk).exists()


@pytest.mark.django_db
def test_typesetter_sees_eo_notes_only_in_own_journal(
    article: Article,
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    article_factory: Callable,
):
    """A typesetter of a journal does not see EO notes on papers of another journal."""
    article_j2 = article_factory(owner=article.owner, correspondence_author=article.correspondence_author)
    assert article_j2.journal != article.journal
    eo_note_j2 = _create_note(eo_user, article_j2)

    assert not get_messages_related_to_me(typesetter, journal=article_j2.journal).filter(pk=eo_note_j2.pk).exists()


@pytest.mark.django_db
def test_user_without_typesetter_role_does_not_see_eo_notes(
    article: Article,
    eo_user: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """A user without the typesetter role does not see EO notes."""
    neelix = create_jcom_user("Neelix")
    eo_note = _create_note(eo_user, article)

    assert not get_messages_related_to_me(neelix, article).filter(pk=eo_note.pk).exists()


@pytest.mark.django_db
def test_director_typesetter_sees_director_view_and_eo_notes(
    article: Article,
    eo_user: JCOMProfile,
    director: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """A director who is also a typesetter sees the union of both views."""
    director.add_account_role(constants.TYPESETTER_ROLE, article.journal)
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(tuvok)
    eo_note = _create_note(eo_user, article)

    other_note = _create_note(chakotay, article)

    messages = get_messages_related_to_me(director, article)
    assert messages.filter(pk=msg.pk).exists()
    assert messages.filter(pk=eo_note.pk).exists()
    assert not messages.filter(pk=other_note.pk).exists()


@pytest.mark.django_db
def test_director_typesetter_sees_eo_notes_on_authored_paper(
    article: Article,
    eo_user: JCOMProfile,
    director: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
):
    """For a director-typesetter, the typesetter rule wins over the director authored-papers exclusion.

    Only for EO notes: the other messages on the authored paper stay hidden.
    """
    director.add_account_role(constants.TYPESETTER_ROLE, article.journal)
    article.correspondence_author = director.janeway_account
    article.save()
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=tuvok,
        subject="",
        body="Not for the author",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(tuvok)
    eo_note = _create_note(eo_user, article)

    for messages in (
        get_messages_related_to_me(director, article),
        get_messages_related_to_me(director, journal=article.journal),
    ):
        assert messages.filter(pk=eo_note.pk).exists()
        assert not messages.filter(pk=msg.pk).exists()


@pytest.mark.django_db
def test_typesetter_downloads_eo_note_attachment(
    article: Article,
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    client,
):
    """A role-based typesetter can download EO notes attachments, but not other messages' ones."""
    eo_note = _create_note(eo_user, article)
    eo_attachment = _add_attachment(eo_note, eo_user, article)

    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    msg.recipients.add(tuvok)
    msg_attachment = _add_attachment(msg, chakotay, article)

    client.force_login(typesetter)
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": eo_note.id, "attachment_id": eo_attachment.id},
    )
    assert client.get(url).status_code == 200

    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": msg.id, "attachment_id": msg_attachment.id},
    )
    assert client.get(url).status_code == 403


@pytest.mark.django_db
def test_typesetter_cannot_download_other_journal_eo_note_attachment(
    article: Article,
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    article_factory: Callable,
    client,
):
    """A typesetter of a journal cannot download EO notes attachments on papers of another journal."""
    article_j2 = article_factory(owner=article.owner, correspondence_author=article.correspondence_author)
    assert article_j2.journal != article.journal
    eo_note_j2 = _create_note(eo_user, article_j2)
    attachment = _add_attachment(eo_note_j2, eo_user, article_j2)

    client.force_login(typesetter)
    # The URL is resolved on the journal of the typesetter (article.journal)
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": eo_note_j2.id, "attachment_id": attachment.id},
    )
    assert client.get(url).status_code == 403


@pytest.mark.django_db
def test_typesetter_cannot_download_generic_message_attachment(
    article: Article,
    typesetter: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    client,
):
    """A typesetter cannot download attachments of messages without recipients: only EO notes are allowed."""
    chakotay = create_jcom_user("Chakotay")
    generic_msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    assert not generic_msg.recipients.exists()
    attachment = _add_attachment(generic_msg, chakotay, article)

    client.force_login(typesetter)
    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": generic_msg.id, "attachment_id": attachment.id},
    )
    assert client.get(url).status_code == 403


@pytest.mark.django_db
def test_write_message_as_director_does_not_set_read_by_eo_flag(
    assigned_article: Article,
    director: JCOMProfile,
    eo_user: JCOMProfile,
    client,
):
    """Test that when a NON-EO user writes a message, the read_by_eo flag is set."""
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="author_can_contact_director",
        journal=assigned_article.journal,
        value=True,
    )
    url = reverse("wjs_message_write", kwargs={"pk": assigned_article.articleworkflow.pk, "recipient_id": eo_user.pk})
    client.force_login(director)
    assert Message.objects.count() == 0
    client.post(
        url,
        data={
            "subject": "subject",
            "body": "body",
            "actor": director.id,
            "content_type": ContentType.objects.get_for_model(assigned_article).id,
            "object_id": assigned_article.id,
            "message_type": Message.MessageTypes.USER,
            "recipientsFS-TOTAL_FORMS": "1",
            "recipientsFS-INITIAL_FORMS": "0",
            "recipientsFS-0-recipient": [eo_user.id],
        },
    )
    new_message = Message.objects.last()
    # read_by_eo must be True only if actor is EO
    assert has_eo_role(new_message.actor) is False
    assert new_message.read_by_eo is False


@pytest.mark.parametrize("message_body_length", [1, 100000])
@pytest.mark.django_db
def test_message_body_length(
    article: Article,
    eo_user: JCOMProfile,
    client,
    message_body_length: int,
):
    """Test that the Message.body field can be as long as the user wants."""
    url = reverse(
        "wjs_message_write",
        kwargs={"pk": article.articleworkflow.pk, "recipient_id": article.correspondence_author.pk},
    )
    client.force_login(eo_user)
    assert Message.objects.count() == 0
    body = "x" * message_body_length
    client.post(
        url,
        data={
            "subject": "subject",
            "body": body,
            "actor": eo_user.id,
            "content_type": ContentType.objects.get_for_model(article).id,
            "object_id": article.id,
            "message_type": Message.MessageTypes.USER,
            "recipientsFS-TOTAL_FORMS": "1",
            "recipientsFS-INITIAL_FORMS": "0",
            "recipientsFS-0-recipient": [article.correspondence_author.id],
        },
    )
    new_message = Message.objects.last()
    assert len(new_message.body) == message_body_length


@pytest.mark.django_db
def test_write_message_as_eo_sets_read_by_eo_flag(
    article: Article,
    eo_user: JCOMProfile,
    client,
):
    """Test that when a user writes a message as EO, the read_by_eo flag is set."""
    url = reverse(
        "wjs_message_write",
        kwargs={"pk": article.articleworkflow.pk, "recipient_id": article.correspondence_author.pk},
    )
    client.force_login(eo_user)
    assert Message.objects.count() == 0
    client.post(
        url,
        data={
            "subject": "subject",
            "body": "body",
            "actor": eo_user.id,
            "content_type": ContentType.objects.get_for_model(article).id,
            "object_id": article.id,
            "message_type": Message.MessageTypes.USER,
            "recipientsFS-TOTAL_FORMS": "1",
            "recipientsFS-INITIAL_FORMS": "0",
            "recipientsFS-0-recipient": [article.correspondence_author.id],
        },
    )
    new_message = Message.objects.last()
    # read_by_eo must be True only if actor is EO
    assert has_eo_role(new_message.actor) is True
    assert new_message.read_by_eo is True


@pytest.mark.django_db
def test_post_message_form_with_attachment_creates_file(
    review_settings,
    article: Article,
    client: Client,
    cleanup_test_files_from_folder_files,
):
    """Test that when a user writes a message with an attachment, the attachment is saved in the article's folder."""
    user = article.owner
    client.force_login(user)  # logged-in user will be the "actor"
    eo_system_user: Account = get_eo_user(article)  # Taking EO as recipient for simplicity
    url = reverse("wjs_message_write", kwargs={"pk": article.articleworkflow.pk, "recipient_id": user.id})
    # Django doc: https://docs.djangoproject.com/en/dev/topics/testing/tools/#django.test.Client.post
    attachment = StringIO("Sono un file!")
    attachment.name = f"fake-file{conftest.TEST_FILES_EXTENSION}"
    # TODO: switch to  in-memory storage
    # Needs pip install dj-inmemorystorage
    # e.g.: with override_settings(DEFAULT_FILE_STORAGE="inmemorystorage.InMemoryStorage"):
    response = client.post(
        url,
        data={
            "subject": "subject",
            "body": "body",
            "attachment": attachment,
            "actor": user.id,
            "content_type": ContentType.objects.get_for_model(article).id,
            "object_id": article.id,
            "message_type": Message.MessageTypes.USER,
            "recipientsFS-TOTAL_FORMS": "1",
            "recipientsFS-INITIAL_FORMS": "0",
            "recipientsFS-0-recipient": [eo_system_user.id],
        },
    )
    assert response.status_code == 302


@pytest.mark.parametrize("author_can_contact_director", (True, False))
@pytest.mark.django_db
def test_message_addressing(
    assigned_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    reviewer: JCOMProfile,
    director: JCOMProfile,
    main_director: JCOMProfile,
    admin: JCOMProfile,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
    author_can_contact_director: bool,
):
    """Verify which sender can write to which recipient."""
    # TODO: the author of the "assigned_article" is an admin user
    # Let's set it to a normal user (no staff and no admin)
    author: Account = create_jcom_user("simple_author").janeway_account
    assigned_article.correspondence_author = author
    assigned_article.save()
    assigned_article.authors.clear()
    assigned_article.authors.add(author)

    # Let's make all actors point directly to the Janeway's account (i.e. not to the JCOMProfile), because it's easier
    # to use.
    reviewer: Account = reviewer.janeway_account

    editor: Account = WjsEditorAssignment.objects.get_current(assigned_article).editor

    director: Account = director.janeway_account

    eo_system_user: Account = get_eo_user(assigned_article)

    past_editor: Account = create_jcom_user("past_editor").janeway_account

    PastEditorAssignment.objects.create(
        article=assigned_article,
        editor=past_editor,
        date_assigned=now() - datetime.timedelta(days=30),
        date_unassigned=now() - datetime.timedelta(days=10),
    )

    # The fixture `review_settings` ensures that all needed (journal) settings exist, but we still need to set the
    # desired value
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="author_can_contact_director",
        journal=assigned_article.journal,
        value=author_can_contact_director,
    )

    # Need to have a reviewer already assigned, so we can test a richer scenario
    fake_request.user = editor  # NB: quick_assign expects request.user to be the editor... sigh...
    service = AssignToReviewer(
        workflow=assigned_article.articleworkflow,
        # we must pass the Account object linked to the JCOMProfile instance, to ensure it
        # can be used in janeway core
        reviewer=reviewer,
        editor=editor,
        form_data={
            "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
            "message": "random message",
        },
        request=fake_request,
    )
    service.run()

    # Let's ensure that our main actors are not "special" in some way
    assert editor.is_staff is False
    assert reviewer.is_staff is False
    assert author.is_staff is False

    # Editor
    # ======
    assert HandleMessage.can_write_to(editor, assigned_article, reviewer) is True
    assert HandleMessage.can_write_to(editor, assigned_article, author) is True
    assert HandleMessage.can_write_to(editor, assigned_article, director) is False
    assert HandleMessage.can_write_to(editor, assigned_article, main_director) is True
    assert HandleMessage.can_write_to(editor, assigned_article, eo_system_user) is True
    assert HandleMessage.can_write_to(editor, assigned_article, past_editor) is False
    assert HandleMessage.can_write_to(editor, assigned_article, editor) is False

    # Reviewer
    # ======
    assert HandleMessage.can_write_to(reviewer, assigned_article, editor) is True
    assert HandleMessage.can_write_to(reviewer, assigned_article, author) is False
    assert HandleMessage.can_write_to(reviewer, assigned_article, director) is False
    assert HandleMessage.can_write_to(reviewer, assigned_article, main_director) is True
    assert HandleMessage.can_write_to(reviewer, assigned_article, eo_system_user) is True
    assert HandleMessage.can_write_to(reviewer, assigned_article, past_editor) is False
    assert HandleMessage.can_write_to(reviewer, assigned_article, reviewer) is False

    # Author
    # ======
    assert HandleMessage.can_write_to(author, assigned_article, editor) is True
    assert HandleMessage.can_write_to(author, assigned_article, reviewer) is False
    assert HandleMessage.can_write_to(author, assigned_article, director) is False
    assert HandleMessage.can_write_to(author, assigned_article, main_director) is author_can_contact_director
    assert HandleMessage.can_write_to(author, assigned_article, eo_system_user) is True
    assert HandleMessage.can_write_to(author, assigned_article, past_editor) is False
    assert HandleMessage.can_write_to(author, assigned_article, author) is False

    # Director
    # ======
    assert HandleMessage.can_write_to(director, assigned_article, editor) is True
    assert HandleMessage.can_write_to(director, assigned_article, reviewer) is True
    assert HandleMessage.can_write_to(director, assigned_article, author) is author_can_contact_director
    assert HandleMessage.can_write_to(director, assigned_article, main_director) is True
    assert HandleMessage.can_write_to(director, assigned_article, eo_system_user) is True
    assert HandleMessage.can_write_to(director, assigned_article, past_editor) is True
    assert HandleMessage.can_write_to(director, assigned_article, director) is False

    # Main Director
    # ======
    assert HandleMessage.can_write_to(main_director, assigned_article, editor) is True
    assert HandleMessage.can_write_to(main_director, assigned_article, reviewer) is True
    assert HandleMessage.can_write_to(main_director, assigned_article, author) is author_can_contact_director
    assert HandleMessage.can_write_to(main_director, assigned_article, director) is True
    assert HandleMessage.can_write_to(main_director, assigned_article, eo_system_user) is True
    assert HandleMessage.can_write_to(main_director, assigned_article, past_editor) is True
    assert HandleMessage.can_write_to(main_director, assigned_article, main_director) is False


@pytest.mark.parametrize("author_can_contact_director", (True, False))
@pytest.mark.django_db
def test_allowed_recipients_director_editor(
    submitted_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director: JCOMProfile,
    director_editor: JCOMProfile,
    eo_user: JCOMProfile,
    fake_request: HttpRequest,
    review_settings,
    review_form: review_models.ReviewForm,
    author_can_contact_director: bool,
):
    """
    Generated list of recipient for director when they are also editor provides the union of the two recipients sets.
    """
    author: Account = create_jcom_user("simple_author").janeway_account
    submitted_article.correspondence_author = author
    submitted_article.save()
    submitted_article.authors.clear()
    submitted_article.authors.add(author)

    reviewer_1: Account = create_jcom_user("reviewer_1").janeway_account
    reviewer_2: Account = create_jcom_user("reviewer_2").janeway_account
    past_editor: Account = create_jcom_user("past_editor").janeway_account

    PastEditorAssignment.objects.create(
        article=submitted_article,
        editor=past_editor,
        date_assigned=now() - datetime.timedelta(days=30),
        date_unassigned=now() - datetime.timedelta(days=10),
    )

    # Let's make all actors point directly to the Janeway's account (i.e. not to the JCOMProfile), because it's easier
    # to use.
    director: Account = director.janeway_account
    main_director: Account = director_editor.janeway_account
    eo_system_user: Account = get_eo_user(submitted_article)

    _assign_article(fake_request, submitted_article, main_director)

    # The fixture `review_settings` ensures that all needed (journal) settings exist, but we still need to set the
    # desired value
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="author_can_contact_director",
        journal=submitted_article.journal,
        value=author_can_contact_director,
    )

    # Need to have a couple of reviewers already assigned, so we can test a richer scenario
    fake_request.user = main_director  # NB: quick_assign expects request.user to be the editor... sigh...
    for reviewer in (reviewer_1, reviewer_2):
        service = AssignToReviewer(
            workflow=submitted_article.articleworkflow,
            # we must pass the Account object linked to the JCOMProfile instance, to ensure it
            # can be used in janeway core
            reviewer=reviewer,
            editor=main_director,
            form_data={
                "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
                "message": "random message",
            },
            request=fake_request,
        )
        service.run()

    # Let's ensure that our main actors are not "special" in some way
    assert main_director.is_staff is False
    assert reviewer_1.is_staff is False
    assert reviewer_2.is_staff is False
    assert author.is_staff is False

    # Main director
    # ======
    allowed_recipients = HandleMessage.allowed_recipients_for_actor(actor=main_director, article=submitted_article)
    # This is different from the director-only case as the editor recipients are added and thus the director / editor
    # can always contact the author
    assert author in allowed_recipients
    assert reviewer_1 in allowed_recipients
    assert reviewer_2 in allowed_recipients
    assert past_editor in allowed_recipients
    assert director in allowed_recipients
    assert eo_system_user in allowed_recipients


@pytest.mark.parametrize("author_can_contact_director", (True, False))
@pytest.mark.django_db
def test_allowed_recipients_for_actor(
    assigned_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director: JCOMProfile,
    main_director: JCOMProfile,
    fake_request: HttpRequest,
    review_form: review_models.ReviewForm,
    author_can_contact_director: bool,
):
    """Test the generation of the list of allowed message recipients for each actor."""
    # TODO: the author of the "assigned_article" is an admin user
    # Let's set it to a normal user (no staff and no admin)
    author: Account = create_jcom_user("simple_author").janeway_account
    assigned_article.correspondence_author = author
    assigned_article.save()
    assigned_article.authors.clear()
    assigned_article.authors.add(author)

    reviewer_1: Account = create_jcom_user("reviewer_1").janeway_account
    reviewer_2: Account = create_jcom_user("reviewer_2").janeway_account
    past_editor: Account = create_jcom_user("past_editor").janeway_account

    PastEditorAssignment.objects.create(
        article=assigned_article,
        editor=past_editor,
        date_assigned=now() - datetime.timedelta(days=30),
        date_unassigned=now() - datetime.timedelta(days=10),
    )

    # Let's make all actors point directly to the Janeway's account (i.e. not to the JCOMProfile), because it's easier
    # to use.
    editor: Account = WjsEditorAssignment.objects.get_current(assigned_article).editor
    director: Account = director.janeway_account
    main_director: Account = main_director.janeway_account
    eo_system_user: Account = get_eo_user(assigned_article)

    # The fixture `review_settings` ensures that all needed (journal) settings exist, but we still need to set the
    # desired value
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="author_can_contact_director",
        journal=assigned_article.journal,
        value=author_can_contact_director,
    )

    # Need to have a couple of reviewers already assigned, so we can test a richer scenario
    fake_request.user = editor  # NB: quick_assign expects request.user to be the editor... sigh...
    for reviewer in (reviewer_1, reviewer_2):
        service = AssignToReviewer(
            workflow=assigned_article.articleworkflow,
            # we must pass the Account object linked to the JCOMProfile instance, to ensure it
            # can be used in janeway core
            reviewer=reviewer,
            editor=editor,
            form_data={
                "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
                "message": "random message",
            },
            request=fake_request,
        )
        service.run()

    # Let's ensure that our main actors are not "special" in some way
    assert editor.is_staff is False
    assert reviewer_1.is_staff is False
    assert reviewer_2.is_staff is False
    assert author.is_staff is False

    # Editor
    # ======
    allowed_recipients = HandleMessage.allowed_recipients_for_actor(actor=editor, article=assigned_article)
    assert author in allowed_recipients
    assert reviewer_1 in allowed_recipients
    assert reviewer_2 in allowed_recipients
    assert past_editor not in allowed_recipients
    assert director not in allowed_recipients
    assert main_director in allowed_recipients
    assert eo_system_user in allowed_recipients

    # Reviewer
    # ======
    allowed_recipients = HandleMessage.allowed_recipients_for_actor(actor=reviewer_1, article=assigned_article)
    assert author not in allowed_recipients
    assert reviewer_2 not in allowed_recipients
    assert editor in allowed_recipients
    assert past_editor not in allowed_recipients
    assert director not in allowed_recipients
    assert main_director in allowed_recipients
    assert eo_system_user in allowed_recipients

    # Author
    # ======
    allowed_recipients = HandleMessage.allowed_recipients_for_actor(actor=author, article=assigned_article)
    assert reviewer_1 not in allowed_recipients
    assert reviewer_2 not in allowed_recipients
    assert editor in allowed_recipients
    assert past_editor not in allowed_recipients
    assert director not in allowed_recipients
    assert (main_director in allowed_recipients) is author_can_contact_director
    assert eo_system_user in allowed_recipients

    # Director
    # ======
    allowed_recipients = HandleMessage.allowed_recipients_for_actor(actor=director, article=assigned_article)
    assert (author in allowed_recipients) is author_can_contact_director
    assert reviewer_1 in allowed_recipients
    assert reviewer_2 in allowed_recipients
    assert editor in allowed_recipients
    assert past_editor in allowed_recipients
    assert main_director in allowed_recipients
    assert eo_system_user in allowed_recipients

    # Main director
    # ======
    allowed_recipients = HandleMessage.allowed_recipients_for_actor(actor=main_director, article=assigned_article)
    assert (author in allowed_recipients) is author_can_contact_director
    assert reviewer_1 in allowed_recipients
    assert reviewer_2 in allowed_recipients
    assert editor in allowed_recipients
    assert past_editor in allowed_recipients
    assert director in allowed_recipients
    assert eo_system_user in allowed_recipients


@pytest.mark.django_db
def test_recipient_can_toggle_read(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    eo_user: JCOMProfile,
    client,
):
    """Test that the read flag can be toggled only by the recipient or staff or EO."""
    chakotay = create_jcom_user("Chakotay")
    tuvok = create_jcom_user("Tuvok")
    msg = Message.objects.create(
        actor=chakotay,
        subject="",
        body="CIAOOONE",
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.id,
    )
    msg.recipients.add(tuvok)
    assert msg.recipients.count() == 1
    assert msg.recipients.first() != chakotay
    assert msg.messagerecipients_set.count() == 1
    mr = msg.messagerecipients_set.first()
    assert mr.recipient_id == tuvok.id

    url = reverse("wjs_message_toggle_read", kwargs={"message_id": msg.id, "recipient_id": tuvok.id})
    client.force_login(chakotay)
    response = client.post(url, data={f"toggle-{mr.pk}-read": True})
    assert response.status_code == 403

    client.force_login(tuvok)
    response = client.post(url, data={f"toggle-{mr.pk}-read": True})
    assert response.status_code == 200
    mr.refresh_from_db()
    assert mr.read is True
    response = client.post(url, data={f"toggle-{mr.pk}-read": False})
    assert response.status_code == 200
    mr.refresh_from_db()
    assert mr.read is False

    assert eo_user.janeway_account.is_active
    client.force_login(eo_user.janeway_account)
    response = client.post(url, data={f"toggle-{mr.pk}-read": True})
    assert response.status_code == 403
    mr.refresh_from_db()
    assert mr.read is False


@pytest.mark.django_db
def test_message_attachment_access(
    assigned_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    fake_request: HttpRequest,
    eo_user: JCOMProfile,
    director: JCOMProfile,
    review_form: review_models.ReviewForm,
    client,
    review_settings,
):
    """Test that only actor, recipient and EO can download an attachment."""
    # TODO: the author of the "assigned_article" is an admin user
    # Let's set it to a normal user (no staff and no admin)
    author: Account = create_jcom_user("simple_author").janeway_account
    assigned_article.correspondence_author = author
    assigned_article.save()
    assigned_article.authors.clear()
    assigned_article.authors.add(author)

    reviewer_1: Account = create_jcom_user("reviewer_1").janeway_account
    reviewer_2: Account = create_jcom_user("reviewer_2").janeway_account

    # Let's make all actors point directly to the Janeway's account (i.e. not to the JCOMProfile), because it's easier
    # to use.
    editor: Account = WjsEditorAssignment.objects.get_current(assigned_article).editor

    eo_user: Account = eo_user.janeway_account

    # Need to have a couple of reviewers already assigned, so we can test a richer scenario
    fake_request.user = editor  # NB: quick_assign expects request.user to be the editor... sigh...
    for reviewer in (reviewer_1, reviewer_2):
        service = AssignToReviewer(
            workflow=assigned_article.articleworkflow,
            # we must pass the Account object linked to the JCOMProfile instance, to ensure it
            # can be used in janeway core
            reviewer=reviewer,
            editor=editor,
            form_data={
                "acceptance_due_date": localtime(now()).date() + datetime.timedelta(days=7),
                "message": "random message",
            },
            request=fake_request,
        )
        service.run()

    # Let's ensure that our main actors are not "special" in some way
    assert editor.is_staff is False
    assert reviewer_1.is_staff is False
    assert reviewer_2.is_staff is False
    assert author.is_staff is False

    # Create a message for the given article.
    # (see also wjs-utils-project scenario_review)
    # The actor is the reviewer and the recipient is the editor
    actor = reviewer_1
    recipient = editor
    message = Message.objects.create(
        actor=actor,
        subject="A random subject",
        body="A random body",
        content_type=ContentType.objects.get_for_model(assigned_article),
        object_id=assigned_article.id,
    )
    message.recipients.add(recipient)

    attachment_dj = DjangoFile(BytesIO(b"ciao"), "Msg attachment.txt")
    attachment_file = core_files.save_file_to_article(
        attachment_dj,
        assigned_article,
        actor,
    )
    attachment_file.label = "Attachment LABEL"
    attachment_file.description = "Long and useless attachment file description"
    attachment_file.save()
    message.attachments.add(attachment_file)

    url = reverse(
        "wjs_message_download_attachment",
        kwargs={"message_id": message.id, "attachment_id": attachment_file.id},
    )
    # Actor
    client.force_login(reviewer_1)
    response = client.get(url)
    assert response.status_code == 200

    # Recipient
    client.force_login(editor)
    response = client.get(url)
    assert response.status_code == 200

    # EO
    client.force_login(eo_user)
    response = client.get(url)
    assert response.status_code == 200

    # Another reviewer from the same paper, but he's not the recipient
    client.force_login(reviewer_2)
    response = client.get(url)
    assert response.status_code == 403

    # Director
    client.force_login(director)
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.parametrize(
    "hijacked, notify_flag, is_notified",
    ((True, False, False), (True, True, True), (False, False, False), (False, True, False)),
)
@pytest.mark.django_db
def test_hijack_notifications(
    eo_user: Account,
    normal_user: Account,
    fake_request: HttpRequest,
    hijacked: bool,
    notify_flag: bool,
    is_notified: bool,
):
    """
    hijack notifications are sent only if user is hijacked and notify flag is set to True.
    """
    fake_request.user = eo_user
    if hijacked:
        hijack_history = fake_request.session.get("hijack_history", [])
        hijack_history.append(fake_request.user._meta.pk.value_to_string(eo_user))
        login(fake_request, normal_user)

        fake_request.session["silent_hijack"] = not notify_flag
        fake_request.session["hijack_history"] = hijack_history
    GlobalRequestMiddleware.process_request(fake_request)
    HijackUserMiddleware(BaseHandler.get_response).process_request(fake_request)

    hijacker = get_hijacker()
    notify = should_notify_actor()
    if hijacked:
        assert fake_request.user == normal_user
    else:
        assert fake_request.user == eo_user
    send_notification = hijacker and notify
    if notify_flag and hijacked:
        assert send_notification
    else:
        assert not send_notification


@pytest.mark.django_db(transaction=True)
def test_role_for_article(
    assigned_article: Article,
    fake_request: HttpRequest,
    eo_user: JCOMProfile,
    create_jcom_user: Callable,
    review_form: review_models.ReviewForm,  # noqa: ARG001
):
    """
    Test the function role_for_article().

    We'll use a paper with the following history:

    - article submitted and assigned to editor-1 (round-1)
    - round-1 has completed, declined and withdrawn review-assignments
      respectively for rev-1, rev-2, and rev-3
    - editor-1 requests major revision
    - author submist revision (round-2)
    - EO change editor to editor-2
    - round-2 has completed, and withdrawn review-assignments
      respectively for rev-1, and rev-3
    - but! round-2 has an accepted review-assignment for rev-2 (that declined in round-1)
    - round-2 also has completed, pending-acceptance, pending-review, declined and withdrawn RAs
      respectively for rev-4, rev-5, rev-6 and rev-7
    """
    article = assigned_article
    now = timezone.localtime(timezone.now())

    author = article.correspondence_author
    editor_1 = WjsEditorAssignment.objects.get_current(article).editor
    editor_2 = create_jcom_user("editor_2")
    editor_2.add_account_role("section-editor", article.journal)

    rev_1 = create_jcom_user("rev_1")
    rev_2 = create_jcom_user("rev_2")
    rev_3 = create_jcom_user("rev_3")
    rev_4 = create_jcom_user("rev_4")
    rev_5 = create_jcom_user("rev_5")
    rev_6 = create_jcom_user("rev_6")
    rev_7 = create_jcom_user("rev_7")

    # Review assignments of round 1
    r1completed_ra = _create_review_assignment(fake_request, rev_1, article)
    r1completed_ra.date_accepted = now  # ⇦
    r1completed_ra.date_complete = now
    r1completed_ra.is_complete = True
    r1completed_ra.save()

    r1declined_ra = _create_review_assignment(fake_request, rev_2, article)
    r1declined_ra.date_declined = now  # ⇦
    r1declined_ra.date_complete = None  # ⇦
    r1declined_ra.is_complete = True
    r1declined_ra.save()

    r1withdrawn_ra = _create_review_assignment(fake_request, rev_3, article)
    r1withdrawn_ra.date_declined = now  # ⇦
    r1withdrawn_ra.decision = ReviewerDecisions.DECISION_WITHDRAWN.value  # ⇦
    r1withdrawn_ra.date_complete = now
    r1withdrawn_ra.is_complete = True
    r1withdrawn_ra.save()

    past_rev = f"past {constants.REVIEWER_ROLE}"
    assert role_for_article(article, rev_1) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_2) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_3) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_1, message_recipient_style=True) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_2, message_recipient_style=True) == past_rev
    assert role_for_article(article, rev_3, message_recipient_style=True) == past_rev
    assert not role_for_article(article, rev_4)
    assert not role_for_article(article, rev_5)
    assert not role_for_article(article, rev_6)
    assert not role_for_article(article, rev_7)

    # Revision request and submission
    fake_request.user = editor_1
    form_data = {
        "decision": ArticleWorkflow.Decisions.MAJOR_REVISION,
        "withdraw_notice": "notice",
        "decision_editor_report": "random message",
        "date_due": now,
    }
    HandleDecision(
        workflow=article.articleworkflow,
        form_data=form_data,
        user=editor_1,
        request=fake_request,
    ).run()

    fake_request.user = author
    form_data = {
        "author_note": "author_note_edit",
        "confirm_title": "on",
        "confirm_styles": "on",
        "confirm_blind": "on",
        "confirm_cover": "on",
    }
    revision = EditorRevisionRequest.objects.get(article=article)
    AuthorHandleRevisionObsolete(
        revision=revision,
        form_data=form_data,
        user=None,
        request=fake_request,
    ).run()

    article.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED

    # Editor change
    assert role_for_article(article, editor_1) == constants.EDITOR_ROLE
    form_data = {
        "selected_editor": editor_2.pk,
        "state": article.articleworkflow.state,
        "note_for_new_editor": "test note",
        "note_for_past_editor": "test note",
    }
    editors = Account.objects.get_editors_with_keywords(article)
    assert editor_2.janeway_account in editors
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
    assert assignment.editor == editor_2.janeway_account

    # Review assignments of round 2
    r2completed_ra = _create_review_assignment(fake_request, rev_1, article)
    r2completed_ra.date_accepted = now  # ⇦
    r2completed_ra.date_complete = now
    r2completed_ra.is_complete = True
    r2completed_ra.save()

    r2rev2accepted_ra = _create_review_assignment(fake_request, rev_2, article)
    r2rev2accepted_ra.date_declined = None
    r2rev2accepted_ra.date_complete = None
    r2rev2accepted_ra.is_complete = False
    r2rev2accepted_ra.save()

    r2withdrawn_ra = _create_review_assignment(fake_request, rev_3, article)
    r2withdrawn_ra.date_declined = now
    r2withdrawn_ra.decision = ReviewerDecisions.DECISION_WITHDRAWN.value
    r2withdrawn_ra.date_complete = now
    r2withdrawn_ra.is_complete = True
    r2withdrawn_ra.save()

    r2rev4completed_ra = _create_review_assignment(fake_request, rev_4, article)
    r2rev4completed_ra.date_accepted = now
    r2rev4completed_ra.date_complete = now
    r2rev4completed_ra.is_complete = True
    r2rev4completed_ra.save()

    r2pending_ra = _create_review_assignment(fake_request, rev_5, article)
    r2pending_ra.date_accepted = now
    r2pending_ra.date_complete = None
    r2pending_ra.is_complete = False
    r2pending_ra.save()

    r2rev6declined_ra = _create_review_assignment(fake_request, rev_6, article)
    r2rev6declined_ra.date_declined = now
    r2rev6declined_ra.date_complete = now
    r2rev6declined_ra.is_complete = True
    r2rev6declined_ra.save()

    r2rev7withdrawn_ra = _create_review_assignment(fake_request, rev_7, article)
    r2rev7withdrawn_ra.date_declined = now
    r2rev7withdrawn_ra.decision = ReviewerDecisions.DECISION_WITHDRAWN.value
    r2rev7withdrawn_ra.date_complete = now
    r2rev7withdrawn_ra.is_complete = True
    r2rev7withdrawn_ra.save()

    assert role_for_article(article, author) == constants.AUTHOR_ROLE
    assert role_for_article(article, author, message_recipient_style=True) == constants.AUTHOR_ROLE

    assert role_for_article(article, editor_1) == f"past {constants.EDITOR_ROLE}"
    assert role_for_article(article, editor_1, message_recipient_style=True) == f"past {constants.EDITOR_ROLE}"

    assert role_for_article(article, editor_2) == constants.EDITOR_ROLE
    assert role_for_article(article, editor_2, message_recipient_style=True) == constants.EDITOR_ROLE

    assert role_for_article(article, rev_1) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_2) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_3) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_4) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_5) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_6) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_7) == constants.REVIEWER_ROLE

    assert role_for_article(article, rev_1, message_recipient_style=True) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_2, message_recipient_style=True) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_3, message_recipient_style=True) == past_rev
    assert role_for_article(article, rev_4, message_recipient_style=True) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_5, message_recipient_style=True) == constants.REVIEWER_ROLE
    assert role_for_article(article, rev_6, message_recipient_style=True) == past_rev
    assert role_for_article(article, rev_7, message_recipient_style=True) == past_rev

    assert role_for_article(article, eo_user) == constants.EO_GROUP


def _set_directors_sign_as_director(journal: Journal, value: bool):
    """Override the ``directors_sign_as_director`` setting for ``journal``."""
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="directors_sign_as_director",
        journal=journal,
        value=value,
    )


def _director_labels(sign_as_director: bool) -> tuple[str, str]:
    """Return the expected (main director, other director) signature roles."""
    if sign_as_director:
        return "Director", "Director"
    return "Editor-in-chief", "Deputy Editor"


@pytest.mark.django_db
@pytest.mark.parametrize("sign_as_director", [True, False])
def test_message_initial_body(
    assigned_article: Article,
    director: JCOMProfile,
    main_director: JCOMProfile,
    eo_user: JCOMProfile,
    fake_request: HttpRequest,
    sign_as_director: bool,
):
    """Test that the expected per-role signatures are present in the initial body."""
    if not sign_as_director:
        _set_directors_sign_as_director(assigned_article.journal, False)
    main_label, other_label = _director_labels(sign_as_director)
    code = assigned_article.journal.code
    view = views.WriteMessage()
    view.request = fake_request
    view.article = assigned_article
    author = assigned_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor

    fake_request.user = main_director
    initial_body = view.get_initial_body()
    assert f"{code} {main_label}\n" in initial_body
    assert main_director.full_name() not in initial_body

    fake_request.user = director
    initial_body = view.get_initial_body()
    assert f"{code} {other_label}\n" in initial_body
    assert director.full_name() not in initial_body

    fake_request.user = editor
    initial_body = view.get_initial_body()
    assert f"{code} Editor-in-charge\n" in initial_body
    assert editor.full_name() not in initial_body

    fake_request.user = author
    initial_body = view.get_initial_body()
    assert not initial_body

    fake_request.user = eo_user
    initial_body = view.get_initial_body()
    assert f"{code} Editorial Office\n" in initial_body
    assert eo_user.full_name() in initial_body

    # Simulate JCOM: the director and the main director have the section-editor role also
    main_director.add_account_role(constants.SECTION_EDITOR_ROLE, assigned_article.journal)
    director.add_account_role(constants.SECTION_EDITOR_ROLE, assigned_article.journal)

    fake_request.user = main_director
    initial_body = view.get_initial_body()
    assert f"{code} {main_label}\n" in initial_body

    fake_request.user = director
    initial_body = view.get_initial_body()
    assert f"{code} {other_label}\n" in initial_body

    # Let the main director be a past editor (this is common in JCOM) and check again:
    PastEditorAssignment.objects.create(
        article=assigned_article,
        editor=main_director,
        date_assigned=now() - datetime.timedelta(days=30),
        date_unassigned=now() - datetime.timedelta(days=10),
    )

    fake_request.user = main_director
    initial_body = view.get_initial_body()
    assert f"{code} {main_label}\n" in initial_body

    fake_request.user = editor
    initial_body = view.get_initial_body()
    assert f"{code} Editor-in-charge\n" in initial_body


@pytest.mark.django_db
@pytest.mark.parametrize("sign_as_director", [True, False])
def test_sender_signature_role(
    assigned_article: Article,
    director: JCOMProfile,
    main_director: JCOMProfile,
    eo_user: JCOMProfile,
    sign_as_director: bool,
):
    """The signature role follows the EO > editor-in-charge > main director > director order."""
    if not sign_as_director:
        _set_directors_sign_as_director(assigned_article.journal, False)
    main_label, other_label = _director_labels(sign_as_director)
    workflow = assigned_article.articleworkflow
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor

    assert sender_signature_role(workflow, eo_user.janeway_account) == "Editorial Office"
    assert sender_signature_role(workflow, editor) == "Editor-in-charge"
    assert sender_signature_role(workflow, main_director.janeway_account) == main_label
    assert sender_signature_role(workflow, director.janeway_account) == other_label
    assert sender_signature_role(workflow, assigned_article.correspondence_author) == ""

    # An EO user who is also a director signs as Editorial Office
    eo_user.add_account_role("director", assigned_article.journal)
    assert sender_signature_role(workflow, eo_user.janeway_account) == "Editorial Office"

    # JCOM case: directors with the section-editor role still sign as directors
    main_director.add_account_role(constants.SECTION_EDITOR_ROLE, assigned_article.journal)
    director.add_account_role(constants.SECTION_EDITOR_ROLE, assigned_article.journal)
    assert sender_signature_role(workflow, main_director.janeway_account) == main_label
    assert sender_signature_role(workflow, director.janeway_account) == other_label

    # A main director who is a past editor still signs as a director
    PastEditorAssignment.objects.create(
        article=assigned_article,
        editor=main_director,
        date_assigned=now() - datetime.timedelta(days=30),
        date_unassigned=now() - datetime.timedelta(days=10),
    )
    assert sender_signature_role(workflow, main_director.janeway_account) == main_label


@pytest.mark.django_db
@pytest.mark.parametrize("sign_as_director", [True, False])
def test_sender_signature_role_director_as_editor(
    fake_request: HttpRequest,
    submitted_article: Article,
    main_director: JCOMProfile,
    review_settings,
    sign_as_director: bool,
):
    """A director who is the paper's current editor-in-charge signs as "Editor-in-charge" (JCOM case)."""
    if not sign_as_director:
        _set_directors_sign_as_director(submitted_article.journal, False)
    main_director.add_account_role(constants.SECTION_EDITOR_ROLE, submitted_article.journal)
    article = conftest._assign_article(fake_request, submitted_article, main_director.janeway_account)
    assert WjsEditorAssignment.objects.get_current(article).editor == main_director.janeway_account
    assert sender_signature_role(article.articleworkflow, main_director.janeway_account) == "Editor-in-charge"


@pytest.mark.django_db
def test_get_director_user_picks_main_director(
    article: Article,
    director: JCOMProfile,
    main_director: JCOMProfile,
):
    """With multiple directors, the main director of the journal is returned."""
    assert get_director_user(article) == main_director.janeway_account


@pytest.mark.django_db
def test_get_director_user_ignores_main_director_of_other_journals(
    article: Article,
    director: JCOMProfile,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    journal_factory: Callable[[str], Journal],
):
    """A director who is main director only of another journal is not the main director of this journal."""
    other_director = create_jcom_user("Other director")
    other_director.add_account_role(constants.DIRECTOR_ROLE, article.journal)
    journal2 = journal_factory("J2")
    other_director.add_account_role(constants.DIRECTOR_ROLE, journal2)
    other_director.add_account_role(constants.DIRECTOR_MAIN_ROLE, journal2)

    # No main director in the article's journal: fallback on the director with the lowest id
    assert get_director_user(article) == director.janeway_account


@pytest.mark.django_db
def test_director_correspondence_author_does_not_see_own_article_messages(
    article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director: JCOMProfile,
):
    """A director who is only the correspondence author (no FrozenAuthor row) is treated as author for messages."""
    tuvok = create_jcom_user("Tuvok")
    article.correspondence_author = director.janeway_account
    article.save()
    assert not article.frozenauthor_set.filter(author=director.janeway_account).exists()
    content_type = ContentType.objects.get_for_model(article)
    msg = Message.objects.create(
        actor=tuvok,
        subject="",
        body="Not for the author",
        content_type=content_type,
        object_id=article.pk,
    )
    msg.recipients.add(tuvok)

    assert not get_messages_related_to_me(director, article).filter(pk=msg.pk).exists()

    msg.recipients.add(director)
    assert get_messages_related_to_me(director, article).filter(pk=msg.pk).exists(), "recipient sees it"
    own_msg = Message.objects.create(
        actor=director.janeway_account,
        subject="",
        body="Written by the author-director",
        content_type=content_type,
        object_id=article.pk,
    )
    own_msg.recipients.add(tuvok)
    assert get_messages_related_to_me(director, article).filter(pk=own_msg.pk).exists(), "actor sees it"


# wjs/specs#3413: author <-> editor-in-charge messages are blocked on closed papers.
# The test journal's code is "JCOM", which is exempt by default: tests expecting the block enable it with
# BLOCK_ON_ALL_JOURNALS (also exercising the fallback on the `None` key for journals not listed).
BLOCK_ON_ALL_JOURNALS = {None: True}


def _set_workflow_state(article: Article, state: str) -> None:
    """Force the workflow state, bypassing transitions (only the state matters to the messaging rule)."""
    ArticleWorkflow.objects.filter(pk=article.articleworkflow.pk).update(state=state)
    article.articleworkflow.refresh_from_db()


@pytest.mark.parametrize("state", BLOCKED_MESSAGING_STATES)
@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_author_and_editor_blocked_on_closed_paper(assigned_article: Article, state: str):
    """On a closed paper the author and the editor-in-charge cannot write to each other, but can write to EO."""
    _set_workflow_state(assigned_article, state)
    author = assigned_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    eo_system_user = get_eo_user(assigned_article)

    author_recipients = HandleMessage.allowed_recipients_for_actor(author, assigned_article)
    editor_recipients = HandleMessage.allowed_recipients_for_actor(editor, assigned_article)

    assert editor not in author_recipients, "The author must not reach the editor-in-charge"
    assert author not in editor_recipients, "The editor-in-charge must not reach the author"
    assert eo_system_user in author_recipients, "The author must still reach EO"
    assert eo_system_user in editor_recipients, "The editor must still reach EO"
    assert not HandleMessage.can_write_to(author, assigned_article, editor)
    assert not HandleMessage.can_write_to(editor, assigned_article, author)


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_appeal_editor_blocked(under_appeal_article_new_editor: Article, appeal_editor: JCOMProfile):
    """During an appeal the blocked editor is the appeal editor."""
    article = under_appeal_article_new_editor
    author = article.correspondence_author
    editor = appeal_editor.janeway_account
    assert WjsEditorAssignment.objects.get_current(article).editor == editor

    assert editor not in HandleMessage.allowed_recipients_for_actor(author, article)
    assert author not in HandleMessage.allowed_recipients_for_actor(editor, article)


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_eo_unaffected_on_closed_paper(rejected_article: Article, eo_user: JCOMProfile):
    """EO can still write to both the author and the editor-in-charge."""
    editor = WjsEditorAssignment.objects.get_current(rejected_article).editor
    eo_recipients = HandleMessage.allowed_recipients_for_actor(eo_user.janeway_account, rejected_article)
    assert rejected_article.correspondence_author in eo_recipients
    assert editor in eo_recipients


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_open_paper_unaffected(assigned_article: Article):
    """A paper in review is not affected."""
    author = assigned_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    assert editor in HandleMessage.allowed_recipients_for_actor(author, assigned_article)
    assert author in HandleMessage.allowed_recipients_for_actor(editor, assigned_article)


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_block_lifts_when_state_leaves(assigned_article: Article):
    """When the paper leaves the closed states, author and editor can write to each other again."""
    author = assigned_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    _set_workflow_state(assigned_article, ArticleWorkflow.ReviewStates.UNDER_APPEAL)
    assert editor not in HandleMessage.allowed_recipients_for_actor(author, assigned_article)

    _set_workflow_state(assigned_article, ArticleWorkflow.ReviewStates.EDITOR_SELECTED)
    assert editor in HandleMessage.allowed_recipients_for_actor(author, assigned_article)
    assert author in HandleMessage.allowed_recipients_for_actor(editor, assigned_article)


@pytest.mark.django_db
def test_jcom_exempt_by_default(rejected_article: Article):
    """With the default setting, JCOM (the test journal) is exempt."""
    assert rejected_article.journal.code == "JCOM"
    author = rejected_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(rejected_article).editor
    assert editor in HandleMessage.allowed_recipients_for_actor(author, rejected_article)
    assert author in HandleMessage.allowed_recipients_for_actor(editor, rejected_article)


def _director_editor_closed_article(
    submitted_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director_editor: JCOMProfile,
    fake_request: HttpRequest,
    author_can_contact_director: bool,
) -> tuple[Article, Account, Account]:
    """Assign `director_editor` (main director) as editor-in-charge and close the paper.

    :return: the article, the corresponding author and the main director / editor-in-charge.
    """
    author: Account = create_jcom_user("simple_author").janeway_account
    submitted_article.correspondence_author = author
    submitted_article.save()
    submitted_article.authors.clear()
    submitted_article.authors.add(author)
    main_director: Account = director_editor.janeway_account
    _assign_article(fake_request, submitted_article, main_director)
    setting_handler.save_setting(
        setting_group_name="wjs_review",
        setting_name="author_can_contact_director",
        journal=submitted_article.journal,
        value=author_can_contact_director,
    )
    _set_workflow_state(submitted_article, ArticleWorkflow.ReviewStates.REJECTED)
    return submitted_article, author, main_director


@pytest.mark.parametrize("author_can_contact_director", (True, False))
@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_editor_director_cannot_reach_author_on_closed_paper(
    submitted_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director_editor: JCOMProfile,
    fake_request: HttpRequest,
    review_settings,
    author_can_contact_director: bool,
):
    """An editor-in-charge who is also a director cannot reach the author (neither via the editor nor the director
    rules)."""
    article, author, main_director = _director_editor_closed_article(
        submitted_article, create_jcom_user, director_editor, fake_request, author_can_contact_director
    )
    assert author not in HandleMessage.allowed_recipients_for_actor(main_director, article)


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_author_cannot_reach_main_director_editor_on_closed_paper(
    submitted_article: Article,
    create_jcom_user: Callable[[Optional[str]], JCOMProfile],
    director_editor: JCOMProfile,
    fake_request: HttpRequest,
    review_settings,
):
    """The author cannot reach a main director who is editor-in-charge, even if authors can contact the director."""
    article, author, main_director = _director_editor_closed_article(
        submitted_article, create_jcom_user, director_editor, fake_request, author_can_contact_director=True
    )
    assert main_director not in HandleMessage.allowed_recipients_for_actor(author, article)


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_blocked_recipients_no_current_editor(assigned_article: Article):
    """A closed paper without a current editor blocks nobody and does not raise."""
    _set_workflow_state(assigned_article, ArticleWorkflow.ReviewStates.REJECTED)
    WjsEditorAssignment.objects.filter(article=assigned_article).delete()
    author = assigned_article.correspondence_author
    assert HandleMessage.blocked_recipients_for_actor(author, assigned_article) == set()


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_run_rejects_blocked_recipient(rejected_article: Article):
    """Sending to a blocked recipient bypassing the UI (e.g. a crafted POST) is refused."""
    author = rejected_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(rejected_article).editor
    message = Message(actor=author, target=rejected_article, subject="Hi", body="Hi")
    with pytest.raises(ValidationError):
        HandleMessage(message=message, form_data={"recipient": editor.pk, "attachment": None}).run()
    assert not Message.objects.filter(actor=author, subject="Hi").exists()


def _user_message(article: Article, actor: Account, recipient: Account, subject: str) -> Message:
    """Create a user message on ``article`` from ``actor`` to ``recipient``."""
    return log_operation(
        message_subject=subject,
        message_body=subject,
        article=article,
        actor=actor,
        recipients=[recipient],
        message_type=Message.MessageTypes.USER,
    )


def _messages_page(client: Client, article: Article, user: Account) -> str:
    """Return the article messages page as seen by ``user``."""
    client.force_login(user)
    response = client.get(
        f"/{article.journal.code}/plugins/wjs-review-articles/messages/{article.articleworkflow.pk}/"
    )
    assert response.status_code == 200
    return response.content.decode()


def _reply_url(article: Article, message: Message) -> str:
    return reverse("wjs_message_reply", kwargs={"pk": article.articleworkflow.pk, "original_message_pk": message.pk})


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_reply_hidden_on_blocked_counterpart_messages(rejected_article: Article, eo_user: JCOMProfile, client: Client):
    """On a closed paper "Reply" is hidden on the blocked counterpart's messages only."""
    author = rejected_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(rejected_article).editor
    eo = eo_user.janeway_account
    m_editor = _user_message(rejected_article, editor, author, "From editor")
    m_eo = _user_message(rejected_article, eo, author, "From EO")
    m_author = _user_message(rejected_article, author, editor, "From author")

    content = _messages_page(client, rejected_article, author)
    assert "From editor" in content, "The editor's message must stay visible"
    assert _reply_url(rejected_article, m_editor) not in content, "No Reply to the editor for the author"
    assert _reply_url(rejected_article, m_eo) in content, "Reply to EO must stay"

    content = _messages_page(client, rejected_article, editor)
    assert "From author" in content, "The author's message must stay visible"
    assert _reply_url(rejected_article, m_author) not in content, "No Reply to the author for the editor"


@override_settings(WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS=BLOCK_ON_ALL_JOURNALS)
@pytest.mark.django_db
def test_reply_shown_on_open_paper(assigned_article: Article, client: Client):
    """On a paper in review the author can reply to the editor."""
    author = assigned_article.correspondence_author
    editor = WjsEditorAssignment.objects.get_current(assigned_article).editor
    m_editor = _user_message(assigned_article, editor, author, "From editor")
    content = _messages_page(client, assigned_article, author)
    assert _reply_url(assigned_article, m_editor) in content
