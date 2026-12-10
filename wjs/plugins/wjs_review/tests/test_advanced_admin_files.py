"""Tests for the File page of the advanced admin (wjs-themes ``FileAdmin``), which has no test suite of its own."""

import os

import pytest
from core.files import save_file_to_article
from core.models import File
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from wjs.advanced_admin.admin import FileProxy, file_open_url

from wjs.jcom_profile.models import JCOMProfile

from .conftest import TEST_FILES_EXTENSION

OLD_CONTENT = b"OLD"
NEW_CONTENT = b"NEW"


FILE_PAGES = [
    pytest.param(FileProxy, id="files-page"),
    pytest.param(File, id="report-file-page"),
]


def _admin_url(model, name, *args):
    opts = model._meta
    return reverse(f"admin:{opts.app_label}_{opts.model_name}_{name}", args=args, current_app="advanced_admin")


def _form_data(file, **overrides):
    """Return the change form data with the file's current values, overridden by ``overrides``."""
    data = {
        "original_filename": file.original_filename,
        "description": file.description or "",
        "owner": file.owner.pk if file.owner else "",
        "mime_type": file.mime_type or "",
        "uuid_filename": file.uuid_filename,
        "privacy": file.privacy,
        "label": file.label or "",
    }
    data.update(overrides)
    return data


def _read(file):
    with open(file.self_article_path(), "rb") as handle:
        return handle.read()


@pytest.fixture
def article_file(article, admin, cleanup_own_article_files):
    """Return a file of the article, with known content and label."""
    upload = SimpleUploadedFile(f"old{TEST_FILES_EXTENSION}", OLD_CONTENT)
    return save_file_to_article(upload, article, admin, label="Old label")


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_replace_file_serves_new_content(model, article_file, admin, client):
    """
    Uploading a new file replaces the content, the filename and keeps the old version in the history.

    The report pages link to the ``core.File`` page of the advanced admin, the menu to the ``FileProxy`` one.
    """
    old_uuid = article_file.uuid_filename
    client.force_login(admin)
    upload = SimpleUploadedFile(f"new{TEST_FILES_EXTENSION}", NEW_CONTENT)

    response = client.post(_admin_url(model, "change", article_file.pk), _form_data(article_file, file_upload=upload))

    assert response.status_code == 302, f"expected a redirect after save, got {response.status_code}"
    article_file.refresh_from_db()
    assert article_file.uuid_filename != old_uuid, "the file must be stored under a new name"
    assert article_file.original_filename == f"new{TEST_FILES_EXTENSION}", "the filename must follow the upload"
    assert _read(article_file) == NEW_CONTENT, "the stored file must have the new content"
    assert article_file.history.count() == 1, "the old version must be kept in the history"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_replace_with_other_extension(model, article_file, admin, client):
    """A file with another extension can replace the current one: name and MIME type follow the new file."""
    client.force_login(admin)
    upload = SimpleUploadedFile("new.pdf", b"%PDF-1.4 new")

    client.post(_admin_url(model, "change", article_file.pk), _form_data(article_file, file_upload=upload))

    article_file.refresh_from_db()
    assert article_file.uuid_filename.endswith(".pdf"), "the stored name must use the new extension"
    assert article_file.original_filename == "new.pdf", "the filename must follow the upload"
    assert article_file.mime_type == "application/pdf", "the MIME type must follow the new file"
    assert _read(article_file) == b"%PDF-1.4 new", "the stored file must have the new content"


@pytest.mark.django_db
def test_add_file_from_report_page(article, admin, client, cleanup_own_article_files):
    """Adding a file from a report page (``?article=``) still writes it into the article's folder."""
    client.force_login(admin)
    upload = SimpleUploadedFile(f"added{TEST_FILES_EXTENSION}", NEW_CONTENT)
    data = {
        "original_filename": f"added{TEST_FILES_EXTENSION}",
        "description": "",
        "owner": admin.pk,
        "privacy": "owner",
        "label": "Added",
        "file_upload": upload,
    }

    response = client.post(f"{_admin_url(File, 'add')}?article={article.pk}", data)

    assert response.status_code == 302, f"expected a redirect after save, got {response.status_code}"
    added = File.objects.get(original_filename=f"added{TEST_FILES_EXTENSION}")
    assert added.article_id == article.pk, "the new file must belong to the article"
    assert _read(added) == NEW_CONTENT, "the new file must be written to disk"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_label_is_saved(model, article_file, admin, client):
    """The label is saved without uploading a new file."""
    client.force_login(admin)

    response = client.post(_admin_url(model, "change", article_file.pk), _form_data(article_file, label="Notes"))

    assert response.status_code == 302, f"expected a redirect after save, got {response.status_code}"
    article_file.refresh_from_db()
    assert article_file.label == "Notes", "the label must be saved"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_blank_label_saved_as_none(model, article_file, admin, client):
    """A blank label is stored as None, so the site falls back to the filename."""
    client.force_login(admin)

    client.post(_admin_url(model, "change", article_file.pk), _form_data(article_file, label=""))

    article_file.refresh_from_db()
    assert article_file.label is None, "a blank label must be stored as None"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_change_without_upload_keeps_file(model, article_file, admin, client):
    """Changing only the description keeps the stored file and adds no history."""
    old_uuid = article_file.uuid_filename
    client.force_login(admin)

    client.post(_admin_url(model, "change", article_file.pk), _form_data(article_file, description="Checked"))

    article_file.refresh_from_db()
    assert article_file.description == "Checked", "the description must be saved"
    assert article_file.uuid_filename == old_uuid, "the stored file must not change"
    assert _read(article_file) == OLD_CONTENT, "the content must not change"
    assert article_file.history.count() == 0, "no history must be added without an upload"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_typed_filename_wins_over_upload(model, article_file, admin, client):
    """A filename typed in the same submit as the upload wins over the uploaded file's name."""
    client.force_login(admin)
    upload = SimpleUploadedFile(f"new{TEST_FILES_EXTENSION}", NEW_CONTENT)
    data = _form_data(article_file, original_filename="kept.pdf", file_upload=upload)

    client.post(_admin_url(model, "change", article_file.pk), data)

    article_file.refresh_from_db()
    assert article_file.original_filename == "kept.pdf", "the typed filename must be kept"
    assert _read(article_file) == NEW_CONTENT, "the content must still be replaced"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_form_labels(model, article_file, admin, client):
    """The page calls the filename "Filename", shows the current label and explains label and description."""
    client.force_login(admin)

    response = client.get(_admin_url(model, "change", article_file.pk))

    form = response.context["adminform"].form
    assert form.fields["original_filename"].label == "Filename", "the filename field must be called Filename"
    assert form["label"].value() == "Old label", "the current label must be shown"
    assert "Not shown on the site" in str(form.fields["description"].help_text), "description help text missing"
    assert "report page" in str(form.fields["label"].help_text), "label help text missing"
    assert not form.fields["file_upload"].required, "the upload must be optional when changing a file"


@pytest.mark.django_db
def test_open_serves_file_inline(article_file, admin, client):
    """The open URL serves the current file inline, under its filename."""
    client.force_login(admin)

    response = client.get(file_open_url(article_file))

    assert response.status_code == 200, f"expected the file, got {response.status_code}"
    assert b"".join(response.streaming_content) == OLD_CONTENT, "the current content must be served"
    disposition = response["Content-Disposition"]
    assert disposition.startswith("inline"), f"the file must open in the browser, got {disposition}"
    assert article_file.original_filename in disposition, "the filename must be sent"


@pytest.mark.django_db
@pytest.mark.parametrize("logged_in", [True, False], ids=["non-staff", "anonymous"])
def test_open_requires_staff(logged_in, article_file, jcom_user, client):
    """Only advanced admin users can open files: the others are sent to the login page."""
    if logged_in:
        client.force_login(jcom_user)

    response = client.get(file_open_url(article_file))

    assert response.status_code == 302, f"expected a redirect to the login, got {response.status_code}"
    assert "login" in response["Location"], f"expected a redirect to the login, got {response['Location']}"


@pytest.mark.django_db
def test_open_missing_file_404(article_file, admin, client):
    """A file missing on disk gives a 404, not an error."""
    os.unlink(article_file.self_article_path())
    client.force_login(admin)

    response = client.get(file_open_url(article_file))

    assert response.status_code == 404, f"expected 404 for a missing file, got {response.status_code}"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_change_page_has_open_link(model, article_file, admin, client):
    """Both File pages link to the current file."""
    client.force_login(admin)

    response = client.get(_admin_url(model, "change", article_file.pk))

    assert file_open_url(article_file) in response.content.decode(), "the page must link to the current file"


@pytest.fixture
def html_file(article, admin, cleanup_own_article_files):
    """Return an HTML file of the article, as a reviewer or author could upload it."""
    upload = SimpleUploadedFile("evil.html", b"<script>alert(1)</script>")
    return save_file_to_article(upload, article, admin)


@pytest.mark.django_db
def test_open_html_served_as_attachment(html_file, admin, client):
    """Files the browser could run (HTML, SVG...) are downloaded, never opened on the admin's site."""
    client.force_login(admin)

    response = client.get(file_open_url(html_file))

    assert response.status_code == 200, f"expected the file, got {response.status_code}"
    disposition = response["Content-Disposition"]
    assert disposition.startswith("attachment"), f"an HTML file must be downloaded, got {disposition}"


@pytest.mark.django_db
def test_open_after_replace_serves_new_pdf_inline(article_file, admin, client):
    """After replacing a file with a PDF, Open serves the new content inline as a PDF."""
    client.force_login(admin)
    upload = SimpleUploadedFile("new.pdf", b"%PDF-1.4 new")
    client.post(_admin_url(File, "change", article_file.pk), _form_data(article_file, file_upload=upload))
    article_file.refresh_from_db()

    response = client.get(file_open_url(article_file))

    assert b"".join(response.streaming_content) == b"%PDF-1.4 new", "the new content must be served"
    assert response["Content-Type"] == "application/pdf", f"wrong content type {response['Content-Type']}"
    assert response["Content-Disposition"].startswith("inline"), "a PDF must open in the browser"


@pytest.mark.django_db
def test_open_unknown_type_sends_valid_content_type(article_file, admin, client):
    """A file whose type could not be guessed is sent as generic binary data, not as "unknown"."""
    article_file.mime_type = "unknown"
    article_file.save()
    client.force_login(admin)

    response = client.get(file_open_url(article_file))

    assert response["Content-Type"] != "unknown", "an invalid content type must not be sent"
    assert response["Content-Disposition"].startswith("attachment"), "an unknown type must be downloaded"


@pytest.mark.django_db
def test_open_requires_file_permission(article_file, client):
    """A staff user without permissions on files cannot open them, as they cannot open the File page."""
    staff = JCOMProfile.objects.create(
        username="staff", email="staff@example.com", is_active=True, is_staff=True, gdpr_checkbox=True
    )
    client.force_login(staff)

    response = client.get(file_open_url(article_file))

    assert response.status_code == 403, f"expected 403 without permissions, got {response.status_code}"


@pytest.mark.django_db
def test_open_refuses_paths_outside_the_article_folder(article_file, admin, client):
    """A stored name pointing outside the article's folder is not served."""
    article_file.uuid_filename = "../../../core/__init__.py"
    article_file.save()
    client.force_login(admin)

    response = client.get(file_open_url(article_file))

    assert (
        response.status_code == 404
    ), f"a path outside the article folder must not be served, got {response.status_code}"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_history_keeps_old_metadata(model, article_file, admin, client):
    """The history row of a replaced file keeps the old filename and label, even if both change in the same submit."""
    client.force_login(admin)
    upload = SimpleUploadedFile(f"new{TEST_FILES_EXTENSION}", NEW_CONTENT)
    data = _form_data(article_file, label="New label", original_filename="typed.pdf", file_upload=upload)

    client.post(_admin_url(model, "change", article_file.pk), data)

    article_file.refresh_from_db()
    old = article_file.history.get()
    assert old.label == "Old label", f"the history must keep the old label, got {old.label}"
    assert old.original_filename == f"old{TEST_FILES_EXTENSION}", "the history must keep the old filename"
    assert article_file.label == "New label", "the new label must be saved"
    assert article_file.original_filename == "typed.pdf", "the typed filename must be saved"


@pytest.mark.django_db
@pytest.mark.parametrize("model", FILE_PAGES)
def test_stored_name_is_read_only(model, article_file, admin, client):
    """The stored file name cannot be edited: a path in it would write and read outside the article folder."""
    old_uuid = article_file.uuid_filename
    client.force_login(admin)

    response = client.post(
        _admin_url(model, "change", article_file.pk), _form_data(article_file, uuid_filename="../../evil.pdf")
    )

    assert response.status_code == 302, f"expected a redirect after save, got {response.status_code}"
    article_file.refresh_from_db()
    assert article_file.uuid_filename == old_uuid, "the stored file name must not change from the form"
