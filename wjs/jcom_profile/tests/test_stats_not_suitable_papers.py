"""Tests for the wjs_stats page listing the papers declared not suitable in a year (specs#3541)."""

import datetime
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import PermissionDenied
from django.http import Http404, QueryDict
from identifiers.models import Identifier
from plugins.wjs_review.models import ArticleWorkflow, EditorDecision
from plugins.wjs_stats.views import NotSuitablePapersView
from review.models import ReviewRound

from wjs.jcom_profile.utils import create_rich_fake_request

# wjs_stats URLs are mounted by Janeway's plugin loader only if the plugin is registered in the DB when the urlconf
# is imported, which does not happen in tests: call the view directly.

DECISIONS = ArticleWorkflow.Decisions
ROME = ZoneInfo("Europe/Rome")


def _get(settings, user, journal, query=""):
    # A request rich enough for Janeway's context processors, which run when the page is rendered.
    request = create_rich_fake_request(journal, settings, user)
    request.journal = journal
    request.method = "GET"
    request.path = "/plugins/wjs-stats/not-suitable-papers/"
    request.GET = QueryDict(query)
    return NotSuitablePapersView.as_view()(request)


def _paper(article_factory, journal, editor, decisions, state=None, arxiv_id=None, preprintid=None):
    """Create a paper with the given decisions, a list of (decision, local datetime) in chronological order."""
    article = article_factory(journal=journal)
    review_round = ReviewRound.objects.create(article=article, round_number=1)
    workflow = article.articleworkflow
    for decision, when in decisions:
        editor_decision = EditorDecision.objects.create(
            workflow=workflow, editor=editor, review_round=review_round, decision=decision
        )
        # "created" is set automatically on creation.
        EditorDecision.objects.filter(pk=editor_decision.pk).update(created=when)
    if state:
        workflow.state = state
        workflow.save()
    if arxiv_id:
        Identifier.objects.create(id_type="arxiv", article=article, identifier=arxiv_id)
    if preprintid:
        Identifier.objects.create(id_type="preprintid", article=article, identifier=preprintid)
    return workflow


@pytest.fixture
def not_suitable_papers(article_factory, journal, admin, settings):
    """Papers with different decision histories, in 2025 and 2026."""
    settings.TIME_ZONE = "Europe/Rome"
    editor = admin.janeway_account

    def at(*args):
        return datetime.datetime(*args, tzinfo=ROME)

    def paper(decisions, **kwargs):
        return _paper(article_factory, journal, editor, decisions, **kwargs)

    return {
        "ns_2026": paper(
            [(DECISIONS.NOT_SUITABLE, at(2026, 3, 1, 10))], arxiv_id="2602.01234v2", preprintid="JCAP_001P_0226"
        ),
        # Just after midnight in Rome, still Dec 31st in UTC: it belongs to 2026.
        "ns_2026_new_year": paper([(DECISIONS.NOT_SUITABLE, at(2026, 1, 1, 0, 30))]),
        "ns_2025": paper([(DECISIONS.NOT_SUITABLE, at(2025, 6, 1, 10))]),
        # A revision before the not-suitable decision does not matter.
        "revision_then_ns_2025": paper(
            [(DECISIONS.MINOR_REVISION, at(2025, 1, 1, 10)), (DECISIONS.NOT_SUITABLE, at(2025, 2, 1, 10))]
        ),
        # Not suitable, appealed, then accepted: the final decision is "accept".
        "ns_then_accepted": paper(
            [(DECISIONS.NOT_SUITABLE, at(2026, 2, 1, 10)), (DECISIONS.ACCEPT, at(2026, 4, 1, 10))]
        ),
        "rejected": paper([(DECISIONS.REJECT, at(2026, 2, 1, 10))]),
        "withdrawn": paper(
            [(DECISIONS.NOT_SUITABLE, at(2026, 2, 1, 10))], state=ArticleWorkflow.ReviewStates.WITHDRAWN
        ),
        # Before the first year shown in the year links.
        "ns_2023": paper([(DECISIONS.NOT_SUITABLE, at(2023, 5, 1, 10))]),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "year,expected_keys",
    [
        (2026, ["ns_2026_new_year", "ns_2026"]),
        (2025, ["revision_then_ns_2025", "ns_2025"]),
        (2024, []),
        # Not in the year links, but still reachable.
        (2023, ["ns_2023"]),
    ],
)
def test_not_suitable_papers(settings, admin, journal, not_suitable_papers, year, expected_keys):
    """Only papers whose final decision is "not suitable" in the year are listed, in decision order."""
    context = _get(settings, admin, journal, f"year={year}").context_data

    assert context["year"] == year, "The requested year must be shown"
    assert [paper.pk for paper in context["papers"]] == [
        not_suitable_papers[key].pk for key in expected_keys
    ], f"Unexpected papers in {year}"


@pytest.mark.django_db
def test_not_suitable_papers_page(settings, admin, journal, not_suitable_papers):
    """The page links arXiv and the paper, and offers the years with not-suitable papers."""
    response = _get(settings, admin, journal, "year=2026")

    context = response.context_data
    years = dict(context["years"])
    assert years[2026] == 2 and years[2025] == 2, f"Unexpected counts per year {context['years']}"
    assert 2023 not in years, f"Years before FIRST_YEAR_SHOWN must not be offered: {context['years']}"
    paper = next(p for p in context["papers"] if p.pk == not_suitable_papers["ns_2026"].pk)
    assert paper.arxiv_id == "2602.01234v2", "The arXiv id must be reported"
    assert paper.preprintid == "JCAP_001P_0226", "The preprint id must be reported"

    response.render()
    content = response.content.decode()
    assert 'href="https://arxiv.org/abs/2602.01234v2"' in content, "The arXiv id must link to arXiv"
    assert not_suitable_papers["ns_2026"].get_absolute_url() in content, "The preprint id must link to the paper"
    assert not_suitable_papers["ns_2026_new_year"].preprint_id in content, "Without preprintid, the workflow id"


@pytest.mark.django_db
def test_not_suitable_papers_bad_year(settings, admin, journal):
    """An invalid year falls back to the current one."""
    context = _get(settings, admin, journal, "year=junk").context_data

    assert context["year"] == datetime.date.today().year, "Invalid year: current year expected"


@pytest.mark.django_db
def test_not_suitable_papers_staff_only(settings, journal, editor):
    """Non-staff users cannot see the page."""
    with pytest.raises(PermissionDenied):
        _get(settings, editor, journal)


@pytest.mark.django_db
def test_not_suitable_papers_needs_journal(settings, admin):
    """At press level there is no journal, hence no papers."""
    with pytest.raises(Http404):
        _get(settings, admin, None)
