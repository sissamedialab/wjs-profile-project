"""Test the one-shot cleanup of the per-person EO attention conditions (wjs-help#207)."""

from datetime import timedelta
from io import StringIO
from typing import Callable

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.utils import timezone
from journal.models import Journal
from plugins.wjs_review import ac_service
from plugins.wjs_review.models import (
    AttentionCondition,
    PastEditorAssignment,
    WjsEditorAssignment,
)
from submission.models import Article

from wjs.jcom_profile import constants
from wjs.jcom_profile.models import JCOMProfile
from wjs.jcom_profile.utils import get_eo_user

Status = AttentionCondition.Status


def _create_eo_human(create_jcom_user: Callable, eo_group: Group, journal: Journal, name: str = "eo_human"):
    """Create an EO person: a member of the EO group, enrolled in the journal."""
    eo_human = create_jcom_user(name)
    eo_human.groups.add(eo_group)
    eo_human.add_account_role(constants.SECTION_EDITOR_ROLE, journal)
    return eo_human


def _row(article: Article, user, code: str) -> AttentionCondition | None:
    """Return the AC row of the user for the code on the article, or None if there is none."""
    return AttentionCondition.objects.filter(article=article, user=user, code=code).first()


def _set_status(ac: AttentionCondition, status: str, *, updated_at=None) -> None:
    """Force the status (and optionally the last update time) of a row, bypassing the service layer."""
    fields = {"status": status}
    if updated_at is not None:
        fields["updated_at"] = updated_at
    AttentionCondition.objects.filter(pk=ac.pk).update(**fields)


def test_codes_for_role_eo_includes_codes_outside_the_map():
    codes = ac_service.codes_for_role("eo")
    assert ac_service.EDITOR_IS_LATE in codes
    assert ac_service.PRODUCTION_EXPORT_SEND_FAILED in codes
    assert ac_service.BLACKLISTED_AUTHOR in codes
    assert ac_service.REVIEWER_LATE not in codes
    assert ac_service.EDITOR_NOT_SELECTED in ac_service.codes_for_role("director")


@pytest.mark.django_db
def test_cleanup_deletes_personal_eo_rows_in_any_status_and_keeps_the_system_row(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """Active, dismissed and already resolved per-person rows are all deleted; the shared row stays."""
    article = assigned_article
    eo_active = _create_eo_human(create_jcom_user, eo_group, journal, "eo_active")
    eo_resolved = _create_eo_human(create_jcom_user, eo_group, journal, "eo_resolved")
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, eo_active, ac_service.EDITOR_IS_LATE, "late")
    _set_status(ac_service.upsert_ac(article, eo_resolved, ac_service.EDITOR_IS_LATE, "late"), Status.RESOLVED)
    ac_service.upsert_ac(article, system_user, ac_service.EDITOR_IS_LATE, "late")

    result = ac_service.cleanup_personal_eo_acs()

    assert result == ac_service.EOCleanupResult(deleted=2, dismissals_carried=0)
    assert _row(article, eo_active, ac_service.EDITOR_IS_LATE) is None
    assert _row(article, eo_resolved, ac_service.EDITOR_IS_LATE) is None
    assert _row(article, system_user, ac_service.EDITOR_IS_LATE).status == Status.ACTIVE


@pytest.mark.django_db
def test_cleanup_carries_a_personal_dismissal_over_to_the_shared_row(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """EO1 dismissed, EO2 did not: the dismissal is the deliberate action, so the shared row becomes dismissed."""
    article = assigned_article
    eo_1 = _create_eo_human(create_jcom_user, eo_group, journal, "eo_1")
    eo_2 = _create_eo_human(create_jcom_user, eo_group, journal, "eo_2")
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    _set_status(ac_service.upsert_ac(article, eo_1, ac_service.MISSING_SOCIAL_MEDIA, "missing"), Status.DISMISSED)
    ac_service.upsert_ac(article, eo_2, ac_service.MISSING_SOCIAL_MEDIA, "missing")
    ac_service.upsert_ac(article, system_user, ac_service.MISSING_SOCIAL_MEDIA, "missing")

    result = ac_service.cleanup_personal_eo_acs()

    assert result == ac_service.EOCleanupResult(deleted=2, dismissals_carried=1)
    shared = _row(article, system_user, ac_service.MISSING_SOCIAL_MEDIA)
    assert shared.status == Status.DISMISSED
    assert shared.dismissed_by_id == eo_1.janeway_account.pk
    assert _row(article, eo_1, ac_service.MISSING_SOCIAL_MEDIA) is None
    assert _row(article, eo_2, ac_service.MISSING_SOCIAL_MEDIA) is None


@pytest.mark.django_db
def test_cleanup_records_the_most_recent_dismisser(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """When several EO people dismissed the same AC, the shared row records the most recent one."""
    article = assigned_article
    eo_early = _create_eo_human(create_jcom_user, eo_group, journal, "eo_early")
    eo_late = _create_eo_human(create_jcom_user, eo_group, journal, "eo_late")
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    now = timezone.now()
    early = ac_service.upsert_ac(article, eo_early, ac_service.EDITOR_IS_LATE, "late")
    late = ac_service.upsert_ac(article, eo_late, ac_service.EDITOR_IS_LATE, "late")
    _set_status(late, Status.DISMISSED, updated_at=now - timedelta(days=1))
    _set_status(early, Status.DISMISSED, updated_at=now - timedelta(days=3))
    ac_service.upsert_ac(article, system_user, ac_service.EDITOR_IS_LATE, "late")

    result = ac_service.cleanup_personal_eo_acs()

    assert result == ac_service.EOCleanupResult(deleted=2, dismissals_carried=1)
    assert _row(article, system_user, ac_service.EDITOR_IS_LATE).dismissed_by_id == eo_late.janeway_account.pk


@pytest.mark.django_db
def test_cleanup_keeps_an_existing_shared_dismissal(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """A shared row already dismissed keeps its own dismisser."""
    article = assigned_article
    eo_1 = _create_eo_human(create_jcom_user, eo_group, journal, "eo_1")
    eo_2 = _create_eo_human(create_jcom_user, eo_group, journal, "eo_2")
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    _set_status(ac_service.upsert_ac(article, eo_1, ac_service.EDITOR_IS_LATE, "late"), Status.DISMISSED)
    shared = ac_service.upsert_ac(article, system_user, ac_service.EDITOR_IS_LATE, "late")
    AttentionCondition.objects.filter(pk=shared.pk).update(status=Status.DISMISSED, dismissed_by=eo_2.janeway_account)

    result = ac_service.cleanup_personal_eo_acs()

    assert result == ac_service.EOCleanupResult(deleted=1, dismissals_carried=0)
    shared.refresh_from_db()
    assert (shared.status, shared.dismissed_by_id) == (Status.DISMISSED, eo_2.janeway_account.pk)


@pytest.mark.django_db
def test_cleanup_does_not_revive_a_resolved_shared_row(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """If the shared row is resolved the condition has ended: a personal dismissal is not carried over."""
    article = assigned_article
    eo_1 = _create_eo_human(create_jcom_user, eo_group, journal, "eo_1")
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    _set_status(ac_service.upsert_ac(article, eo_1, ac_service.EDITOR_IS_LATE, "late"), Status.DISMISSED)
    _set_status(ac_service.upsert_ac(article, system_user, ac_service.EDITOR_IS_LATE, "late"), Status.RESOLVED)

    result = ac_service.cleanup_personal_eo_acs()

    assert result == ac_service.EOCleanupResult(deleted=1, dismissals_carried=0)
    shared = _row(article, system_user, ac_service.EDITOR_IS_LATE)
    assert (shared.status, shared.dismissed_by_id) == (Status.RESOLVED, None)


@pytest.mark.django_db
def test_cleanup_keeps_a_row_that_another_role_produces(
    assigned_article: Article, eo_group: Group, director: JCOMProfile
):
    """The row (and its personal dismissal) of a role the person holds is theirs: kept, and not carried over."""
    article = assigned_article
    director.groups.add(eo_group)
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    own = ac_service.upsert_ac(article, director.janeway_account, ac_service.EDITOR_NOT_SELECTED, "no editor")
    _set_status(own, Status.DISMISSED)
    ac_service.upsert_ac(article, system_user, ac_service.EDITOR_NOT_SELECTED, "no editor")

    result = ac_service.cleanup_personal_eo_acs()

    assert result == ac_service.EOCleanupResult(deleted=0, dismissals_carried=0)
    assert _row(article, director.janeway_account, ac_service.EDITOR_NOT_SELECTED).status == Status.DISMISSED
    assert _row(article, system_user, ac_service.EDITOR_NOT_SELECTED).status == Status.ACTIVE


@pytest.mark.django_db
def test_cleanup_covers_former_eo_members(assigned_article: Article, create_jcom_user: Callable):
    article = assigned_article
    former = create_jcom_user("former_eo")
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, former, ac_service.TYPESETTER_LATE, "late")

    assert ac_service.cleanup_personal_eo_acs().deleted == 1

    assert _row(article, former, ac_service.TYPESETTER_LATE) is None


@pytest.mark.django_db
def test_cleanup_deletes_a_row_of_a_past_editor(assigned_article: Article, create_jcom_user: Callable):
    """A past editor is not a key role of the map: its EO-code row is deleted."""
    article = assigned_article
    past_editor = create_jcom_user("past_editor")
    PastEditorAssignment.objects.create(
        editor=past_editor,
        article=article,
        date_assigned=timezone.now() - timedelta(days=15),
        date_unassigned=timezone.now() - timedelta(days=5),
    )
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, past_editor, ac_service.EDITOR_IS_LATE, "late")

    assert ac_service.cleanup_personal_eo_acs().deleted == 1

    assert _row(article, past_editor, ac_service.EDITOR_IS_LATE) is None


@pytest.mark.django_db
def test_cleanup_keeps_a_row_of_the_current_editor_when_the_code_is_mapped_for_editor(assigned_article: Article):
    """AUTHOR_REVISION_LATE_ESCALATED is mapped for both "eo" and "editor": the current editor keeps the row."""
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, editor, ac_service.AUTHOR_REVISION_LATE_ESCALATED, "late")

    assert ac_service.cleanup_personal_eo_acs().deleted == 0

    assert _row(article, editor, ac_service.AUTHOR_REVISION_LATE_ESCALATED).status == Status.ACTIVE


@pytest.mark.django_db
def test_cleanup_deletes_a_row_of_a_current_reviewer(assigned_article_with_reviewer: Article):
    """No EO code is mapped for "reviewer": a current reviewer (normalised to "reviewer") loses the row."""
    article = assigned_article_with_reviewer
    reviewer = article.reviewassignment_set.get().reviewer
    assert not ac_service.codes_for_role("eo") & ac_service.codes_for_role("reviewer")
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, reviewer, ac_service.AUTHOR_REVISION_LATE_ESCALATED, "late")

    assert ac_service.cleanup_personal_eo_acs().deleted == 1

    assert _row(article, reviewer, ac_service.AUTHOR_REVISION_LATE_ESCALATED) is None


@pytest.mark.django_db
def test_cleanup_ignores_non_eo_codes(assigned_article: Article):
    article = assigned_article
    editor = WjsEditorAssignment.objects.get_current(article).editor
    AttentionCondition.objects.all().delete()
    ac_service.upsert_ac(article, editor, ac_service.REVIEWER_LATE, "late")

    assert ac_service.cleanup_personal_eo_acs().deleted == 0

    assert _row(article, editor, ac_service.REVIEWER_LATE).status == Status.ACTIVE


@pytest.mark.django_db
def test_cleanup_dry_run_and_idempotence(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    """A dry run counts both changes and writes nothing; a second real run finds nothing left."""
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    _set_status(ac_service.upsert_ac(article, eo_human, ac_service.EDITOR_IS_LATE, "late"), Status.DISMISSED)
    ac_service.upsert_ac(article, system_user, ac_service.EDITOR_IS_LATE, "late")
    expected = ac_service.EOCleanupResult(deleted=1, dismissals_carried=1)

    assert ac_service.cleanup_personal_eo_acs(dry_run=True) == expected
    assert _row(article, eo_human, ac_service.EDITOR_IS_LATE).status == Status.DISMISSED
    assert _row(article, system_user, ac_service.EDITOR_IS_LATE).status == Status.ACTIVE

    assert ac_service.cleanup_personal_eo_acs() == expected
    assert ac_service.cleanup_personal_eo_acs() == ac_service.EOCleanupResult(deleted=0, dismissals_carried=0)
    assert _row(article, system_user, ac_service.EDITOR_IS_LATE).status == Status.DISMISSED


@pytest.mark.django_db
def test_cleanup_command_output(
    assigned_article: Article, create_jcom_user: Callable, eo_group: Group, journal: Journal
):
    article = assigned_article
    eo_human = _create_eo_human(create_jcom_user, eo_group, journal)
    system_user = get_eo_user(article)
    AttentionCondition.objects.all().delete()
    _set_status(ac_service.upsert_ac(article, eo_human, ac_service.EDITOR_IS_LATE, "late"), Status.DISMISSED)
    ac_service.upsert_ac(article, system_user, ac_service.EDITOR_IS_LATE, "late")

    out = StringIO()
    call_command("cleanup_eo_attention_conditions", "--dry-run", stdout=out)
    assert "Would delete 1 personal EO attention conditions and carry over 1 dismissals." in out.getvalue()
    assert _row(article, eo_human, ac_service.EDITOR_IS_LATE) is not None

    out = StringIO()
    call_command("cleanup_eo_attention_conditions", stdout=out)
    assert "Deleted 1 personal EO attention conditions and carried over 1 dismissals." in out.getvalue()

    out = StringIO()
    call_command("cleanup_eo_attention_conditions", "-v", "0", stdout=out)
    assert out.getvalue() == ""
