"""Tests for the editor and reviewer report pages of the advanced admin, and the logic they use."""

import pytest
from core.files import save_file_to_article
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from review.models import ReviewRound
from wjs.advanced_admin.admin import file_open_url

from wjs.jcom_profile.models import JCOMProfile

from ..advanced_admin.admin import render_file_row
from ..logic import HandleDecision, SetReviewFileSharedWithAuthor
from ..models import (
    ArticleWorkflow,
    EditorDecision,
    Message,
    PermissionAssignment,
    WjsEditorAssignment,
    WorkflowReviewAssignment,
)
from .conftest import TEST_FILES_EXTENSION


@pytest.fixture
def review_with_file(submitted_review_assignment, cleanup_own_article_files):
    """Return a completed review with an attachment."""
    assignment = WorkflowReviewAssignment.objects.get(pk=submitted_review_assignment.pk)
    upload = SimpleUploadedFile(f"notes{TEST_FILES_EXTENSION}", b"notes")
    assignment.review_file = save_file_to_article(upload, assignment.article, assignment.reviewer, label="Notes")
    assignment.save()
    return assignment


def _shareable(assignment, review_round=None):
    return WorkflowReviewAssignment.objects.shareable_files(
        assignment.article, review_round or assignment.review_round
    )


def _author_permissions(assignment):
    return PermissionAssignment.objects.filter(
        user=assignment.article.correspondence_author,
        content_type=ContentType.objects.get_for_model(WorkflowReviewAssignment),
        object_id=assignment.pk,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "shared,secondary",
    [
        (True, PermissionAssignment.BinaryPermissionType.ALL),
        (False, PermissionAssignment.BinaryPermissionType.DENY),
    ],
    ids=["yes", "no"],
)
def test_set_review_file_shared_with_author(shared, secondary, submitted_review_assignment):
    """The review's flag and the author's permission follow the choice, with a single permission row."""
    assignment = WorkflowReviewAssignment.objects.get(pk=submitted_review_assignment.pk)

    SetReviewFileSharedWithAuthor(assignment=assignment, shared=shared).run()
    SetReviewFileSharedWithAuthor(assignment=assignment, shared=shared).run()

    assignment.refresh_from_db()
    assert assignment.shared_report is shared, "shared_report must follow the choice"
    permissions = _author_permissions(assignment)
    assert permissions.count() == 1, "running twice must keep a single permission row"
    assert permissions.get().permission_secondary == secondary, "the author's file permission must follow"


@pytest.mark.django_db
def test_decision_shares_review_file(submitted_review_assignment, fake_request):
    """The editor decision still shares the reviewer's attachment chosen by the editor."""
    article = submitted_review_assignment.article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    fake_request.user = editor

    HandleDecision(
        workflow=article.articleworkflow,
        form_data={
            "decision": ArticleWorkflow.Decisions.MAJOR_REVISION,
            "decision_editor_report": "report",
            "date_due": timezone.localtime(timezone.now()).date(),
            "withdraw_notice": "automatic",
            "send_review_file": [(str(submitted_review_assignment.pk), "yes")],
        },
        user=editor,
        request=fake_request,
    ).run()

    assignment = WorkflowReviewAssignment.objects.get(pk=submitted_review_assignment.pk)
    assert assignment.shared_report, "the decision must share the chosen attachment"
    assert _author_permissions(assignment).get().permission_secondary == PermissionAssignment.BinaryPermissionType.ALL


@pytest.mark.django_db
def test_shareable_files_only_completed_with_file(review_with_file):
    """Only completed, not withdrawn reviews of the round with an attachment can be shared."""
    assert review_with_file in _shareable(review_with_file), "a completed review with a file must be listed"
    other_round = ReviewRound.objects.create(article=review_with_file.article, round_number=99)
    assert review_with_file not in _shareable(review_with_file, other_round), "other rounds must not be listed"

    review_with_file.decision = "withdrawn"
    review_with_file.save()
    assert review_with_file not in _shareable(review_with_file), "a withdrawn review must not be listed"

    review_with_file.decision = ""
    review_with_file.is_complete = False
    review_with_file.save()
    assert review_with_file not in _shareable(review_with_file), "a pending review must not be listed"

    review_with_file.is_complete = True
    review_with_file.review_file = None
    review_with_file.save()
    assert review_with_file not in _shareable(review_with_file), "a review without a file must not be listed"


@pytest.mark.django_db
def test_is_file_shared_with_author(review_with_file):
    """The author sees the file only when the flag and the permission both allow it."""
    assert not review_with_file.is_file_shared_with_author(), "a file is not shared by default"

    review_with_file.shared_report = True
    review_with_file.save()
    assert not review_with_file.is_file_shared_with_author(), "the flag alone does not share the file"

    SetReviewFileSharedWithAuthor(assignment=review_with_file, shared=True).run()
    assert review_with_file.is_file_shared_with_author(), "the file must be shared after sharing it"

    SetReviewFileSharedWithAuthor(assignment=review_with_file, shared=False).run()
    assert not review_with_file.is_file_shared_with_author(), "the file must not be shared after unsharing it"


@pytest.mark.django_db
def test_render_file_row_escapes_and_links(review_with_file):
    """The row shows filename and site name escaped, and links to open and edit the file."""
    file = review_with_file.review_file
    file.original_filename = "<b>notes</b>.pdf"

    html = str(render_file_row(file, "<i>Notes</i>"))

    assert "&lt;b&gt;notes&lt;/b&gt;.pdf" in html, "the filename must be escaped"
    assert "&lt;i&gt;Notes&lt;/i&gt;" in html, "the site name must be escaped"
    assert file_open_url(file) in html, "the row must link to the file"
    edit_url = reverse("admin:core_file_change", args=[file.pk], current_app="advanced_admin")
    assert edit_url in html, "the row must link to the File page"


@pytest.mark.django_db
def test_render_file_row_site_name_is_filename(review_with_file):
    """When the site shows the filename, the row shows it once, with no separate filename line."""
    file = review_with_file.review_file

    html = str(render_file_row(file, file.original_filename))

    assert html.count(file.original_filename) == 1, "the filename must be shown once"
    assert "File:" not in html, "no separate filename line when the site shows the filename"


def test_render_file_row_without_file():
    """A missing file is shown as a dash."""
    assert str(render_file_row(None, "anything")) == "-", "a missing file must be shown as a dash"


def _report_url(assignment):
    return reverse(
        "admin:wjs_review_workflowreviewassignmentproxy_change", args=[assignment.pk], current_app="advanced_admin"
    )


@pytest.fixture
def review_with_tex_pdf(review_with_file):
    """Give the review a PDF generated from LaTeX too."""
    upload = SimpleUploadedFile(f"report{TEST_FILES_EXTENSION}", b"pdf")
    review_with_file.tex_report_pdf = save_file_to_article(
        upload, review_with_file.article, review_with_file.reviewer, label="Reviewer report PDF"
    )
    review_with_file.report_form_answers = {"author_review": "Good paper", "author_file_title": "Extra notes"}
    review_with_file.save()
    return review_with_file


@pytest.mark.django_db
def test_attachment_title_saved(review_with_tex_pdf, admin, client):
    """The attachment title is saved into the report answers, leaving the report text alone."""
    client.force_login(admin)

    response = client.post(
        _report_url(review_with_tex_pdf), {"author_file_title": "Extra tables", "reviewer_report": "Good paper"}
    )

    assert response.status_code == 302, f"expected a redirect after save, got {response.status_code}"
    review_with_tex_pdf.refresh_from_db()
    answers = review_with_tex_pdf.report_form_answers
    assert answers["author_file_title"] == "Extra tables", "the attachment title must be saved"
    assert answers["author_review"] == "Good paper", "the report text must not change"


@pytest.mark.django_db
def test_attachment_title_initial(review_with_tex_pdf, admin, client):
    """The form shows the stored attachment title."""
    client.force_login(admin)

    form = client.get(_report_url(review_with_tex_pdf)).context["adminform"].form

    assert form["author_file_title"].value() == "Extra notes", "the stored attachment title must be shown"


@pytest.mark.django_db
def test_reviewer_report_page_shows_site_names(review_with_tex_pdf, admin, client):
    """The page shows each file with the name the site shows and links to open it."""
    client.force_login(admin)

    html = client.get(_report_url(review_with_tex_pdf)).content.decode()

    assert "Read the review (PDF From LaTeX)" in html, "the LaTeX PDF's site name must be shown"
    assert "file label not used" in html, "the page must say the LaTeX PDF's label is not used"
    assert "Notes" in html, "the attachment's label (article page name) must be shown"
    assert file_open_url(review_with_tex_pdf.tex_report_pdf) in html, "the LaTeX PDF must have an open link"
    assert file_open_url(review_with_tex_pdf.review_file) in html, "the attachment must have an open link"
    assert "on the site" not in html, "each file must have a single row, not a separate site-name row"


@pytest.mark.django_db
def test_reviewer_report_page_without_files_keeps_selects(review_with_file, admin, client):
    """Without files, the page keeps the file selects so a file can be attached."""
    review_with_file.review_file = None
    review_with_file.save()
    client.force_login(admin)

    form = client.get(_report_url(review_with_file)).context["adminform"].form

    assert "review_file" in form.fields, "the attachment select must be shown without an attachment"
    assert "tex_report_pdf" in form.fields, "the LaTeX PDF select must be shown without a LaTeX PDF"


def _decision_url(decision):
    return reverse("admin:wjs_review_editordecisionproxy_change", args=[decision.pk], current_app="advanced_admin")


def _toggle(assignment):
    return f"shared_with_author_{assignment.pk}"


@pytest.fixture
def decision(review_with_file, fake_request):
    """Return the editor decision of the review's round, with an editor report PDF and nothing shared."""
    article = review_with_file.article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    fake_request.user = editor
    HandleDecision(
        workflow=article.articleworkflow,
        form_data={
            "decision": ArticleWorkflow.Decisions.MAJOR_REVISION,
            "decision_editor_report": "report",
            "date_due": timezone.localtime(timezone.now()).date(),
            "withdraw_notice": "automatic",
        },
        user=editor,
        request=fake_request,
    ).run()
    editor_decision = EditorDecision.objects.get(
        workflow=article.articleworkflow, review_round=review_with_file.review_round
    )
    upload = SimpleUploadedFile(f"editor{TEST_FILES_EXTENSION}", b"pdf")
    editor_decision.decision_editor_report_pdf = save_file_to_article(upload, article, editor, label="Editor PDF")
    editor_decision.save()
    return editor_decision


def _post_decision(client, decision, **toggles):
    data = {"decision_editor_report": decision.decision_editor_report, **toggles}
    return client.post(_decision_url(decision), data)


@pytest.mark.django_db
def test_attachments_list_only_completed_with_file(decision, review_with_file, admin, client):
    """The page offers a toggle only for the round's completed reviews with an attachment."""
    client.force_login(admin)

    form = client.get(_decision_url(decision)).context["adminform"].form
    assert _toggle(review_with_file) in form.fields, "a completed review with a file must have a toggle"
    assert form[_toggle(review_with_file)].value() == "no", "the file is not shared yet"

    review_with_file.review_file = None
    review_with_file.save()
    form = client.get(_decision_url(decision)).context["adminform"].form
    assert _toggle(review_with_file) not in form.fields, "a review without a file must have no toggle"


@pytest.mark.django_db
def test_attachment_row_links_to_open_and_edit(decision, review_with_file, admin, client):
    """Each reviewer attachment row links to open the file and to its File page."""
    client.force_login(admin)

    html = client.get(_decision_url(decision)).content.decode()
    edit_url = reverse("admin:core_file_change", args=[review_with_file.review_file.pk], current_app="advanced_admin")
    assert file_open_url(review_with_file.review_file) in html, "the row must link to open the attachment"
    assert edit_url in html, "the row must link to the attachment's File page"


@pytest.mark.django_db
def test_toggle_shares_file(decision, review_with_file, admin, client):
    """Saving yes shares the file with the author, saving no stops sharing it."""
    client.force_login(admin)

    response = _post_decision(client, decision, **{_toggle(review_with_file): "yes"})
    assert response.status_code == 302, f"expected a redirect after save, got {response.status_code}"
    review_with_file.refresh_from_db()
    assert review_with_file.is_file_shared_with_author(), "the file must be shared"

    _post_decision(client, decision, **{_toggle(review_with_file): "no"})
    review_with_file.refresh_from_db()
    assert not review_with_file.is_file_shared_with_author(), "the file must not be shared any more"


@pytest.mark.django_db
def test_untouched_toggle_writes_nothing(decision, review_with_file, admin, client):
    """Saving the page without changing the toggle creates no permission for the author."""
    client.force_login(admin)
    permissions = _author_permissions(review_with_file).count()

    _post_decision(client, decision, **{_toggle(review_with_file): "no"})

    assert _author_permissions(review_with_file).count() == permissions, "an untouched toggle must write nothing"


@pytest.mark.django_db
def test_toggle_is_silent(decision, review_with_file, admin, client):
    """Sharing a file from the advanced admin sends no message."""
    client.force_login(admin)
    messages = Message.objects.count()

    _post_decision(client, decision, **{_toggle(review_with_file): "yes"})

    assert Message.objects.count() == messages, "the toggle must not create messages"


@pytest.mark.django_db
def test_editor_report_page_shows_pdf_site_name(decision, admin, client):
    """The page shows the editor report PDF with its site name and a link to open it."""
    client.force_login(admin)

    html = client.get(_decision_url(decision)).content.decode()

    assert "Editor PDF" in html, "the PDF's label (its name on the site) must be shown"
    assert file_open_url(decision.decision_editor_report_pdf) in html, "the PDF must have an open link"
    assert "on the site" not in html, "the PDF must have a single row, not a separate site-name row"


@pytest.mark.django_db
def test_editor_report_page_view_only(decision, client):
    """A staff user who can only view editor reports gets the page, without the attachment toggles."""
    viewer = JCOMProfile.objects.create(
        username="viewer", email="viewer@example.com", is_active=True, is_staff=True, gdpr_checkbox=True
    )
    viewer.user_permissions.add(Permission.objects.get(codename="view_editordecisionproxy"))
    client.force_login(viewer)

    response = client.get(_decision_url(decision))

    assert response.status_code == 200, f"a view-only user must get the page, got {response.status_code}"
