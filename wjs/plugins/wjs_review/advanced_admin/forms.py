from django import forms
from django.apps import apps
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from wjs.advanced_admin.admin import advanced_admin_site, file_open_url

from ..logic import SetReviewFileSharedWithAuthor

EditorDecision = apps.get_model("wjs_review", "EditorDecision")
WorkflowReviewAssignment = apps.get_model("wjs_review", "WorkflowReviewAssignment")

SHARED_WITH_AUTHOR_PREFIX = "shared_with_author_"
YES_NO_CHOICES = (("yes", _("Yes")), ("no", _("No")))


class WorkflowReviewAssignmentForm(forms.ModelForm):
    author_file_title = forms.CharField(
        required=False,
        label=_("Attachment title"),
        help_text=_(
            "Name of the attachment on the review and decision pages. The decision box of the article page shows the "
            "file label instead, which is edited on the file's page."
        ),
    )
    reviewer_report = forms.CharField(
        required=False,
        widget=forms.Textarea,
        label="Reviewer report (txt only, no Latex)",
    )

    class Meta:
        model = WorkflowReviewAssignment
        fields = "__all__"
        labels = {
            "tex_report_pdf": "PDF generated from LaTeX",
            "review_file": "Attachment",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["reviewer_report"].initial = self.instance.report_form_answers.get("author_review")
            self.fields["author_file_title"].initial = self.instance.report_form_answers.get("author_file_title")

    def save(self, commit=True):
        instance = super().save(commit=False)

        report_form_answers = instance.report_form_answers or {}
        report_form_answers["author_review"] = self.cleaned_data["reviewer_report"]
        report_form_answers["author_file_title"] = self.cleaned_data["author_file_title"]
        instance.report_form_answers = report_form_answers

        if commit:
            instance.save()

        return instance


class EditorDecisionForm(forms.ModelForm):
    """
    Edit an editor report, and which reviewer attachments of its round the author can see.

    One yes/no field per shareable review (``shared_with_author_<review pk>``). Only the changed ones are saved,
    through :py:class:`SetReviewFileSharedWithAuthor`, silently.
    """

    class Meta:
        model = EditorDecision
        fields = ("decision_editor_report",)

    def __init__(self, *args, **kwargs):
        """Add a "Shown to author" field per shareable reviewer attachment of the decision's round."""
        super().__init__(*args, **kwargs)
        self.shareable_reviews = {}
        if not self.instance.pk:
            return
        reviews = WorkflowReviewAssignment.objects.shareable_files(
            self.instance.workflow.article, self.instance.review_round
        ).select_related("reviewer", "review_file")
        for review in reviews:
            name = f"{SHARED_WITH_AUTHOR_PREFIX}{review.pk}"
            self.shareable_reviews[name] = review
            file = review.review_file
            self.fields[name] = forms.ChoiceField(
                choices=YES_NO_CHOICES,
                widget=forms.RadioSelect,
                initial="yes" if review.is_file_shared_with_author() else "no",
                label=_("Shown to author: %(reviewer)s, %(file)s")
                % {"reviewer": review.reviewer, "file": file.label or file.original_filename},
                help_text=format_html(
                    '<a href="{}" target="_blank" rel="noopener">{}</a> | <a href="{}">{}</a>. {}',
                    file_open_url(file),
                    _("Open"),
                    reverse("admin:core_file_change", args=[file.pk], current_app=advanced_admin_site.name),
                    _("Edit file"),
                    _("Applies to the whole review round."),
                ),
            )

    def save(self, commit=True):
        """Save the report, and share or unshare the attachments whose field changed."""
        instance = super().save(commit=commit)
        for name in self.changed_data:
            if name in self.shareable_reviews:
                SetReviewFileSharedWithAuthor(
                    assignment=self.shareable_reviews[name], shared=self.cleaned_data[name] == "yes"
                ).run()
        return instance
