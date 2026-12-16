import glob
import io
import os
import zipfile
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Callable, Iterator
from unittest import mock

import pytest
from core import files
from core import models as core_models
from core.models import (
    Account,
    Country,
    File,
    Galley,
    SupplementaryFile,
    Workflow,
    WorkflowElement,
)
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core import mail
from django.core.files import File as DjangoFile
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.http import HttpRequest
from django.urls import get_script_prefix, set_script_prefix
from django.utils import timezone
from events import logic as events_logic
from identifiers.models import Identifier
from journal.models import Issue, Journal
from PIL import Image
from plugins.hydra.models import LinkedArticle, LinkType
from review import models as review_models
from submission.models import Article, Section
from typesetting.models import GalleyProofing, TypesettingAssignment
from utils import setting_handler
from utils.install import update_settings

from wjs.jcom_profile import constants
from wjs.jcom_profile.tests.conftest import *  # noqa

from .. import ac_service
from ..events import ReviewEvent
from ..logic import (
    AssignToEditor,
    AssignTypesetter,
    AuthorHandleRevisionObsolete,
    AuthorSendsCorrections,
    HandleDecision,
    OpenAppeal,
    ReadyForPublication,
    RequestProofs,
    TypesettedFilesUpload,
    VerifyProductionRequirements,
)
from ..models import (
    ArticleWorkflow,
    AttentionCondition,
    EditorRevisionRequest,
    LatexPreamble,
    Message,
    WjsEditorAssignment,
    WorkflowReviewAssignment,
)
from ..plugin_settings import (
    HANDSHAKE_URL,
    SHORT_NAME,
    STAGE,
    set_default_plugin_settings,
)
from ..utils import guess_typesetted_texfile_name
from .test_helpers import (
    ThreadedHTTPServer,
    _create_review_assignment,
    _submit_review,
    create_mock_zip,
)

TEST_FILES_EXTENSION = ".santaveronica"


def pytest_addoption(parser):
    """Allow for marking tests as "academic" or "collaborations" and run them on demand only.

    Tests marked with:
    @pytest.mark.skipif("not config.getoption('--run-academic')")
    will be run only if pytest is invoked as
    pytest --run-academic ...

    The same applies to --run-collaborations-api for the collaborations API tests.
    """
    # see also https://jwodder.github.io/kbits/posts/pytest-mark-off/#option-2-use-pytest-mark-skipif
    parser.addoption(
        "--run-academic",
        action="store_true",
        default=False,
        help="Run academic tests",
    )
    parser.addoption(
        "--run-collaborations-api",
        action="store_true",
        default=False,
        help="Run collaborations API tests",
    )


def cleanup_notifications_side_effects():
    """Clean up messages and notifications."""
    mail.outbox = []
    Message.objects.all().delete()
    # Creating a message also creates the recipient's HAS_UNREAD_MESSAGE attention condition:
    # drop it too, or the fixtures would leave behind an AC without any message to read.
    AttentionCondition.objects.filter(code=ac_service.HAS_UNREAD_MESSAGE).delete()


@pytest.fixture
def apply_wjs_settings(db):
    """Update Janeway settings with our defaults."""
    call_command("apply_wjs_settings", "--noinput")


@pytest.fixture
def review_settings(
    journal: Journal,
    eo_user: JCOMProfile,  # noqa: ARG001, F405
    apply_wjs_settings: Callable,  # noqa: ARG001
    install_wjs_submission_settings: Callable,  # noqa: ARG001
):
    """
    Initialize plugin settings and install wjs_review as part of the workflow.

    It must be declared as first fixture in the test function to ensure it's called before the other fixtures.
    """
    set_default_plugin_settings(force=True)
    call_command("create_custom_settings")
    # TODO: use plugin_settings.ensure_workflow_elements ?
    workflow = Workflow.objects.get(journal=journal)
    workflow.elements.filter(element_name="review").delete()
    workflow.elements.add(
        WorkflowElement.objects.create(
            element_name=SHORT_NAME,
            journal=journal,
            order=0,
            stage=STAGE,
            handshake_url=HANDSHAKE_URL,
        ),
    )


@pytest.fixture
def install_wjs_submission_settings(
    journal: Journal,
):
    """
    Install a wjs_submission.
    """
    update_settings(file_path="plugins/wjs_submission/install/settings.json")


def _assign_article(fake_request, article, section_editor, cleanup_side_effects: bool = True) -> Article:
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    article.articleworkflow.save()
    assignment = AssignToEditor(
        article=article, editor=section_editor, request=fake_request, first_assignment=True
    ).run()
    workflow = assignment.article.articleworkflow
    workflow.refresh_from_db()
    assert workflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return workflow.article


@pytest.fixture
def assigned_article(fake_request, submitted_article, section_editor, review_settings) -> Article:
    """
    Assign an editor to an article.

    By default the assignment creates notifications (one mail and one message), and this can give problems
    in the tests using this fixture, because they have to distinguish between these notifications and the
    ones that are to be checked during the test itself.

    Calling the cleanup_notifications_side_effects() function here will remove the AssignToEditor() mail and
    message, so that the test using this fixture can check the notifications created *during* the test without
    interferences and without knowing the side effects of the fixture or of AssignToEditor().
    """
    return _assign_article(fake_request, submitted_article, section_editor)


@pytest.fixture
def assigned_article_with_reviewer(
    fake_request: HttpRequest,
    reviewer: JCOMProfile,  # noqa: F405
    assigned_article: submission_models.Article,  # noqa: F405
    review_form: review_models.ReviewForm,
) -> Article:
    assignment = _create_review_assignment(fake_request, reviewer, assigned_article)
    return assignment.article


def _set_complete_affiliation(article: Article, country: Country) -> None:
    """Give the article a complete affiliation (institution, city, country): the corresponding author's one."""
    organization = core_models.Organization.objects.create()
    core_models.OrganizationName.objects.create(custom_label_for=organization, value="Complete Org")
    organization.locations.add(core_models.Location.objects.create(name="Trieste", country=country))
    submission_data = article.submission_data
    submission_data.affiliation = core_models.ControlledAffiliation.objects.create(organization=organization)
    submission_data.save()


def _accept_article(
    fake_request: HttpRequest,
    article: Article,
    cleanup_side_effects: bool = True,
) -> Article:
    """Accept an article."""
    article = _apply_decision(article, fake_request, ArticleWorkflow.Decisions.ACCEPT, cleanup_side_effects)
    workflow = article.articleworkflow
    # An accepted article can be moved to READY_FOR_TYPESETTER (most common case) or be left in ACCEPTED state if there
    # are issues that must be resolved before the paper is ready for tyepsetters.
    assert workflow.state in (
        ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER,
        ArticleWorkflow.ReviewStates.ACCEPTED,
    )
    return workflow.article


@pytest.fixture
def accepted_article(fake_request, assigned_article) -> Article:
    """Create and return an accepted article.

    See notes about notifications in `assigned_article`.

    Remember that accepted != ready-for-typesetter
    """
    if fake_request.user is None:
        # This can happen when this fixture is called by other fixtures
        # In this case it should be safe to assume that the editor assigned to the article is performing the acceptance
        # (which is the most common case)
        fake_request.user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    return _accept_article(fake_request, assigned_article)


def _reject_article(article: Article, fake_request: HttpRequest, cleanup_side_effects: bool = True) -> Article:
    """Reject an article."""
    article = _apply_decision(article, fake_request, ArticleWorkflow.Decisions.REJECT, cleanup_side_effects)
    workflow = article.articleworkflow
    assert workflow.state == ArticleWorkflow.ReviewStates.REJECTED
    return workflow.article


def _apply_decision(
    article: Article, fake_request: HttpRequest, decision: ArticleWorkflow.Decisions, cleanup_side_effects: bool = True
) -> Article:
    """ "Apply a generic decision to an article."""
    form_data = {
        "decision": decision,
        "decision_editor_report": "Some editor report",
        "withdraw_notice": "Some withdraw notice",
        "date_due": datetime.now() + timedelta(days=1),
    }
    assert fake_request.user is not None
    editor_decision = HandleDecision(
        workflow=article.articleworkflow,
        form_data=form_data,
        user=fake_request.user,
        request=fake_request,
    ).run()
    workflow = editor_decision.workflow
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return workflow.article


@pytest.fixture
def rejected_article(fake_request, assigned_article) -> Article:
    """Create and return a rejected article.

    See notes about notifications in `assigned_article`.
    """
    if fake_request.user is None:
        # This can happen when this fixture is called by other fixtures
        # In this case it should be safe to assume that the editor assigned to the article is performing the rejection
        # (which is the most common case)
        fake_request.user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    return _reject_article(assigned_article, fake_request)


def _under_appeal_article(
    article: Article,
    fake_request: HttpRequest,
    eo_user: Account,
    section_editor: Account,
    cleanup_side_effects: bool = True,
) -> Article:
    fake_request.user = eo_user.janeway_account

    OpenAppeal(section_editor, article, fake_request).run()
    article.articleworkflow.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.UNDER_APPEAL
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return article


@pytest.fixture
def under_appeal_article(fake_request, rejected_article, eo_user, section_editor) -> Article:
    """Return an under appeal article."""
    return _under_appeal_article(rejected_article, fake_request, eo_user, section_editor)


@pytest.fixture
def appeal_editor(create_jcom_user, roles, journal, keywords) -> JCOMProfile:  # noqa: F405
    """Return a section editor, different from `section_editor`, to be assigned on appeal."""
    user = create_jcom_user("appeal_editor")
    user.add_account_role("section-editor", journal)
    return user


@pytest.fixture
def under_appeal_article_new_editor(fake_request, rejected_article, eo_user, appeal_editor) -> Article:
    """Return an under appeal article whose appeal has been assigned to a new editor (`appeal_editor`)."""
    return _under_appeal_article(rejected_article, fake_request, eo_user, appeal_editor)


def _appeal_submitted_article(
    article: Article, fake_request: HttpRequest, cleanup_side_effects: bool = False
) -> Article:
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.UNDER_APPEAL
    author = article.correspondence_author
    fake_request.user = author

    revision = EditorRevisionRequest.objects.filter(article=article).order_by().last()
    AuthorHandleRevisionObsolete(
        revision=revision,
        form_data={},
        user=author,
        request=fake_request,
    ).run()

    article.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.EDITOR_SELECTED
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return article


@pytest.fixture
def appeal_submitted_article(fake_request: HttpRequest, under_appeal_article_new_editor: Article) -> Article:
    """Return an article whose author resubmitted after an appeal assigned to `appeal_editor`."""
    return _appeal_submitted_article(under_appeal_article_new_editor, fake_request)


def _ready_for_typesetter_article(article: Article, cleanup_side_effects: bool = True) -> Article:
    workflow = article.articleworkflow
    if workflow.state == ArticleWorkflow.ReviewStates.ACCEPTED:
        workflow = VerifyProductionRequirements(articleworkflow=workflow).run()
    assert workflow.state == ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return workflow.article


@pytest.fixture
def ready_for_typesetter_article(accepted_article: Article) -> Article:
    """Create and return an ready_for_typed article.

    See notes about notifications in `assigned_article`.
    """
    return _ready_for_typesetter_article(accepted_article)


def _assigned_to_typesetter_article(
    article: Article,
    typesetter: Account,
    fake_request: HttpRequest,
    cleanup_side_effects: bool = True,
) -> Article:
    typesetting_assignment = AssignTypesetter(article, typesetter, fake_request).run()
    workflow = typesetting_assignment.round.article.articleworkflow
    assert workflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    assert workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.NOT_TESTED
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return workflow.article


@pytest.fixture
def assigned_to_typesetter_article(
    ready_for_typesetter_article: Article,
    typesetter: Account,
    fake_request: HttpRequest,
) -> Article:
    """Create and return an article assigned to a typesetter.

    See notes about notifications in `assigned_article`.
    """
    return _assigned_to_typesetter_article(ready_for_typesetter_article, typesetter, fake_request)


def _assigned_to_typesetter_article_with_parent(
    article: Article,
    typesetter: Account,
    fake_request: HttpRequest,
    cleanup_side_effects: bool = True,
) -> Article:
    parent_article = Article.objects.create(
        title="Parent article",
        journal=article.journal,
    )
    LinkedArticle.objects.create(
        from_article=parent_article,
        to_article=article,
        relationship=LinkType.COMMENTARY,
    )

    parent_article.articleworkflow.latex_desc = "parent article desc"
    parent_article.articleworkflow.save()
    article.articleworkflow.latex_desc = "child article desc"
    article.articleworkflow.save()
    AssignTypesetter(article, typesetter, fake_request).run()
    article.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return article


@pytest.fixture
def assigned_to_typesetter_article_with_parent(
    ready_for_typesetter_article: Article,
    typesetter: Account,
    fake_request: HttpRequest,
) -> Article:
    """Create and return an article assigned to a typesetter with a parent article, both with a latex_desc."""
    return _assigned_to_typesetter_article_with_parent(ready_for_typesetter_article, typesetter, fake_request)


def _assigned_to_typesetter_article_with_files_to_typeset(
    assigned_to_typesetter_article: Article, typesetter: Account, fake_request: HttpRequest, zip_with_tex_with_query
) -> Article:
    assignment = assigned_to_typesetter_article.typesettinground_set.first().typesettingassignment
    fake_request.user = typesetter
    article_with_file = TypesettedFilesUpload(
        typesetter=typesetter,
        request=fake_request,
        assignment=assignment,
        file_to_upload=zip_with_tex_with_query(assigned_to_typesetter_article),
    ).run()
    # Don't save(): the (sync) galley generation has already updated the workflow, and our copy is older
    article_with_file.articleworkflow.refresh_from_db()
    return article_with_file


@pytest.fixture
def assigned_to_typesetter_article_with_files_to_typeset(
    assigned_to_typesetter_article: Article,
    fake_request: HttpRequest,
    typesetter: Account,
    zip_with_tex_with_query,
    mock_jcomassistant_post,
) -> Article:
    """Return an assigned to typesetter article with files to typeset."""
    return _assigned_to_typesetter_article_with_files_to_typeset(
        assigned_to_typesetter_article, typesetter, fake_request, zip_with_tex_with_query
    )


def _stage_proofing_article(
    article: Article,
    typesetter: Account,
    fake_request: HttpRequest,
    cleanup_side_effects: bool = True,
) -> Article:
    typesetting_assignment = TypesettingAssignment.objects.get(
        round=article.typesettinground_set.first(),
        typesetter=typesetter,
    )
    assert not typesetting_assignment.completed
    RequestProofs(
        assignment=typesetting_assignment,
        typesetter=typesetter,
        request=fake_request,
        workflow=article.articleworkflow,
    ).run()
    article.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.PROOFREADING
    assert typesetting_assignment.completed
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return article


@pytest.fixture
def stage_proofing_article(
    assigned_to_typesetter_article_with_files_to_typeset: Article,
    typesetter: Account,
    fake_request: HttpRequest,
) -> Article:
    """Create and return an article in proofreading."""
    return _stage_proofing_article(assigned_to_typesetter_article_with_files_to_typeset, typesetter, fake_request)


def _assigned_to_typesetter_proofs_done_article(
    article: Article,
    fake_request: HttpRequest,
    cleanup_side_effects: bool = True,
) -> Article:
    """Let the author proof-read an article.

    Assume the given article is in the PROOFREADING state.
    """
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.PROOFREADING
    old_typesetting_assignment = article.typesettinground_set.first().typesettingassignment
    author = article.correspondence_author
    # A GalleyProofing object is created when the paper is sent from the typ to the author.
    # The author can upload files and add notes.
    # Then he sends the paper back to the typ.
    author_proofs: GalleyProofing = old_typesetting_assignment.round.galleyproofing_set.first()
    author_proofs.notes = "Dear typ, please correct this and that... 🙂"
    author_proofs.save()
    AuthorSendsCorrections(
        user=author,
        old_assignment=old_typesetting_assignment,
        request=fake_request,
    ).run()
    article.refresh_from_db()
    assert article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED
    if cleanup_side_effects:
        cleanup_notifications_side_effects()
    return article


@pytest.fixture
def assigned_to_typesetter_proofs_done_article(
    stage_proofing_article: Article,
    fake_request: HttpRequest,
) -> Article:
    """Create and return an article assigned to a typesetter after the author has done some proofs.

    See notes about notifications in `assigned_article`.
    """
    return _assigned_to_typesetter_proofs_done_article(stage_proofing_article, fake_request)


def _create_generic_galleys(article: Article) -> [Galley, Galley, Galley]:
    """Create a PDF, an epub and an HTML "files" wrapped into a Galley object."""
    pdf_corefile = File.objects.create(
        mime_type="application/pdf",
        original_filename="of.pdf",
        uuid_filename="uf.pdf",
        is_galley=True,
    )
    pdf_galley = Galley.objects.create(file=pdf_corefile, label="PDF", type="pdf", article=article)

    epub_corefile = File.objects.create(
        mime_type="application/epub+zip",
        original_filename="of.epub",
        uuid_filename="uf.epub",
        is_galley=True,
    )
    epub_galley = Galley.objects.create(file=epub_corefile, label="EPUB", type="epub", article=article)

    html_corefile = File.objects.create(
        mime_type="text/html",
        original_filename="of.html",
        uuid_filename="uf.html",
        is_galley=True,
    )
    html_galley = Galley.objects.create(file=html_corefile, label="HTML", type="html", article=article)

    return (pdf_galley, epub_galley, html_galley)


def _create_rfp_article(
    article: Article,
    issue: Issue,
    user: Account,
    request: HttpRequest,
) -> Article:
    """Create an article ready for publication.

    We expect the given article to have an incomplete TypesettingAssignment
    """
    issue.articles.add(article)
    # we must reload article from db as Article.primary_issue is set by a signal triggered by
    # m2m save, and thus our in memory article object has no knowledge of that change
    article.refresh_from_db()

    # Force the article to have a section named "article" to ease pubid/doi generation
    article.section.name = "Article"
    article.section.save()
    article.section.wjssection.doi_sectioncode = "02"
    article.section.wjssection.pubid_and_tex_sectioncode = "A"
    article.section.wjssection.save()

    # Reminder: source files for the (publication) galleys are in the latest typesetting assignment, not in the
    # Article.source_files
    ta = article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
    request.user = ta.typesetter
    TypesettedFilesUpload(
        typesetter=ta.typesetter,
        request=request,
        assignment=ta,
        file_to_upload=_zip_with_tex_without_query(article),
    ).run()

    # Just a reminder: UploadFile does not complete the TA
    assert not ta.completed

    article.articleworkflow.production_flag_no_queries = True
    article.articleworkflow.production_flag_no_checks_needed = True
    article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    ta.galleys_created.set(
        # FIXME! the files on the filesystem don't exist!
        _create_generic_galleys(article=article),
    )
    article.articleworkflow.save()

    ReadyForPublication(workflow=article.articleworkflow, user=user).run()

    # Now the TA should result completed
    ta.refresh_from_db()
    assert ta.completed

    article.refresh_from_db()
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION
    article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    return article


@pytest.fixture
def rfp_article(
    assigned_to_typesetter_article_with_files_to_typeset: Article,
    fb_issue: Issue,
    fake_request: HttpRequest,
) -> Article:
    """Create an article in ready-for-publication."""
    workflow = assigned_to_typesetter_article_with_files_to_typeset.articleworkflow
    typesetter = workflow.get_latest_typesetting_assignment(only_completed=False).typesetter
    article = _create_rfp_article(
        article=assigned_to_typesetter_article_with_files_to_typeset,
        issue=fb_issue,
        user=typesetter,
        request=fake_request,
    )
    return article


@pytest.fixture(scope="session")
def http_server():
    """Run a dummy jcomassistant server for the whole test session."""
    # Port 0: the OS picks a free port, read back from `server.server.server_port`. A random port was not enough:
    # pytest-randomly seeds `random` in the same way in every xdist worker, so all workers picked the same port.
    server = ThreadedHTTPServer("localhost", 0)
    server.start()
    yield server
    server.stop()


@pytest.fixture
def submitted_workflow(
    journal: Journal,
    create_submitted_articles: Callable,
) -> ArticleWorkflow:
    article = create_submitted_articles(journal, count=1)[0]
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.SUBMITTED
    article.articleworkflow.save()
    return article.articleworkflow


@pytest.fixture
def review_form(journal: Journal) -> review_models.ReviewForm:
    current_setting = setting_handler.get_setting(
        "general",
        "default_review_form",
        journal,
    ).value
    if current_setting:
        return review_models.ReviewForm.objects.get(pk=current_setting)
    else:
        review_form = review_models.ReviewForm.objects.create(
            name="A Form",
            intro="i",
            thanks="t",
            journal=journal,
        )

        review_form_element, __ = review_models.ReviewFormElement.objects.get_or_create(
            name="Review",
            kind="text",
            order=1,
            required=True,
        )
        review_form.elements.add(review_form_element)
        setting_handler.save_setting(
            "general",
            "default_review_form",
            journal,
            review_form_element.pk,
        )
        return review_form


@pytest.fixture
def review_assignment_invited_user(
    fake_request: HttpRequest,
    invited_user: JCOMProfile,  # noqa: F405
    assigned_article: submission_models.Article,  # noqa: F405
    review_form: review_models.ReviewForm,
) -> WorkflowReviewAssignment:
    """Create an review assignment for an invited (non active / confirmed) user."""
    return _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=invited_user,
        assigned_article=assigned_article,
    )


@pytest.fixture
def review_assignment(
    fake_request: HttpRequest,
    reviewer: JCOMProfile,  # noqa: F405
    assigned_article: submission_models.Article,  # noqa: F405
    review_form: review_models.ReviewForm,
) -> WorkflowReviewAssignment:
    """Create an review assignment for reviewer users."""
    return _create_review_assignment(
        fake_request=fake_request,
        reviewer_user=reviewer,
        assigned_article=assigned_article,
    )


@pytest.fixture
def submitted_review_assignment(
    review_assignment: WorkflowReviewAssignment,
    fake_request: HttpRequest,
) -> WorkflowReviewAssignment:
    """Create a submitted review assignment for reviewer users."""
    return _submit_review(review_assignment=review_assignment, fake_request=fake_request)


@pytest.fixture
def with_no_hooks_for_on_article_workflow_submitted():
    """Disable ReviewEvent.ON_ARTICLEWORKFLOW_SUBMITTED hook to skip chained events."""
    old_setting = events_logic.Events._hooks[ReviewEvent.ON_ARTICLEWORKFLOW_SUBMITTED]
    events_logic.Events._hooks[ReviewEvent.ON_ARTICLEWORKFLOW_SUBMITTED] = []
    yield
    events_logic.Events._hooks[ReviewEvent.ON_ARTICLEWORKFLOW_SUBMITTED] = old_setting


@pytest.fixture
def cleanup_test_files_from_folder_files(settings):
    """Remove all files with extension .santaveronica from src/files."""
    yield
    for f in glob.glob(f"{settings.BASE_DIR}/files/**/*{TEST_FILES_EXTENSION}", recursive=True):
        os.unlink(f)


@pytest.fixture
def cleanup_own_article_files(settings):
    """
    Remove the article files the test wrote, current and replaced versions.

    Unlike :py:func:`cleanup_test_files_from_folder_files`, it removes only the files recorded in the test's own
    database, so tests running in parallel do not delete each other's files.
    """
    yield
    paths = set()
    for file in core_models.File.objects.exclude(article_id=None):
        paths.add(file.self_article_path())
        paths.update(
            os.path.join(os.path.dirname(file.self_article_path()), old.uuid_filename)  # noqa: PTH118, PTH120
            for old in file.history.all()
        )
    for path in paths:
        if os.path.exists(path):  # noqa: PTH110
            os.unlink(path)  # noqa: PTH108


@pytest.fixture
def create_set_of_articles_with_assignments(
    fake_request: HttpRequest,
    eo_user: Account,
    journal: journal_models.Journal,  # noqa
    main_director: Account,
    review_settings,
    coauthors_setting,
):
    """
    Create a set of articles with assignments using scenario_review command.

    It's a bit heavy in terms of time of execution but it's the most reliable way to have a significant data set
    for testing the managers and the queries.
    """
    # TODO: Using scenario_review has two drawbacks:
    #  - it's slow
    #  - it ties the tests to a command meant more for local develoment than test purposes
    #  In the future we must evaluate if it's possible to replace this fixture with a more targeted one.
    #  For now it's too much work for little benefit and we must handle other tasks.
    call_command("scenario_review")


@pytest.fixture
def editor_revision(assigned_article: Article, fake_request: HttpRequest) -> EditorRevisionRequest:
    """Return the revision of the article that is in the editor's hands."""
    decision = HandleDecision(
        workflow=assigned_article.articleworkflow,
        form_data={
            "decision": ArticleWorkflow.Decisions.MAJOR_REVISION,
            "decision_editor_report": "skip",
            "date_due": timezone.localtime(timezone.now()).date(),
            "withdraw_notice": "automatic",
        },
        user=WjsEditorAssignment.objects.get_current(assigned_article).editor,
        request=fake_request,
    ).run()
    revision_request = decision.review_round.editorrevisionrequest_set.first()
    file_obj = File.objects.create(original_filename=f"JCOM_0101_2022_R0{assigned_article.pk}_new.pdf")
    assigned_article.manuscript_files.set([file_obj])
    file_obj = File.objects.create(original_filename=f"JCOM_0101_2022_R0{assigned_article.pk}_new.png")
    assigned_article.data_figure_files.set([file_obj])
    file_obj = File.objects.create(original_filename=f"JCOM_0101_2022_R0{assigned_article.pk}_new.txt")
    assigned_article.supplementary_files.set([SupplementaryFile.objects.create(file=file_obj)])
    return revision_request


def _create_supplementary_files(
    article: Article,
    author: Account,
    n: int = 1,
):
    """Nomen Omen."""
    for i in range(n):
        # TODO: conftest fixture
        supplementary_dj = DjangoFile(BytesIO(b"ciao"), f"ESM_file_{i}.txt")
        supplementary_file = files.save_file_to_article(
            supplementary_dj,
            article,
            author,
        )
        supplementary_file.label = "ESM LABEL"
        supplementary_file.description = "Supplementary file description"
        supplementary_file.save()
        supp_file = core_models.SupplementaryFile.objects.create(file=supplementary_file)
        article.supplementary_files.add(supp_file)
    return supp_file


# Could have added this in the method above but supplementary files are handled slightly different. Could RFC this.
def _create_article_files(
    article: Article,
    author: Account,
    n: int = 1,
):
    """Nomen Omen."""
    file_types = {
        "manuscript_files": b"manuscript content",
        "data_figure_files": b"data figure content",
        "source_files": b"source content",
    }

    for file_category, file_content_bytes in file_types.items():
        for i in range(n):
            file_name = f"{file_category[:-1]}_{i}.txt"
            file_data = BytesIO(file_content_bytes)
            django_file = DjangoFile(file_data, file_name)

            file_instance = files.save_file_to_article(
                django_file,
                article,
                author,
            )
            getattr(article, file_category).add(file_instance)


def _create_galleyproofing_proofed_files(
    article: Article,
    author: Account,
    proofing_assignment: GalleyProofing,
    n: int = 1,
):
    """Nomen Omen."""

    for i in range(n):
        for file_type in ["PDF", "epub", "html"]:
            galley_dj = DjangoFile(BytesIO(b"ciao"), f"Galley_{i}.{file_type}")
            galley_file = files.save_file_to_article(
                galley_dj,
                article,
                author,
            )
            galley_file.label = f"{file_type}"
            galley_file.description = f"{file_type} galley description"
            galley_file.save()
            galley = core_models.Galley.objects.create(
                file=galley_file,
                article=article,
            )
            proofing_assignment.proofed_files.add(galley)

            if file_type == "html":
                article.render_galley = galley
                article.save()


@pytest.fixture
def mock_jcomassistant_post():
    """Fixture to mock requests.post for JcomAssistantClient."""
    import requests

    response = requests.models.Response()
    response.status_code = 200
    response._content = create_mock_zip().getvalue()

    with mock.patch.object(requests, "post", return_value=response) as mocked_requests__post:
        yield mocked_requests__post


@pytest.fixture
def jcom_automatic_preamble(journal: journal_models.Journal):  # noqa
    """Create an automatic preamble for JCOM."""
    preamble_text = """
    {% load wjs_tags wjs_tex %}
    {% with article.title as title %}
    {% with article.date_accepted|date:"Y-m-d" as date_accepted %}
    {% with journal.code as journal %}
    {% with article.section.wjssection.pubid_and_tex_sectioncode as type_code %}
    {% with article.articleworkflow.latex_desc as latex_desc %}
    {% with article|article_parent as parent_article %}
    {% with parent_article.articleworkflow.latex_desc as latex_desc_parent %}
    {% with article.primary_issue.issueparameters.latex_fragment as latex_desc_issue %}
    \\article{{{ title }}}
    \\accepted{{{ date_accepted }}}
    \\journal{{{ journal }}}
    \\doc_type{{{ type_code }}}
    \\latex_desc{{{ latex_desc }}}
    \\latex_desc_parent{{{ latex_desc_parent }}}
    \\subheader{{{ latex_desc_issue }}}
    {% endwith %}
    {% endwith %}
    {% endwith %}
    {% endwith %}
    {% endwith %}
    {% endwith %}
    {% endwith %}
    {% endwith %}

    %% Filled-in during publication:
    \\published{???} %% (jcom2, v.2.7-)
    \\history{pub}{???} %% (jsty3, v.3.0 and jcom2, v.2.8+ )
    \\publicationyear{xxxx}
    \\publicationvolume{xx}
    \\publicationissue{xx}
    \\publicationnum{xx}
    \\doiInfo{doi}{xxxxxxx}

    """
    automatic_preamble = LatexPreamble.objects.create(
        journal=journal,
        preamble=preamble_text,
    )
    yield automatic_preamble.preamble


def _zip_with_tex_with_query(article: Article) -> SimpleUploadedFile:
    """Create a zip archive containing a .tex file with a query."""
    with open(Path(__file__).parent / "files" / "source.tex", "rb") as source:
        tex_content = source.read()
    tex_content = tex_content.replace(
        rb"\begin{document}",
        rb"""\query{This is a sample query in the document}
\proofs  % This macro triggers the "proof" behavior
\begin{document}""",
    )
    file_obj = io.BytesIO()
    with zipfile.ZipFile(file_obj, mode="w", compression=zipfile.ZIP_DEFLATED) as zipf:
        zipf.writestr(guess_typesetted_texfile_name(article), tex_content)

    file_obj.seek(0)
    return SimpleUploadedFile("source_tex_file.zip", file_obj.getvalue(), content_type="application/zip")


def _zip_with_tex_without_query(article: Article) -> SimpleUploadedFile:
    """Create a zip archive containing a .tex file without any query."""
    with open(Path(__file__).parent / "files" / "source.tex", "rb") as source:
        tex_content = source.read()
    tex_content = tex_content.replace(
        rb"\begin{document}",
        rb"""\newcommand\noproofs[1]{\relax}
\noproofs{This is not a sample query in the document}
\query{This macro is ignored if the macro proofs is not active}
\begin{document}""",
    )
    file_obj = io.BytesIO()
    with zipfile.ZipFile(file_obj, mode="w", compression=zipfile.ZIP_DEFLATED) as zipf:
        zipf.writestr(guess_typesetted_texfile_name(article), tex_content)

    file_obj.seek(0)
    return SimpleUploadedFile("source_tex_file.zip", file_obj.getvalue(), content_type="application/zip")


@pytest.fixture
def zip_with_tex_with_query() -> Callable:
    return _zip_with_tex_with_query


@pytest.fixture
def zip_with_tex_without_query() -> Callable:
    return _zip_with_tex_without_query


@pytest.fixture
def create_note() -> Callable[[Account, Article, str, str], Message]:
    """Return a function to create a personal note."""

    def _create_note(
        actor: Account,
        target: Article,
        subject: str,
        body: str,
    ) -> Message:
        article_type = ContentType.objects.get_for_model(target)
        message = Message.objects.create(
            actor=actor,
            content_type=article_type,
            object_id=target.pk,
            message_type=Message.MessageTypes.NOTE,
            subject=subject,
            body=body,
        )
        message.recipients.add(actor)
        return message

    return _create_note


@pytest.fixture
def create_user_message() -> Callable[[Account, Article, str, str, list[Account], Message.MessageTypes], Message]:
    """Return a function to create a user message."""

    def _create_message(
        actor: Account,
        target: Article,
        subject: str,
        body: str,
        recipients: list[Account],
        message_type: Message.MessageTypes = Message.MessageTypes.USER,
    ) -> Message:
        article_type = ContentType.objects.get_for_model(target)
        message = Message.objects.create(
            actor=actor,
            content_type=article_type,
            object_id=target.pk,
            message_type=message_type,
            subject=subject,
            body=body,
        )
        message.recipients.set(recipients)
        return message

    return _create_message


def _jump_article_to_rfp(article: Article, typesetter: Account, request: HttpRequest) -> Article:
    """Quickly (?) bring a pristine paper into ready-for-publication state."""
    article.articleworkflow.state = ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
    ta: TypesettingAssignment = AssignTypesetter(article, typesetter, request).run()
    assert ta.typesetter == typesetter
    article.refresh_from_db()

    # Upload typesetted source files
    request.user = typesetter
    TypesettedFilesUpload(
        typesetter=typesetter,
        request=request,
        assignment=ta,
        file_to_upload=_zip_with_tex_without_query(article),
    ).run()

    # TODO: generate TA galleys
    article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
    article.articleworkflow.production_flag_no_checks_needed = True
    article.articleworkflow.production_flag_no_queries = True
    article.articleworkflow.save()

    ReadyForPublication(article.articleworkflow, typesetter).run()
    article.refresh_from_db()
    return article


@pytest.fixture
def generate_image(width=1, height=1, color=(250, 0, 0)):
    image = Image.new("RGB", (width, height), color)
    image_io = BytesIO()
    image.save(image_io, format="JPEG")
    image_content = ContentFile(image_io.getvalue(), "generated_image.jpg")

    return image_content


@pytest.fixture
def country() -> Country:
    """Create a country. Useful in profile-editing pages."""
    return Country.objects.create(code="IT", name="Italy")


def _doi_identifier(article: Article) -> Identifier:
    return Identifier.objects.create(
        article=article,
        id_type="doi",
        identifier="random-doi-stuff",
    )


@pytest.fixture
def doi_identifier() -> Callable:
    """Return a function that can be used to create the DOI of an article."""
    return _doi_identifier


@pytest.fixture
def review_sections(journal: Journal, section_factory: Callable) -> list[Section]:
    """
    Create and return review sections in JCOM.

    We need these two section to exist in JCOM, because of the way that the publicationid-eid is computed
    """
    sections = []
    if journal.code == "JCOM":
        sections.extend(
            (
                section_factory(name="Conference Review", journal=journal),  # noqa: F405
                section_factory(name="Book Review", journal=journal),  # noqa: F405
            ),
        )
    return sections


@pytest.fixture
def two_workflows(journal: Journal, create_submitted_articles: Callable) -> tuple[ArticleWorkflow, ArticleWorkflow]:
    """Return two workflows of submitted articles (used by the "Action Required" filter tests)."""
    articles = create_submitted_articles(journal, count=2)
    return articles[0].articleworkflow, articles[1].articleworkflow


@pytest.fixture
def in_review_workflows(
    two_workflows: tuple[ArticleWorkflow, ArticleWorkflow]
) -> tuple[ArticleWorkflow, ArticleWorkflow]:
    """Return the two workflows, both in a state shown by the EO "Pending" list."""
    for workflow in two_workflows:
        workflow.state = ArticleWorkflow.ReviewStates.EDITOR_SELECTED
        workflow.save()
    return two_workflows


@pytest.fixture
def three_in_review(journal: Journal, create_submitted_articles: Callable) -> list[ArticleWorkflow]:
    """Return three workflows shown by the EO "Pending" list, the first one being the oldest."""
    workflows = []
    for days, article in zip((30, 20, 10), create_submitted_articles(journal, count=3)):
        article.title = f"Paper submitted {days} days ago"
        article.date_submitted = timezone.now() - timedelta(days=days)
        article.save()
        workflow = article.articleworkflow
        workflow.state = ArticleWorkflow.ReviewStates.EDITOR_SELECTED
        workflow.save()
        workflows.append(workflow)
    return workflows


@pytest.fixture
def ac_user(create_jcom_user: Callable) -> Account:
    """Return a user, with no EO role, whose attention conditions the tests look at."""
    return create_jcom_user("ac_editor").janeway_account


@pytest.fixture
def eo_human(create_jcom_user: Callable, eo_group: Group, journal: Journal) -> Account:
    """Return an EO person (a member of the EO group, enrolled in the journal) with no workload on it."""
    eo = create_jcom_user("eo_human")
    eo.groups.add(eo_group)
    eo.add_account_role(constants.SECTION_EDITOR_ROLE, journal)
    return eo.janeway_account


@pytest.fixture
def user_for_role(create_jcom_user: Callable, eo_group: Group, journal: Journal) -> Callable[[str], Account]:
    """Return a function that creates a user with the given role (an EO person for "eo", with no workload)."""

    def _create(role: str) -> Account:
        user = create_jcom_user(role)
        if role == "eo":
            user.groups.add(eo_group)
        else:
            user.add_account_role(role, journal)
        return user.janeway_account

    return _create


@pytest.fixture
def jquant_code() -> Iterator[Callable[[Article], Journal]]:
    """
    Return a function that gives the article's journal a mixed-case code, as JQuant has (wjs/specs#3536).

    The test journal code ("JCOM") is already uppercase, so it cannot tell apart the journal code from its
    uppercase version used in the typesetting filenames.
    """

    def _rename(article: Article) -> Journal:
        journal = article.journal
        old_prefix = f"/{journal.code}/"
        journal.code = "JQuant"
        journal.save()
        # Janeway routes journals by path: keep reverse() pointing to the renamed journal
        if get_script_prefix() == old_prefix:
            set_script_prefix(f"/{journal.code}/")
        return journal

    script_prefix = get_script_prefix()
    yield _rename
    set_script_prefix(script_prefix)
