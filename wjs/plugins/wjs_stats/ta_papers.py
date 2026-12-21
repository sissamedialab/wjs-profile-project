"""Rows of the EO list of accepted transformative-agreement papers (wjs/specs#3578).

Quick and dirty, waiting for wjs/specs#1962: the EO copies these rows into a spreadsheet shared with the publisher,
so the columns follow that spreadsheet's order.
"""

import dataclasses
from typing import TYPE_CHECKING, Optional

from django.utils.translation import gettext_lazy as _
from plugins.wjs_review.metadata_export.mappers import (
    _affiliation_dto_from_controlled_affiliation,
)

if TYPE_CHECKING:
    from core.models import ControlledAffiliation
    from plugins.wjs_review.models import ArticleWorkflow

COLUMN_HEADERS = (
    _("Corresponding author"),
    _("Institution 1"),
    _("Country 1"),
    _("Institution 2"),
    _("Country 2"),
    _("Email"),
    _("Title"),
    _("Journal"),
    _("Type"),
    _("Preprint number"),
    # Column K, empty on the page: the copy button fills it with the date-time of the copy (see the
    # wjs_stats/ta_papers.html template, which lists the copied cells in this order).
    "",
)


@dataclasses.dataclass
class TAPaperRow:
    """The values of one row, in the order of :py:data:`COLUMN_HEADERS`."""

    workflow: "ArticleWorkflow"
    corresponding_author: str
    institution_1: str
    country_1: str
    institution_2: str
    country_2: str
    email: str
    title: str
    journal: str
    article_type: str
    preprint_number: str
    empty: str

    @property
    def values(self) -> tuple[str, ...]:
        """Return the cell values, in column order."""
        return tuple(getattr(self, field.name) for field in dataclasses.fields(self) if field.name != "workflow")

    @classmethod
    def from_workflow(cls, workflow: "ArticleWorkflow") -> "TAPaperRow":
        """Build the row of a workflow.

        Institution 1 is the corresponding author's affiliation chosen at submission (``submission_data.affiliation``),
        the one eligible for the agreement, as in the metadata export. Institution 2 is the first other affiliation
        of the corresponding author on this article, primary first.
        """
        article = workflow.article
        author = article.correspondence_author
        submission_data = getattr(article, "submission_data", None)
        affiliation_1 = getattr(submission_data, "affiliation", None)
        dto_1 = _affiliation_dto_from_controlled_affiliation(affiliation_1)
        dto_2 = _affiliation_dto_from_controlled_affiliation(_other_affiliation(workflow, affiliation_1))
        return cls(
            workflow=workflow,
            corresponding_author=author.get_full_name() if author else "",
            institution_1=dto_1.institution,
            country_1=dto_1.country,
            institution_2=dto_2.institution,
            country_2=dto_2.country,
            email=author.email if author else "",
            title=article.title or "",
            journal=article.journal.name,
            article_type=article.section.name if article.section else "",
            preprint_number=workflow.preprint_id,
            empty="",
        )


def _other_affiliation(
    workflow: "ArticleWorkflow",
    affiliation_1: Optional["ControlledAffiliation"],
) -> Optional["ControlledAffiliation"]:
    """Return the corresponding author's first affiliation on the article other than ``affiliation_1``."""
    article = workflow.article
    if not article.correspondence_author_id:
        return None
    frozen_author = article.frozenauthor_set.filter(author_id=article.correspondence_author_id).first()
    if frozen_author is None:
        return None
    affiliations = frozen_author.controlledaffiliation_set.select_related("organization").order_by("-is_primary", "pk")
    if affiliation_1 is not None:
        affiliations = affiliations.exclude(pk=affiliation_1.pk)
        if affiliation_1.organization_id:
            affiliations = affiliations.exclude(organization_id=affiliation_1.organization_id)
    return affiliations.first()
