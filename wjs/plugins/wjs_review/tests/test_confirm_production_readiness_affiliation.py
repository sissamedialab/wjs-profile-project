"""EO confirmation of production readiness while the corresponding author's affiliation is incomplete (specs#3496)."""

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.test import Client
from plugins.wjs_review.logic__production import (
    ConfirmProductionReadiness,
    SendProductionXMLToPublisher,
)
from plugins.wjs_review.models import ArticleWorkflow, WjsEditorAssignment
from submission.models import Article

from wjs.jcom_profile.utils import get_eo_user

from .conftest import _accept_article, _set_complete_affiliation

JCAP_CHECK = "plugins.wjs_review.events.checks_after_acceptance.jcap_production_readiness_not_confirmed"
SEND_FUNCTION = "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop"


@pytest.fixture
def publisher_sends(monkeypatch) -> list:
    """Record every attempt to send the production zip to the publisher."""
    calls = []

    def fake_run(self, **kwargs):
        calls.append(self.articleworkflow.article.pk)
        return self.articleworkflow

    monkeypatch.setattr(SendProductionXMLToPublisher, "run", fake_run)
    return calls


@pytest.fixture
def held_article(assigned_article: Article, fake_request: HttpRequest, settings) -> Article:
    """Accept a paper without a complete affiliation, with the JCAP check configured: it is held in ACCEPTED."""
    code = assigned_article.journal.code
    settings.WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS = {code: [JCAP_CHECK]}
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {code: SEND_FUNCTION}
    fake_request.user = WjsEditorAssignment.objects.get_current(assigned_article).editor
    _accept_article(fake_request, assigned_article)
    assigned_article.refresh_from_db()
    assert assigned_article.articleworkflow.state == ArticleWorkflow.ReviewStates.ACCEPTED, "precondition: held"
    return assigned_article


def _confirm_url(article: Article) -> str:
    return (
        f"/{article.journal.code}/plugins/wjs-review-articles/confirm_production_ready/{article.articleworkflow.pk}/"
    )


@pytest.mark.django_db
def test_confirm_refused_while_affiliation_incomplete(held_article, publisher_sends):
    """The EO cannot send the paper on while the affiliation is incomplete: no transition, no zip."""
    with pytest.raises(ValidationError):
        ConfirmProductionReadiness(workflow=held_article.articleworkflow, user=get_eo_user(held_article)).run()

    held_article.articleworkflow.refresh_from_db()
    assert held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.ACCEPTED, "State must not change"
    assert publisher_sends == [], "Nothing must be sent to the publisher"


@pytest.mark.django_db
def test_confirm_works_after_affiliation_is_fixed(held_article, publisher_sends, country):
    """Once the article affiliation is complete the same confirmation goes through and the zip is sent once."""
    _set_complete_affiliation(held_article, country)

    workflow = ConfirmProductionReadiness(workflow=held_article.articleworkflow, user=get_eo_user(held_article)).run()

    assert workflow.state == ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER, "Must reach ready for typesetter"
    assert publisher_sends == [held_article.pk], "The zip must be sent once"


@pytest.mark.django_db
def test_confirm_not_guarded_for_journal_without_zip_send_function(held_article, publisher_sends, settings):
    """Journals that send nothing to a publisher are not affected by the affiliation guard."""
    settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {}

    workflow = ConfirmProductionReadiness(workflow=held_article.articleworkflow, user=get_eo_user(held_article)).run()

    assert workflow.state == ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER, "No guard without a send function"


@pytest.mark.django_db
def test_confirm_view_shows_error_and_does_not_transition(held_article, publisher_sends, client: Client):
    """The view reports the problem to the EO instead of failing."""
    client.force_login(get_eo_user(held_article))

    response = client.post(_confirm_url(held_article))

    assert response.status_code == 302, "The view must redirect back to the article"
    shown = [str(m) for m in get_messages(response.wsgi_request)]
    assert any("affiliation" in message for message in shown), f"The affiliation error must be shown: {shown}"
    held_article.articleworkflow.refresh_from_db()
    assert held_article.articleworkflow.state == ArticleWorkflow.ReviewStates.ACCEPTED, "State must not change"
    assert publisher_sends == [], "Nothing must be sent to the publisher"
