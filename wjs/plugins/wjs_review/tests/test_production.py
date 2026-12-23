import contextlib
import io
import json
import logging
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable, Optional
from unittest import mock

import freezegun
import html2text
import pytest
import requests
from core import files as core_files
from core.models import File as JanewayFile
from core.models import SupplementaryFile
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages import get_messages
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.models import QuerySet
from django.http import HttpRequest
from django.test import override_settings
from django.test.client import Client
from django.urls import reverse
from django.utils import timezone
from identifiers import models as identifiers_models
from journal.models import Journal
from plugins.wjs_review import ac_service
from plugins.wjs_review.metadata_export import service
from plugins.wjs_review.metadata_export.sftp import SFTPSendError
from plugins.wjs_review.states import BaseState
from press.models import Press
from submission import models as submission_models
from submission.models import Article, FrozenAuthor, Keyword, Section
from typesetting.models import GalleyProofing, TypesettingAssignment
from utils import setting_handler

from wjs.jcom_profile import article_links, constants
from wjs.jcom_profile.import_utils import decide_galley_label
from wjs.jcom_profile.models import JCOMProfile
from wjs.jcom_profile.tests.conftest import _journal_factory
from wjs.jcom_profile.utils import get_eo_user, render_template_from_setting

from ..events.handlers import send_notification_when_article_is_published
from ..logic__production import (
    PUBLICATION_BUNDLE_LABEL,
    AttachGalleys,
    BeginPublication,
    FinishPublication,
    HandleDownloadRevisionFiles,
    JAGalleySaver,
    JcomAssistantClient,
    MissingIssueError,
    PublicationBundle,
    PublicationBundleError,
    SendProductionXMLToPublisher,
    SimulatePublicationIdentifiers,
    TypesettedFilesUpload,
    TypesetterTestsGalleyGeneration,
    build_esms_zip,
    check_ja_service_log,
)
from ..models import (
    ArticleWorkflow,
    AttentionCondition,
    LatexPreamble,
    Message,
    MessageThread,
    WjsEditorAssignment,
)
from ..utils import (
    guess_typesetted_texfile_name,
    tex_file_has_queries,
    typesetting_file_stem,
)
from ..views__production import (
    DownloadRevisionFiles,
    TypesetterPending,
    TypesetterWorkingOn,
)
from .conftest import (
    _accept_article,
    _assign_article,
    _assigned_to_typesetter_article,
    _jump_article_to_rfp,
    _ready_for_typesetter_article,
    _stage_proofing_article,
)
from .test_helpers import (
    MOCK_BUNDLE_NAME,
    ThreadedHTTPServer,
    create_mock_publication_bundle_zip,
    create_mock_zip,
)

Account = get_user_model()

Account = get_user_model()


@pytest.mark.django_db
def test_typesetters_can_access_codone(
    client: Client,
    normal_user: JCOMProfile,
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    assigned_article: submission_models.Article,
):
    """Test that typesetters and EO can access the pile of papers ready for typesetters."""
    url = reverse("wjs_review_typesetter_pending")
    client.force_login(normal_user.janeway_account)
    response = client.get(url)
    assert response.status_code == 403

    client.force_login(eo_user.janeway_account)
    response = client.get(url)
    assert response.status_code == 200

    client.force_login(typesetter.janeway_account)
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_codone_lists_papers_from_all_journals(
    client: Client,
    press: Press,
    journal: Journal,
    director: JCOMProfile,  # only needed to silence the JCOM-has-no-director error message
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    create_jcom_user: Callable,
    ready_for_typesetter_article: Article,
    article_factory: Callable,
    fake_request: HttpRequest,
):
    """Test that the pile has all papers ready for typesetter for all journals that a user is typesetter of."""
    # We need to setup a scenario with:
    # - 2 journals
    # - 2 ready-for-typ articles (one for each journal)
    # - 2 typesetters:
    #   - typ_1 is typesetter both on journal_1 and journal_2
    #   - typ_2 is typesetter only on journal_2
    # We can thus test that, visiting the codone on journal_1
    # - typ_1 sees both papers
    # - typ_2 sees only the paper from journal_2
    #
    # NB: the facts that
    # - typ_2 is related only to journal_2
    # - we will visit urls always from journal_1 (e.g. http://jcom..., not http://jcomal...)
    # should ensure that the url/journal from which we are listing the articles does invalidate the test

    # By using the fixtures, we have a paper ready for typesetter and a typesetter in JCOM.
    article_1 = ready_for_typesetter_article  # just an alias

    typesetter_role_slug = "typesetter"
    journal_2 = _journal_factory("JCOMAL", press, domain="jcomal.sissa.it")
    # Add a director to the second journal
    # only needed to silence the JCOMAL-has-no-director error message
    director_role_slug = "director"
    director.add_account_role(director_role_slug, journal_2)
    typesetter_2 = create_jcom_user("typesetter 2")
    typesetter_2.add_account_role(typesetter_role_slug, journal_2)
    typesetter.add_account_role(typesetter_role_slug, journal_2)

    # Use the same editor for both articles
    # NB: the user must have editor or section-editor role in both journals!
    editor = WjsEditorAssignment.objects.get_current(article_1).editor
    editor_role_slug = "section-editor"
    editor.add_account_role(editor_role_slug, journal_2)
    fake_request.user = editor

    title_2 = "Uncommon title 2222 that I can scrape"
    article_2 = article_factory(
        journal=journal_2,
        correspondence_author=article_1.correspondence_author,
        title=title_2,
    )
    _assign_article(fake_request, article_2, editor)
    article_2.refresh_from_db()
    _accept_article(fake_request, article_2)
    article_2.refresh_from_db()
    _ready_for_typesetter_article(article_2)
    article_2.refresh_from_db()

    # Let's test:
    # the user that is typesetter in all journals sees all papers
    view = TypesetterPending()
    fake_request.user = typesetter.janeway_account
    view.request = fake_request
    view.kwargs = {}
    article_ids_of_views_qs = view.get_queryset().values_list("id", flat=True)
    assert article_1.id in article_ids_of_views_qs
    assert article_2.id in article_ids_of_views_qs

    # the user that is typesetter only in journal_2 sees only article_2
    view.request.user = typesetter_2.janeway_account
    article_ids_of_views_qs = view.get_queryset().values_list("id", flat=True)
    assert article_1.id not in article_ids_of_views_qs
    assert article_2.id in article_ids_of_views_qs

    # EO sees all
    view.request.user = eo_user.janeway_account
    article_ids_of_views_qs = view.get_queryset().values_list("id", flat=True)
    assert article_1.id in article_ids_of_views_qs
    assert article_2.id in article_ids_of_views_qs


@pytest.mark.django_db
def test_codone_shows_and_orders_by_acceptance_date(
    client: Client,
    journal: Journal,
    typesetter: JCOMProfile,
    ready_for_typesetter_article: Article,
    article_factory: Callable,
    fake_request: HttpRequest,
):
    """Test that the pile shows the acceptance date and lists the oldest accepted papers first."""
    article_1 = ready_for_typesetter_article
    editor = WjsEditorAssignment.objects.get_current(article_1).editor
    fake_request.user = editor
    article_2 = article_factory(journal=journal, correspondence_author=article_1.correspondence_author)
    _assign_article(fake_request, article_2, editor)
    article_2.refresh_from_db()
    _accept_article(fake_request, article_2)
    article_2.refresh_from_db()
    _ready_for_typesetter_article(article_2)
    article_2.refresh_from_db()

    # article_1 has been accepted first, but its workflow has been modified more recently:
    # the list must follow the acceptance date, not the modification date
    now = timezone.now()
    Article.objects.filter(pk=article_1.pk).update(date_accepted=now - timezone.timedelta(days=10))
    Article.objects.filter(pk=article_2.pk).update(date_accepted=now - timezone.timedelta(days=2))
    article_2.articleworkflow.save()

    client.force_login(typesetter.janeway_account)
    response = client.get(reverse("wjs_review_typesetter_pending"))
    assert response.status_code == 200
    workflow_ids = [workflow.pk for workflow in response.context["workflows"]]
    assert workflow_ids == [
        article_1.articleworkflow.pk,
        article_2.articleworkflow.pk,
    ], "Papers must be ordered by acceptance date, oldest first"
    content = response.content.decode()
    assert "Accepted" in content, "The acceptance date column header is missing"
    for article in (article_1, article_2):
        article.refresh_from_db()
        expected = timezone.localtime(article.date_accepted).strftime("%d-%b-%Y")
        assert expected in content, f"Acceptance date {expected} of article {article.pk} not shown"


def _create_note(actor: Account, article: Article, body: str) -> Message:
    """Create a "note to self" written by actor on article."""
    note = Message.objects.create(
        actor=actor,
        subject="",
        body=body,
        message_type=Message.MessageTypes.NOTE,
        content_type=ContentType.objects.get_for_model(article),
        object_id=article.pk,
    )
    note.recipients.add(actor)
    return note


@pytest.mark.parametrize(
    "url_name,article_fixture,archived",
    (
        ("wjs_review_typesetter_pending", "ready_for_typesetter_article", False),
        ("wjs_review_typesetter_workingon", "assigned_to_typesetter_article", False),
        ("wjs_review_typesetter_archived", "ready_for_typesetter_article", True),
    ),
)
@pytest.mark.django_db
def test_typesetter_lists_show_latest_eo_note_and_own_note(
    request: pytest.FixtureRequest,
    client: Client,
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    create_jcom_user: Callable,
    url_name: str,
    article_fixture: str,
    archived: bool,
):
    """The typesetter lists show both the typesetter's own latest note and the latest EO note (wjs/specs#3491)."""
    article = request.getfixturevalue(article_fixture)
    if archived:
        ArticleWorkflow.objects.filter(pk=article.articleworkflow.pk).update(
            state=ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION,
        )
    with freezegun.freeze_time(timezone.now() - timezone.timedelta(days=1)):
        _create_note(eo_user, article, "Older EO note body")
    _create_note(eo_user, article, "Latest EO note body")
    _create_note(typesetter.janeway_account, article, "Own typesetter note body")
    _create_note(create_jcom_user("Chakotay"), article, "Somebody else note body")

    client.force_login(typesetter.janeway_account)
    response = client.get(reverse(url_name))
    assert response.status_code == 200
    assert [workflow.pk for workflow in response.context["workflows"]] == [article.articleworkflow.pk]
    content = response.content.decode()
    assert "Latest EO note body" in content
    assert "Own typesetter note body" in content
    assert "Older EO note body" not in content, "Only the latest EO note must be shown"
    assert "Somebody else note body" not in content


@pytest.mark.django_db
def test_typesetter_list_shows_eo_own_note_once_to_eo(
    client: Client,
    eo_user: JCOMProfile,
    ready_for_typesetter_article: Article,
):
    """When an EO opens a typesetter list, their own latest note (also the latest EO note) is shown once."""
    _create_note(eo_user, ready_for_typesetter_article, "EO own note body")

    client.force_login(eo_user.janeway_account)
    response = client.get(reverse("wjs_review_typesetter_pending"))
    assert response.status_code == 200
    content = response.content.decode()
    assert content.count("EO own note body") == 1


@pytest.mark.django_db
def test_typesetter_workingon_lists_active_papers(
    client: Client,
    press: Press,
    journal: Journal,
    director: JCOMProfile,  # only needed to silence the JCOM-has-no-director error message
    eo_user: JCOMProfile,
    typesetter: JCOMProfile,
    create_jcom_user: Callable,
    ready_for_typesetter_article: Article,
    article_factory: Callable,
    fake_request: HttpRequest,
):
    """Test that the main page for a typesetter is showing active papers of the typesetter.

    In this simple scenario, we have one typesetter with
    - one active paper in typesetting
    - one active paper to the author for proofs
    - TODO: one done (in ready for publication); TODO after specs#692 or specs#778
    - one not assigned
    The view should list only the two active papers.

    """
    # NB: do _not_ use the fixtures
    # - ready_for_typesetter_article
    # - assigned_to_typesetter_article
    # - stage_proofing_article
    # as if they are different articles in different stages:
    # they all work on the _same_ article!

    author = ready_for_typesetter_article.correspondence_author
    editor = ready_for_typesetter_article.editorassignment_set.last().editor

    fake_request.user = editor

    assigned_to_typesetter_article = _assigned_to_typesetter_article(
        typesetter=typesetter,
        fake_request=fake_request,
        article=_ready_for_typesetter_article(
            article=_accept_article(
                fake_request=fake_request,
                article=_assign_article(
                    fake_request=fake_request,
                    section_editor=editor,
                    article=article_factory(
                        journal=journal,
                        correspondence_author=author,
                    ),
                ),
            ),
        ),
    )

    stage_proofing_article = _stage_proofing_article(
        typesetter=typesetter,
        fake_request=fake_request,
        article=_assigned_to_typesetter_article(
            typesetter=typesetter,
            fake_request=fake_request,
            article=_ready_for_typesetter_article(
                article=_accept_article(
                    fake_request=fake_request,
                    article=_assign_article(
                        fake_request=fake_request,
                        section_editor=editor,
                        article=article_factory(
                            journal=journal,
                            correspondence_author=author,
                        ),
                    ),
                ),
            ),
        ),
    )

    view = TypesetterWorkingOn()
    fake_request.user = typesetter.janeway_account
    view.request = fake_request
    view.kwargs = {}
    article_ids_of_views_qs = view.get_queryset().values_list("id", flat=True)
    assert ready_for_typesetter_article.id not in article_ids_of_views_qs
    assert assigned_to_typesetter_article.id in article_ids_of_views_qs
    assert stage_proofing_article.id in article_ids_of_views_qs


@pytest.mark.django_db
def test_au_writes_to_typ(
    assigned_to_typesetter_article: Article,
    client: Client,
):
    """Author can write to typesetter without explicitly setting the recipient."""
    content_type = ContentType.objects.get_for_model(assigned_to_typesetter_article)
    object_id = assigned_to_typesetter_article.pk
    assert not Message.objects.filter(
        content_type=content_type,
        object_id=object_id,
    ).exists()

    workflow = assigned_to_typesetter_article.articleworkflow
    url = reverse("wjs_message_write_to_typ", kwargs={"pk": workflow.pk})
    data = {
        "subject": "A subject",
        "body": "A body",
    }
    author = assigned_to_typesetter_article.correspondence_author
    client.force_login(author)
    response = client.post(url, data=data)
    assert response.status_code == 302  # POST redirects to "details" page

    messages = Message.objects.filter(content_type=content_type, object_id=object_id)
    assert messages.count() == 1

    typesetter = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment.typesetter
    assert messages.filter(recipients__in=[typesetter]).count() == 1


@pytest.mark.django_db
def test_typ_writes_to_au(
    assigned_to_typesetter_article: Article,
    client: Client,
):
    """When typ writes to author, a message is created that goes to EO and that should be forwarded to the author."""
    content_type = ContentType.objects.get_for_model(assigned_to_typesetter_article)
    object_id = assigned_to_typesetter_article.pk
    assert not Message.objects.filter(
        content_type=content_type,
        object_id=object_id,
    ).exists()

    workflow = assigned_to_typesetter_article.articleworkflow
    url = reverse("wjs_message_write_to_auwm", kwargs={"pk": workflow.pk})
    data = {
        "subject": "A subject",
        "body": "A body",
    }
    typesetter = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment.typesetter
    client.force_login(typesetter)
    response = client.post(url, data=data)
    assert response.status_code == 302  # POST redirects to "details" page

    messages = Message.objects.filter(content_type=content_type, object_id=object_id)
    assert messages.count() == 1
    message = messages.first()

    assert set(message.recipients.all()) == {get_eo_user(assigned_to_typesetter_article)}
    author = assigned_to_typesetter_article.correspondence_author
    assert message.to_be_forwarded_to == author


@pytest.mark.django_db
def test_eo_forwards_msg(
    assigned_to_typesetter_article: Article,
    client: Client,
    eo_user: JCOMProfile,
):
    """When EO forwards a message, the original message is not changed and a new message is created."""
    content_type = ContentType.objects.get_for_model(assigned_to_typesetter_article)
    object_id = assigned_to_typesetter_article.pk
    assert not Message.objects.filter(
        content_type=content_type,
        object_id=object_id,
    ).exists()

    # Simulate a message that should be forwarded.
    typesetter = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment.typesetter
    author = assigned_to_typesetter_article.correspondence_author
    m1 = Message.objects.create(
        content_type=content_type,
        object_id=object_id,
        subject="A subject",
        body="A body",
        actor=typesetter,
        to_be_forwarded_to=author,
    )
    m1.recipients.add(eo_user.janeway_account)

    url = reverse("wjs_message_forward", kwargs={"original_message_pk": m1.pk})
    data = {
        "subject": "A subject EDITED",
        "body": "A body EDITED",
    }
    client.force_login(eo_user.janeway_account)
    response = client.post(url, data=data)
    assert response.status_code == 302  # POST redirects to "details" page
    assert response.headers["Location"] == reverse("wjs_article_details", kwargs={"pk": object_id})
    assert "/login" not in response.url

    messages = Message.objects.filter(content_type=content_type, object_id=object_id).order_by("created")
    assert messages.count() == 2
    assert m1 == messages.first()
    m2 = messages.last()

    assert set(m2.recipients.all()) == {author}
    assert m2.to_be_forwarded_to is None

    m1m2_relation = MessageThread.objects.get(parent_message=m1, child_message=m2)
    assert m1m2_relation.relation_type == MessageThread.MessageRelation.FORWARD


@pytest.mark.django_db
def test_author_sends_corrections(
    stage_proofing_article: Article,
    client: Client,
):
    stage_proofing_article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    stage_proofing_article.articleworkflow.save()
    client.force_login(stage_proofing_article.correspondence_author)
    galleyproofing = (
        GalleyProofing.objects.filter(
            round__article=stage_proofing_article,
        )
        .order_by("round__round_number")
        .last()
    )
    url = reverse("wjs_list_annotated_files", kwargs={"pk": galleyproofing.pk})
    response = client.post(url, data={"action": "send_corrections"})
    assert response.status_code == 200
    assert not response.context["form"].is_valid()
    assert response.context["form"].errors["notes"] == ["No correction provided"]

    response = client.post(url, data={"action": "send_corrections", "notes": "Some notes"})
    assert response.status_code == 302
    galleyproofing.refresh_from_db()
    assert galleyproofing.notes == "Some notes"
    messages = list(get_messages(response.wsgi_request))
    assert any("Corrections have been dispatched" in message.message for message in messages)

    stage_proofing_article.refresh_from_db()
    assert stage_proofing_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    assert (
        stage_proofing_article.articleworkflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED
    )


@pytest.mark.django_db
def test_send_corrections_denied_shows_form_error(
    stage_proofing_article: Article,
    client: Client,
):
    """A denied "send corrections" (e.g. stale page, state already moved on) must show a form error, not silence it."""
    client.force_login(stage_proofing_article.correspondence_author)
    galleyproofing = (
        GalleyProofing.objects.filter(
            round__article=stage_proofing_article,
        )
        .order_by("round__round_number")
        .last()
    )
    url = reverse("wjs_list_annotated_files", kwargs={"pk": galleyproofing.pk})
    # author_sends_corrections only transitions from PROOFREADING: move the workflow out of it.
    stage_proofing_article.articleworkflow.state = ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    stage_proofing_article.articleworkflow.save()

    response = client.post(url, data={"action": "send_corrections", "notes": "Some notes"})

    assert response.status_code == 200
    assert not response.context["form"].is_valid()
    assert "Invalid state transition" in str(response.context["form"].errors)


@pytest.mark.django_db
def test_delete_annotated_file_denied_does_not_crash(
    stage_proofing_article: Article,
    client: Client,
):
    """Deleting an annotated file when conditions are no longer met must not 500.

    See check_annotated_file_conditions.
    """
    client.force_login(stage_proofing_article.correspondence_author)
    galleyproofing = (
        GalleyProofing.objects.filter(
            round__article=stage_proofing_article,
        )
        .order_by("round__round_number")
        .last()
    )
    url = reverse("wjs_list_annotated_files", kwargs={"pk": galleyproofing.pk})
    # Move the article out of the proofing stage: check_annotated_file_conditions now denies the action.
    stage_proofing_article.stage = submission_models.STAGE_TYPESETTING
    stage_proofing_article.save()

    response = client.post(url, data={"action": "delete_file", "file_to_delete": 1})

    assert response.status_code == 200
    assert not response.context["form"].is_valid()
    assert "Cannot delete files" in str(response.context["form"].errors)


@pytest.mark.django_db
def test_delete_annotated_file_denied_shows_form_error_htmx(
    stage_proofing_article: Article,
    client: Client,
):
    """The Delete button posts via htmx: the denial error must be rendered in the swapped markup.

    Unlike the plain-POST test above, this reproduces what the browser actually sends (HX-Request
    header), which only renders the "#proofing-notes" partial instead of the full page.
    """
    client.force_login(stage_proofing_article.correspondence_author)
    galleyproofing = (
        GalleyProofing.objects.filter(
            round__article=stage_proofing_article,
        )
        .order_by("round__round_number")
        .last()
    )
    url = reverse("wjs_list_annotated_files", kwargs={"pk": galleyproofing.pk})
    # Move the article out of the proofing stage: check_annotated_file_conditions now denies the action.
    stage_proofing_article.stage = submission_models.STAGE_TYPESETTING
    stage_proofing_article.save()

    response = client.post(
        url,
        data={"action": "delete_file", "file_to_delete": 1},
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    assert not response.context["form"].is_valid()
    assert "Cannot delete files" in response.content.decode()


@pytest.mark.django_db
def test_typ_marks_unpublishable(
    assigned_to_typesetter_article: Article,
    client: Client,
):
    url = reverse("wjs_toggle_publishable", kwargs={"pk": assigned_to_typesetter_article.articleworkflow.pk})
    typesetter = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment.typesetter
    client.force_login(typesetter)
    assert not assigned_to_typesetter_article.articleworkflow.production_flag_no_checks_needed
    client.post(url)
    assigned_to_typesetter_article.refresh_from_db()
    assert assigned_to_typesetter_article.articleworkflow.production_flag_no_checks_needed
    client.post(url)
    assigned_to_typesetter_article.refresh_from_db()
    assert not assigned_to_typesetter_article.articleworkflow.production_flag_no_checks_needed


@pytest.mark.django_db
def test_typesetter_galley_generation(
    assigned_to_typesetter_article_with_files_to_typeset: Article,
    client: Client,
    fake_request: HttpRequest,
    caplog,
):
    """Test della vista di generazione dei galleys con mock di JcomAssistantClient."""
    article = assigned_to_typesetter_article_with_files_to_typeset
    typesetting_assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    client.force_login(typesetting_assignment.typesetter)

    galleys_created = typesetting_assignment.galleys_created.all()
    assert galleys_created.count() == 3
    assert any(galley.file.original_filename.endswith(".html") for galley in galleys_created)
    assert any(galley.file.original_filename.endswith(".epub") for galley in galleys_created)

    typesetting_assignment.files_to_typeset.all().delete()
    fake_request.user = typesetting_assignment.typesetter
    mail.outbox = []
    caplog.set_level(logging.ERROR)
    TypesetterTestsGalleyGeneration(typesetting_assignment, fake_request).run()
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == f"[{article.articleworkflow.preprint_id}] Galley generation failed to start"
    assert "Galley generation failed to start" in caplog.text


@pytest.mark.django_db
def test_record_of_state_change(
    assigned_to_typesetter_article: Article,
):
    """On state change, the date of change is recorded."""
    # We test this on a random state. Any would do.
    workflow = assigned_to_typesetter_article.articleworkflow
    record_me = workflow.latest_state_change

    workflow.state = ArticleWorkflow.ReviewStates.PROOFREADING
    workflow.refresh_from_db()
    assert workflow.latest_state_change == record_me

    workflow.typesetter_submits()
    workflow.refresh_from_db()
    assert workflow.latest_state_change > record_me


@pytest.mark.parametrize("user_is_author", (True, False))
@pytest.mark.django_db
def test_author_deems_paper_rfp(stage_proofing_article: Article, client, user_is_author: bool):
    """The author can deem rft only articles that have all production flags in the expected state."""
    workflow = stage_proofing_article.articleworkflow

    if user_is_author:
        operator = stage_proofing_article.correspondence_author
        # ugly hack (?) author and typ can do the same action with the same conditions,
        # but from different states, so I have to force the state
        initial_state = ArticleWorkflow.ReviewStates.PROOFREADING
    else:
        operator = stage_proofing_article.typesettinground_set.first().typesettingassignment.typesetter
        initial_state = ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED

    client.force_login(operator)
    workflow.state = initial_state
    # The fixtures ran the galley generation: bring the galleys flag back to its default
    workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.NOT_TESTED
    workflow.save()

    # These are the default states of the production flags:
    assert workflow.production_flag_no_checks_needed is False
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED.value
    assert workflow.production_flag_no_queries is False
    # so the article is not "ready for publication"
    assert workflow.can_be_set_rfp() is False

    # the rfp action should not be visible to the author in the status page
    # TODO: do we have any preference for the typesetter?
    if user_is_author:
        url = reverse("wjs_article_details", kwargs={"pk": stage_proofing_article.articleworkflow.pk})
        response = client.get(url)
        assert response.status_code == 200
        state_class = BaseState.get_state_class(workflow)
        action = state_class.get_action_by_name("author_deems_paper_ready_for_publication")
        assert action.label not in response.content.decode()

        # TODO: drop che client.get + response.content stuff and just do
        actions_available_to_the_user_in_this_state = [
            action for action in state_class.article_actions if action.is_available(workflow, operator)
        ]
        assert action not in actions_available_to_the_user_in_this_state

    # even if the author manages to run the action, the process ends in a well-behaved error
    url = reverse("wjs_review_rfp", kwargs={"pk": stage_proofing_article.articleworkflow.pk})
    response = client.post(url)
    assert response.status_code == 302

    messages = list(get_messages(response.wsgi_request))
    assert any("Paper not yet ready for publication" in message.message for message in messages)
    assert workflow.state == initial_state

    # now, let's make the paper ready
    workflow.production_flag_no_checks_needed = True
    workflow.production_flag_no_queries = True
    workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    workflow.save()
    assert workflow.can_be_set_rfp() is True

    response = client.post(url)
    assert response.status_code == 302

    workflow.refresh_from_db()
    assert workflow.state == ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION


@pytest.mark.django_db
def test_eo_sends_back_to_typesetter(
    stage_proofing_article: Article,
    client: Client,
    eo_user: JCOMProfile,
):
    url = reverse("wjs_send_back_to_typ", kwargs={"pk": stage_proofing_article.articleworkflow.pk})
    client.force_login(eo_user.janeway_account)
    stage_proofing_article.articleworkflow.state = ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION
    stage_proofing_article.articleworkflow.save()
    form_data = {
        "subject": f"Article {stage_proofing_article.articleworkflow.article.id} back to typesetter",
        "body": "This is a test message body.",
    }
    response = client.post(url, data=form_data)
    stage_proofing_article.articleworkflow.refresh_from_db()
    assert response.status_code == 302
    assert stage_proofing_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED


@pytest.mark.django_db
def test_automatic_preamble_generation(
    jcom_automatic_preamble: LatexPreamble,
    journal: Journal,
    assigned_to_typesetter_article_with_parent: Article,
):
    article = assigned_to_typesetter_article_with_parent
    article.section.wjssection.pubid_and_tex_sectioncode = "A"
    article.save()
    context = {
        "journal": journal,
        "article": article,
    }
    rendered_preamble = HandleDownloadRevisionFiles.render_latexpreamble(jcom_automatic_preamble, context)

    local_date_accepted = timezone.localtime(article.date_accepted)
    formatted_date_accepted = local_date_accepted.strftime("%Y-%m-%d")
    expected_preamble_pieces = (
        f"\\article{{{article.title}}}",
        f"\\accepted{{{formatted_date_accepted}}}",
        f"\\journal{{{journal.code}}}",
        f"\\doc_type{{{article.section.wjssection.pubid_and_tex_sectioncode}}}",
        f"\\latex_desc{{{article.articleworkflow.latex_desc}}}",
        f"\\latex_desc_parent{{{article_links.parent(article).articleworkflow.latex_desc}}}",
    )
    for piece in expected_preamble_pieces:
        assert piece in rendered_preamble


@pytest.mark.parametrize(
    "src_value",
    [
        "./figure/image1.png",
        "./a/b/c/x.y",
        "/z",  # corner case that should not happen
    ],
)
@pytest.mark.django_db
def test_mangle_images(
    tmp_path: Path,
    src_value: str,
):
    """
    mangle_images should replace <img src> with the stored image label and rewrite the galley file.

    Note that mangle_images():
    - takes its input from the galley that it is given,
      thus we mock the part that gives the input (galley.file.get_file())
    - writes its output into a file among the article files,
      thus we mock the part that gives the output file path (galley.file.self_article_path())
    - uses JAGalleySaver.store_galleyimage() to save the image files themselves,
      thus we mock that part too
    """
    mocked_galley = mock.MagicMock()
    mocked_galley.file.get_file.return_value = f'<html><body><img src="{src_value}"/></body></html>'
    # galley_file.self_article_path() must return a real writable path
    out_path = tmp_path / "galley.html"
    mocked_galley.file.self_article_path.return_value = out_path

    service = JAGalleySaver(
        article=None,
        request=None,
        unpack_dir=tmp_path,
    )

    # Weak spot: JAGalleySaver.store_galleyimage() receives a Path,
    # from which it takes the "name" (as in Path.name);
    # that "name" is then used as label for the galley-image
    # and as original filename for the associated file object,
    # and then returned to the caller.
    # It is the "link" between the HTML (<img src="name">) and the DB object.
    # Here we simulate the relation between it and the galley-image file by taking the name of a Path
    # created from the original image src value.
    mocked_stored_file = mock.MagicMock()
    mocked_stored_file.label = Path(src_value).name
    with mock.patch.object(service, "store_galleyimage", return_value=mocked_stored_file) as mock_store:
        service.mangle_images(mocked_galley)

    # store_galleyimage() was called with the resolved image path and the galley;
    # here we test that mangle_images() does not alter the value of the src attribute
    expected_img_path = service.unpack_dir / src_value
    mock_store.assert_called_once_with(expected_img_path, mocked_galley)

    # the rewritten HTML contains the new src
    written_html = out_path.read_bytes().decode()
    assert f'src="{mocked_stored_file.label}"' in written_html
    # the original relative path is gone
    assert src_value not in written_html


@pytest.mark.django_db
def test_production_flag_galleys_ok(
    assigned_to_typesetter_article: Article,
    client: Client,
    zip_with_tex_without_query: Callable,
    mock_jcomassistant_post: Callable,  # noqa: ARG001
):
    """Test the production flag galleys_ok correctly indicates the status of the galleys."""
    article = assigned_to_typesetter_article
    typesetting_assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    assert article.articleworkflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED.value

    # This is needed because we only have the NOT_TESTED value during the time period after the file is
    # uploaded but before the galleys are generated (and the galley generation process is asynchronous)
    def test_async_flag(func):
        assert article.articleworkflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED.value
        return func

    TypesetterTestsGalleyGeneration.run = test_async_flag(TypesetterTestsGalleyGeneration.run)

    url = reverse("wjs_typesetter_upload_files", kwargs={"pk": typesetting_assignment.pk})
    client.force_login(typesetting_assignment.typesetter)
    client.post(url, data={"file_to_upload": zip_with_tex_without_query(article)})
    article.refresh_from_db()
    assert article.articleworkflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED.value

    # Test that when the generation failed the flag is set to TEST_FAILED
    mail.outbox = []
    with mock.patch(
        "plugins.wjs_review.logic__production.AttachGalleys._check_conditions",
        side_effect=Exception("I am a teapot"),
    ):
        url = reverse("wjs_typesetter_upload_files", kwargs={"pk": typesetting_assignment.pk})
        client.force_login(typesetting_assignment.typesetter)
        response = client.post(url, data={"file_to_upload": zip_with_tex_without_query(article)})
        article.refresh_from_db()
        assert article.articleworkflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_FAILED.value

        # [Just a reminder for me]
        # Even if the generation failed, the typesetter did not see (django) message indicating the issue in the
        # response he received. The generation is async, and errors are delivered via email.
        messages = list(get_messages(response.wsgi_request))
        assert not any("I am a teapot" in message.message for message in messages)

        assert mail.outbox[0].subject == f"[{article.articleworkflow.preprint_id}] Galleys generation error"
        assert "I am a teapot" in mail.outbox[0].body


def _upload_sources_without_galleys(article: Article, fake_request: HttpRequest, zip_file) -> TypesettedFilesUpload:
    """Upload the sources without running the galley generation, i.e. as if it were still running."""
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    fake_request.user = assignment.typesetter
    service = TypesettedFilesUpload(
        typesetter=assignment.typesetter,
        request=fake_request,
        assignment=assignment,
        file_to_upload=zip_file,
        do_create_galleys=False,
    )
    service.run()
    return service


@pytest.mark.django_db
def test_upload_refused_while_galley_generation_in_progress(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
    settings,
):
    """New sources cannot be uploaded while the galleys of the previous ones are being generated (specs#3256)."""
    article = assigned_to_typesetter_article
    workflow = article.articleworkflow
    assert not workflow.galley_generation_in_progress(), "No sources uploaded yet: nothing should be in progress"

    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    workflow.refresh_from_db()
    assert workflow.galley_generation_in_progress(), "Sources just uploaded and not tested yet: should be in progress"

    upload_action = next(
        action
        for action in BaseState.get_state_class(workflow).article_actions
        if action.view_name == "wjs_typesetter_upload_files"
    )
    typesetter = workflow.get_latest_typesetting_assignment(only_completed=False).typesetter
    assert upload_action.as_dict(workflow, typesetter)["disabled"], "The upload action should be grayed out"

    with pytest.raises(ValidationError, match="still being generated"):
        _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))

    # If the generation never reported back, after a while we assume it died and let the typesetter upload again
    assignment = workflow.get_latest_typesetting_assignment(only_completed=False)
    old_date = timezone.now() - timezone.timedelta(minutes=settings.WJS_GALLEY_GENERATION_STALE_AFTER_MINUTES + 1)
    assignment.files_to_typeset.update(date_uploaded=old_date)
    assert not workflow.galley_generation_in_progress(), "Stale sources: the generation should be considered dead"
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))


@pytest.mark.django_db
def test_upload_allowed_after_galley_generation_completed(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
):
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    for status in (ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED, ArticleWorkflow.GalleysStatus.TEST_FAILED):
        article.articleworkflow.production_flag_galleys_ok = status
        article.articleworkflow.save()
        assert (
            not article.articleworkflow.galley_generation_in_progress()
        ), f"{status.label}: should not be in progress"
        _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))


@pytest.mark.django_db
def test_typesetting_file_names_use_uppercase_journal_code(article: Article, jquant_code: Callable):
    """Typesetting filenames always use the uppercase journal code, whatever its casing (wjs/specs#3536)."""
    jquant_code(article)
    assert typesetting_file_stem(article) == f"JQUANT_{article.id}"
    assert guess_typesetted_texfile_name(article) == f"JQUANT_{article.id}.tex"


@pytest.mark.django_db
def test_upload_accepts_uppercase_tex_name(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    jquant_code: Callable,
):
    """A JQuant typesetter uploads JQUANT_<id>.tex (wjs/specs#3536)."""
    article = assigned_to_typesetter_article
    jquant_code(article)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.writestr(f"JQUANT_{article.id}.tex", "\\documentclass{article}")
    upload = SimpleUploadedFile("sources.zip", archive.getvalue(), content_type="application/zip")

    _upload_sources_without_galleys(article, fake_request, upload)

    article.articleworkflow.refresh_from_db()
    assert article.articleworkflow.production_flag_no_queries, "The uppercase TeX file should have been read"


@pytest.mark.django_db
def test_upload_refuses_journal_code_casing(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    jquant_code: Callable,
):
    """The TeX file named after the journal code as is (JQuant_<id>.tex) is refused (wjs/specs#3536)."""
    article = assigned_to_typesetter_article
    jquant_code(article)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.writestr(f"JQuant_{article.id}.tex", "\\documentclass{article}")
    upload = SimpleUploadedFile("sources.zip", archive.getvalue(), content_type="application/zip")

    with pytest.raises(ValidationError) as error:
        _upload_sources_without_galleys(article, fake_request, upload)

    assert f"JQUANT_{article.id}.tex" in str(error.value)


@pytest.mark.django_db
def test_revision_archive_filename_uses_uppercase_code(assigned_to_typesetter_article: Article, jquant_code: Callable):
    """The archive the typesetter downloads is named after the uppercase journal code (wjs/specs#3536)."""
    article = assigned_to_typesetter_article
    jquant_code(article)
    view = DownloadRevisionFiles()
    view.object = article.articleworkflow

    assert view._get_revision_archive_filename() == f"JQUANT_{article.pk}_v1.zip"


def _complete_typesetting_assignment(workflow: ArticleWorkflow) -> None:
    TypesettingAssignment.objects.filter(
        pk=workflow.get_latest_typesetting_assignment(only_completed=False).pk,
    ).update(completed=timezone.now())


def _deem_ready_for_publication(workflow: ArticleWorkflow) -> None:
    # Use a separate object, as the typesetter would do from another request
    ArticleWorkflow.objects.filter(pk=workflow.pk).update(state=ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION)
    _complete_typesetting_assignment(workflow)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change_paper,expected_reason",
    (
        (_complete_typesetting_assignment, "typesetting assignment has been completed"),
        (_deem_ready_for_publication, "typesetting assignment has been completed"),
        (
            lambda workflow: ArticleWorkflow.objects.filter(pk=workflow.pk).update(
                state=ArticleWorkflow.ReviewStates.SEND_TO_EDITOR_FOR_CHECK
            ),
            "has moved to state",
        ),
    ),
)
def test_galley_generation_result_discarded_if_paper_moved_on(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
    change_paper: Callable,
    expected_reason: str,
):
    """While jcomassistant is working, the paper moves on: the result must not touch the paper (specs#3256)."""
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    state_before = None

    def jcomassistant_while_paper_moves_on(self, source_file):
        nonlocal state_before
        change_paper(article.articleworkflow)
        state_before = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk).state
        return create_mock_zip().getvalue()

    mail.outbox = []
    with mock.patch.object(
        TypesetterTestsGalleyGeneration,
        "_get_galleys_archive",
        jcomassistant_while_paper_moves_on,
    ):
        TypesetterTestsGalleyGeneration(assignment, fake_request).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.state == state_before, "The galley generation must not revert the state of the paper"
    assert (
        workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED
    ), "The galley generation must not set the flag of a paper that moved on"
    assert not assignment.galleys_created.exists(), "No galleys should have been attached"
    assert [m.subject for m in mail.outbox] == [
        f"[{article.articleworkflow.preprint_id}] Galleys generation result discarded"
    ], "Expected only the discard mail"
    assert expected_reason in mail.outbox[0].body, "The reason should be explained to the typesetter"


@pytest.mark.django_db
def test_galley_generation_result_discarded_if_new_sources(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
    zip_with_tex_with_query: Callable,
):
    """The result of the generation of superseded sources must not be saved (specs#3256)."""
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    article.articleworkflow.refresh_from_db()
    assert article.articleworkflow.production_flag_no_queries, "First sources have no queries"
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)

    def jcomassistant_while_typesetter_uploads(self, source_file):
        # Pretend the first generation is old enough for the typesetter to be allowed to upload again
        assignment.files_to_typeset.update(date_uploaded=timezone.now() - timezone.timedelta(days=1))
        _upload_sources_without_galleys(article, fake_request, zip_with_tex_with_query(article))
        return create_mock_zip().getvalue()

    mail.outbox = []
    with mock.patch.object(
        TypesetterTestsGalleyGeneration,
        "_get_galleys_archive",
        jcomassistant_while_typesetter_uploads,
    ):
        TypesetterTestsGalleyGeneration(assignment, fake_request).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED, "Flag must not be set"
    assert not workflow.production_flag_no_queries, "The queries flag of the new sources must not be overwritten"
    assert not assignment.galleys_created.exists(), "No galleys should have been attached"
    assert [m.subject for m in mail.outbox] == [
        f"[{article.articleworkflow.preprint_id}] Galleys generation result discarded"
    ], "Expected only the discard mail"
    assert "New sources have been uploaded" in mail.outbox[0].body, "The reason should be explained"


@pytest.mark.django_db
def test_galley_generation_not_started_if_paper_already_moved_on(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
):
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    _complete_typesetting_assignment(article.articleworkflow)
    assignment.refresh_from_db()

    mail.outbox = []
    with mock.patch.object(TypesetterTestsGalleyGeneration, "_get_galleys_archive") as mocked_jcomassistant:
        TypesetterTestsGalleyGeneration(assignment, fake_request).run()
    assert not mocked_jcomassistant.called, "Jcomassistant should not be bothered"
    assert [m.subject for m in mail.outbox] == [
        f"[{article.articleworkflow.preprint_id}] Galleys generation result discarded"
    ], "Expected only the discard mail"


@pytest.mark.django_db
def test_galley_generation_not_started_if_sources_replaced(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
    zip_with_tex_with_query: Callable,
):
    """A (queued or retried) generation of superseded sources must not compile the new ones (specs#3256)."""
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    old_source_file_id = assignment.files_to_typeset.get().pk
    # Pretend the first generation is old enough for the typesetter to be allowed to upload again
    assignment.files_to_typeset.update(date_uploaded=timezone.now() - timezone.timedelta(days=1))
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_with_query(article))

    mail.outbox = []
    with mock.patch.object(TypesetterTestsGalleyGeneration, "_get_galleys_archive") as mocked_jcomassistant:
        TypesetterTestsGalleyGeneration(assignment, fake_request, source_file_id=old_source_file_id).run()
    assert not mocked_jcomassistant.called, "Jcomassistant should not be bothered"
    assert [m.subject for m in mail.outbox] == [
        f"[{article.articleworkflow.preprint_id}] Galleys generation result discarded"
    ], "Expected only the discard mail"
    assert "New sources have been uploaded" in mail.outbox[0].body, "The reason should be explained"


@pytest.mark.django_db
def test_upload_enqueues_galley_generation_of_uploaded_sources(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
):
    """The galley generation task must know which sources it was requested for (specs#3256)."""
    article = assigned_to_typesetter_article
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    fake_request.user = assignment.typesetter
    with mock.patch(f"{TypesettedFilesUpload.__module__}.async_task") as mocked_async_task:
        TypesettedFilesUpload(
            typesetter=assignment.typesetter,
            request=fake_request,
            assignment=assignment,
            file_to_upload=zip_with_tex_without_query(article),
            do_create_galleys=True,
        ).run()
    assert mocked_async_task.call_args.args[1:] == (
        assignment.pk,
        assignment.files_to_typeset.get().pk,
    ), "The task should receive the assignment and the uploaded sources"


@pytest.mark.django_db
@pytest.mark.parametrize("failing_method", ("_get_galleys_archive", "_save_galleys"))
def test_galley_generation_error_sets_flag(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
    failing_method: str,
):
    """A failure of jcomassistant or of saving the galleys is recorded on the paper."""
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)

    mail.outbox = []
    with (
        mock.patch.object(
            TypesetterTestsGalleyGeneration, "_get_galleys_archive", return_value=create_mock_zip().getvalue()
        ),
        mock.patch.object(TypesetterTestsGalleyGeneration, failing_method, side_effect=RuntimeError("Boom")),
    ):
        TypesetterTestsGalleyGeneration(assignment, fake_request).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED, "State should not change"
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_FAILED, "Failure not recorded"
    assert [m.subject for m in mail.outbox] == [
        f"[{workflow.preprint_id}] Galleys generation error"
    ], "Expected only the error mail"
    assert "Boom" in mail.outbox[0].body, "The error should be reported to the typesetter"


@pytest.mark.django_db
def test_galley_generation_error_discarded_if_paper_moved_on(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
):
    """A failure must not be recorded on a paper that moved on meanwhile (specs#3256)."""
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)

    def jcomassistant_fails_while_paper_moves_on(self, source_file):
        _complete_typesetting_assignment(article.articleworkflow)
        raise RuntimeError("Boom")

    mail.outbox = []
    with mock.patch.object(
        TypesetterTestsGalleyGeneration,
        "_get_galleys_archive",
        jcomassistant_fails_while_paper_moves_on,
    ):
        TypesetterTestsGalleyGeneration(assignment, fake_request).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert (
        workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED
    ), "The galley generation must not set the flag of a paper that moved on"
    assert [m.subject for m in mail.outbox] == [
        f"[{article.articleworkflow.preprint_id}] Galleys generation result discarded"
    ], "Expected only the discard mail"
    assert "typesetting assignment has been completed" in mail.outbox[0].body, "The reason should be explained"
    assert "Boom" in mail.outbox[0].body, "The error should be reported too"


def _assert_galleys_ready_mail(workflow: ArticleWorkflow) -> None:
    """Check that the only mail sent is the success one, with preprint ID and link to the status page (specs#3531)."""
    assert [m.subject for m in mail.outbox] == [
        f"[{workflow.preprint_id}] Galleys ready"
    ], "Expected only the success mail, with the preprint ID in the subject"
    html_body = mail.outbox[0].alternatives[0][0]
    assert f'<a href="{workflow.url}">' in html_body, "The HTML body should link to the status page"
    assert workflow.preprint_id in mail.outbox[0].body, "The text body should mention the preprint ID"


@pytest.mark.django_db
def test_galley_generation_succeeds_without_touching_other_fields(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    zip_with_tex_without_query: Callable,
    mock_jcomassistant_post: Callable,  # noqa: ARG001
):
    article = assigned_to_typesetter_article
    _upload_sources_without_galleys(article, fake_request, zip_with_tex_without_query(article))
    assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)

    mail.outbox = []
    TypesetterTestsGalleyGeneration(assignment, fake_request).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED, "State should not change"
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED, "Galleys should be ok"
    assert assignment.galleys_created.exists(), "Galleys should have been attached"
    _assert_galleys_ready_mail(workflow)


@pytest.mark.parametrize(
    "logs,expected_error",
    (
        ({}, "No service log"),
        ({"galley-a.srvc_log": "DEBUG ok\n", "galley-b.srvc_log": "DEBUG ok\n"}, "Found 2 service logs"),
        ({"galleys-output.srvc_log": "INFO ok\nERROR From: something broke\n"}, "Errors found"),
        ({"galleys-output.srvc_log": "INFO ok\nCRITICAL From: something broke\n"}, "Errors found"),
    ),
)
def test_check_ja_service_log_refuses(tmp_path: Path, logs: dict[str, str], expected_error: str):
    """A JA response is refused when its service log is missing, duplicated or reports an error (specs#3192)."""
    (tmp_path / "galley-x.pdf").write_bytes(b"%PDF")
    for name, content in logs.items():
        (tmp_path / name).write_text(content)

    with pytest.raises(ValueError, match=expected_error):
        check_ja_service_log(tmp_path)


def test_check_ja_service_log_accepts_clean_log(tmp_path: Path):
    """A single service log without errors or criticals is accepted, warnings included."""
    (tmp_path / "galleys-output.srvc_log").write_text("DEBUG From: a\nINFO From: b\nWARNING From: c\n")

    check_ja_service_log(tmp_path)


@pytest.mark.django_db
def test_attach_galleys_fails_without_service_log(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
):
    """A JA response without its service log is a galley generation failure, for every journal (specs#3192)."""
    article = assigned_to_typesetter_article
    here = Path(__file__).parent / "files"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.write(here / "galley-x.pdf", arcname="galley-x.pdf")

    mail.outbox = []
    AttachGalleys(
        archive_with_galleys=archive.getvalue(),
        article=article,
        request=fake_request,
        expected_galleys=["pdf"],
    ).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_FAILED, "Failure not recorded"
    assert [m.subject for m in mail.outbox] == [
        f"[{workflow.preprint_id}] Galleys generation error"
    ], "Expected only the error mail"
    assert "No service log" in mail.outbox[0].body, "The reason should be reported"


@pytest.mark.parametrize(
    "file_name,file_mimetype,expected",
    (
        ("galley_eng.xml", "application/xml", ("XML", None)),
        ("galley_eng.pdf", "application/pdf+zip", ("PDF", None)),
        ("galley_por_translation.xml", "application/xml", ("XML (por)", "por")),
    ),
)
def test_decide_galley_label(file_name: str, file_mimetype: str, expected: tuple[str, Optional[str]]):
    """XML galleys get their own label, translations included (specs#3192)."""
    assert decide_galley_label(file_name=file_name, file_mimetype=file_mimetype) == expected, "Wrong galley label"


@pytest.mark.django_db
def test_attach_galleys_saves_pdf_and_xml(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
):
    """IOP journals expect PDF and XML galleys during production (specs#3192)."""
    article = assigned_to_typesetter_article
    here = Path(__file__).parent / "files"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zip_file:
        for name in ("galley-x.pdf", "galley-x.xml", "galley-x.srvc_log"):
            zip_file.write(here / name, arcname=name)

    mail.outbox = []
    galleys = AttachGalleys(
        archive_with_galleys=archive.getvalue(),
        article=article,
        request=fake_request,
        expected_galleys=["pdf", "xml"],
    ).run()

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED, "Galleys should be ok"
    assert sorted(galley.label for galley in galleys) == ["PDF", "XML"], "Expected a PDF and an XML galley"
    xml_galley = next(galley for galley in galleys if galley.label == "XML")
    assert xml_galley.file.original_filename == "galley-x.xml", "The XML galley should be the file from JA"
    _assert_galleys_ready_mail(workflow)


def _add_esm(article: Article, file_name: str, content: bytes) -> SupplementaryFile:
    """Add an ESM (supplementary file) to the article, stored on disk as the typesetter's upload does."""
    file_obj = core_files.save_file_to_article(
        SimpleUploadedFile(file_name, content),
        article,
        article.correspondence_author,
        label=file_name,
    )
    supplementary_file = SupplementaryFile.objects.create(file=file_obj)
    article.supplementary_files.add(supplementary_file)
    return supplementary_file


@pytest.mark.django_db
def test_build_esms_zip(assigned_to_typesetter_article: Article):
    """Every ESM goes into the zip for JA, named by its original file name (specs#3192)."""
    article = assigned_to_typesetter_article
    # The fixture's ESMs have no file on disk
    article.supplementary_files.clear()
    assert build_esms_zip(article) is None, "No ESM, no zip: the request to JA goes without it"

    _add_esm(article, "esm-1.pdf", b"first")
    _add_esm(article, "data set.csv", b"second")

    with zipfile.ZipFile(io.BytesIO(build_esms_zip(article))) as esms_zip:
        contents = {name: esms_zip.read(name) for name in esms_zip.namelist()}
    assert contents == {"esm-1.pdf": b"first", "data set.csv": b"second"}, "Wrong ESMs in the zip"


@pytest.mark.django_db
def test_build_esms_zip_refuses_an_esm_without_its_file(assigned_to_typesetter_article: Article):
    """An ESM whose file is missing from disk stops the bundle, with a clear error."""
    article = assigned_to_typesetter_article
    article.supplementary_files.clear()
    supplementary_file = _add_esm(article, "esm-1.pdf", b"first")
    Path(supplementary_file.file.self_article_path()).unlink()

    with pytest.raises(FileNotFoundError, match="esm-1.pdf"):
        build_esms_zip(article)


def _publication_sources(article: Article) -> JanewayFile:
    """Store a sources archive for the article, as BeginPublication does."""
    return core_files.save_file_to_article(
        SimpleUploadedFile(f"{article.journal.code}_{article.pk}.zip", b"PK-sources", content_type="application/zip"),
        article,
        article.correspondence_author,
        label="Final sources",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("esms_zip", (b"PK-esms", None))
def test_ask_jcomassistant_for_publication_bundle(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
    esms_zip: Optional[bytes],
):
    """The sources and the optional ESMs are posted to JA's iop_bundle endpoint as zip files (specs#3192)."""
    sources = _publication_sources(assigned_to_typesetter_article)
    response = requests.models.Response()
    response.status_code = 200
    response._content = b"PK-answer"

    with (
        override_settings(JCOMASSISTANT_URL="http://ja.test/api/v2/"),
        mock.patch.object(requests, "post", return_value=response) as mocked_post,
    ):
        answer = JcomAssistantClient(
            archive_with_files_to_process=sources,
            user=eo_user,
            galleys_to_request=[],
        ).ask_jcomassistant_for_publication_bundle(esms_zip=esms_zip)

    assert answer is response, "The JA answer should be returned"
    kwargs = mocked_post.call_args.kwargs
    assert kwargs["url"] == "http://ja.test/api/v2/iop_bundle", "Wrong JA endpoint"
    files = kwargs["files"]
    assert files["file"][0].endswith(".zip") and files["file"][2] == "application/zip", "Sources must be a zip"
    if esms_zip is None:
        assert "esms" not in files, "No ESM: the esms field must be left out"
    else:
        assert files["esms"] == ("esms.zip", esms_zip, "application/zip"), "ESMs must be a zip"


@pytest.mark.django_db
def test_ask_jcomassistant_for_publication_bundle_refuses_non_200(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
):
    """A JA error is reported to the operator and raised, as for galleys."""
    sources = _publication_sources(assigned_to_typesetter_article)
    response = requests.models.Response()
    response.status_code = 500
    response._content = b"Internal Server Error"

    mail.outbox = []
    with mock.patch.object(requests, "post", return_value=response):
        with pytest.raises(ValueError, match="500"):
            JcomAssistantClient(
                archive_with_files_to_process=sources,
                user=eo_user,
                galleys_to_request=[],
            ).ask_jcomassistant_for_publication_bundle(esms_zip=None)

    assert [m.subject for m in mail.outbox] == [
        f"[{assigned_to_typesetter_article.articleworkflow.preprint_id}] Unexpected status code from jcomassistant"
    ], "Expected the error mail"


def _bundle_response(content: bytes) -> requests.Response:
    """Return a JA answer with the given content."""
    response = requests.models.Response()
    response.status_code = 200
    response._content = content
    return response


def _zip_names(archive: bytes) -> list[str]:
    """Return the sorted names in the given zip."""
    with zipfile.ZipFile(io.BytesIO(archive)) as zip_file:
        return sorted(zip_file.namelist())


def _publication_bundle(article: Article, user: Account, request: HttpRequest) -> PublicationBundle:
    """Prepare the article as BeginPublication does and return its PublicationBundle."""
    article.supplementary_files.clear()  # the fixture's ESMs have no file on disk
    workflow = article.articleworkflow
    workflow.publication_galleys_source_file = _publication_sources(article)
    workflow.save()
    return PublicationBundle(workflow=workflow, user=user, request=request)


@pytest.mark.django_db
def test_publication_bundle_generate_and_attach(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
):
    """PDF and XML become galleys, the rest of the bundle is stored without them and without ESMs (specs#3192)."""
    article = assigned_to_typesetter_article
    bundle = _publication_bundle(article, eo_user, fake_request)
    _add_esm(article, "esm-1.pdf", b"first")
    answer = create_mock_publication_bundle_zip(esms={"esm-1.pdf": b"first"})

    with mock.patch.object(
        JcomAssistantClient, "ask_jcomassistant_for_publication_bundle", return_value=_bundle_response(answer)
    ) as mocked_ja:
        galleys = bundle.generate_and_attach()

    assert _zip_names(mocked_ja.call_args.kwargs["esms_zip"]) == ["esm-1.pdf"], "The ESMs should be sent to JA"

    assert sorted(galley.label for galley in galleys) == ["PDF", "XML"], "Expected a PDF and an XML galley"
    assert all(galley.public for galley in galleys), "Publication galleys are public"
    pdf_galley = next(galley for galley in galleys if galley.label == "PDF")
    assert pdf_galley.file.original_filename == f"{MOCK_BUNDLE_NAME}.pdf", "The PDF galley is the bundle's, not an ESM"

    assert bundle.remote_name == f"{MOCK_BUNDLE_NAME}.zip", "The bundle is sent under the name chosen by JA"
    assert _zip_names(bundle.bundle) == [f"{MOCK_BUNDLE_NAME}ej.zip", f"{MOCK_BUNDLE_NAME}info.xml"], "Full bundle"
    with zipfile.ZipFile(io.BytesIO(bundle.bundle)) as full:
        full_ej = _zip_names(full.read(f"{MOCK_BUNDLE_NAME}ej.zip"))
    assert full_ej == [
        "esm-1.pdf",
        "images/",
        "images/cc-by.png",
        f"{MOCK_BUNDLE_NAME}.pdf",
        f"{MOCK_BUNDLE_NAME}.xml",
    ], "The bundle to send must be complete"

    stored = PublicationBundle.get_stored_file(article)
    assert stored is not None, "The bundle should be stored"
    stored_bytes = Path(stored.self_article_path()).read_bytes()
    with zipfile.ZipFile(io.BytesIO(stored_bytes)) as stored_zip:
        assert sorted(stored_zip.namelist()) == [f"{MOCK_BUNDLE_NAME}ej.zip", f"{MOCK_BUNDLE_NAME}info.xml"]
        stored_ej = _zip_names(stored_zip.read(f"{MOCK_BUNDLE_NAME}ej.zip"))
    assert stored_ej == ["images/", "images/cc-by.png"], "PDF, XML and ESMs must not be stored twice"

    workflow = ArticleWorkflow.objects.get(pk=article.articleworkflow.pk)
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED, "Galleys should be ok"
    assert set(bundle.written_paths) == {Path(galley.file.self_article_path()) for galley in galleys} | {
        Path(stored.self_article_path())
    }, "Every file written must be tracked"


@pytest.mark.django_db
def test_publication_bundle_replaces_the_stored_bundle(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    django_capture_on_commit_callbacks,
):
    """A new bundle replaces the stored one, file included, once the transaction commits."""
    article = assigned_to_typesetter_article
    answer = _bundle_response(create_mock_publication_bundle_zip())
    with mock.patch.object(JcomAssistantClient, "ask_jcomassistant_for_publication_bundle", return_value=answer):
        _publication_bundle(article, eo_user, fake_request).generate_and_attach()
        first = PublicationBundle.get_stored_file(article)
        first_path = Path(first.self_article_path())
        with django_capture_on_commit_callbacks(execute=True):
            _publication_bundle(article, eo_user, fake_request).generate_and_attach()

    assert JanewayFile.objects.filter(article_id=article.pk, label=PUBLICATION_BUNDLE_LABEL).count() == 1, "One only"
    assert PublicationBundle.get_stored_file(article).pk != first.pk, "The new bundle should be the stored one"
    assert not first_path.exists(), "The previous bundle file should be removed"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "answer_kwargs,expected_error",
    (
        ({"with_bundle": False}, "Expected one bundle"),
        ({"service_log": None}, "No service log"),
        ({"service_log": "INFO ok\nERROR From: no pdf for you\n"}, "Errors found"),
    ),
)
def test_publication_bundle_refuses_a_bad_answer(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    answer_kwargs: dict,
    expected_error: str,
):
    """A JA answer without bundle or with a missing/failing service log stops the publication (specs#3192)."""
    article = assigned_to_typesetter_article
    bundle = _publication_bundle(article, eo_user, fake_request)
    answer = _bundle_response(create_mock_publication_bundle_zip(**answer_kwargs))

    with mock.patch.object(JcomAssistantClient, "ask_jcomassistant_for_publication_bundle", return_value=answer):
        with pytest.raises(PublicationBundleError, match=expected_error) as exc_info:
            bundle.generate_and_attach()

    assert (answer_kwargs.get("service_log") or "") in exc_info.value.service_log, "The log is kept for the operator"
    assert PublicationBundle.get_stored_file(article) is None, "Nothing should be stored"
    assert bundle.written_paths == [], "Nothing should be written"


@pytest.mark.django_db
def test_publication_bundle_reports_ja_errors(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
):
    """JA not answering is a PublicationBundleError too."""
    bundle = _publication_bundle(assigned_to_typesetter_article, eo_user, fake_request)

    with mock.patch.object(
        JcomAssistantClient, "ask_jcomassistant_for_publication_bundle", side_effect=ValueError("Unexpected 500")
    ):
        with pytest.raises(PublicationBundleError, match="Unexpected 500"):
            bundle.generate_and_attach()


@pytest.mark.django_db
def test_publication_bundle_send_and_discard(
    assigned_to_typesetter_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    tmp_path: Path,
):
    """The full bundle is sent under JA's name; written files can be discarded after a rollback."""
    article = assigned_to_typesetter_article
    bundle = _publication_bundle(article, eo_user, fake_request)
    bundle.remote_name = "jcap_2026_11_001.zip"
    bundle.bundle = b"PK-full-bundle"
    written = tmp_path / "written.pdf"
    written.write_bytes(b"%PDF")
    bundle.written_paths = [written]

    with (
        mock.patch("plugins.wjs_review.metadata_export.publishers.send_publication_bundle_to_iop") as mocked_send,
        override_settings(
            WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS={
                article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_publication_bundle_to_iop"
            }
        ),
    ):
        bundle.send_to_publisher()
    mocked_send.assert_called_once_with(article, b"PK-full-bundle", "jcap_2026_11_001.zip")

    bundle.discard_written_files()
    assert not written.exists(), "Written files should be removed"
    assert bundle.written_paths == [], "Nothing left to discard"


BUNDLE_SENDER = "plugins.wjs_review.metadata_export.publishers.send_publication_bundle_to_iop"
BUNDLE_DELIVERED_SUBJECT = "Publication bundle sent to the publisher"


def _article_files(article: Article) -> set[str]:
    """Return the names of the files in the article's folder."""
    folder = Path(settings.BASE_DIR) / "files" / "articles" / str(article.pk)
    return {path.name for path in folder.rglob("*") if path.is_file()} if folder.exists() else set()


def _publish_with_bundle(
    article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    ja_answer: Optional[bytes] = None,
    send_side_effect: Optional[Exception] = None,
) -> tuple[mock.MagicMock, set[str]]:
    """
    Publish the article as a journal with a publication-bundle sender (specs#3192).

    BeginPublication runs FinishPublication itself (django-q is sync in tests). JA answers `ja_answer` (by default a
    good bundle; note that the article fixtures mock `requests.post` anyway); the sender is mocked.

    :return: the mocked sender, and the article's files right before FinishPublication.
    """
    article.supplementary_files.clear()  # the fixture's ESMs have no file on disk
    files_before = set()

    def remember_files(*args, **kwargs):
        files_before.update(_article_files(article))
        return original_generate(*args, **kwargs)

    original_generate = PublicationBundle.generate_and_attach
    patches = [
        override_settings(WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS={article.journal.code: BUNDLE_SENDER}),
        mock.patch(BUNDLE_SENDER, side_effect=send_side_effect),
        mock.patch.object(PublicationBundle, "generate_and_attach", autospec=True, side_effect=remember_files),
        mock.patch.object(
            JcomAssistantClient,
            "ask_jcomassistant_for_publication_bundle",
            return_value=_bundle_response(ja_answer or create_mock_publication_bundle_zip()),
        ),
    ]
    with contextlib.ExitStack() as stack:
        mocks = [stack.enter_context(patch) for patch in patches]
        BeginPublication(workflow=article.articleworkflow, user=eo_user, request=fake_request).run()
    return mocks[1], files_before


@pytest.mark.django_db
def test_finish_publication_with_publication_bundle(
    review_sections: list[Section],  # noqa: ARG001
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
):
    """The bundle's PDF and XML are published, the bundle is stored and sent (specs#3192)."""
    mocked_send, _ = _publish_with_bundle(rfp_article, eo_user, fake_request)

    workflow = ArticleWorkflow.objects.get(pk=rfp_article.articleworkflow.pk)
    assert workflow.state == ArticleWorkflow.ReviewStates.PUBLISHED, "The paper should be published"
    article = workflow.article
    assert sorted(galley.label for galley in article.galley_set.all()) == ["PDF", "XML"], "Wrong galleys"
    assert PublicationBundle.get_stored_file(article) is not None, "The bundle should be stored"
    mocked_send.assert_called_once()
    sent_article, sent_bundle, sent_name = mocked_send.call_args.args
    assert sent_article.pk == article.pk, "The bundle of this article should be sent"
    assert sent_name == f"{MOCK_BUNDLE_NAME}.zip", "The bundle is sent under JA's name"
    assert _zip_names(sent_bundle) == [f"{MOCK_BUNDLE_NAME}ej.zip", f"{MOCK_BUNDLE_NAME}info.xml"], "Full bundle"

    # wjs-profile-project#298: the EO is told, with a message that is information, not a task
    delivery_messages = Message.objects.filter(object_id=article.pk, subject__startswith=BUNDLE_DELIVERED_SUBJECT)
    assert delivery_messages.count() == 1, "Exactly one delivery message is expected"
    delivery_message = delivery_messages.get()
    assert delivery_message.read_by_eo, "The delivery message must be flagged as read by the EO"
    assert list(delivery_message.recipients.all()) == [get_eo_user(article)], "The delivery message is for the EO"
    assert not Message.objects.filter(
        object_id=article.pk, pk__gt=delivery_message.pk, subject__startswith=BUNDLE_DELIVERED_SUBJECT
    ).exists(), "Only one delivery message"
    later_messages = Message.objects.filter(object_id=article.pk, pk__gt=delivery_message.pk)
    assert later_messages.exists(), "The publication message is logged after the delivery one"


@pytest.mark.django_db
def test_finish_publication_rolls_back_when_the_bundle_is_not_delivered(
    review_sections: list[Section],  # noqa: ARG001
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
):
    """A failed send fails the whole publication: nothing is kept, the operator is told (specs#3192)."""
    galleys_before = set(rfp_article.galley_set.values_list("pk", flat=True))
    mail.outbox = []

    mocked_send, files_before = _publish_with_bundle(
        rfp_article, eo_user, fake_request, send_side_effect=SFTPSendError("connection refused")
    )

    mocked_send.assert_called_once()
    workflow = ArticleWorkflow.objects.get(pk=rfp_article.articleworkflow.pk)
    assert workflow.state == ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS, "The paper must not be published"
    article = workflow.article
    assert article.stage != submission_models.STAGE_PUBLISHED, "The article must not be published"
    assert set(article.galley_set.values_list("pk", flat=True)) == galleys_before, "Galleys must be unchanged"
    assert PublicationBundle.get_stored_file(article) is None, "No bundle should be stored"
    assert _article_files(article) == files_before, "Files written for the publication should be removed"
    failure_mails = [
        m
        for m in mail.outbox
        if m.subject == f"[{workflow.preprint_id}] Publication failed: bundle not delivered to the publisher"
    ]
    assert len(failure_mails) == 1, "The operator should be told"
    assert "connection refused" in failure_mails[0].body, "The reason should be reported"
    assert not Message.objects.filter(
        object_id=article.pk, subject__startswith=BUNDLE_DELIVERED_SUBJECT
    ).exists(), "No delivery message for a bundle that was not delivered"


@pytest.mark.django_db
def test_finish_publication_stops_when_the_bundle_is_not_generated(
    review_sections: list[Section],  # noqa: ARG001
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
):
    """A failed bundle generation stops the publication before anything is sent (specs#3192)."""
    mail.outbox = []

    mocked_send, files_before = _publish_with_bundle(
        rfp_article,
        eo_user,
        fake_request,
        ja_answer=create_mock_publication_bundle_zip(service_log="INFO ok\nERROR From: bad xml\n"),
    )

    mocked_send.assert_not_called()
    workflow = ArticleWorkflow.objects.get(pk=rfp_article.articleworkflow.pk)
    assert workflow.state == ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS, "The paper must not be published"
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_FAILED, "Failure not recorded"
    assert PublicationBundle.get_stored_file(workflow.article) is None, "No bundle should be stored"
    assert _article_files(workflow.article) == files_before, "Files written for the publication should be removed"
    failure_mails = [m for m in mail.outbox if m.subject == f"[{workflow.preprint_id}] Final galley generation failed"]
    assert len(failure_mails) == 1, "The operator should be told"
    assert "ERROR From: bad xml" in failure_mails[0].body, "The JA log should be reported"


@pytest.mark.django_db
def test_typesetter_takes_in_charge(
    ready_for_typesetter_article: Article,
    client: Client,
    typesetter: JCOMProfile,
):
    assert ready_for_typesetter_article.articleworkflow.state == ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
    url = reverse("wjs_typ_take_in_charge", kwargs={"pk": ready_for_typesetter_article.articleworkflow.pk})
    client.force_login(typesetter.janeway_account)
    response = client.post(url)
    assert response.status_code == 302
    ready_for_typesetter_article.refresh_from_db()
    assert ready_for_typesetter_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    assert (
        ready_for_typesetter_article.typesettinground_set.get().typesettingassignment.typesetter
        == typesetter.janeway_account
    )
    assert (
        ready_for_typesetter_article.articleworkflow.production_flag_galleys_ok
        == ArticleWorkflow.GalleysStatus.NOT_TESTED
    )
    assert ready_for_typesetter_article.articleworkflow.production_flag_no_queries is False
    assert ready_for_typesetter_article.articleworkflow.production_flag_no_checks_needed is False


@pytest.mark.django_db
def test_typ_upload_file_with_query(
    assigned_to_typesetter_article: Article,
    client: Client,
    zip_with_tex_with_query: Callable,
    zip_with_tex_without_query: Callable,
    tmp_path: Path,
):
    assigned_to_typesetter_article.articleworkflow.production_flag_no_queries = True
    assigned_to_typesetter_article.articleworkflow.save()
    typesetting_assignment = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment

    url = reverse("wjs_typesetter_upload_files", kwargs={"pk": typesetting_assignment.pk})
    client.force_login(typesetting_assignment.typesetter)

    mock_file = tmp_path / "jcomassistant_mock_file.zip"
    mock_file.write_bytes(create_mock_zip().read())
    with override_settings(JCOMASSISTANT_MOCK_FILE=mock_file.absolute()):
        client.post(url, data={"file_to_upload": zip_with_tex_with_query(assigned_to_typesetter_article)})
    assigned_to_typesetter_article.refresh_from_db()
    assert assigned_to_typesetter_article.articleworkflow.production_flag_no_queries is False
    assert assigned_to_typesetter_article.galley_set.count() == 0
    assert typesetting_assignment.galleys_created.count() == 3
    assert not any(typesetting_assignment.galleys_created.all().values_list("public", flat=True))

    url = reverse("wjs_typesetter_upload_files", kwargs={"pk": typesetting_assignment.pk})
    client.force_login(typesetting_assignment.typesetter)
    client.post(url, data={"file_to_upload": zip_with_tex_without_query(assigned_to_typesetter_article)})
    assigned_to_typesetter_article.refresh_from_db()
    assert assigned_to_typesetter_article.articleworkflow.production_flag_no_queries


pesky_lines = (
    (rb"\proofs", True),
    (rb" \proofs", True),
    (rb"%\proofs", False),
    (rb"%% \proofs", False),
    (b"\\proofs\n%\\proofs", True),
    (rb"\proofsomething", False),
    (rb"\queryOptions{showall}", True),
    (rb" \queryOptions{remove}", False),
    (rb"\queryOptions{remove,showall}", False),
    (rb"\queryOptionssomething", False),
)


@pytest.mark.parametrize("line,expected_result", pesky_lines)
def test_tex_file_has_queries(line, expected_result):
    template = rb"""\documentclass{article}
PLACEHOLDER
\otherStuff
and text
    """
    template = template.replace(b"PLACEHOLDER", line)
    with tempfile.NamedTemporaryFile(delete=True, mode="w") as temp_file:
        temp_file.write(template.decode("utf-8"))
        temp_file.flush()
        temp_file_path = temp_file.name
        assert tex_file_has_queries(temp_file_path) == expected_result


@pytest.mark.django_db
def test_publication(
    review_settings,
    review_sections: list[Section],  # noqa: ARG001
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
):
    """
    Test publication.

    An article in state ready-for-publication can be published by EO.
    """
    assert rfp_article.section.name == "Article"
    workflow: ArticleWorkflow = rfp_article.articleworkflow
    assert workflow.compute_eid() == "A01"

    context = {
        "article": workflow.article,
        "authors_string": workflow.article_authors_string,
    }
    message_subject = render_template_from_setting(
        setting_group_name="email_subject",
        setting_name="article_publication_social_subject",
        journal=workflow.article.journal,
        request=fake_request,
        context=context,
    )
    message_body = render_template_from_setting(
        setting_group_name="email",
        setting_name="article_publication_social_body",
        journal=workflow.article.journal,
        request=fake_request,
        context=context,
    )
    message_body_text = html2text.html2text(message_body)
    # Save the current email messages to exclude them below
    mails_before = list(mail.outbox)
    with (
        mock.patch("plugins.wjs_review.logic__production.FinishPublication.generate_final_galleys"),
        mock.patch("plugins.wjs_review.logic__production.BeginPublication.prepare_source_files"),
    ):
        BeginPublication(workflow=workflow, user=eo_user, request=fake_request).run()
    workflow.refresh_from_db()
    assert workflow.state == ArticleWorkflow.ReviewStates.PUBLISHED
    # EID stays the same even if re-computed...
    assert workflow.compute_eid() == "A01"
    # ...because it's stored as page_numbers
    assert workflow.article.page_numbers == "A01"
    # refs #1705
    # Check that we did not send a social email before
    recipients = settings.WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS[workflow.article.journal.code]
    for m in mails_before:
        assert recipients[0] not in m.recipients()
    # Check the new email sent to the social address
    new_mails = [x for x in mail.outbox if x not in mails_before and list(x.recipients()) == list(recipients)]
    assert len(new_mails) == 1
    new_mail_to_check = new_mails[0]
    assert new_mail_to_check.subject == message_subject
    assert new_mail_to_check.body == message_body_text


@pytest.mark.django_db
@pytest.mark.parametrize("journal_has_social", (True, False))
def test_social_notification_depends_on_journal_settings(
    rfp_article: Article,
    fake_request: HttpRequest,
    journal_has_social: bool,
    settings,
    caplog,
):
    """The "social" email is sent only for journals listed in the social-media settings (refs specs#3016)."""
    journal_code = rfp_article.journal.code
    recipient = "social@example.com"
    if journal_has_social:
        settings.WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS = {journal_code: (recipient,)}
    else:
        settings.WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS = {"OTHER": (recipient,)}
    settings.WJS_JOURNALS_WITH_SOCIAL_MEDIA_FILES = list(settings.WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS)
    ArticleWorkflow.objects.filter(pk=rfp_article.articleworkflow.pk).update(
        state=ArticleWorkflow.ReviewStates.PUBLISHED,
    )
    rfp_article.articleworkflow.refresh_from_db()
    mail.outbox = []

    with caplog.at_level(logging.ERROR):
        send_notification_when_article_is_published(article=rfp_article, request=fake_request)

    social_mails = [m for m in mail.outbox if recipient in m.recipients()]
    assert len(social_mails) == (1 if journal_has_social else 0), f"Unexpected social mails: {social_mails}"
    assert "WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS" not in caplog.text, "No error should be logged"


@pytest.mark.django_db
def test_publication_with_fake_galley_generation(
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
    http_server: ThreadedHTTPServer,
    review_sections: list[Section],  # noqa: ARG001
):
    """
    Test publication.

    Galleys are stored (they are received from a dummy server).
    """
    assert rfp_article.section.name == "Article"
    workflow: ArticleWorkflow = rfp_article.articleworkflow
    assert workflow.compute_eid() == "A01"

    # TODO: patch core.files.save_file_to_article so that a core.File is generated, but no file arrives on the
    # filesystem
    with override_settings(
        JCOMASSISTANT_URL=f"http://{http_server.server.server_name}:{http_server.server.server_port}/",
    ):
        BeginPublication(workflow=workflow, user=eo_user, request=fake_request).run()
    workflow.refresh_from_db()
    assert workflow.state == ArticleWorkflow.ReviewStates.PUBLISHED
    assert workflow.article.galley_set.count() == 3
    assert all(workflow.article.galley_set.all().values_list("public", flat=True))


@pytest.mark.parametrize("missing", ["section", "wjssection", "section_code"])
@pytest.mark.django_db
def test_publication_requires_section_code(
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
    missing: str,
):
    """Publication is not allowed if the paper's section has no PUBID code (the LaTeX compilation would fail)."""
    if missing == "section":
        rfp_article.section = None
        rfp_article.save()
        expected_reason = "Paper has no section associated."
    else:
        if missing == "wjssection":
            rfp_article.section.wjssection.delete(keep_parents=True)
        else:
            rfp_article.section.wjssection.pubid_and_tex_sectioncode = ""
            rfp_article.section.wjssection.save()
        expected_reason = "has no PUBID code"
    workflow = ArticleWorkflow.objects.get(pk=rfp_article.articleworkflow.pk)

    with (
        mock.patch("plugins.wjs_review.logic__production.BeginPublication.prepare_source_files") as prepare,
        mock.patch("plugins.wjs_review.logic__production.BeginPublication.trigger_galley_generation"),
        pytest.raises(ValueError, match=expected_reason),
    ):
        BeginPublication(workflow=workflow, user=eo_user, request=fake_request).run()
    prepare.assert_not_called()
    workflow.refresh_from_db()
    assert workflow.state == ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION, "Paper should not be published"
    assert workflow.article.get_pubid() is None, "No pubid should be assigned"


@pytest.mark.django_db
def test_publication_multiple_articles(
    journal: Journal,
    jcom_doi_prefix: Callable,  # noqa: ARG001
    article_factory: Callable,
    section_factory: Callable,
    issue_factory: Callable,
    review_settings: Callable,  # noqa: ARG001
    fake_request: HttpRequest,
    create_jcom_user: Callable,
    http_server: ThreadedHTTPServer,
    review_sections: list[Section],  # noqa: ARG001
    install_wjs_submission_settings: Callable,  # noqa: ARG001
):
    """Publication proceeds correctly even if one article's final galleys fail.

    Here we simulate an issue with three articles:
    - the first is correctly published
    - the second begins publication, but the final step fails
    - the third is correctly published
    - infrastrucute problems are fixed and the second can correctly finish publication
    """
    author = create_jcom_user("AUTHOR")
    typ = create_jcom_user("TYP")
    typ.add_account_role(constants.TYPESETTER_ROLE, journal)
    issue = issue_factory(journal=journal, volume=1, issue="02")
    article_section = section_factory(name="article", journal=journal)
    # HHHHHAAAAAAAAA!!!!!!! without the refresh below, I get a NotNullViolation: for column "journal_id" of
    # relation "submission_section" as soon as I hit the save()!!! WHY??? 😢🤯
    article_section.refresh_from_db()
    assert article_section.journal == journal
    assert article_section.wjssection is not None
    article_section.wjssection.doi_sectioncode = "02"
    article_section.wjssection.pubid_and_tex_sectioncode = "A"
    article_section.wjssection.save()
    assert article_section.wjssection.section == article_section

    a1 = article_factory(
        title="Article 1",
        journal=journal,
        section=article_section,
        primary_issue=issue,
        date_published=timezone.now(),
        correspondence_author=author,
    )
    _jump_article_to_rfp(a1, typ, fake_request)
    with override_settings(
        JCOMASSISTANT_URL=f"http://{http_server.server.server_name}:{http_server.server.server_port}/",
    ):
        service = BeginPublication(workflow=a1.articleworkflow, user=typ, request=fake_request)
        service.run()
    a1.refresh_from_db()
    # during tests, async processes are made sync, so we should be published, not publication-in-progress
    assert a1.articleworkflow.state == ArticleWorkflow.ReviewStates.PUBLISHED
    assert a1.get_identifier("pubid").endswith("A01")

    a2 = article_factory(
        title="Article 2",
        journal=journal,
        section=article_section,
        primary_issue=issue,
        date_published=timezone.now(),
        correspondence_author=author,
    )
    _jump_article_to_rfp(a2, typ, fake_request)
    # _jcom_assistant_injection is mocked so source-prep succeeds (and publication_galleys_source_file
    # is saved), the transaction commits, and only then galley generation fails via /server_error.
    with (
        mock.patch(
            "plugins.wjs_review.logic__production.BeginPublication._jcom_assistant_injection",
            return_value="modified tex",
        ),
        override_settings(
            JCOMASSISTANT_URL=f"http://{http_server.server.server_name}:{http_server.server.server_port}/server_error",
        ),
    ):
        #                                                                                                    ⮴ 💩 ⮵
        service = BeginPublication(workflow=a2.articleworkflow, user=typ, request=fake_request)
        with pytest.raises(ValueError):
            service.run()
    # TODO: simulate other kinds of errors:
    # - missing files pdf/epub/html
    # - errors in the log file
    a2.refresh_from_db()
    a2.articleworkflow.refresh_from_db()
    assert a2.articleworkflow.state == ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS
    assert a2.get_identifier("pubid").endswith("A02")

    a3 = article_factory(
        title="Article 3",
        journal=journal,
        section=article_section,
        primary_issue=issue,
        date_published=timezone.now(),
        correspondence_author=author,
    )
    _jump_article_to_rfp(a3, typ, fake_request)
    with override_settings(
        JCOMASSISTANT_URL=f"http://{http_server.server.server_name}:{http_server.server.server_port}/",
    ):
        service = BeginPublication(workflow=a3.articleworkflow, user=typ, request=fake_request)
        service.run()
    a3.refresh_from_db()
    assert a3.articleworkflow.state == ArticleWorkflow.ReviewStates.PUBLISHED
    assert a3.get_identifier("pubid").endswith("A03")

    # retry a2: expect change in the state, but not in the pubid etc.
    with override_settings(
        JCOMASSISTANT_URL=f"http://{http_server.server.server_name}:{http_server.server.server_port}/",
    ):
        service = FinishPublication(workflow=a2.articleworkflow, user=typ, request=fake_request)
        #    ⚠  Finish! (not "Begin")
        service.run()
    a2.refresh_from_db()
    assert a2.articleworkflow.state == ArticleWorkflow.ReviewStates.PUBLISHED
    assert a2.get_identifier("pubid").endswith("A02")


def _publish_concurrently(workflows: list[ArticleWorkflow], user: Account, request: HttpRequest) -> list[Exception]:
    """Run BeginPublication on the given workflows at the same time, each in its own thread (and DB connection).

    The injection into the TeX source is slow, so that, without locks, each publication would compute its pubid
    before the others commit. Return the exceptions raised by the publications.
    """
    services = [BeginPublication(workflow=workflow, user=user, request=request) for workflow in workflows]
    errors = []

    def slow_injection(*args, **kwargs):
        time.sleep(1)
        return "modified tex"

    def publish(service: BeginPublication):
        try:
            service.run()
        except Exception as e:
            errors.append(e)
        finally:
            connection.close()

    with (
        mock.patch.object(BeginPublication, "_jcom_assistant_injection", side_effect=slow_injection),
        mock.patch.object(BeginPublication, "trigger_galley_generation"),
    ):
        threads = [threading.Thread(target=publish, args=(service,)) for service in services]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    return errors


@pytest.mark.django_db(transaction=True)
def test_concurrent_publications_get_different_pubids(
    journal: Journal,
    jcom_doi_prefix: Callable,  # noqa: ARG001
    article_factory: Callable,
    section_factory: Callable,
    issue_factory: Callable,
    review_settings: Callable,  # noqa: ARG001
    fake_request: HttpRequest,
    create_jcom_user: Callable,
    review_sections: list[Section],  # noqa: ARG001
    install_wjs_submission_settings: Callable,  # noqa: ARG001
):
    """Two papers of the same issue published at the same time get different pubids and coherent TeX data."""
    author = create_jcom_user("AUTHOR")
    typ = create_jcom_user("TYP")
    typ.add_account_role(constants.TYPESETTER_ROLE, journal)
    issue = issue_factory(journal=journal, volume=1, issue="02")
    article_section = section_factory(name="article", journal=journal)
    article_section.refresh_from_db()  # see test_publication_multiple_articles
    article_section.wjssection.pubid_and_tex_sectioncode = "A"
    article_section.wjssection.save()
    articles = []
    for title in ["Article 1", "Article 2"]:
        article = article_factory(
            title=title,
            journal=journal,
            section=article_section,
            primary_issue=issue,
            correspondence_author=author,
        )
        articles.append(_jump_article_to_rfp(article, typ, fake_request))

    errors = _publish_concurrently([article.articleworkflow for article in articles], typ, fake_request)

    assert not errors, f"Unexpected errors in concurrent publications: {errors}"
    pubids = sorted(article.get_identifier("pubid") for article in articles)
    assert pubids == [f"JCOM_0102_{timezone.now().year}_A01", f"JCOM_0102_{timezone.now().year}_A02"], pubids
    for article in articles:
        article.refresh_from_db()
        assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS
        assert article.get_identifier("pubid").endswith(article.page_numbers), "eid and pubid disagree"


@pytest.mark.django_db(transaction=True)
def test_concurrent_publications_of_the_same_paper(
    rfp_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    review_sections: list[Section],  # noqa: ARG001
):
    """A paper published twice at the same time (e.g. a double click) is published once, with one pubid."""
    workflows = [ArticleWorkflow.objects.get(pk=rfp_article.articleworkflow.pk) for _ in range(2)]

    errors = _publish_concurrently(workflows, eo_user, fake_request)

    assert len(errors) == 1, f"Expected exactly one publication to fail, got {errors}"
    assert "Paper not in expected state" in str(errors[0]), errors[0]
    assert (
        identifiers_models.Identifier.objects.filter(article=rfp_article, id_type="pubid").count() == 1
    ), "Duplicated pubid"
    rfp_article.articleworkflow.refresh_from_db()
    assert rfp_article.articleworkflow.state == ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS


@pytest.mark.skip(reason="Only tests the helper server.")
def test_good_galleys(http_server: ThreadedHTTPServer, tmp_path):
    url = f"http://{http_server.server.server_name}:{http_server.server.server_port}/good_galleys"
    response = requests.post(url)
    assert response.status_code == 200
    assert len(response.content) > 0
    inmemory_targz = io.BytesIO()
    inmemory_targz.write(response.content)
    inmemory_targz.seek(0)
    with tarfile.open(fileobj=inmemory_targz, mode="r:gz") as tar:
        tar.extractall(path=tmp_path)
    # We should get pdf, html, epub and log files
    assert len(list(tmp_path.glob("*"))) == 4


@pytest.mark.skip(reason="Only tests the helper server.")
def test_http_server_root(http_server):
    url = f"http://{http_server.server.server_name}:{http_server.server.server_port}/"
    response = requests.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_check_state_on_typ_upload_file_with_query(
    assigned_to_typesetter_article: Article,
    zip_with_tex_with_query: Callable,
    fake_request: HttpRequest,
):
    assert assigned_to_typesetter_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED

    assigned_to_typesetter_article.articleworkflow.production_flag_no_queries = True
    assigned_to_typesetter_article.articleworkflow.save()
    typesetting_assignment = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment

    fake_request.user = typesetting_assignment.typesetter

    TypesettedFilesUpload(
        typesetter=typesetting_assignment.typesetter,
        request=fake_request,
        assignment=typesetting_assignment,
        file_to_upload=zip_with_tex_with_query(assigned_to_typesetter_article),
    ).run()

    assigned_to_typesetter_article.refresh_from_db()
    assert assigned_to_typesetter_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED


@pytest.mark.django_db
def test_wrong_state_on_typ_upload_file_with_query(
    stage_proofing_article: Article,
    zip_with_tex_with_query: Callable,
    fake_request: HttpRequest,
):
    assert stage_proofing_article.articleworkflow.state == ArticleWorkflow.ReviewStates.PROOFREADING

    stage_proofing_article.articleworkflow.production_flag_no_queries = True
    stage_proofing_article.articleworkflow.save()
    typesetting_assignment = stage_proofing_article.typesettinground_set.first().typesettingassignment

    fake_request.user = typesetting_assignment.typesetter

    with pytest.raises(ValueError, match="Invalid article state"):
        TypesettedFilesUpload(
            typesetter=typesetting_assignment.typesetter,
            request=fake_request,
            assignment=typesetting_assignment,
            file_to_upload=zip_with_tex_with_query(stage_proofing_article),
            do_create_galleys=False,
        ).run()

    stage_proofing_article.refresh_from_db()
    assert stage_proofing_article.articleworkflow.state == ArticleWorkflow.ReviewStates.PROOFREADING


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.django_db
def test_identifiers_on_takes_in_charge_producion_settings(
    ready_for_typesetter_article: Article,
    client: Client,
    typesetter: JCOMProfile,
    zip_with_tex_with_query: Callable,
    zip_with_tex_without_query: Callable,
    tmp_path: Path,
):
    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=ready_for_typesetter_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=ready_for_typesetter_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=ready_for_typesetter_article.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=ready_for_typesetter_article,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=ready_for_typesetter_article,
        id_type="doi",
        enabled=True,
    ).identifier

    assert ready_for_typesetter_article.get_pubid() is None
    assert ready_for_typesetter_article.get_doi() == test_doi
    assert ready_for_typesetter_article.get_identifier("preprintid") == test_preprintid

    assert ready_for_typesetter_article.articleworkflow.state == ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
    url = reverse("wjs_typ_take_in_charge", kwargs={"pk": ready_for_typesetter_article.articleworkflow.pk})
    client.force_login(typesetter.janeway_account)
    response = client.post(url)
    assert response.status_code == 302
    ready_for_typesetter_article.refresh_from_db()

    assert ready_for_typesetter_article.get_pubid() is None
    assert ready_for_typesetter_article.get_doi() == test_doi
    assert ready_for_typesetter_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=ready_for_typesetter_article).count() == 2


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.django_db
def test_identifiers_on_typ_upload_file_with_query(
    assigned_to_typesetter_article: Article,
    client: Client,
    zip_with_tex_with_query: Callable,
    zip_with_tex_without_query: Callable,
    tmp_path: Path,
    fake_request: HttpRequest,
):
    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=assigned_to_typesetter_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=assigned_to_typesetter_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=assigned_to_typesetter_article.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=assigned_to_typesetter_article,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=assigned_to_typesetter_article,
        id_type="doi",
        enabled=True,
    ).identifier

    assert assigned_to_typesetter_article.get_pubid() is None
    assert assigned_to_typesetter_article.get_doi() == test_doi
    assert assigned_to_typesetter_article.get_identifier("preprintid") == test_preprintid

    assigned_to_typesetter_article.articleworkflow.production_flag_no_queries = True
    assigned_to_typesetter_article.articleworkflow.save()
    typesetting_assignment = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment

    url = reverse("wjs_typesetter_upload_files", kwargs={"pk": typesetting_assignment.pk})
    client.force_login(typesetting_assignment.typesetter)

    mock_file = tmp_path / "jcomassistant_mock_file.zip"
    mock_file.write_bytes(create_mock_zip().read())
    with override_settings(JCOMASSISTANT_MOCK_FILE=mock_file.absolute()):
        client.post(url, data={"file_to_upload": zip_with_tex_with_query(assigned_to_typesetter_article)})
    assigned_to_typesetter_article.refresh_from_db()

    assert assigned_to_typesetter_article.get_pubid() is None
    assert assigned_to_typesetter_article.get_doi() == test_doi
    assert assigned_to_typesetter_article.get_identifier("preprintid") == test_preprintid

    url = reverse("wjs_typesetter_upload_files", kwargs={"pk": typesetting_assignment.pk})
    client.force_login(typesetting_assignment.typesetter)
    client.post(url, data={"file_to_upload": zip_with_tex_without_query(assigned_to_typesetter_article)})
    assigned_to_typesetter_article.refresh_from_db()

    assert assigned_to_typesetter_article.get_pubid() is None
    assert assigned_to_typesetter_article.get_doi() == test_doi
    assert assigned_to_typesetter_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=assigned_to_typesetter_article).count() == 2


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.django_db
def test_identifiers_on_typesetter_galley_generation(
    assigned_to_typesetter_article_with_files_to_typeset: Article,
    client: Client,
    fake_request: HttpRequest,
):
    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=assigned_to_typesetter_article_with_files_to_typeset.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=assigned_to_typesetter_article_with_files_to_typeset.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=assigned_to_typesetter_article_with_files_to_typeset.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=assigned_to_typesetter_article_with_files_to_typeset,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=assigned_to_typesetter_article_with_files_to_typeset,
        id_type="doi",
        enabled=True,
    ).identifier

    assert assigned_to_typesetter_article_with_files_to_typeset.get_pubid() is None
    assert assigned_to_typesetter_article_with_files_to_typeset.get_doi() == test_doi
    assert assigned_to_typesetter_article_with_files_to_typeset.get_identifier("preprintid") == test_preprintid

    # galley generation
    article = assigned_to_typesetter_article_with_files_to_typeset
    typesetting_assignment = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    client.force_login(typesetting_assignment.typesetter)

    typesetting_assignment.galleys_created.all()

    typesetting_assignment.files_to_typeset.all().delete()
    fake_request.user = typesetting_assignment.typesetter
    TypesetterTestsGalleyGeneration(typesetting_assignment, fake_request).run()
    assigned_to_typesetter_article_with_files_to_typeset.refresh_from_db()

    assert assigned_to_typesetter_article_with_files_to_typeset.get_pubid() is None
    assert assigned_to_typesetter_article_with_files_to_typeset.get_doi() == test_doi
    assert assigned_to_typesetter_article_with_files_to_typeset.get_identifier("preprintid") == test_preprintid
    assert (
        identifiers_models.Identifier.objects.filter(
            article=assigned_to_typesetter_article_with_files_to_typeset
        ).count()
        == 2
    )


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.django_db
def test_identifiers_on_author_sends_corrections(
    stage_proofing_article: Article,
    client: Client,
):
    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=stage_proofing_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=stage_proofing_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=stage_proofing_article.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=stage_proofing_article,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=stage_proofing_article,
        id_type="doi",
        enabled=True,
    ).identifier

    assert stage_proofing_article.get_pubid() is None
    assert stage_proofing_article.get_doi() == test_doi
    assert stage_proofing_article.get_identifier("preprintid") == test_preprintid

    # auth send corr
    stage_proofing_article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    stage_proofing_article.articleworkflow.save()
    client.force_login(stage_proofing_article.correspondence_author)
    galleyproofing = (
        GalleyProofing.objects.filter(
            round__article=stage_proofing_article,
        )
        .order_by("round__round_number")
        .last()
    )
    url = reverse("wjs_list_annotated_files", kwargs={"pk": galleyproofing.pk})
    client.post(url, data={"action": "send_corrections"})
    client.post(url, data={"action": "send_corrections", "notes": "Some notes"})
    galleyproofing.refresh_from_db()

    stage_proofing_article.refresh_from_db()
    assert stage_proofing_article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    assert (
        stage_proofing_article.articleworkflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED
    )
    assert stage_proofing_article.get_pubid() is None
    assert stage_proofing_article.get_doi() == test_doi
    assert stage_proofing_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=stage_proofing_article).count() == 2


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.parametrize("user_is_author", (True, False))
@pytest.mark.django_db
def test_identifiers_on_author_deems_paper_rfp(
    stage_proofing_article: Article, client, user_is_author: bool, install_wjs_submission_settings: Callable
):
    """The author can deem rft only articles that have all production flags in the expected state."""

    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=stage_proofing_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=stage_proofing_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=stage_proofing_article.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=stage_proofing_article,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=stage_proofing_article,
        id_type="doi",
        enabled=True,
    ).identifier

    assert stage_proofing_article.get_pubid() is None
    assert stage_proofing_article.get_doi() == test_doi
    assert stage_proofing_article.get_identifier("preprintid") == test_preprintid

    workflow = stage_proofing_article.articleworkflow

    if user_is_author:
        operator = stage_proofing_article.correspondence_author
        initial_state = ArticleWorkflow.ReviewStates.PROOFREADING
    else:
        operator = stage_proofing_article.typesettinground_set.first().typesettingassignment.typesetter
        initial_state = ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED

    client.force_login(operator)
    workflow.state = initial_state
    workflow.save()

    # even if the author manages to run the action, the process ends in a well-behaved error
    url = reverse("wjs_review_rfp", kwargs={"pk": stage_proofing_article.articleworkflow.pk})
    client.post(url)

    # now, let's make the paper ready
    workflow.production_flag_no_checks_needed = True
    workflow.production_flag_no_queries = True
    workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    workflow.save()

    client.post(url)
    workflow.refresh_from_db()

    assert stage_proofing_article.get_pubid() is None
    assert stage_proofing_article.get_doi() == test_doi
    assert stage_proofing_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=stage_proofing_article).count() == 2


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.django_db
def test_identifiers_on_publication(
    rfp_article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
):
    """Test publication.

    An article in state ready-for-publication can be published by EO.
    """

    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=rfp_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=rfp_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=rfp_article.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=rfp_article,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=rfp_article,
        id_type="doi",
        enabled=True,
    ).identifier

    assert rfp_article.get_pubid() is None
    assert rfp_article.get_doi() == test_doi
    assert rfp_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=rfp_article).count() == 2

    assert rfp_article.section.name == "Article"
    workflow: ArticleWorkflow = rfp_article.articleworkflow
    assert workflow.compute_eid() == "A01"

    with (
        mock.patch("plugins.wjs_review.logic__production.FinishPublication.generate_final_galleys"),
        mock.patch("plugins.wjs_review.logic__production.BeginPublication.prepare_source_files"),
    ):
        BeginPublication(workflow=workflow, user=eo_user, request=fake_request).run()
    workflow.refresh_from_db()
    assert workflow.state == ArticleWorkflow.ReviewStates.PUBLISHED

    assert isinstance(rfp_article.get_pubid(), str) and rfp_article.get_pubid()
    assert rfp_article.get_pubid() != test_preprintid
    all_dois = identifiers_models.Identifier.objects.filter(
        article=rfp_article,
        id_type="doi",
        enabled=True,
    )
    assert all_dois.count() == 1
    assert all_dois[0].identifier == test_doi
    assert rfp_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=rfp_article).count() == 3


@pytest.mark.skipif("not config.getoption('--run-academic')", reason="See wjs-profile-projects#197")
@pytest.mark.django_db
def test_identifiers_on_eo_sends_back_to_typesetter(
    stage_proofing_article: Article,
    client: Client,
    eo_user: JCOMProfile,
):
    # production settings and crossref_test True
    setting_handler.save_setting(
        "Identifiers",
        "use_crossref",
        journal=stage_proofing_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "crossref_test",
        journal=stage_proofing_article.journal,
        value=True,
    )
    setting_handler.save_setting(
        "Identifiers",
        "register_doi_at_acceptance",
        journal=stage_proofing_article.journal,
        value=False,
    )

    test_preprintid = "TEST_PREPRINTID"
    identifiers_models.Identifier.objects.create(
        identifier=test_preprintid,
        article=stage_proofing_article,
        id_type="preprintid",  # NOT a member of the set identifiers_models.IDENTIFIER_TYPES
        enabled=True,
    )

    test_doi = identifiers_models.Identifier.objects.get(
        article=stage_proofing_article,
        id_type="doi",
        enabled=True,
    ).identifier

    assert stage_proofing_article.get_pubid() is None
    assert stage_proofing_article.get_doi() == test_doi
    assert stage_proofing_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=stage_proofing_article).count() == 2

    url = reverse("wjs_send_back_to_typ", kwargs={"pk": stage_proofing_article.articleworkflow.pk})
    client.force_login(eo_user.janeway_account)
    stage_proofing_article.articleworkflow.state = ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION
    stage_proofing_article.articleworkflow.save()
    form_data = {
        "subject": f"Article {stage_proofing_article.articleworkflow.article.id} back to typesetter",
        "body": "This is a test message body.",
    }
    client.post(url, data=form_data)
    stage_proofing_article.articleworkflow.refresh_from_db()

    assert stage_proofing_article.get_pubid() is None
    assert stage_proofing_article.get_doi() == test_doi
    assert stage_proofing_article.get_identifier("preprintid") == test_preprintid
    assert identifiers_models.Identifier.objects.filter(article=stage_proofing_article).count() == 2


@pytest.mark.xfail(reason="Since Janeway 1.8 authors are frozen when added to the article")
@pytest.mark.django_db
def test_authors_frozen_at_acceptance(assigned_article: Article, fake_request: HttpRequest):
    """Verify that authors are frozen (snapshotted) at acceptance."""
    article = assigned_article
    assert article.authors.count() == 2
    assert len(article.frozen_authors()) == 0

    a1 = article.authors.order_by("id").first()
    a1.orcid = "1234-0000-0000-000X"
    a1.save()

    fake_request.user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    _accept_article(fake_request, article)

    assert len(article.frozen_authors()) == 2
    a1_f = article.frozen_authors().order_by("author_id").first()
    # We should use the property FrozenAuthor.orcid, not FrozenAuthor.frozen_orcid directly!
    assert not a1_f.frozen_orcid
    assert a1_f.orcid == a1.orcid


@pytest.mark.django_db
def test_preamble_authors(accepted_article: Article, keywords: QuerySet[Keyword]):
    """Document a viable preamble template."""
    article = accepted_article
    assert len(article.frozen_authors()) == 2

    a1: FrozenAuthor = article.frozen_authors().order_by("author__pk").first()
    # Note that here we modify the account, not the froze-author object,
    # but FrozenAuthor objects have `orcid` and `biography` properties (and other)
    # that fallback to the account values if values from FA are missing.
    a1.author.orcid = "1234-0000-0000-000X"
    a1.author.biography = "Vita, morte e miracoli."
    a1.author.save()

    for kwd in keywords[:3]:
        article.keywords.add(kwd)

    context = {"article": article, "journal": article.journal}
    preamble = r"""{% load wjs_tex %}
{% for au in article.frozen_authors %}
\author[{{ au.last_name }},~{{ au.first_name|first }}.]
 {{{ au.full_name|space_to_tilde }}}
 {{{ au.email }}}
 {% if au.orcid %}[{{ au.orcid }}]{% else %}% [orcid]{% endif %}
 {{{ au.biography }}}

{% endfor %}

\keywords{{% for kwd in article.keywords.all %}{{ kwd }}{% if not forloop.last %}; {% endif %}{% endfor %}}{}{}
"""
    rendered_preamble = HandleDownloadRevisionFiles.render_latexpreamble(preamble, context)

    assert (
        rendered_preamble
        == r"""

\author[author,~U.]
 {User~author}
 {author@sissa.it}
 [1234-0000-0000-000X]
 {Vita, morte e miracoli.}


\author[Coauthor,~C.]
 {Coauthor~Coauthor}
 {coauthor@coauthor.it}
 % [orcid]
 {}



\keywords{0-keyword; 1-keyword; 2-keyword}{}{}
"""
    )


@pytest.mark.django_db
def test_set_label_of_esm_file(
    client: Client,
    typesetter: JCOMProfile,
    assigned_to_typesetter_article: Article,
    zip_with_tex_without_query: Callable,
):

    url = reverse("create_supplementary_file", kwargs={"article_id": assigned_to_typesetter_article.id})
    client.force_login(typesetter.janeway_account)
    existing_supplementary_files_ids = set(
        assigned_to_typesetter_article.supplementary_files.all().values_list("id", flat=True)
    )
    new_supplementary_file = zip_with_tex_without_query(assigned_to_typesetter_article)
    new_supplementary_file_label = "ESM_file_1.zip (zip)"
    form_data = {
        "user": typesetter,
        "file": new_supplementary_file,
        "label": new_supplementary_file_label,
    }
    response = client.post(url, data=form_data)
    assert response.status_code == 200
    assigned_to_typesetter_article.refresh_from_db()
    s_files = assigned_to_typesetter_article.supplementary_files.all().exclude(id__in=existing_supplementary_files_ids)
    assert s_files.count() == 1 and s_files[0].label == new_supplementary_file_label
    assert s_files.count() == 1 and s_files[0].label == new_supplementary_file_label


# ---------------------------------------------------------------------------
# Unit tests for BeginPublication._jcom_assistant_injection
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_jcom_assistant_injection_happy_path(rfp_article: Article, eo_user: Account, fake_request: HttpRequest):
    """Successful POST returns the response text."""
    service = BeginPublication(workflow=rfp_article.articleworkflow, user=eo_user, request=fake_request)
    source_file = io.BytesIO(b"some tex content")
    data = json.dumps({"publication_data": {"doi": "10.22323/1.001001.0001"}})
    modified_tex = r"\published{2025-01-01}" + "\n"

    mock_response = mock.Mock()
    mock_response.status_code = 200
    mock_response.text = modified_tex

    # TODO: check if overriding JCOMASSISTANT_URL is necessary
    with override_settings(JCOMASSISTANT_URL="http://test-jcomassistant/"):
        with mock.patch("requests.post", return_value=mock_response) as mock_post:
            result = service._jcom_assistant_injection(source_file=source_file, data=data)

    assert result == modified_tex
    mock_post.assert_called_once()
    call_kwargs = mock_post.call_args.kwargs
    assert call_kwargs["url"] == "http://test-jcomassistant/pubdata"
    # The file must be sent as a (filename, fileobj) tuple: BytesIO has no `.name`
    file_field = call_kwargs["files"]["file"]
    assert file_field[0] == f"{rfp_article.journal.code}_{rfp_article.id}.tex"
    assert file_field[1] is source_file
    assert file_field[2] == "text/plain"
    # `data` is a form field (FastAPI `Form()`), so it must be sent via `data=`
    assert "data" not in call_kwargs["files"]
    assert call_kwargs["data"]["data"] == data


@pytest.mark.django_db
def test_jcom_assistant_injection_non_200_raises(rfp_article: Article, eo_user: Account, fake_request: HttpRequest):
    """Non-200 response raises HTTPError containing the status code."""
    service = BeginPublication(workflow=rfp_article.articleworkflow, user=eo_user, request=fake_request)

    mock_response = mock.Mock()
    mock_response.status_code = 500

    with override_settings(JCOMASSISTANT_URL="http://test-jcomassistant/"):
        with mock.patch("requests.post", return_value=mock_response):
            with pytest.raises(requests.exceptions.HTTPError, match="500"):
                service._jcom_assistant_injection(source_file=io.BytesIO(b"tex"), data="{}")


@pytest.mark.django_db
def test_jcom_assistant_injection_uses_uppercase_name(
    rfp_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    jquant_code: Callable,
):
    """The TeX file sent to jcomassistant is named after the uppercase journal code (wjs/specs#3536)."""
    jquant_code(rfp_article)
    service = BeginPublication(workflow=rfp_article.articleworkflow, user=eo_user, request=fake_request)
    mock_response = mock.Mock(status_code=200, text="tex")

    with mock.patch("requests.post", return_value=mock_response) as mock_post:
        service._jcom_assistant_injection(source_file=io.BytesIO(b"tex"), data="{}")

    assert mock_post.call_args.kwargs["files"]["file"][0] == f"JQUANT_{rfp_article.id}.tex"


@pytest.mark.django_db
def test_begin_publication_reads_and_replaces_uppercase_source(
    rfp_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    jquant_code: Callable,
    tmp_path: Path,
):
    """
    The publication reads JQUANT_<id>.tex and puts the prepared version in its place (wjs/specs#3536).

    The prepared file must replace the original one: a second main TeX file would leave jcomassistant compiling
    the one without the publication data.
    """
    jquant_code(rfp_article)
    tex_name = f"JQUANT_{rfp_article.id}.tex"
    source_zip = tmp_path / "sources.zip"
    with zipfile.ZipFile(source_zip, "w") as zip_file:
        zip_file.writestr(tex_name, b"A")
        zip_file.writestr("other.bib", b"@article{}")
    service = BeginPublication(workflow=rfp_article.articleworkflow, user=eo_user, request=fake_request)
    service.source_files = source_zip

    assert service._get_source_file().read() == b"A"

    service._store_prepared_source(io.BytesIO(b"B"))

    final_sources = rfp_article.articleworkflow.publication_galleys_source_file
    assert final_sources.original_filename == f"JQUANT_{rfp_article.id}.zip"
    with zipfile.ZipFile(final_sources.self_article_path()) as zip_file:
        assert sorted(zip_file.namelist()) == sorted([tex_name, "other.bib"]), "No second TeX file expected"
        assert zip_file.read(tex_name) == b"B"


# ---------------------------------------------------------------------------
# Unit tests for BeginPublication._prepare_source
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_prepare_source_injection_data_structure(
    rfp_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    review_sections: list[Section],  # noqa: ARG001 (JCOM's counter needs its review sections)
):
    """_prepare_source passes a correctly structured JSON payload to the injection service."""
    workflow = rfp_article.articleworkflow
    article = workflow.article

    # Ensure the fields _prepare_source reads are populated.
    article.date_published = article.date_published or timezone.now()
    article.page_numbers = "A01"
    article.save()

    service = BeginPublication(workflow=workflow, user=eo_user, request=fake_request)

    captured = {}

    def fake_injection(source_file, data):
        captured["data"] = json.loads(data)
        return "modified tex"

    with mock.patch.object(service, "_jcom_assistant_injection", side_effect=fake_injection):
        result = service._prepare_source(io.BytesIO(b"source tex"), workflow.collect_publication_data())

    pub = captured["data"]["publication_data"]
    expected_date = article.date_published.strftime("%Y-%m-%d")
    assert pub["date_published"] == expected_date
    assert pub["year"] == expected_date.split("-")[0]
    assert pub["volume"] == f"{article.primary_issue.volume:02d}"
    assert pub["issue"] == f"{int(article.primary_issue.issue):02d}"
    assert pub["eid"] == "A01"
    assert pub["counter"] == "01"
    assert pub["section"] == article.section.wjssection.pubid_and_tex_sectioncode
    assert pub["doi"] == article.get_doi()

    assert isinstance(result, io.BytesIO)
    assert result.read() == b"modified tex"


@pytest.mark.parametrize(
    ("section_code", "page_numbers"),
    [
        (None, "002001"),
        ("E", "010003"),
    ],
)
@pytest.mark.django_db
def test_prepare_source_injection_data_jquant(
    rfp_article: Article,
    eo_user: Account,
    fake_request: HttpRequest,
    section_code: Optional[str],
    page_numbers: str,
):
    """For JQuant, the eid is the whole tail of the pubid (the section code is sent separately)."""
    workflow = rfp_article.articleworkflow
    article = workflow.article
    article.journal.code = "JQuant"  # not saved: only _prepare_source needs to see it
    article.section.wjssection.pubid_and_tex_sectioncode = section_code
    article.section.wjssection.save()
    article.date_published = article.date_published or timezone.now()
    article.page_numbers = page_numbers
    article.save()

    service = BeginPublication(workflow=workflow, user=eo_user, request=fake_request)

    captured = {}

    def fake_injection(source_file, data):
        captured["data"] = json.loads(data)
        return "modified tex"

    with mock.patch.object(service, "_jcom_assistant_injection", side_effect=fake_injection):
        service._prepare_source(io.BytesIO(b"source tex"), workflow.collect_publication_data())

    pub = captured["data"]["publication_data"]
    assert pub["volume"] == f"{int(article.primary_issue.volume)}"
    assert pub["issue"] == f"{int(article.primary_issue.issue):03d}"
    assert pub["section"] == (section_code or "")
    assert pub["eid"] == page_numbers
    assert pub["counter"] == "001"


@pytest.mark.django_db
def test_prepare_source_missing_doi_raises(rfp_article: Article, eo_user: Account, fake_request: HttpRequest):
    """_prepare_source raises ValueError when the article has no enabled DOI."""
    from identifiers.models import Identifier

    workflow = rfp_article.articleworkflow
    article = workflow.article
    article.date_published = article.date_published or timezone.now()
    article.page_numbers = "A01"
    article.save()
    Identifier.objects.filter(article=article, id_type="doi").delete()

    service = BeginPublication(workflow=workflow, user=eo_user, request=fake_request)

    with pytest.raises(ValueError, match="DOI"):
        # the DOI is checked before the publication data are used
        service._prepare_source(io.BytesIO(b"source tex"), publication_data={})


@pytest.mark.django_db
def test_send_production_xml_to_publisher_noop_for_unsupported_journal(accepted_article: Article):
    """No entry in WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS for the article's journal: nothing happens."""
    workflow = accepted_article.articleworkflow

    with (
        mock.patch("plugins.wjs_review.logic__production.build_production_export_zip") as mock_build_zip,
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation") as mock_log,
    ):
        result = SendProductionXMLToPublisher(articleworkflow=workflow).run()

    assert result == workflow
    mock_build_zip.assert_not_called()
    mock_log.assert_not_called()


@pytest.mark.django_db
def test_send_production_xml_to_publisher_sends_zip_and_logs_message(
    accepted_article: Article,
    settings,
):
    """A configured journal: the export zip is built, handed to the send function, and logged to EO."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    # The article fixture pre-populates manuscript_files with placeholder File rows that have no
    # real content on disk (see wjs.jcom_profile.tests.conftest); drop them so building the zip
    # doesn't try to read a nonexistent file.
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow

    with (
        mock.patch("plugins.wjs_review.metadata_export.publishers.send_zip_to_iop") as mock_send,
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation") as mock_log,
    ):
        result = SendProductionXMLToPublisher(articleworkflow=workflow).run()

    assert result == workflow
    mock_send.assert_called_once()
    called_article, called_zip_bytes = mock_send.call_args.args
    assert called_article == accepted_article
    xml_entry_name = service.metadata_xml_entry_name(accepted_article.articleworkflow.preprint_id)
    with zipfile.ZipFile(io.BytesIO(called_zip_bytes)) as archive:
        assert xml_entry_name in archive.namelist()
        assert archive.read(xml_entry_name).decode().strip().startswith("<?xml")
    # Not assert_called_once_with: the accepted_article fixture's corresponding author ends up with
    # an incomplete affiliation, which adds a second (unrelated) EO message -- see
    # test_send_production_xml_to_publisher_logs_warning_when_corresponding_author_affiliation_incomplete
    # below for that behaviour. This only asserts on the "export prepared" message, the first call.
    export_prepared_call = mock_log.call_args_list[0]
    assert export_prepared_call.kwargs["article"] == accepted_article
    assert export_prepared_call.kwargs["actor"] is None
    assert export_prepared_call.kwargs["recipients"] == [get_eo_user(accepted_article)]
    assert export_prepared_call.kwargs["verbosity"] == Message.MessageVerbosity.FULL
    assert export_prepared_call.kwargs["flag_as_read_by_eo"] is True, "the EO is informed, not asked to act"


@pytest.mark.django_db
def test_send_production_xml_to_publisher_message_is_read_by_eo(
    accepted_article: Article,
    settings,
):
    """The 'XML sent to publisher' message is created already read by the EO (wjs-profile-project#298)."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    # Same placeholder-file workaround as test_send_production_xml_to_publisher_sends_zip_and_logs_message.
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow
    existing_message_ids = set(Message.objects.filter(object_id=accepted_article.pk).values_list("pk", flat=True))

    with mock.patch("plugins.wjs_review.metadata_export.publishers.send_zip_to_iop"):
        SendProductionXMLToPublisher(articleworkflow=workflow).run()

    new_messages = Message.objects.filter(object_id=accepted_article.pk).exclude(pk__in=existing_message_ids)
    assert new_messages.count() == 1, "exactly one 'XML sent to publisher' message is expected"
    assert new_messages.get().read_by_eo, "the 'XML sent to publisher' message must be flagged as read by the EO"


@pytest.mark.django_db
def test_send_production_xml_to_publisher_logs_no_second_message_when_corresponding_author_affiliation_incomplete(
    accepted_article: Article,
    settings,
):
    """The sender no longer warns about an incomplete affiliation: it is stopped before the transition (specs#3496)."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    # The article fixture pre-populates manuscript_files with placeholder File rows that have no
    # real content on disk (see wjs.jcom_profile.tests.conftest); drop them so building the zip
    # doesn't try to read a nonexistent file (same workaround as the sibling test above).
    accepted_article.manuscript_files.clear()
    accepted_article.frozenauthor_set.all().delete()
    FrozenAuthor.objects.create(article=accepted_article, order=1, first_name="Solo")
    accepted_article.correspondence_author = None
    accepted_article.save()
    workflow = accepted_article.articleworkflow

    with (
        mock.patch("plugins.wjs_review.metadata_export.publishers.send_zip_to_iop"),
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation") as mock_log,
    ):
        SendProductionXMLToPublisher(articleworkflow=workflow).run()

    assert mock_log.call_count == 1, "only the 'export prepared' message is logged, no affiliation warning"


@pytest.mark.django_db
def test_send_production_xml_to_publisher_send_failure_creates_attention_condition(
    accepted_article: Article,
    settings,
):
    """An SFTPSendError from the send function creates an EO attention condition and does not raise.

    No message is logged: the "export prepared" one never fires on failure.
    """
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow

    with (
        mock.patch(
            "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
            side_effect=SFTPSendError("connection refused"),
        ),
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation") as mock_log,
    ):
        result = SendProductionXMLToPublisher(articleworkflow=workflow).run()

    assert result == workflow
    mock_log.assert_not_called()
    ac = AttentionCondition.objects.get(
        article=accepted_article,
        user=get_eo_user(accepted_article),
        code=ac_service.PRODUCTION_EXPORT_SEND_FAILED,
    )
    assert ac.status == AttentionCondition.Status.ACTIVE
    assert "connection refused" in ac.message


@pytest.mark.django_db
def test_send_production_xml_to_publisher_send_failure_truncates_long_message(
    accepted_article: Article,
    settings,
):
    """An oversized SFTPSendError message (e.g. BadHostKeyException) is truncated, not a DataError."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow
    max_length = AttentionCondition._meta.get_field("message").max_length

    with (
        mock.patch(
            "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
            side_effect=SFTPSendError("x" * (max_length + 100)),
        ),
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation"),
    ):
        result = SendProductionXMLToPublisher(articleworkflow=workflow).run()

    assert result == workflow
    ac = AttentionCondition.objects.get(
        article=accepted_article,
        user=get_eo_user(accepted_article),
        code=ac_service.PRODUCTION_EXPORT_SEND_FAILED,
    )
    assert len(ac.message) == max_length, "message should be truncated to the field's max_length"
    assert ac.message.endswith("…"), "truncated message should end with an ellipsis"


@pytest.mark.django_db
def test_send_production_xml_to_publisher_success_resolves_prior_send_failure(
    accepted_article: Article,
    settings,
):
    """A successful send resolves any PRODUCTION_EXPORT_SEND_FAILED AC left over from an earlier failure."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow
    ac_service.upsert_for_role(
        accepted_article,
        "eo",
        ac_service.PRODUCTION_EXPORT_SEND_FAILED,
        message="connection refused",
        priority=ac_service.PRODUCTION_EXPORT_SEND_FAILED_PRIORITY,
    )

    with (
        mock.patch("plugins.wjs_review.metadata_export.publishers.send_zip_to_iop"),
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation"),
    ):
        SendProductionXMLToPublisher(articleworkflow=workflow).run()

    ac = AttentionCondition.objects.get(
        article=accepted_article,
        user=get_eo_user(accepted_article),
        code=ac_service.PRODUCTION_EXPORT_SEND_FAILED,
    )
    assert ac.status == AttentionCondition.Status.RESOLVED


@pytest.mark.django_db
def test_send_production_xml_to_publisher_silent_success_skips_logging_and_ac_resolve(
    accepted_article: Article,
    settings,
):
    """silent=True: the send still happens, but no message is logged and no AC gets resolved."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow
    ac_service.upsert_for_role(
        accepted_article,
        "eo",
        ac_service.PRODUCTION_EXPORT_SEND_FAILED,
        message="connection refused",
        priority=ac_service.PRODUCTION_EXPORT_SEND_FAILED_PRIORITY,
    )

    with (
        mock.patch("plugins.wjs_review.metadata_export.publishers.send_zip_to_iop") as mock_send,
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation") as mock_log,
    ):
        result = SendProductionXMLToPublisher(articleworkflow=workflow).run(silent=True)

    assert result == workflow
    mock_send.assert_called_once()
    mock_log.assert_not_called()
    ac = AttentionCondition.objects.get(
        article=accepted_article,
        user=get_eo_user(accepted_article),
        code=ac_service.PRODUCTION_EXPORT_SEND_FAILED,
    )
    assert ac.status == AttentionCondition.Status.ACTIVE, "silent=True must not resolve a pre-existing AC either"


@pytest.mark.django_db
def test_send_production_xml_to_publisher_silent_failure_reraises_without_ac_or_logging(
    accepted_article: Article,
    settings,
):
    """silent=True: an SFTPSendError propagates to the caller instead of being swallowed into an AC.

    Unlike the non-silent path, there's no attention condition or EO message to surface the
    failure, so the direct caller (silent=True implies a synchronous, interactive caller) needs
    the exception itself to know the send failed.
    """
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
        accepted_article.journal.code: "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
    }
    accepted_article.manuscript_files.clear()
    workflow = accepted_article.articleworkflow

    with (
        mock.patch(
            "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
            side_effect=SFTPSendError("connection refused"),
        ),
        mock.patch("plugins.wjs_review.logic__production.communication_utils.log_operation") as mock_log,
    ):
        with pytest.raises(SFTPSendError, match="connection refused"):
            SendProductionXMLToPublisher(articleworkflow=workflow).run(silent=True)

    mock_log.assert_not_called()
    assert not AttentionCondition.objects.filter(
        article=accepted_article,
        code=ac_service.PRODUCTION_EXPORT_SEND_FAILED,
    ).exists()


# ---------------------------------------------------------------------------
# Simulate pubid
# ---------------------------------------------------------------------------


def _assert_nothing_published(article: Article):
    """The article has no publication date, no page numbers and no pubid."""
    article.refresh_from_db()
    assert article.date_published is None, "the simulation saved the publication date"
    assert not article.page_numbers, "the simulation saved the page numbers"
    assert article.get_pubid() is None, "the simulation created the pubid"


@pytest.mark.django_db
def test_simulate_publication_identifiers(
    rfp_article: Article,
    review_sections: list[Section],  # noqa: ARG001 (JCOM's eid needs its review sections)
):
    """The simulation returns the pubid and how-to-cite that the paper would get, and saves nothing."""
    workflow = rfp_article.articleworkflow
    year = timezone.now().year
    volume = f"{rfp_article.issue.volume:02d}"
    issue = f"{int(rfp_article.issue.issue):02d}"

    simulation = SimulatePublicationIdentifiers(workflow=workflow).run()

    assert simulation["pubid"] == f"JCOM_{volume}{issue}_{year}_A01", "unexpected pubid"
    assert simulation["eid"] == "A01", "unexpected eid"
    assert simulation["doi"] == rfp_article.get_doi(), "unexpected DOI"
    assert f"({year})" in simulation["how_to_cite"], "the how-to-cite has no publication year"
    assert "A01" in simulation["how_to_cite"], "the how-to-cite has no eid"
    _assert_nothing_published(rfp_article)
    # ...and the caller's objects are not touched either
    assert workflow.article.date_published is None, "the simulation changed the caller's article"


@pytest.mark.django_db
def test_simulate_pubid_view(
    client: Client,
    eo_user: JCOMProfile,
    rfp_article: Article,
    review_sections: list[Section],  # noqa: ARG001 (JCOM's eid needs its review sections)
):
    """EO sees the simulated pubid in the modal; calling the view twice gives the same result and saves nothing."""
    url = reverse("wjs-simulate-pubid", kwargs={"pk": rfp_article.articleworkflow.pk})
    client.force_login(eo_user.janeway_account)

    responses = [client.get(url, headers={"HX-Request": "true"}) for _ in range(2)]

    assert [response.status_code for response in responses] == [200, 200], "the EO cannot simulate the pubid"
    pubid = f"JCOM_{rfp_article.issue.volume:02d}{int(rfp_article.issue.issue):02d}_{timezone.now().year}_A01"
    for response in responses:
        assert pubid in response.content.decode(), "the modal does not show the pubid"
    _assert_nothing_published(rfp_article)


@pytest.mark.django_db
def test_simulate_pubid_view_shows_errors(client: Client, eo_user: JCOMProfile, rfp_article: Article):
    """If the publication data cannot be computed, the modal shows the reason.

    Here JCOM's eid cannot be computed because the journal has no "Book Review" and "Conference Review" sections.
    """
    url = reverse("wjs-simulate-pubid", kwargs={"pk": rfp_article.articleworkflow.pk})
    client.force_login(eo_user.janeway_account)

    response = client.get(url, headers={"HX-Request": "true"})

    assert response.status_code == 200, "the modal should be shown anyway"
    assert "Cannot compute the publication data" in response.content.decode(), "the modal does not show the error"


@pytest.mark.django_db
def test_simulate_pubid_view_is_for_eo_only(client: Client, normal_user: JCOMProfile, rfp_article: Article):
    """Users other than EO cannot simulate the pubid."""
    url = reverse("wjs-simulate-pubid", kwargs={"pk": rfp_article.articleworkflow.pk})
    client.force_login(normal_user.janeway_account)

    response = client.get(url, headers={"HX-Request": "true"})

    assert response.status_code == 403, "a non-EO user could simulate the pubid"


@pytest.mark.django_db
def test_simulate_pubid_action(eo_user: JCOMProfile, rfp_article: Article):
    """The "Simulate pubid" action is available to EO in Ready for publication."""
    workflow = rfp_article.articleworkflow
    state_class = BaseState.get_state_class(workflow)
    action = state_class.get_action_by_name("simulate pubid")

    assert action is not None, "the action is missing from Ready for publication"
    assert action.is_available(workflow, eo_user.janeway_account), "the action is not available to EO"
    assert action.get_url(workflow, eo_user.janeway_account) == reverse(
        "wjs-simulate-pubid", kwargs={"pk": workflow.pk}
    ), "unexpected action URL"


@pytest.mark.django_db
def test_simulate_publication_identifiers_without_issue(rfp_article: Article):
    """The simulation requires the paper to be associated to an issue."""
    rfp_article.primary_issue = None
    rfp_article.save()

    with pytest.raises(MissingIssueError):
        SimulatePublicationIdentifiers(workflow=rfp_article.articleworkflow).run()
    _assert_nothing_published(rfp_article)


@pytest.mark.django_db
def test_simulate_pubid_view_without_issue(client: Client, eo_user: JCOMProfile, rfp_article: Article):
    """If the paper has no issue, the modal shows a warning and a link to Janeway's issue manager."""
    rfp_article.primary_issue = None
    rfp_article.save()
    url = reverse("wjs-simulate-pubid", kwargs={"pk": rfp_article.articleworkflow.pk})
    client.force_login(eo_user.janeway_account)

    response = client.get(url, headers={"HX-Request": "true"})

    assert response.status_code == 200, "the modal should be shown anyway"
    content = response.content.decode()
    assert "is not associated to any issue" in content, "the modal does not warn about the missing issue"
    assert f'href="{reverse("manage_issues")}"' in content, "the modal does not link to the issue manager"
    assert "Cannot compute the publication data" not in content, "the missing issue is shown as a generic error"
