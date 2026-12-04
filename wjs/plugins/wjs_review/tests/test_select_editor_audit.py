"""Tests for the algorithm calculation shown on, and recorded by, the "Select new editor" page."""

import importlib
import json
from types import SimpleNamespace
from unittest import mock

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.test.client import Client
from django.urls import reverse
from django.utils import timezone
from journal.models import Issue, IssueType
from submission.models import FrozenAuthor, KeywordArticle

from wjs.jcom_profile.models import StaffKeyword, StaffWorkloadParameters

from ..events.assignment import (
    REASON_LOWER_SCORE,
    REASON_MONTHLY_LIMIT,
    REASON_NOT_AVAILABLE,
    REASON_NOT_SELECTED,
    REASON_PAST_EDITOR,
    REASON_SELECTED,
    ReplayCandidate,
    SharedKeyword,
    explain_default_assignment_candidates,
    record_automatic_assignment_audit,
    record_manual_selection_audit,
)
from ..forms import SupervisorAssignEditorForm
from ..models import (
    ArticleWorkflow,
    AutomaticAssignmentAudit,
    PastEditorAssignment,
    WjsEditorAssignment,
)
from ..selection_snapshot import (
    MAX_SNAPSHOTS,
    SESSION_INDEX_KEY,
    SESSION_KEY_TEMPLATE,
    clear_snapshot,
    load_snapshot,
    store_snapshot,
)


def _parameters(editor, journal):
    return StaffWorkloadParameters.objects.get(user=editor, journal=journal)


def _keyword_article(article, keyword, weight):
    """Give the article the keyword with the given weight."""
    KeywordArticle.objects.update_or_create(article=article, keyword=keyword, defaults={"weight": weight})


def _share_keyword(editor, journal, keyword, weight):
    StaffKeyword.objects.create(parameters=_parameters(editor, journal), keyword=keyword, weight=weight)


@pytest.fixture
def audited_article(article, journal, editors, keywords):
    """
    Article with two keywords; editors[0] and editors[1] share one, editors[2] shares none.

    editors[0] is the best match, editors[1] the second one.
    """
    article.keywords.clear()
    _keyword_article(article, keywords[0], 50)
    _keyword_article(article, keywords[1], 50)
    _share_keyword(editors[0], journal, keywords[0], 100)
    _share_keyword(editors[0], journal, keywords[1], 100)
    _share_keyword(editors[1], journal, keywords[0], 10)
    return article


def _by_editor(candidates):
    return {candidate.editor: candidate for candidate in candidates}


@pytest.mark.django_db
def test_dry_run_default_keeps_only_editors_sharing_a_keyword(review_settings, audited_article, editors):
    """Without the flag an editor with no shared keyword is not explained (replay and audit behaviour)."""
    candidates = explain_default_assignment_candidates(audited_article)

    assert {c.editor for c in candidates} == {editors[0], editors[1]}, "only editors sharing a keyword"


@pytest.mark.django_db
def test_dry_run_with_flag_lists_every_section_editor_except_authors(
    review_settings, audited_article, editors, journal
):
    """With the flag every section editor is listed, but the article's authors."""
    FrozenAuthor.objects.create(article=audited_article, author=editors[2], order=99)

    candidates = explain_default_assignment_candidates(audited_article, include_all_section_editors=True)

    assert {c.editor for c in candidates} == {editors[0], editors[1]}, "the editor-author is not listed"
    assert audited_article.correspondence_author not in {c.editor for c in candidates}, "article author not listed"


@pytest.mark.django_db
def test_dry_run_with_flag_lists_every_section_editor(review_settings, audited_article, editors):
    """With the flag the editors sharing no keyword are listed too."""
    candidates = explain_default_assignment_candidates(audited_article, include_all_section_editors=True)

    assert {c.editor for c in candidates} == set(editors), "all the section editors are listed"


@pytest.mark.django_db
def test_dry_run_ranks_available_editor_without_keyword_last(review_settings, audited_article, editors):
    """An available editor sharing no keyword is ranked, after every matching editor, without score."""
    candidates = explain_default_assignment_candidates(audited_article, include_all_section_editors=True)

    no_keyword = _by_editor(candidates)[editors[2]]
    assert no_keyword.rank == 3, "ranked after the two matching editors"
    assert no_keyword.matching_keywords_count == 0, "no shared keyword"
    assert no_keyword.keyword_score is None, "no keyword score"
    assert [c.editor for c in candidates] == [editors[0], editors[1], editors[2]], "rank order"
    assert [c.rank for c in candidates] == [1, 2, 3], "contiguous ranks"


@pytest.mark.django_db
def test_dry_run_unranked_reasons(review_settings, audited_article, editors, journal):
    """A disabled editor and an editor at the monthly cap are listed without rank, with the reason."""
    StaffWorkloadParameters.objects.filter(user=editors[1], journal=journal).update(enabled=False)
    StaffWorkloadParameters.objects.filter(user=editors[2], journal=journal).update(brake_on=-1)

    candidates = _by_editor(explain_default_assignment_candidates(audited_article, include_all_section_editors=True))

    assert candidates[editors[1]].rank is None, "disabled editor is not ranked"
    assert candidates[editors[1]].reason == REASON_NOT_AVAILABLE, "disabled editor is not available"
    assert candidates[editors[2]].rank is None, "editor at the cap is not ranked"
    assert candidates[editors[2]].reason == REASON_MONTHLY_LIMIT, "editor at the cap reached the monthly limit"
    assert candidates[editors[0]].rank == 1, "the remaining editor wins"


@pytest.mark.django_db
def test_dry_run_order_is_ranked_then_unranked(review_settings, audited_article, editors, journal):
    """Ranked candidates come first, by rank, then the unranked ones."""
    StaffWorkloadParameters.objects.filter(user=editors[0], journal=journal).update(enabled=False)

    candidates = explain_default_assignment_candidates(audited_article, include_all_section_editors=True)

    assert [c.editor for c in candidates] == [editors[1], editors[2], editors[0]], "ranked first, unranked last"
    assert [c.rank for c in candidates] == [1, 2, None], "ranks in order, then the unranked"


def test_replay_candidate_shared_keywords_display():
    """The display matches AutomaticAssignmentCandidate.shared_keywords_display, with a dash for no weight."""
    candidate = ReplayCandidate(
        editor=None,
        reason="",
        rank=None,
        keyword_score=None,
        matching_keywords_count=2,
        shared_keywords=[
            SharedKeyword(word="alpha", article_weight=50, editor_weight=100),
            SharedKeyword(word="beta", article_weight=None, editor_weight=10),
        ],
        monthly_workload=None,
        workload_30d=None,
        workload_cap=None,
    )

    assert (
        candidate.shared_keywords_display == "alpha (article 50, editor 100); beta (article —, editor 10)"
    ), "article and editor weights, dash for a missing one"
    assert (
        ReplayCandidate(
            editor=None,
            reason="",
            rank=None,
            keyword_score=None,
            matching_keywords_count=0,
            shared_keywords=[],
            monthly_workload=None,
            workload_30d=None,
            workload_cap=None,
        ).shared_keywords_display
        == ""
    ), "no shared keyword, empty display"


def _candidate(editor, rank, **kwargs):
    values = {
        "reason": "",
        "keyword_score": None,
        "matching_keywords_count": 0,
        "shared_keywords": [],
        "monthly_workload": None,
        "workload_30d": None,
        "workload_cap": None,
    }
    values.update(kwargs)
    return ReplayCandidate(editor=editor, rank=rank, **values)


@pytest.mark.django_db
def test_manual_audit_stores_candidates_in_given_order_and_marks_the_chosen_one(article, editors):
    """Rows keep the given order through ``position`` and ``rank`` as given; only the chosen editor is selected."""
    candidates = [_candidate(editors[1], 1), _candidate(editors[2], 2), _candidate(editors[0], None)]

    audit = record_manual_selection_audit(article=article, editor=editors[2], candidates=candidates)

    rows = list(audit.candidates.order_by("position"))
    assert [row.editor for row in rows] == [editors[1], editors[2], editors[0]], "rows in the given order"
    assert [row.position for row in rows] == [1, 2, 3], "positions follow the given order"
    assert [row.rank for row in rows] == [1, 2, None], "ranks stored as given"
    assert [row.selected for row in rows] == [False, True, False], "only the chosen editor is selected"
    assert audit.algorithm == AutomaticAssignmentAudit.Algorithms.MANUAL, "manual algorithm"


@pytest.mark.django_db
def test_manual_audit_copies_summary_fields_from_the_chosen_candidate(article, editors):
    """The summary figures come from the chosen candidate; the max keyword weight is not in the snapshot."""
    chosen = _candidate(
        editors[0],
        1,
        keyword_score=0.75,
        matching_keywords_count=2,
        monthly_workload=3,
        workload_30d=4,
        workload_cap=8,
    )

    audit = record_manual_selection_audit(
        article=article, editor=editors[0], candidates=[_candidate(editors[1], 2), chosen]
    )

    assert audit.matching_keywords_count == 2, "keyword count from the chosen candidate"
    assert audit.keyword_score == 0.75, "keyword score from the chosen candidate"
    assert audit.workload_available == 3, "monthly workload from the chosen candidate"
    assert audit.workload_cap == 8, "workload cap from the chosen candidate"
    assert audit.workload_available_30d == 4, "30-day workload from the chosen candidate"
    assert audit.matched_by_keyword is True, "matched by keyword when keywords are shared"
    assert audit.max_matching_keyword_weight is None, "max keyword weight not in the snapshot"


@pytest.mark.django_db
def test_manual_audit_with_unranked_chosen_editor(article, editors):
    """An editor not ranked by the algorithm can still be chosen; the audit is built from its figures."""
    chosen = _candidate(editors[0], None, reason=REASON_NOT_AVAILABLE, monthly_workload=5, workload_cap=5)

    audit = record_manual_selection_audit(article=article, editor=editors[0], candidates=[chosen])

    row = audit.candidates.get()
    assert row.selected is True, "the unranked editor is selected"
    assert row.rank is None, "no rank"
    assert audit.matching_keywords_count == 0, "no shared keyword"
    assert audit.matched_by_keyword is False, "not matched by keyword"
    assert audit.workload_available == 5, "monthly workload from the chosen candidate"
    assert audit.workload_cap == 5, "workload cap from the chosen candidate"


def test_manual_algorithm_display_is_manual_selection():
    assert (
        AutomaticAssignmentAudit(algorithm="manual").get_algorithm_display() == "Manual selection"
    ), "manual algorithm label"


def _snapshot_candidates(editors):
    return [
        _candidate(
            editors[1],
            1,
            reason="Selected",
            keyword_score=12.5,
            matching_keywords_count=2,
            shared_keywords=[SharedKeyword("kw-a", 50, 100), SharedKeyword("kw-b", None, 10)],
            monthly_workload=3,
            workload_30d=4,
            workload_cap=5,
        ),
        _candidate(editors[0], None, reason=REASON_NOT_AVAILABLE),
    ]


@pytest.mark.django_db
def test_snapshot_round_trip_preserves_order_and_values(article, editors):
    session = {}
    candidates = _snapshot_candidates(editors)

    store_snapshot(session, article, candidates)
    loaded = load_snapshot(session, article)

    assert loaded == candidates, "order and values preserved"


@pytest.mark.django_db
def test_snapshot_is_per_article(article, submitted_article, editors):
    session = {}
    first = _snapshot_candidates(editors)
    second = [_candidate(editors[2], 1, keyword_score=1.0)]

    store_snapshot(session, article, first)
    store_snapshot(session, submitted_article, second)

    assert load_snapshot(session, article) == first, "first article keeps its snapshot"
    assert load_snapshot(session, submitted_article) == second, "second article keeps its snapshot"


@pytest.mark.django_db
def test_load_snapshot_missing_returns_none(article):
    assert load_snapshot({}, article) is None, "no snapshot stored"


@pytest.mark.django_db
def test_snapshot_drops_deleted_editor(article, editors):
    session = {}
    candidates = _snapshot_candidates(editors)
    store_snapshot(session, article, candidates)
    editors[1].delete()

    loaded = load_snapshot(session, article)

    assert [c.editor for c in loaded] == [editors[0]], "deleted editor dropped"


@pytest.mark.django_db
def test_snapshot_is_json_serialisable(article, editors):
    session = {}
    store_snapshot(session, article, _snapshot_candidates(editors))

    assert json.dumps(dict(session)), "the whole session payload is JSON serialisable"


@pytest.mark.django_db
def test_store_snapshot_marks_django_session_modified(article, editors):
    class FakeSession(dict):
        modified = False

    session = FakeSession()

    store_snapshot(session, article, _snapshot_candidates(editors))

    assert session.modified is True, "session marked as modified"


@pytest.mark.django_db
def test_manual_audit_rejects_editor_not_among_candidates(article, editors):
    """The chosen editor must be one of the snapshot candidates: a clear error, not a bare StopIteration."""
    with pytest.raises(ValueError, match="editor not among candidates"):
        record_manual_selection_audit(article=article, editor=editors[2], candidates=[_candidate(editors[0], 1)])

    assert not AutomaticAssignmentAudit.objects.exists(), "nothing recorded"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        lambda editors: "not a list",
        lambda editors: [{"editor": editors[0].pk}],
        lambda editors: [{"rank": 1}],
        lambda editors: ["not a dict"],
        lambda editors: 42,
    ],
    ids=["string", "missing-keys", "missing-editor", "row-not-a-dict", "integer"],
)
def test_load_snapshot_malformed_payload_returns_none(article, editors, payload):
    """A payload that does not have the stored shape is treated as a missing snapshot."""
    session = {}
    store_snapshot(session, article, _snapshot_candidates(editors))
    session[SESSION_KEY_TEMPLATE.format(article_pk=article.pk)] = payload(editors)

    assert load_snapshot(session, article) is None, "malformed payload treated as missing"


# --- "Select new editor" view and form ---------------------------------------------------------------------------

EXPIRED_MESSAGE = "The editor list has expired, please reload the page."
REFRESHED_MESSAGE = "The editor list has been refreshed, please review it and confirm again."
SEARCH_HEADERS = {"HX-Request": "true", "Hx-Trigger-Name": "search-editor-form"}


@pytest.fixture
def selection_article(review_settings, assigned_article, journal, editors, keywords):
    """
    Article with a current editor (the ``section_editor`` fixture) and three more section editors.

    The algorithm ranks editors[0] first, editors[1] second (fewer, lighter shared keywords) and editors[2] third
    (no shared keyword).
    """
    assigned_article.keywords.clear()
    _keyword_article(assigned_article, keywords[0], 50)
    _keyword_article(assigned_article, keywords[1], 50)
    _share_keyword(editors[0], journal, keywords[0], 100)
    _share_keyword(editors[0], journal, keywords[1], 100)
    _share_keyword(editors[1], journal, keywords[0], 10)
    return assigned_article


@pytest.fixture
def eo_client(eo_user):
    client = Client()
    client.force_login(eo_user.janeway_account)
    return client


def _select_editor_url(article):
    return reverse("wjs_assign_editor", args=(article.articleworkflow.pk,))


def _confirm_data(editor):
    return {"selected_editor": editor.pk, "note_for_past_editor": "past", "note_for_new_editor": "new"}


def _current_editor(article):
    try:
        return WjsEditorAssignment.objects.get_current(article).editor
    except WjsEditorAssignment.DoesNotExist:
        return None


@pytest.mark.django_db
def test_get_page_stores_snapshot_and_writes_nothing(selection_article, eo_client, editors, section_editor):
    """Opening the page stores the calculation in the session and writes nothing to the database."""
    audits_before = AutomaticAssignmentAudit.objects.count()

    response = eo_client.get(_select_editor_url(selection_article))

    assert response.status_code == 200, "EO can open the page"
    snapshot = load_snapshot(eo_client.session, selection_article)
    assert [c.editor for c in snapshot] == [*editors, section_editor.janeway_account], "snapshot in algorithm order"
    assert [c.rank for c in snapshot] == [
        1,
        2,
        3,
        None,
    ], "snapshot keeps the algorithm ranks (current editor unranked)"
    assert AutomaticAssignmentAudit.objects.count() == audits_before, "no audit written on GET"
    assert _current_editor(selection_article) == section_editor.janeway_account, "assignment unchanged"


@pytest.mark.django_db
def test_htmx_search_filters_rows_without_recomputing(selection_article, eo_client, editors):
    """The name search filters the rows of the stored snapshot; it neither recomputes nor alters it."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    snapshot = load_snapshot(eo_client.session, selection_article)

    with mock.patch("plugins.wjs_review.views.explain_default_assignment_candidates") as dry_run:
        response = eo_client.get(url, {"search": "editor1"}, headers=SEARCH_HEADERS)

    assert response.status_code == 200, "htmx search rendered"
    assert not dry_run.called, "the htmx search does not recompute"
    assert [c.editor for c in response.context["candidates"]] == [editors[1]], "only the matching row"
    assert load_snapshot(eo_client.session, selection_article) == snapshot, "snapshot unchanged"


@pytest.mark.django_db
def test_htmx_search_without_snapshot_shows_expired_message(selection_article, eo_client):
    """Without a snapshot the htmx table shows the expired message and computes nothing."""
    with mock.patch("plugins.wjs_review.views.explain_default_assignment_candidates") as dry_run:
        response = eo_client.get(_select_editor_url(selection_article), headers=SEARCH_HEADERS)

    assert response.status_code == 200, "htmx table rendered"
    assert not dry_run.called, "nothing computed"
    assert EXPIRED_MESSAGE in response.content.decode(), "expired message shown"
    assert list(response.context["candidates"]) == [], "no rows"


@pytest.mark.django_db
def test_confirm_assigns_and_records_a_manual_round(selection_article, eo_client, editors):
    """Confirming a non-rank-1 editor assigns it and records the calculation shown on GET as a manual round."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    shown = load_snapshot(eo_client.session, selection_article)

    response = eo_client.post(url, _confirm_data(editors[1]))

    assert response.status_code == 302, response.context and response.context["form"].errors
    assert _current_editor(selection_article) == editors[1], "chosen editor assigned"
    audit = AutomaticAssignmentAudit.objects.get(article=selection_article)
    assert audit.algorithm == AutomaticAssignmentAudit.Algorithms.MANUAL, "manual algorithm"
    assert audit.editor == editors[1], "chosen editor recorded"
    rows = list(audit.candidates.order_by("position"))
    assert [row.editor for row in rows] == [c.editor for c in shown], "order shown on GET"
    assert [row.rank for row in rows] == [c.rank for c in shown], "ranks shown on GET"
    assert [row.selected for row in rows] == [False, True, False, False], "only the chosen editor is selected"


@pytest.mark.django_db
def test_confirm_does_not_recompute(selection_article, eo_client, editors, journal):
    """The figures stored on confirm are the ones computed on GET, even if a workload changed meanwhile."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    shown = {c.editor: c for c in load_snapshot(eo_client.session, selection_article)}
    StaffWorkloadParameters.objects.filter(user=editors[1], journal=journal).update(workload=99)

    eo_client.post(url, _confirm_data(editors[1]))

    row = AutomaticAssignmentAudit.objects.get(article=selection_article).candidates.get(editor=editors[1])
    assert row.monthly_workload == shown[editors[1]].monthly_workload, "monthly workload from GET"
    assert row.workload_30d == shown[editors[1]].workload_30d, "30-day workload from GET"
    assert row.monthly_workload != 99, "not recomputed"


TYPED_DATA = {
    "note_for_past_editor": "Typed note for the past editor",
    "note_for_new_editor": "Typed note for the new editor",
    "set_visibility_rights": "on",
}


def _radio(soup, editor):
    return soup.select_one(f"input#selected-editor-{editor.pk}")


@pytest.mark.django_db
def test_confirm_without_snapshot_refreshes_the_list(selection_article, eo_client, editors, section_editor):
    """
    Without a snapshot the POST assigns nothing: the list is recomputed and the page shown again, keeping the input.

    The refreshed notice is shown once, no field error is shown, the chosen editor stays selected.
    """
    response = eo_client.post(_select_editor_url(selection_article), {"selected_editor": editors[1].pk, **TYPED_DATA})

    assert response.status_code == 200, "page re-rendered"
    assert _current_editor(selection_article) == section_editor.janeway_account, "nothing assigned"
    assert not AutomaticAssignmentAudit.objects.exists(), "no audit"
    snapshot = load_snapshot(eo_client.session, selection_article)
    assert [c.editor for c in snapshot] == [*editors, section_editor.janeway_account], "snapshot recomputed and stored"
    content = response.content.decode()
    assert content.count(REFRESHED_MESSAGE) == 1, "refreshed notice shown once"
    assert EXPIRED_MESSAGE not in content, "no expired message"
    assert not response.context["form"].is_bound, "unbound form: no field errors"
    soup = _soup(response)
    assert soup.select_one(".alert-info"), "info-style notice"
    assert not soup.select(".invalid-feedback, .alert-danger"), "no error shown"
    assert set(_rows(soup)) == {c.editor.pk for c in snapshot}, "table rendered from the new snapshot"
    assert TYPED_DATA["note_for_past_editor"] in content, "past editor note kept"
    assert TYPED_DATA["note_for_new_editor"] in content, "new editor note kept"
    assert _radio(soup, editors[1]).has_attr("checked"), "chosen editor preselected"
    assert not _radio(soup, editors[0]).has_attr("checked"), "other editors not preselected"
    assert "display:none" not in soup.select_one("#new-editor-form").get("style", "").replace(
        " ", ""
    ), "new editor message shown"
    assert soup.select_one("#id_set_visibility_rights").has_attr("checked"), "visibility switch kept"


@pytest.mark.django_db
def test_confirm_after_refresh_uses_the_regenerated_snapshot(selection_article, eo_client, editors):
    """The confirm after a refresh assigns and records one manual round from the regenerated snapshot."""
    url = _select_editor_url(selection_article)
    eo_client.post(url, _confirm_data(editors[1]))
    regenerated = load_snapshot(eo_client.session, selection_article)

    response = eo_client.post(url, _confirm_data(editors[1]))

    assert response.status_code == 302, "confirm redirects"
    assert _current_editor(selection_article) == editors[1], "chosen editor assigned"
    audit = AutomaticAssignmentAudit.objects.get(article=selection_article)
    rows = list(audit.candidates.order_by("position"))
    assert [row.editor for row in rows] == [c.editor for c in regenerated], "order of the regenerated snapshot"
    assert [row.rank for row in rows] == [c.rank for c in regenerated], "ranks of the regenerated snapshot"
    assert [row.selected for row in rows] == [False, True, False, False], "only the chosen editor is selected"


@pytest.mark.django_db
def test_confirm_without_snapshot_chosen_editor_no_longer_listed(
    selection_article, eo_client, editors, section_editor
):
    """If the chosen editor is not in the recomputed list, nothing is preselected and nothing assigned."""
    FrozenAuthor.objects.create(article=selection_article, author=editors[2], order=99)

    response = eo_client.post(_select_editor_url(selection_article), _confirm_data(editors[2]))

    assert response.status_code == 200, "page re-rendered"
    soup = _soup(response)
    assert not soup.select("input[name=selected_editor][checked]"), "no radio preselected"
    assert _radio(soup, editors[2]) is None, "the editor is not listed any more"
    assert _current_editor(selection_article) == section_editor.janeway_account, "nothing assigned"
    assert not AutomaticAssignmentAudit.objects.exists(), "no audit"


@pytest.mark.django_db
def test_confirm_with_malformed_snapshot_refreshes_the_list(selection_article, eo_client, editors, section_editor):
    """A malformed snapshot payload on POST is handled like a missing one."""
    session = eo_client.session
    session[SESSION_KEY_TEMPLATE.format(article_pk=selection_article.pk)] = "garbage"
    session.save()

    response = eo_client.post(_select_editor_url(selection_article), _confirm_data(editors[1]))

    assert response.status_code == 200, "page re-rendered"
    assert REFRESHED_MESSAGE in response.content.decode(), "refreshed notice shown"
    assert _current_editor(selection_article) == section_editor.janeway_account, "nothing assigned"
    assert not AutomaticAssignmentAudit.objects.exists(), "no audit"
    assert load_snapshot(eo_client.session, selection_article), "a valid snapshot is stored"


@pytest.mark.django_db
@pytest.mark.parametrize("selected_editor", ["abc", "²", "①", "", "-1", "99999999999999999999"])
def test_confirm_without_snapshot_with_bad_editor_value_refreshes_the_list(
    selection_article, eo_client, editors, section_editor, selected_editor
):
    """Any unusable ``selected_editor`` value on a POST without snapshot just means no preselection."""
    response = eo_client.post(
        _select_editor_url(selection_article),
        {"selected_editor": selected_editor, "note_for_past_editor": "past", "note_for_new_editor": "new"},
    )

    assert response.status_code == 200, "page re-rendered"
    assert response.content.decode().count(REFRESHED_MESSAGE) == 1, "refreshed notice shown once"
    assert _current_editor(selection_article) == section_editor.janeway_account, "nothing assigned"
    assert not AutomaticAssignmentAudit.objects.exists(), "no audit"
    assert not _soup(response).select("input[name=selected_editor][checked]"), "no radio preselected"


@pytest.mark.django_db
def test_refresh_keeps_the_default_message_for_absent_fields(selection_article, eo_client):
    """A field absent from the POST keeps the form's default (the default new-editor message body)."""
    url = _select_editor_url(selection_article)

    refreshed = eo_client.post(url, {"note_for_past_editor": "past"})
    default = eo_client.get(url)

    refreshed_body = refreshed.context["form"]["note_for_new_editor"].value()
    assert refreshed_body, "default body rendered, not blank"
    assert refreshed_body == default.context["form"]["note_for_new_editor"].value(), "same default as on GET"


@pytest.mark.django_db
def test_refresh_escapes_the_posted_input(selection_article, eo_client, editors):
    """Posted search and note text are rendered escaped on the refresh path."""
    payload = "<script>alert(1)</script>"

    response = eo_client.post(
        _select_editor_url(selection_article),
        {
            "selected_editor": editors[1].pk,
            "search": payload,
            "note_for_past_editor": "past",
            "note_for_new_editor": payload,
        },
    )

    content = response.content.decode()
    assert REFRESHED_MESSAGE in content, "refresh path taken"
    assert payload not in content, "no raw script"
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content, "posted text shown escaped"


@pytest.mark.django_db
def test_page_and_htmx_fragments_are_never_cached(selection_article, eo_client):
    """The full page and the htmx fragments are never cached, so Back re-requests and recomputes."""
    url = _select_editor_url(selection_article)

    for response in (eo_client.get(url), eo_client.get(url, {"search": "editor"}, headers=SEARCH_HEADERS)):
        cache_control = response["Cache-Control"]
        assert "no-store" in cache_control, "no-store"
        assert "no-cache" in cache_control, "no-cache"
        assert "max-age=0" in cache_control, "max-age=0"


@pytest.mark.django_db
def test_confirm_editor_not_in_snapshot_is_rejected(selection_article, eo_client, editors, section_editor):
    """An editor pk absent from the snapshot (stale or tampered) makes the form invalid."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    session = eo_client.session
    store_snapshot(session, selection_article, load_snapshot(session, selection_article)[:2])
    session.save()

    response = eo_client.post(url, _confirm_data(editors[2]))

    assert response.status_code == 200, "form re-rendered"
    assert "selected_editor" in response.context["form"].errors, "chosen editor rejected"
    assert _current_editor(selection_article) == section_editor.janeway_account, "nothing assigned"
    assert not AutomaticAssignmentAudit.objects.exists(), "no audit"


@pytest.mark.django_db
def test_confirm_rolls_back_the_assignment_when_the_audit_fails(selection_article, eo_client, editors, section_editor):
    """Assignment and audit are stored in one transaction."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)

    with mock.patch("plugins.wjs_review.forms.record_manual_selection_audit", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            eo_client.post(url, _confirm_data(editors[1]))

    assert _current_editor(selection_article) == section_editor.janeway_account, "assignment rolled back"


@pytest.mark.django_db
def test_first_assignment_records_the_audit(review_settings, submitted_article, eo_client, editors):
    """An article without editor: nothing to exclude, the AssignToEditor path records the manual round."""
    workflow = submitted_article.articleworkflow
    workflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    workflow.save()
    url = _select_editor_url(submitted_article)
    eo_client.get(url)
    assert set(editors) <= {
        c.editor for c in load_snapshot(eo_client.session, submitted_article)
    }, "every section editor in the snapshot"

    response = eo_client.post(url, _confirm_data(editors[0]))

    assert response.status_code == 302, "confirm redirects"
    assert _current_editor(submitted_article) == editors[0], "editor assigned"
    audit = AutomaticAssignmentAudit.objects.get(article=submitted_article)
    assert audit.algorithm == AutomaticAssignmentAudit.Algorithms.MANUAL, "manual algorithm"
    assert audit.candidates.get(selected=True).editor == editors[0], "chosen editor selected"


@pytest.mark.django_db
def test_authors_are_not_listed_but_the_current_editor_is(selection_article, eo_client, editors, section_editor):
    """The article's authors are neither shown nor stored; the current editor is (marked, not selectable)."""
    FrozenAuthor.objects.create(article=selection_article, author=editors[2], order=99)

    response = eo_client.get(_select_editor_url(selection_article))

    listed = {c.editor for c in response.context["candidates"]}
    stored = {c.editor for c in load_snapshot(eo_client.session, selection_article)}
    current = section_editor.janeway_account
    assert listed == stored == {editors[0], editors[1], current}, "non-author editors listed and stored"
    assert current in listed, "current editor listed"
    assert not listed & set(selection_article.author_accounts.all()), "authors not listed"


def _issue(journal, issue_type, managing_editors, article):
    issue = Issue.objects.create(
        issue_title="An issue",
        short_name="an-issue",
        journal=journal,
        date_open=timezone.now() - timezone.timedelta(days=1),
        date_close=timezone.now() + timezone.timedelta(days=1),
        issue_type=issue_type,
    )
    issue.managing_editors.set(managing_editors)
    issue.articles.add(article)
    # Article.primary_issue is set by a signal on the m2m save
    article.refresh_from_db()
    assert article.primary_issue == issue, "precondition: primary issue set"
    return issue


@pytest.mark.django_db
def test_special_issue_managing_editors_listed_first_keeping_their_rank(
    selection_article, eo_client, editors, journal, section_editor
):
    """In a special issue the managing editors come first with their algorithm rank; the stored order is unchanged."""
    _issue(journal, IssueType.objects.get(journal=journal, code="collection"), [editors[2]], selection_article)

    response = eo_client.get(_select_editor_url(selection_article))

    shown = response.context["candidates"]
    current = section_editor.janeway_account
    assert [c.editor for c in shown] == [editors[2], editors[0], editors[1], current], "managing editor first"
    assert [c.rank for c in shown] == [3, 1, 2, None], "ranks unchanged"
    assert response.context["managing_editor_ids"] == {editors[2].pk}, "managing editors of the special issue"
    stored = load_snapshot(eo_client.session, selection_article)
    assert [c.editor for c in stored] == [*editors, current], "stored in algorithm order"


@pytest.mark.django_db
def test_non_special_issue_order_is_plain_rank_order(
    selection_article, eo_client, editors, journal, issue_type, section_editor
):
    """An issue that is not a special issue does not reorder, even with managing editors."""
    _issue(journal, issue_type, [editors[2]], selection_article)

    response = eo_client.get(_select_editor_url(selection_article))

    assert [c.editor for c in response.context["candidates"]] == [
        editors[0],
        editors[1],
        editors[2],
        section_editor.janeway_account,
    ], "plain algorithm order"
    assert [c.rank for c in response.context["candidates"]] == [1, 2, 3, None], "plain rank order"
    assert response.context["managing_editor_ids"] == set(), "no managing editors for a non-special issue"


@pytest.mark.django_db
def test_jcom_journal_uses_the_default_algorithm_ranking(selection_article, eo_client, journal):
    """The page shows the default algorithm's calculation whatever assignment function the journal uses."""

    def _shown(function):
        with override_settings(WJS_ARTICLE_ASSIGNMENT_FUNCTIONS={None: function, journal.code: function}):
            response = eo_client.get(_select_editor_url(selection_article))
        return [(c.editor, c.rank) for c in response.context["candidates"]]

    jcom = _shown("plugins.wjs_review.events.assignment.jcom_assign_editors_to_articles")
    default = _shown("plugins.wjs_review.events.assignment.default_assign_editors_to_articles")

    assert jcom == default, "same list as the default algorithm"
    assert [rank for _editor, rank in jcom] == [1, 2, 3, None], "default ranking (current editor unranked)"


@pytest.mark.django_db
def test_form_with_snapshot_rejects_editor_outside_snapshot(selection_article, fake_request, eo_user, editors):
    """With a snapshot the form accepts only its editors, whatever ``selectable_editors`` holds."""
    fake_request.user = eo_user.janeway_account
    form = SupervisorAssignEditorForm(
        data=_confirm_data(editors[2]),
        user=eo_user,
        request=fake_request,
        instance=selection_article.articleworkflow,
        selectable_editors=get_user_model().objects.filter(pk__in=[e.pk for e in editors]),
        snapshot=[_candidate(editors[0], 1), _candidate(editors[1], 2)],
    )

    assert not form.is_valid(), "form invalid"
    assert "selected_editor" in form.errors, "chosen editor rejected"


# --- Section editors without workload parameters, snapshot lifecycle ----------------------------------------------


@pytest.mark.django_db
def test_dry_run_with_flag_lists_section_editor_without_parameters(review_settings, audited_article, editors, journal):
    """A section editor with no StaffWorkloadParameters row is listed unranked with the flag, and only with it."""
    StaffWorkloadParameters.objects.filter(user=editors[1], journal=journal).delete()

    with_flag = explain_default_assignment_candidates(audited_article, include_all_section_editors=True)
    without_flag = explain_default_assignment_candidates(audited_article)

    unconfigured = _by_editor(with_flag)[editors[1]]
    assert unconfigured.rank is None, "not ranked"
    assert unconfigured.reason == REASON_NOT_AVAILABLE, "not available"
    assert unconfigured.matching_keywords_count == 0, "no shared keyword"
    assert unconfigured.shared_keywords == [], "no shared keywords"
    assert unconfigured.keyword_score is None, "no keyword score"
    assert unconfigured.monthly_workload is None, "no monthly workload"
    assert unconfigured.workload_30d is None, "no 30-day workload"
    assert unconfigured.workload_cap is None, "no workload cap"
    assert [c.editor for c in with_flag] == [editors[0], editors[2], editors[1]], "after the ranked editors"
    assert editors[1] not in {c.editor for c in without_flag}, "default path unchanged"


@pytest.mark.django_db
def test_dry_run_with_flag_skips_author_without_parameters(review_settings, audited_article, editors, journal):
    """An author with the section-editor role and no parameters row is still excluded."""
    StaffWorkloadParameters.objects.filter(user=editors[2], journal=journal).delete()
    FrozenAuthor.objects.create(article=audited_article, author=editors[2], order=99)

    candidates = explain_default_assignment_candidates(audited_article, include_all_section_editors=True)

    assert editors[2] not in {c.editor for c in candidates}, "author excluded"


@pytest.mark.django_db
def test_section_editor_without_parameters_is_listed_and_selectable(selection_article, eo_client, editors, journal):
    """The page lists an editor without parameters row; confirming it records it as the chosen, unranked candidate."""
    StaffWorkloadParameters.objects.filter(user=editors[2], journal=journal).delete()
    url = _select_editor_url(selection_article)

    response = eo_client.get(url)

    assert editors[2] in {c.editor for c in response.context["candidates"]}, "listed"
    response = eo_client.post(url, _confirm_data(editors[2]))
    assert response.status_code == 302, "accepted"
    assert _current_editor(selection_article) == editors[2], "editor without parameters assigned"
    row = AutomaticAssignmentAudit.objects.get(article=selection_article).candidates.get(selected=True)
    assert row.editor == editors[2], "chosen editor recorded"
    assert row.rank is None, "recorded unranked"


@pytest.mark.django_db
def test_successful_confirm_clears_the_snapshot(selection_article, eo_client, editors, section_editor):
    """After a successful confirm the snapshot is gone: a stale re-POST assigns nothing and refreshes the list."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    eo_client.post(url, _confirm_data(editors[1]))

    assert load_snapshot(eo_client.session, selection_article) is None, "snapshot removed"
    response = eo_client.post(url, _confirm_data(editors[0]))
    assert response.status_code == 200, "page re-rendered"
    assert REFRESHED_MESSAGE in response.content.decode(), "refreshed notice shown"
    assert _current_editor(selection_article) == editors[1], "second POST assigned nothing"
    assert AutomaticAssignmentAudit.objects.filter(article=selection_article).count() == 1, "no second audit"


# --- Page rendering ---------------------------------------------------------------------------------------------

EXPECTED_HEADERS = [
    "Rank",
    "Editor",
    "Matching keywords",
    "Keyword score",
    "Workload cap",
    "Available workload",
    "Available (30-day)",
    "Special Issue",
    "Completed (last 365 days)",
    "Pending",
    "Select",
]


def _soup(response):
    return BeautifulSoup(response.content.decode(), "html.parser")


def _rows(soup):
    """Return the table body rows as lists of cells, keyed by the selectable editor's pk."""
    rows = {}
    for tr in soup.select("table#editors tbody tr"):
        radio = tr.select_one("input[name=selected_editor]")
        cells = [" ".join(cell.get_text().split()) for cell in tr.find_all(["td", "th"])]
        rows[int(radio["value"])] = cells
    return rows


@pytest.fixture
def director_client(director):
    client = Client()
    client.force_login(director.janeway_account)
    return client


@pytest.mark.django_db
def test_page_has_audit_layout(selection_article, eo_client):
    """Article header with a link to the article page, scores help, one candidates table, no summary list."""
    soup = _soup(eo_client.get(_select_editor_url(selection_article)))

    article_link = reverse("wjs_article_details", args=(selection_article.articleworkflow.pk,))
    assert soup.select_one(f"a[href='{article_link}']"), "link to the article page"
    header = " ".join(soup.select_one("h2.fs-4.mb-3").get_text().split())
    assert header.startswith(f"{selection_article.pk} - {selection_article.title}"), "article header"
    assert soup.select_one("#audit-scores-help"), "scores help"
    assert len(soup.select("table#editors")) == 1, "one candidates table"
    assert not [dl for dl in soup.select("dl") if not dl.find_parent(class_="modal")], "no summary list"


@pytest.mark.django_db
def test_page_columns(selection_article, eo_client):
    """The table has the audit columns plus the selection ones, and no Outcome column."""
    soup = _soup(eo_client.get(_select_editor_url(selection_article)))

    headers = [" ".join(th.get_text().split()) for th in soup.select("table#editors thead th")]
    assert headers == EXPECTED_HEADERS, "audit columns plus the selection ones, no Outcome"


@pytest.mark.django_db
def test_page_rank_dash_for_unranked_and_markers_kept(selection_article, eo_client, editors, journal, section_editor):
    """Unranked editors show a dash as rank, keep their markers and stay selectable."""
    StaffWorkloadParameters.objects.filter(user=editors[1], journal=journal).update(
        vacancy_start=timezone.localdate() - timezone.timedelta(days=1),
        vacancy_end=timezone.localdate() + timezone.timedelta(days=10),
    )
    StaffWorkloadParameters.objects.filter(user=editors[2], journal=journal).update(brake_on=-1)
    PastEditorAssignment.objects.create(
        article=selection_article,
        editor=editors[0],
        date_assigned=timezone.now() - timezone.timedelta(days=5),
        date_unassigned=timezone.now() - timezone.timedelta(days=2),
    )

    soup = _soup(eo_client.get(_select_editor_url(selection_article)))

    rows = _rows(soup)
    assert rows[editors[0].pk][0] == "1", "ranked editor shows its rank"
    assert "past editor" in rows[editors[0].pk][1], "past editor marker kept"
    assert rows[editors[1].pk][0] == "—", "unavailable editor is unranked"
    assert "Unavailable" in rows[editors[1].pk][1], "unavailable marker kept"
    assert rows[editors[2].pk][0] == "—", "disabled editor is unranked"
    assert "Permanently disabled" in rows[editors[2].pk][1], "permanently disabled marker kept"
    assert set(rows) == {editor.pk for editor in [*editors, section_editor.janeway_account]}, "every row has its radio"


@pytest.mark.django_db
def test_page_shows_keywords_without_the_setting(selection_article, eo_client, editors):
    """The keyword columns are always shown (no per-journal setting is consulted)."""
    soup = _soup(eo_client.get(_select_editor_url(selection_article)))

    row = _rows(soup)[editors[0].pk]
    assert "Matching keywords" in [
        " ".join(th.get_text().split()) for th in soup.select("table#editors thead th")
    ], "keyword columns shown"
    assert row[2].startswith("2"), "matching keyword count"
    assert "(article 50, editor 100)" in row[2], "shared keywords listed"
    assert row[3].endswith("%"), "keyword score shown"


@pytest.mark.django_db
def test_special_issue_column(selection_article, eo_client, editors, journal, issue_type):
    """The special issue title is shown for managing editors only, and nowhere without a special issue."""
    special_issue_cell = EXPECTED_HEADERS.index("Special Issue")
    url = _select_editor_url(selection_article)
    rows = _rows(_soup(eo_client.get(url)))
    assert {cells[special_issue_cell] for cells in rows.values()} == {""}, "empty without an issue"

    _issue(journal, issue_type, [editors[2]], selection_article)
    rows = _rows(_soup(eo_client.get(url)))
    assert {cells[special_issue_cell] for cells in rows.values()} == {""}, "empty for a non special issue"

    selection_article.primary_issue.issue_type = IssueType.objects.get(journal=journal, code="collection")
    selection_article.primary_issue.save()
    rows = _rows(_soup(eo_client.get(url)))
    assert rows[editors[2].pk][special_issue_cell] == "An issue", "title for the managing editor"
    assert rows[editors[0].pk][special_issue_cell] == "", "empty for the others"
    assert rows[editors[1].pk][special_issue_cell] == "", "empty Special Issue cell for non-managing editors"


@pytest.mark.django_db
def test_page_for_director_matches_eo(selection_article, eo_client, director_client, editors):
    """The director sees the same table as the EO."""
    url = _select_editor_url(selection_article)

    eo_rows = _rows(_soup(eo_client.get(url)))
    director_response = director_client.get(url)

    assert director_response.status_code == 200, "director can open the page"
    assert _rows(_soup(director_response)) == eo_rows, "director sees the same rows as the EO"


@pytest.mark.django_db
def test_page_no_available_editor_renders_all_dashes_and_selectable(
    selection_article, eo_client, editors, journal, section_editor
):
    """With no available editor every rank is a dash, the rows stay selectable and confirming audits the choice."""
    StaffWorkloadParameters.objects.filter(user__in=editors, journal=journal).update(enabled=False)
    url = _select_editor_url(selection_article)

    response = eo_client.get(url)

    assert response.status_code == 200, "page renders"
    soup = _soup(response)
    rows = _rows(soup)
    assert set(rows) == {editor.pk for editor in [*editors, section_editor.janeway_account]}, "all candidates listed"
    assert not any(_radio(soup, editor).has_attr("disabled") for editor in editors), "all but the current selectable"
    assert {cells[0] for cells in rows.values()} == {"—"}, "every rank is a dash"

    response = eo_client.post(url, _confirm_data(editors[1]))

    assert response.status_code == 302, "confirm redirects"
    assert _current_editor(selection_article) == editors[1], "chosen editor assigned"
    audit = AutomaticAssignmentAudit.objects.get(article=selection_article)
    assert audit.algorithm == AutomaticAssignmentAudit.Algorithms.MANUAL, "manual algorithm"
    chosen = audit.candidates.get(selected=True)
    assert chosen.editor == editors[1], "chosen editor recorded"
    assert chosen.rank is None, "the unranked chosen candidate is recorded as such"


@pytest.mark.django_db
def test_page_article_without_keywords_shows_dashes(selection_article, eo_client, editors):
    """An article without keywords shows dashes as keyword score and no shared keywords."""
    selection_article.keywords.clear()
    selection_article.keywordarticle_set.all().delete()

    response = eo_client.get(_select_editor_url(selection_article))

    assert response.status_code == 200, "page renders"
    rows = _rows(_soup(response))
    assert rows, "candidates listed"
    for cells in rows.values():
        assert cells[3] == "—", "no keyword score"
        assert cells[2] == "0", "no matching keywords"


@pytest.mark.django_db
def test_refreshed_notice_shown_once_on_post_without_snapshot(selection_article, eo_client, editors):
    """A POST without snapshot shows the refreshed notice once, and no confusing field error."""
    response = eo_client.post(_select_editor_url(selection_article), _confirm_data(editors[1]))

    content = response.content.decode()
    assert content.count(REFRESHED_MESSAGE) == 1, "notice shown once"
    assert "Select a valid choice" not in content, "no confusing second message"


def _article_audit_soup(eo_user, article):
    client = Client()
    client.force_login(eo_user)
    response = client.get(reverse("wjs-automatic-assignment-audit-article", args=(article.pk,)))
    assert response.status_code == 200, "form re-rendered"
    return BeautifulSoup(response.content.decode(), "html.parser")


@pytest.mark.django_db
def test_article_audit_page_shows_manual_round(article, editors, eo_user):
    """A manual round shows its algorithm, the candidates in stored order and only the chosen row highlighted."""
    candidates = [_candidate(editors[1], 1), _candidate(editors[2], 2), _candidate(editors[0], None)]
    record_manual_selection_audit(article=article, editor=editors[2], candidates=candidates)

    soup = _article_audit_soup(eo_user, article)

    assert "Manual selection" in soup.select_one("section h3").get_text(), "manual round label in the header"
    rows = soup.select("section table tbody tr")
    names = [row.select_one("th").get_text(strip=True) for row in rows]
    assert names == [editor.full_name() for editor in (editors[1], editors[2], editors[0])], "stored order"
    assert ["table-success" in (row.get("class") or []) for row in rows] == [
        False,
        True,
        False,
    ], "only the chosen editor highlighted"


@pytest.mark.django_db
def test_article_audit_page_manual_round_candidates_heading(article, editors, eo_user):
    """A manual round's candidates heading names the ranked journal editors; automatic rounds keep the keyword one."""
    record_manual_selection_audit(article=article, editor=editors[0], candidates=[_candidate(editors[0], 1)])
    automatic = AutomaticAssignmentAudit.objects.create(
        article=article, editor=editors[1], algorithm=AutomaticAssignmentAudit.Algorithms.DEFAULT
    )
    automatic.candidates.create(editor=editors[1], position=1, rank=1, selected=True)

    soup = _article_audit_soup(eo_user, article)

    headings = {
        section["aria-labelledby"]: section.select_one("h4").get_text(strip=True)
        for section in soup.select("section.card")
    }
    assert (
        headings[f"audit-{automatic.pk}-heading"] == "Editors sharing at least 1 keyword with the manuscript"
    ), "automatic rounds keep their heading"
    manual_headings = [text for key, text in headings.items() if key != f"audit-{automatic.pk}-heading"]
    assert manual_headings == [
        "Journal editors ranked by the assignment algorithm"
    ], "manual rounds use their own heading"


@pytest.mark.django_db
def test_audit_list_shows_manual_row_figures(article, editors, eo_user):
    """The list row of a manual round shows the chosen editor's figures, not dashes."""
    chosen = _candidate(
        editors[0], 1, keyword_score=0.5, matching_keywords_count=3, monthly_workload=4, workload_30d=6, workload_cap=9
    )
    record_manual_selection_audit(article=article, editor=editors[0], candidates=[chosen])
    client = Client()
    client.force_login(eo_user)

    soup = BeautifulSoup(client.get(reverse("wjs-automatic-assignment-audit")).content.decode(), "html.parser")

    headers = [th.get_text(strip=True) for th in soup.select("table thead th")]
    cells = [td.get_text(strip=True) for td in soup.select("table tbody tr")[0].select("td")]
    first_figure = next(i for i, header in enumerate(headers) if header.startswith("Matching"))
    assert cells[first_figure:] == [
        "3",
        "—",
        "50%",
        "9",
        "4",
        "6",
    ], "count, max weight (unknown), score, cap, workload, 30d"
    assert cells[next(i for i, header in enumerate(headers) if header == "Rank")] == "1", "the pick's rank"
    assert cells[next(i for i, header in enumerate(headers) if header == "Selection")] == "Manual", "a manual round"


def test_editor_keywords_visibility_setting_and_filter_are_gone():
    from django.conf import settings
    from django.template.backends.django import get_installed_libraries
    from django.template.library import import_library

    old_setting = "WJS_SHOW_" + "EDITOR_KEYWORDS"  # split so that grepping for the removed name finds nothing
    old_filter = "show_" + "editor_keywords"
    assert not hasattr(settings, old_setting), "setting removed"
    library = import_library(get_installed_libraries()["wjs_review"])
    assert old_filter not in library.filters, "filter unregistered"


# --- Snapshot bound per session ---------------------------------------------------------------------------------


def _stand_in(pk):
    """An article stand-in: the snapshot functions only use the pk."""
    return SimpleNamespace(pk=pk)


def _stored_pks(session):
    prefix = SESSION_KEY_TEMPLATE.format(article_pk="")
    return {int(key.removeprefix(prefix)) for key in session if key.startswith(prefix) and key != SESSION_INDEX_KEY}


def test_store_snapshot_evicts_the_oldest_beyond_the_limit():
    """Storing one snapshot more than the limit drops the least recently stored one."""
    session = {}
    for pk in range(1, MAX_SNAPSHOTS + 2):
        store_snapshot(session, _stand_in(pk), [])

    assert MAX_SNAPSHOTS == 10, "ten snapshots per session"
    assert _stored_pks(session) == set(range(2, MAX_SNAPSHOTS + 2)), "the oldest snapshot is evicted"
    assert session[SESSION_INDEX_KEY] == list(range(2, MAX_SNAPSHOTS + 2)), "index oldest first"


def test_store_snapshot_again_refreshes_recency():
    """Re-storing an article's snapshot makes it the most recent, so the next eviction spares it."""
    session = {}
    for pk in range(1, MAX_SNAPSHOTS + 1):
        store_snapshot(session, _stand_in(pk), [])
    store_snapshot(session, _stand_in(1), [])

    store_snapshot(session, _stand_in(MAX_SNAPSHOTS + 1), [])

    assert 1 in _stored_pks(session), "refreshed snapshot kept"
    assert 2 not in _stored_pks(session), "the least recently stored one is evicted instead"
    assert session[SESSION_INDEX_KEY][-2:] == [1, MAX_SNAPSHOTS + 1], "refreshed article moved to the end"


def test_clear_snapshot_removes_it_from_the_index():
    """Clearing a snapshot drops both the payload and its index entry."""
    session = {}
    store_snapshot(session, _stand_in(1), [])
    store_snapshot(session, _stand_in(2), [])

    clear_snapshot(session, _stand_in(1))

    assert _stored_pks(session) == {2}, "payload removed"
    assert session[SESSION_INDEX_KEY] == [2], "index entry removed"


@pytest.mark.django_db
def test_bounded_snapshots_stay_separate_per_article(article, submitted_article, editors):
    """With the bound in place two articles still keep their own snapshots."""
    session = {}
    first = _snapshot_candidates(editors)
    second = [_candidate(editors[2], 1, keyword_score=1.0)]

    store_snapshot(session, article, first)
    store_snapshot(session, submitted_article, second)

    assert load_snapshot(session, article) == first, "first article keeps its snapshot"
    assert load_snapshot(session, submitted_article) == second, "second article keeps its snapshot"
    assert session[SESSION_INDEX_KEY] == [article.pk, submitted_article.pk], "both indexed"


@pytest.mark.django_db
def test_invalid_confirm_keeps_the_snapshot(selection_article, eo_client, editors):
    """An invalid POST (editor not in the snapshot) leaves the snapshot in place for the next attempt."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    session = eo_client.session
    store_snapshot(session, selection_article, load_snapshot(session, selection_article)[:2])
    session.save()
    before = load_snapshot(eo_client.session, selection_article)

    response = eo_client.post(url, _confirm_data(editors[2]))

    assert response.status_code == 200, "form re-rendered"
    assert load_snapshot(eo_client.session, selection_article) == before, "snapshot kept"


# --- Outcome of a manual round --------------------------------------------------------------------------------------


def _algorithm_snapshot(editors):
    """A snapshot as the dry run returns it: rank 1 has the ``selected`` reason, an unranked editor last."""
    return [
        _candidate(editors[0], 1, reason=REASON_SELECTED),
        _candidate(editors[1], 2, reason=REASON_LOWER_SCORE),
        _candidate(editors[2], None, reason=REASON_NOT_AVAILABLE),
    ]


def _stored_reasons(audit):
    return [row.reason for row in audit.candidates.order_by("position")]


@pytest.mark.django_db
def test_manual_audit_marks_only_the_chosen_editor_as_selected(article, editors):
    """Choosing rank 2: it reads "selected", the algorithm's rank 1 "highest ranked, not selected", others as is."""
    audit = record_manual_selection_audit(article=article, editor=editors[1], candidates=_algorithm_snapshot(editors))

    reasons = _stored_reasons(audit)
    assert reasons == [REASON_NOT_SELECTED, REASON_SELECTED, REASON_NOT_AVAILABLE], "only the chosen one selected"
    assert reasons.count(REASON_SELECTED) == 1, "exactly one selected row"
    assert REASON_NOT_SELECTED == "highest ranked, not selected", "wording of the not-selected rank 1"


@pytest.mark.django_db
def test_manual_audit_choosing_rank_one_keeps_the_reasons(article, editors):
    """Choosing the algorithm's rank 1 stores the snapshot reasons unchanged."""
    snapshot = _algorithm_snapshot(editors)

    audit = record_manual_selection_audit(article=article, editor=editors[0], candidates=snapshot)

    assert _stored_reasons(audit) == [c.reason for c in snapshot], "reasons as in the snapshot"


@pytest.mark.django_db
def test_manual_audit_unranked_chosen_editor_is_selected(article, editors):
    """An unranked chosen editor reads "selected"; the algorithm's rank 1 does not."""
    audit = record_manual_selection_audit(article=article, editor=editors[2], candidates=_algorithm_snapshot(editors))

    assert _stored_reasons(audit) == [REASON_NOT_SELECTED, REASON_LOWER_SCORE, REASON_SELECTED], "chosen one selected"


@pytest.mark.django_db
def test_manual_audit_does_not_mutate_the_snapshot(article, editors):
    """The candidates passed in keep their reasons."""
    snapshot = _algorithm_snapshot(editors)

    record_manual_selection_audit(article=article, editor=editors[1], candidates=snapshot)

    assert [c.reason for c in snapshot] == [REASON_SELECTED, REASON_LOWER_SCORE, REASON_NOT_AVAILABLE], "unchanged"
    assert not any(c.selected for c in snapshot), "selected flag untouched"


@pytest.mark.django_db
def test_automatic_audit_keeps_the_algorithm_reasons(article, editors):
    """Automatic rounds store the reasons as given (the manual rewrite does not apply)."""
    snapshot = _algorithm_snapshot(editors)

    audit = record_automatic_assignment_audit(
        article=article, editor=editors[0], algorithm="default", matched_by_keyword=True, candidates=snapshot
    )

    assert _stored_reasons(audit) == [REASON_SELECTED, REASON_LOWER_SCORE, REASON_NOT_AVAILABLE], "reasons as given"


@pytest.mark.django_db
def test_article_audit_page_manual_round_shows_one_selected_outcome(selection_article, eo_client, editors, eo_user):
    """After confirming a non-rank-1 editor, only the highlighted row of the manual round reads "selected"."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    eo_client.post(url, _confirm_data(editors[1]))
    audit = AutomaticAssignmentAudit.objects.get(article=selection_article)

    soup = _article_audit_soup(eo_user.janeway_account, selection_article)

    rows = soup.select(f"section[aria-labelledby='audit-{audit.pk}-heading'] table tbody tr")
    assert rows, "manual round table rendered"
    outcomes = [" ".join(row.find_all(["td", "th"])[2].get_text().split()) for row in rows]
    assert outcomes.count("selected") == 1, "exactly one selected outcome"
    selected_row = rows[outcomes.index("selected")]
    assert "table-success" in (selected_row.get("class") or []), "the selected outcome is the highlighted row"
    assert "highest ranked, not selected" in outcomes, "the algorithm's rank 1 is marked not selected"


# --- Current editor in the list -------------------------------------------------------------------------------------


def _editor_cell(soup, editor):
    return _rows(soup)[editor.pk][1]


@pytest.mark.django_db
def test_page_lists_the_current_editor_marked_and_not_selectable(
    selection_article, eo_client, editors, section_editor
):
    """The current editor is listed with its marker and a disabled radio; authors are still not listed."""
    FrozenAuthor.objects.create(article=selection_article, author=editors[2], order=99)
    current = section_editor.janeway_account

    response = eo_client.get(_select_editor_url(selection_article))

    soup = _soup(response)
    assert current in {c.editor for c in response.context["candidates"]}, "current editor listed"
    assert current in {c.editor for c in load_snapshot(eo_client.session, selection_article)}, "and stored"
    assert "current editor" in _editor_cell(soup, current), "current editor marker"
    assert "past editor" not in _editor_cell(soup, current), "no past editor marker on the current editor"
    radio = _radio(soup, current)
    assert radio.has_attr("disabled"), "current editor not selectable"
    assert not radio.has_attr("hx-get"), "no htmx request for the current editor"
    assert soup.select_one(f"label[for=selected-editor-{current.pk}]"), "accessible label kept"
    assert not _radio(soup, editors[0]).has_attr("disabled"), "other editors selectable"
    assert "current editor" not in _editor_cell(soup, editors[0]), "marker only on the current editor"
    assert editors[2] not in {c.editor for c in response.context["candidates"]}, "authors not listed"


@pytest.mark.django_db
def test_confirm_current_editor_is_rejected(selection_article, eo_client, section_editor):
    """Choosing the current editor (tampered POST) is an invalid choice: nothing assigned, snapshot kept."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    before = load_snapshot(eo_client.session, selection_article)

    response = eo_client.post(url, _confirm_data(section_editor.janeway_account))

    assert response.status_code == 200, "form re-rendered"
    assert "selected_editor" in response.context["form"].errors, "invalid choice"
    assert _current_editor(selection_article) == section_editor.janeway_account, "nothing assigned"
    assert not AutomaticAssignmentAudit.objects.exists(), "no audit"
    assert load_snapshot(eo_client.session, selection_article) == before, "snapshot kept"


@pytest.mark.django_db
def test_stored_round_contains_the_current_editor_and_the_dry_run_ranks(
    selection_article, eo_client, editors, section_editor
):
    """The stored round lists the current editor as such, with the dry run's ranks for every candidate."""
    url = _select_editor_url(selection_article)
    eo_client.get(url)
    dry_run = explain_default_assignment_candidates(selection_article, include_all_section_editors=True)

    eo_client.post(url, _confirm_data(editors[1]))

    rows = list(AutomaticAssignmentAudit.objects.get(article=selection_article).candidates.order_by("position"))
    assert [row.editor for row in rows] == [c.editor for c in dry_run], "every dry run candidate stored"
    assert [row.rank for row in rows] == [c.rank for c in dry_run], "ranks as in the dry run, no gaps"
    current_row = next(row for row in rows if row.editor == section_editor.janeway_account)
    assert current_row.reason == REASON_PAST_EDITOR, "past editor marked"
    assert [row.reason for row in rows].count(REASON_SELECTED) == 1, "one selected row"


@pytest.mark.django_db
def test_opening_the_page_without_selecting_stores_no_round(selection_article, eo_client, section_editor):
    """No selection, no round: the current editor is not replaced, so nobody is stored as past editor."""
    url = _select_editor_url(selection_article)

    eo_client.get(url)
    eo_client.get(url)

    assert not AutomaticAssignmentAudit.objects.exists(), "opening (twice) the page records nothing"
    assert _current_editor(selection_article) == section_editor.janeway_account, "editor unchanged"


@pytest.mark.django_db
def test_first_assignment_has_no_current_editor_row(review_settings, submitted_article, eo_client, editors):
    """Without a current editor nothing is marked as such."""
    workflow = submitted_article.articleworkflow
    workflow.state = ArticleWorkflow.ReviewStates.EDITOR_TO_BE_SELECTED
    workflow.save()
    url = _select_editor_url(submitted_article)
    response = eo_client.get(url)
    assert "current editor" not in response.content.decode(), "no current editor marker"

    eo_client.post(url, _confirm_data(editors[0]))

    reasons = [row.reason for row in AutomaticAssignmentAudit.objects.get(article=submitted_article).candidates.all()]
    assert REASON_PAST_EDITOR not in reasons, "no current editor row"


@pytest.mark.django_db
def test_consecutive_manual_selections_keep_the_outgoing_editor(selection_article, eo_client, editors):
    """Three selections A, B, C: each round stores the previous choice as current editor; the 4th page marks them."""
    url = _select_editor_url(selection_article)
    for editor in editors:
        eo_client.get(url)
        response = eo_client.post(url, _confirm_data(editor))
        assert response.status_code == 302, f"{editor} assigned"

    soup = _soup(eo_client.get(url))

    assert "past editor" in _editor_cell(soup, editors[0]), "A is a past editor"
    assert "past editor" in _editor_cell(soup, editors[1]), "B is a past editor"
    assert "current editor" in _editor_cell(soup, editors[2]), "C is the current editor"
    assert "past editor" not in _editor_cell(soup, editors[2]), "current wins over past"
    assert _radio(soup, editors[2]).has_attr("disabled"), "C not selectable"
    rounds = list(AutomaticAssignmentAudit.objects.filter(article=selection_article).order_by("pk"))
    assert len(rounds) == 3, "one round per selection"
    for previous, audit in zip(editors, rounds[1:]):
        row = audit.candidates.get(editor=previous)
        assert row.reason == REASON_PAST_EDITOR, f"{previous} stored as past editor"


@pytest.mark.django_db
def test_manual_audit_current_editor_at_rank_one_reads_past_editor(article, editors):
    """The replaced editor at rank 1 reads "past editor", not "highest ranked, not selected"."""
    audit = record_manual_selection_audit(
        article=article, editor=editors[1], candidates=_algorithm_snapshot(editors), current_editor=editors[0]
    )

    reasons = _stored_reasons(audit)
    assert reasons == [REASON_PAST_EDITOR, REASON_SELECTED, REASON_NOT_AVAILABLE], "replaced, chosen, unchanged"
    assert reasons.count(REASON_SELECTED) == 1, "exactly one selected row"
    assert REASON_NOT_SELECTED not in reasons, "no highest-ranked-not-selected row"


@pytest.mark.django_db
def test_migration_renames_current_editor_reason_on_manual_rounds_only(article, editors):
    """Rounds stored with the old "current editor" wording are rewritten; automatic rounds and the rest are left."""
    migration = importlib.import_module("wjs.plugins.wjs_review.migrations.0028_manual_audit_past_editor_reason")
    manual = record_manual_selection_audit(
        article=article, editor=editors[1], candidates=_algorithm_snapshot(editors), current_editor=editors[0]
    )
    manual.candidates.filter(reason=REASON_PAST_EDITOR).update(reason=migration.OLD_REASON)
    automatic = record_manual_selection_audit(
        article=article, editor=editors[1], candidates=_algorithm_snapshot(editors), current_editor=editors[0]
    )
    automatic.candidates.filter(reason=REASON_PAST_EDITOR).update(reason=migration.OLD_REASON)
    AutomaticAssignmentAudit.objects.filter(pk=automatic.pk).update(
        algorithm=AutomaticAssignmentAudit.Algorithms.DEFAULT
    )

    migration.forwards(apps, None)

    assert _stored_reasons(manual) == [REASON_PAST_EDITOR, REASON_SELECTED, REASON_NOT_AVAILABLE], "manual migrated"
    assert migration.OLD_REASON in _stored_reasons(automatic), "automatic round untouched"

    migration.backwards(apps, None)

    assert migration.OLD_REASON in _stored_reasons(manual), "reversible"


@pytest.mark.django_db
def test_manual_audit_current_editor_keeps_other_reasons(article, editors):
    """Marking an unranked current editor leaves every other reason as computed (rank 1 not chosen)."""
    snapshot = _algorithm_snapshot(editors)

    audit = record_manual_selection_audit(
        article=article, editor=editors[1], candidates=snapshot, current_editor=editors[2]
    )

    assert _stored_reasons(audit) == [REASON_NOT_SELECTED, REASON_SELECTED, REASON_PAST_EDITOR], "others as before"
    assert [c.reason for c in snapshot] == [REASON_SELECTED, REASON_LOWER_SCORE, REASON_NOT_AVAILABLE], "not mutated"


@pytest.mark.django_db
def test_refresh_lists_the_current_editor_marked_and_disabled(selection_article, eo_client, editors, section_editor):
    """The refresh path (POST without snapshot) also lists the current editor, marked and not selectable."""
    current = section_editor.janeway_account

    response = eo_client.post(_select_editor_url(selection_article), _confirm_data(editors[1]))

    soup = _soup(response)
    assert REFRESHED_MESSAGE in response.content.decode(), "refresh path taken"
    assert "current editor" in _editor_cell(soup, current), "current editor marked"
    assert _radio(soup, current).has_attr("disabled"), "current editor not selectable"


@pytest.mark.django_db
def test_refresh_does_not_preselect_the_current_editor(selection_article, eo_client, section_editor):
    """A POST without snapshot choosing the current editor refreshes the list without preselecting it."""
    current = section_editor.janeway_account

    response = eo_client.post(_select_editor_url(selection_article), _confirm_data(current))

    soup = _soup(response)
    assert not soup.select("input[name=selected_editor][checked]"), "no radio preselected"
    assert response.context["preselected_editor_pk"] is None, "current editor not preselected"
    assert _current_editor(selection_article) == current, "nothing assigned"
