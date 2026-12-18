from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.utils.timezone import localtime, now
from django.utils.translation import gettext_lazy as _
from easy_select2 import Select2Multiple
from journal.models import Journal


class DummyManagerForm(forms.Form):
    dummy_field = forms.CharField()


class FilterForm(forms.Form):
    """Filter stats result by period and issue."""

    from_date = forms.DateField(
        label="From Date",
        widget=forms.DateInput(attrs={"type": "date"}),
        initial=localtime(now()).date() - timedelta(days=30),
    )
    to_date = forms.DateField(
        label="To Date",
        widget=forms.DateInput(attrs={"type": "date"}),
        initial=localtime(now()).date(),
    )
    issues = forms.ModelMultipleChoiceField(
        queryset=None,
        widget=Select2Multiple,
        label="Select Issues",
        required=False,
    )


class TypesetterPaymentsForm(forms.Form):
    """Select the period (both dates included) and, optionally, journal and typesetter of the payments stats."""

    from_date = forms.DateField(label=_("From (included)"), widget=forms.DateInput(attrs={"type": "date"}))
    to_date = forms.DateField(label=_("To (included)"), widget=forms.DateInput(attrs={"type": "date"}))
    journal = forms.ModelChoiceField(
        label=_("Journal"),
        queryset=Journal.objects.order_by("code"),
        required=False,
        empty_label=_("All journals"),
    )
    typesetter = forms.ModelChoiceField(
        label=_("Typesetter"),
        queryset=None,
        required=False,
        empty_label=_("All typesetters"),
    )

    def __init__(self, *args, **kwargs):
        """Show journals by code and offer only typesetters who sent at least one paper to proofreading."""
        super().__init__(*args, **kwargs)
        self.fields["journal"].label_from_instance = lambda journal: journal.code
        self.fields["typesetter"].queryset = (
            get_user_model()
            .objects.filter(galley_manager__isnull=False)
            .distinct()
            .order_by("last_name", "first_name")
        )

    def clean(self):
        """Check that the period is not reversed."""
        cleaned_data = super().clean()
        from_date, to_date = cleaned_data.get("from_date"), cleaned_data.get("to_date")
        if from_date and to_date and from_date > to_date:
            self.add_error("to_date", _("The end of the period cannot be before its start."))
        return cleaned_data
