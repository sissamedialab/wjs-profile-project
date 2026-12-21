"""Tests for the wjs_stats view that counts the papers to be paid to the typesetters."""

import datetime
from zoneinfo import ZoneInfo

import freezegun
import pytest
from core.urls import urlpatterns as core_urlpatterns
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.urls import include, path, reverse
from django.utils import timezone
from plugins.wjs_stats.views import TypesetterPaymentsView
from typesetting.models import GalleyProofing, TypesettingRound

from wjs.jcom_profile import constants

# wjs_stats URLs are mounted by Janeway's plugin loader only if the plugin is registered in the DB when the urlconf
# is imported, which does not happen in tests: mount them here, because the template needs them.
urlpatterns = [path("plugins/wjs-stats/", include("plugins.wjs_stats.urls")), *core_urlpatterns]
pytestmark = [pytest.mark.django_db, pytest.mark.urls(__name__)]

PERIOD = {"from_date": "2026-11-21", "to_date": "2026-12-20"}


@pytest.fixture(autouse=True)
def rome(settings):
    """Use the time zone of production."""
    settings.TIME_ZONE = "Europe/Rome"
    timezone.get_default_timezone.cache_clear()
    yield
    timezone.get_default_timezone.cache_clear()


@pytest.fixture
def other_typesetter(create_jcom_user, journal, roles):
    """Create a second typesetter."""
    user = create_jcom_user("other_typesetter")
    user.add_account_role(constants.TYPESETTER_ROLE, journal)
    return user


def _get(rf, user, site, **params):
    request = rf.get("/plugins/wjs-stats/typesetter-payments/", params)
    request.user = user
    request.journal = site
    return TypesetterPaymentsView.as_view()(request)


def _send_to_proofs(article, typesetter, *when, round_number=1):
    """Record that the typesetter sent the paper to the author, at the given Rome local time."""
    typesetting_round, _ = TypesettingRound.objects.get_or_create(article=article, round_number=round_number)
    assigned = datetime.datetime(*when, tzinfo=ZoneInfo("Europe/Rome"))
    return GalleyProofing.objects.create(
        round=typesetting_round,
        manager=typesetter.janeway_account,
        proofreader=article.correspondence_author,
        assigned=assigned,
        due=assigned,
    )


def _article_ids(response):
    return {paper["article_id"] for paper in response.context_data["papers"]}


def test_only_first_proofs_count(rf, admin, journal, typesetter, other_typesetter, create_submitted_articles):
    """A paper counts once, in the period of its first proofs, for the typesetter who sent them."""
    twice, earlier, reassigned = create_submitted_articles(journal, 3)
    _send_to_proofs(twice, typesetter, 2026, 12, 1)
    _send_to_proofs(twice, typesetter, 2026, 12, 10, round_number=2)
    # First proofs before the period: the second ones must not count.
    _send_to_proofs(earlier, typesetter, 2026, 11, 10)
    _send_to_proofs(earlier, typesetter, 2026, 12, 2, round_number=2)
    _send_to_proofs(reassigned, other_typesetter, 2026, 12, 3)
    _send_to_proofs(reassigned, typesetter, 2026, 12, 4, round_number=2)

    response = _get(rf, admin, journal, **PERIOD)

    assert _article_ids(response) == {twice.pk, reassigned.pk}, "Only first proofs in the period must count"
    credited = {paper["article_id"]: paper["typesetter_id"] for paper in response.context_data["papers"]}
    assert credited == {twice.pk: typesetter.pk, reassigned.pk: other_typesetter.pk}, "Wrong typesetter credited"
    assert [total["papers"] for total in response.context_data["totals"]] == [1, 1], "Wrong totals"


def test_period_includes_both_days_in_local_time(rf, admin, journal, typesetter, create_submitted_articles):
    """Both extremes are included and days are those of the site's time zone, not UTC."""
    before, first, last, after = create_submitted_articles(journal, 4)
    _send_to_proofs(before, typesetter, 2026, 11, 20, 23, 59)
    _send_to_proofs(first, typesetter, 2026, 11, 21, 0, 10)
    _send_to_proofs(last, typesetter, 2026, 12, 20, 23, 50)
    _send_to_proofs(after, typesetter, 2026, 12, 21, 0, 10)

    response = _get(rf, admin, journal, **PERIOD)

    assert _article_ids(response) == {first.pk, last.pk}, "Wrong papers at the edges of the period"


def test_filter_by_typesetter(rf, admin, journal, typesetter, other_typesetter, create_submitted_articles):
    """The typesetter filter restricts the list."""
    mine, other = create_submitted_articles(journal, 2)
    _send_to_proofs(mine, typesetter, 2026, 12, 1)
    _send_to_proofs(other, other_typesetter, 2026, 12, 1)

    response = _get(rf, admin, journal, typesetter=typesetter.pk, **PERIOD)

    assert _article_ids(response) == {mine.pk}, "Only the papers of the selected typesetter must be listed"


def test_filter_by_journal(rf, admin, journal, journal_factory, typesetter, create_submitted_articles):
    """The current journal is the default; another one, or all of them, can be selected."""
    second_journal = journal_factory("OTHER")
    (here,) = create_submitted_articles(journal, 1)
    (elsewhere,) = create_submitted_articles(second_journal, 1)
    _send_to_proofs(here, typesetter, 2026, 12, 1)
    _send_to_proofs(elsewhere, typesetter, 2026, 12, 2)

    default = _get(rf, admin, journal, **PERIOD)
    other = _get(rf, admin, journal, journal=second_journal.pk, **PERIOD)
    everything = _get(rf, admin, journal, journal="", **PERIOD)

    assert _article_ids(default) == {here.pk}, "The current journal must be the default"
    assert _article_ids(other) == {elsewhere.pk}, "Only the papers of the selected journal must be listed"
    assert _article_ids(everything) == {here.pk, elsewhere.pk}, "Papers of all journals must be listed"
    totals = {total["journal"]: total["papers"] for total in everything.context_data["totals"]}
    assert totals == {journal.code: 1, second_journal.code: 1}, "Totals must be split by journal"
    urls = {paper["article_id"]: paper["url"] for paper in everything.context_data["papers"]}
    assert urls[elsewhere.pk].startswith(second_journal.site_url()), "Papers must link to their own journal"


def test_page_is_rendered(client, admin, journal, typesetter, create_submitted_articles):
    """The page shows the paper and the total."""
    (article,) = create_submitted_articles(journal, 1)
    _send_to_proofs(article, typesetter, 2026, 12, 1)

    client.force_login(admin)
    content = client.get(reverse("wjs_stats_typesetter_payments"), PERIOD).content.decode()

    assert "Total: 1" in content, "The total must be shown"
    assert f"{journal.code}_{article.pk}" in content, "The paper must be listed"
    assert "2026-12-01" in content, "The date of the first proofs must be shown"


@pytest.mark.parametrize(
    ("today", "from_date", "to_date"),
    [
        ("2026-12-16", datetime.date(2026, 11, 21), datetime.date(2026, 12, 20)),
        ("2026-12-31", datetime.date(2026, 11, 21), datetime.date(2026, 12, 20)),
        ("2027-01-05", datetime.date(2026, 12, 21), datetime.date(2027, 1, 20)),
    ],
)
def test_default_period(rf, admin, journal, today, from_date, to_date):
    """Without parameters, the page shows the period that closes on the 20th of the current month."""
    with freezegun.freeze_time(today):
        form = _get(rf, admin, journal).context_data["form"]

    assert form.is_valid(), f"The default period must be valid: {form.errors}"
    assert (form.cleaned_data["from_date"], form.cleaned_data["to_date"]) == (from_date, to_date), "Wrong period"


def test_reversed_period_is_an_error(rf, admin, journal):
    """A reversed period gives a form error and no results."""
    response = _get(rf, admin, journal, from_date="2026-12-20", to_date="2026-11-21")

    assert "to_date" in response.context_data["form"].errors, "A reversed period must be reported"
    assert "papers" not in response.context_data, "No results with an invalid period"


def test_staff_only(rf, journal, typesetter):
    """Non-staff users, typesetters included, cannot see the page."""
    with pytest.raises(PermissionDenied):
        _get(rf, typesetter, journal)


def test_needs_journal(rf, admin):
    """The page is not available at press level."""
    with pytest.raises(Http404):
        _get(rf, admin, None)
