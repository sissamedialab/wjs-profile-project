"""Tests for the per-journal reviewer report forms (recommendation choices)."""

import pytest

from ..forms import JCOMReportForm, JQuantReportForm
from ..utils import get_report_form
from .test_helpers import jcom_report_form_data

JCAP_RECOMMENDATION_CHOICES = [
    ("", "---"),
    ("publish", "Accept"),
    ("revise_minor", "Minor revision"),
    ("revise_major", "Major revision"),
    ("reject", "Not to be published"),
]


def _choices(form_class) -> list[tuple[str, str]]:
    return [(key, str(label)) for key, label in form_class.base_fields["recommendation"].choices]


def test_get_report_form_jcap_choices():
    form_class = get_report_form("JCAP")

    assert form_class.__name__ == "JCAPReportForm"
    assert issubclass(form_class, JCOMReportForm)
    assert _choices(form_class) == JCAP_RECOMMENDATION_CHOICES
    assert form_class.base_fields["recommendation"].required is True


@pytest.mark.parametrize("journal_code", ["JCOM", "JCOMAL", None])
def test_get_report_form_jcom_unchanged(journal_code):
    form_class = get_report_form(journal_code)

    assert form_class is JCOMReportForm
    choices = dict(_choices(form_class))
    assert choices["publish"] == "It can be published in this form."
    assert choices["reject"] == "The paper is not to be published."


def test_get_report_form_jquant_unchanged():
    form_class = get_report_form("JQuant")

    assert form_class is JQuantReportForm
    assert [key for key, _ in _choices(form_class)] == ["", "accept", "revise_minor", "revise_major", "reject"]


@pytest.mark.parametrize(
    "key,label",
    [
        ("publish", "Accept"),
        ("revise_minor", "Minor revision"),
        ("revise_major", "Major revision"),
        ("reject", "Not to be published"),
    ],
)
def test_jcap_stored_keys_resolve_to_new_labels(key, label):
    """Answers stored with the old keys are rendered with the new labels (no data migration)."""
    assert dict(_choices(get_report_form("JCAP")))[key] == label


def test_jcap_keeps_jcom_fields():
    assert set(get_report_form("JCAP").base_fields) == set(JCOMReportForm.base_fields)


@pytest.mark.django_db
@pytest.mark.parametrize("recommendation", ["revise_minor", "revise_major"])
def test_jcap_follow_up_required_on_revise(review_settings, journal, recommendation):  # noqa: ARG001
    form_class = get_report_form("JCAP")
    data = {**jcom_report_form_data, "recommendation": recommendation}

    form = form_class(data=data, journal=journal)
    assert not form.is_valid()
    assert "follow_up_action" in form.errors

    form = form_class(data={**data, "follow_up_action": "no_review"}, journal=journal)
    form.is_valid()
    assert "follow_up_action" not in form.errors
