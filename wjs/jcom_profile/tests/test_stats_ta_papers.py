"""The wjs_stats list of accepted transformative-agreement papers (wjs/specs#3578)."""

import pytest
from core.models import (
    ControlledAffiliation,
    Country,
    Location,
    Organization,
    OrganizationName,
)
from django.core.exceptions import PermissionDenied
from identifiers.models import Identifier
from plugins.wjs_review.models import ArticleWorkflow
from plugins.wjs_stats.ta_papers import COLUMN_HEADERS, TAPaperRow
from plugins.wjs_stats.views import TAPapersView
from plugins.wjs_submission.models import AccessMode
from plugins.wjs_submission.settings import OA_CODE_TA
from submission.models import Article, FrozenAuthor

# wjs_stats URLs are mounted by Janeway's plugin loader only if the plugin is registered in the DB when the urlconf
# is imported, which does not happen in tests: call the view directly.


def _get(rf, user, journal):
    request = rf.get("/plugins/wjs_stats/ta-papers/")
    request.user = user
    request.journal = journal
    return TAPapersView.as_view()(request)


@pytest.fixture
def country() -> Country:
    return Country.objects.create(code="IT", name="Italy")


def _organization(name: str, country) -> Organization:
    organization = Organization.objects.create()
    OrganizationName.objects.create(custom_label_for=organization, value=name)
    organization.locations.add(Location.objects.create(name="Somewhere", country=country))
    return organization


def _make_accepted_ta(article: Article) -> ArticleWorkflow:
    """Put the article in ACCEPTED with the transformative-agreement access mode."""
    access_mode = AccessMode.objects.filter(code=OA_CODE_TA).first() or AccessMode.objects.create(
        name="Transformative agreement", code=OA_CODE_TA
    )
    submission_data = article.submission_data
    submission_data.access_mode = access_mode
    submission_data.save()
    workflow = article.articleworkflow
    workflow.state = ArticleWorkflow.ReviewStates.ACCEPTED
    workflow.save()
    return workflow


@pytest.mark.django_db
def test_accepted_transformative_agreement_keeps_only_accepted_ta_papers(article, journal):
    """Only accepted papers with the TA access mode are listed."""
    workflow = _make_accepted_ta(article)
    assert list(ArticleWorkflow.objects.accepted_transformative_agreement(journal)) == [
        workflow
    ], "an accepted TA paper must be listed"

    workflow.state = ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER
    workflow.save()
    assert not ArticleWorkflow.objects.accepted_transformative_agreement(journal).exists(), "only ACCEPTED papers"

    workflow.state = ArticleWorkflow.ReviewStates.ACCEPTED
    workflow.save()
    article.submission_data.access_mode = AccessMode.objects.create(name="Paid", code="open-access-paid")
    article.submission_data.save()
    assert not ArticleWorkflow.objects.accepted_transformative_agreement(journal).exists(), "only TA papers"


@pytest.mark.django_db
def test_row_values(article, country):
    """The row follows the spreadsheet: institution 1 is the TA one, column K is empty and last."""
    workflow = _make_accepted_ta(article)
    author = article.correspondence_author

    ta_organization = _organization("TA Org", country)
    article.submission_data.affiliation = ControlledAffiliation.objects.create(organization=ta_organization)
    article.submission_data.save()
    article.frozenauthor_set.all().delete()
    frozen_author = FrozenAuthor.objects.create(article=article, author=author, order=1)
    # Same organization as the TA affiliation: not a second institution.
    ControlledAffiliation.objects.create(frozen_author=frozen_author, organization=ta_organization, is_primary=True)
    ControlledAffiliation.objects.create(frozen_author=frozen_author, organization=_organization("Other Org", country))

    row = TAPaperRow.from_workflow(workflow)

    assert row.values == (
        author.get_full_name(),
        "TA Org",
        str(country),
        "Other Org",
        str(country),
        author.email,
        article.title,
        article.journal.name,
        article.section.name,
        workflow.preprint_id,
        "",
    ), "the values must follow the spreadsheet columns"
    assert len(row.values) == len(COLUMN_HEADERS), "one value per column"


@pytest.mark.django_db
def test_row_ignores_the_wjapp_preprintid(article):
    """The preprint number is always the WJS one, also for papers imported from wjapp."""
    workflow = _make_accepted_ta(article)
    Identifier.objects.create(identifier="JCAP_001P_1025", article=article, id_type="preprintid", enabled=True)

    row = TAPaperRow.from_workflow(workflow)

    assert row.preprint_number == workflow.preprint_id, "the WJS preprint number must be used, not the wjapp id"
    assert row.institution_1 == "", "without the submission affiliation, institution 1 is empty, not an error"


@pytest.mark.django_db
def test_copied_preprint_link_is_absolute(article):
    """The copied preprint number links to the status page with a full URL, so that it works in a spreadsheet."""
    workflow = _make_accepted_ta(article)

    row = TAPaperRow.from_workflow(workflow)

    assert row.workflow.url.startswith(("http://", "https://")), f"not an absolute URL: {row.workflow.url}"
    assert row.workflow.url.endswith(workflow.get_absolute_url()), "the link must point to the status page"


@pytest.mark.django_db
def test_view_lists_ta_papers_for_eo(rf, article, journal, eo_user):
    """The EO sees the paper."""
    workflow = _make_accepted_ta(article)

    response = _get(rf, eo_user.janeway_account, journal)

    assert response.status_code == 200, "the EO must reach the list"
    assert [row.workflow for row in response.context_data["rows"]] == [workflow], "the TA paper must be listed"


@pytest.mark.django_db
def test_view_refuses_non_eo(rf, journal, article):
    """Authors (and anybody but EO and staff) cannot see the list."""
    with pytest.raises(PermissionDenied):
        _get(rf, article.correspondence_author, journal)
