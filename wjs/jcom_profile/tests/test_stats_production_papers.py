"""Tests for the wjs_stats page listing the papers in production (wjs/wjs-help#244)."""

import pytest
from django.core.exceptions import PermissionDenied
from django.http import Http404, QueryDict
from identifiers.models import Identifier
from plugins.wjs_review.models import ArticleWorkflow
from plugins.wjs_stats.views import ProductionPapersView

from wjs.jcom_profile.utils import create_rich_fake_request

# wjs_stats URLs are mounted by Janeway's plugin loader only if the plugin is registered in the DB when the urlconf
# is imported, which does not happen in tests: call the view directly.

STATES = ArticleWorkflow.ReviewStates


def _get(settings, user, journal, query=""):
    # A request rich enough for Janeway's context processors, which run when the page is rendered.
    request = create_rich_fake_request(journal, settings, user)
    request.journal = journal
    request.method = "GET"
    request.path = "/plugins/wjs-stats/production-papers/"
    request.GET = QueryDict(query)
    return ProductionPapersView.as_view()(request)


def _paper(article_factory, journal, state, confirmed=False, access_mode=None, preprintid=None):
    article = article_factory(journal=journal)
    workflow = article.articleworkflow
    workflow.state = state
    workflow.production_flag_iop_ready = confirmed
    workflow.save()
    if access_mode:
        article.submission_data.access_mode = access_mode
        article.submission_data.save()
    if preprintid:
        Identifier.objects.create(id_type="preprintid", article=article, identifier=preprintid)
    return workflow


@pytest.fixture
def production_papers(article_factory, journal, access_mode_oa, settings):
    """Papers of a journal requiring the publisher confirmation, in and out of production."""
    settings.WJS_JOURNALS_REQUIRING_PUBLISHER_CONFIRMATION = [journal.code]
    return {
        "confirmed": _paper(
            article_factory,
            journal,
            STATES.READY_FOR_PUBLICATION,
            confirmed=True,
            access_mode=access_mode_oa,
            preprintid="JCAP_001P_1226",
        ),
        "not_confirmed": _paper(article_factory, journal, STATES.PROOFREADING),
        "accepted": _paper(article_factory, journal, STATES.ACCEPTED),
        "not_in_production": _paper(article_factory, journal, STATES.EDITOR_SELECTED, confirmed=True),
        # A technical state that lasts a few moments: not considered in production.
        "publication_in_progress": _paper(article_factory, journal, STATES.PUBLICATION_IN_PROGRESS, confirmed=True),
    }


@pytest.mark.django_db
def test_production_papers(settings, admin, journal, access_mode_oa, production_papers):
    """Only papers in production are listed, in workflow order, with access mode and confirmation.

    The summary counts the papers per state.
    """
    response = _get(settings, admin, journal)

    assert response.status_code == 200, f"Unexpected status {response.status_code}"
    context = response.context_data
    assert context["requires_confirmation"], "The journal requires the publisher confirmation"
    papers = context["papers"]
    expected = [production_papers[key] for key in ("accepted", "not_confirmed", "confirmed")]
    assert [paper.pk for paper in papers] == [w.pk for w in expected], "Only production papers, in workflow order"
    confirmed = papers[2]
    assert confirmed.preprintid == "JCAP_001P_1226", "The preprintid identifier must be reported"
    assert confirmed.access_mode == access_mode_oa, "The access mode must be reported"
    assert papers[1].preprintid is None and papers[1].access_mode is None, "Missing data must not break the page"
    by_state = {row["state"]: (row["total"], row["confirmed"]) for row in context["summary"]}
    assert by_state[STATES.PROOFREADING.label] == (1, 0), f"Unexpected summary {by_state}"
    assert by_state[STATES.READY_FOR_PUBLICATION.label] == (1, 1), f"Unexpected summary {by_state}"
    assert by_state[STATES.ACCEPTED.label] == (1, 0), f"Unexpected summary {by_state}"
    assert by_state[STATES.READY_FOR_TYPESETTER.label] == (0, 0), "States without papers must be listed with zero"
    assert (context["summary_total"], context["summary_confirmed"]) == (3, 1), "Unexpected summary totals"

    response.render()
    content = response.content.decode()
    assert "JCAP_001P_1226" in content, "The preprint ID must be shown"
    assert production_papers["not_confirmed"].preprint_id in content, "Without preprintid, the workflow id is shown"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query,expected_keys",
    [
        ("confirmed=yes", ["confirmed"]),
        ("confirmed=no", ["accepted", "not_confirmed"]),
        ("confirmed=junk", ["accepted", "not_confirmed", "confirmed"]),
    ],
)
def test_production_papers_confirmed_filter(settings, admin, journal, production_papers, query, expected_keys):
    """The list can be filtered on the publisher confirmation; the summary always covers all papers."""
    context = _get(settings, admin, journal, query).context_data

    assert [paper.pk for paper in context["papers"]] == [
        production_papers[key].pk for key in expected_keys
    ], f"Unexpected papers for {query}"
    assert context["summary_total"] == 3, "The summary must not be filtered"


@pytest.mark.django_db
def test_production_papers_without_publisher_confirmation(admin, journal, production_papers, settings):
    """Journals not requiring the confirmation get the list, without confirmation and filter."""
    settings.WJS_JOURNALS_REQUIRING_PUBLISHER_CONFIRMATION = []

    response = _get(settings, admin, journal, "confirmed=yes")

    context = response.context_data
    assert not context["requires_confirmation"], "The journal does not require the publisher confirmation"
    assert len(context["papers"]) == 3, "The confirmed filter must be ignored"
    response.render()
    assert "Publisher confirmed" not in response.content.decode(), "No confirmation column for this journal"


@pytest.mark.django_db
def test_production_papers_staff_only(settings, journal, editor):
    """Non-staff users cannot see the page."""
    with pytest.raises(PermissionDenied):
        _get(settings, editor, journal)


@pytest.mark.django_db
def test_production_papers_needs_journal(settings, admin):
    """At press level there is no journal, hence no papers."""
    with pytest.raises(Http404):
        _get(settings, admin, None)
