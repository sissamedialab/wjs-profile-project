from collections.abc import Callable

import pytest
from journal.models import Journal
from plugins.wjs_submission.step5.forms import RevisionStep5Form, SubmissionStep5Form
from plugins.wjs_submission.unique_check import check_article_unique
from submission.models import STAGE_REJECTED, STAGE_UNSUBMITTED, Article

from ..models import ArticleWorkflow


@pytest.mark.django_db
def test_unique_submission_for_submitted(article: Article, submitted_article: Article):
    """
    An unsubmitted article with the same metadata as submitted one, fails uniqueness validation.

    A submitted article with the same metadata as unsubmitted one, passes uniqueness validation.

    :param article: The original article instance used for testing uniqueness.
    :type article: Article
    :param submitted_article: The submitted article instance being tested for duplication.
    :type submitted_article: Article
    """
    submitted_article.title = article.title
    submitted_article.abstract = article.abstract
    submitted_article.save()
    response_content = {
        "arxiv_id": None,
        "title": article.title,
        "abstract": article.abstract,
    }
    assert not check_article_unique(response_content, article.journal, article.pk)
    assert check_article_unique(response_content, submitted_article.journal, submitted_article.pk)


@pytest.mark.django_db
def test_unique_submission_for_self(article: Article):
    """
    Article itself is not considered in uniqueness validation.

    :param article: The article instance to test for uniqueness.
    :type article: Article
    :return: None
    """
    response_content = {
        "arxiv_id": None,
        "title": article.title,
        "abstract": article.abstract,
    }
    assert check_article_unique(response_content, article.journal, article.pk)


@pytest.mark.parametrize(
    "revision",
    (True, False),
)
@pytest.mark.django_db
def test_unique_submission_form_for_self(article: Article, revision: bool):
    """
    Article itself is not considered in uniqueness validation when submitting a new article.

    :param article: The Article instance used to populate and validate the form
    :type article: Article
    :param revision: Whether the article is a revision or not
    :type revision: bool
    """
    data = {
        "title": article.title,
        "abstract": article.abstract,
        "language": article.language,
        "section": article.journal.section_set.first().pk,
        "license": article.journal.licence_set.first().pk,
    }
    if revision:
        form = RevisionStep5Form(step=5, journal=article.journal, data=data, instance=article)
    else:
        form = SubmissionStep5Form(step=5, journal=article.journal, data=data, instance=article)
    assert form.is_valid()


@pytest.mark.parametrize(
    "revision",
    (True, False),
)
@pytest.mark.django_db
def test_unique_submission_form_with_submitted(article: Article, submitted_article: Article, revision: bool):
    """
    If a submitted article exists, newly submitted article fails uniqueness check; a revision is not checked.

    :param article: The Article instance used to populate and validate the form
    :type article: Article
    :param submitted_article: The submitted article instance being tested for duplication.
    :type submitted_article: Article
    :param revision: Whether the article is a revision or not
    :type revision: bool
    """
    submitted_article.title = article.title
    submitted_article.abstract = article.abstract
    submitted_article.save()
    data = {
        "title": article.title,
        "abstract": article.abstract,
        "language": article.language,
        "section": article.journal.section_set.first().pk,
        "license": article.journal.licence_set.first().pk,
    }
    if revision:
        form = RevisionStep5Form(step=5, journal=article.journal, data=data, instance=article)
        # Revisions are not checked again: the article passed the check when it was first submitted
        assert form.is_valid(), f"A revision should not be blocked: {form.errors}"
    else:
        form = SubmissionStep5Form(step=5, journal=article.journal, data=data, instance=article)
        assert not form.is_valid(), "A new submission duplicating a submitted article should be blocked"


@pytest.mark.django_db
def test_unique_submission_form_for_submitted_article(article: Article, submitted_article: Article):
    """
    Submitted article is considered unique during revision, unsubmitted one is ignored.

    :param article: The Article instance used to populate and validate the form
    :type article: Article
    :param submitted_article: The submitted article instance being tested for duplication.
    :type submitted_article: Article
    """
    submitted_article.title = article.title
    submitted_article.abstract = article.abstract
    submitted_article.save()
    data = {
        "title": article.title,
        "abstract": article.abstract,
        "language": article.language,
        "section": article.journal.section_set.first().pk,
        "license": article.journal.licence_set.first().pk,
    }
    form = RevisionStep5Form(step=5, journal=submitted_article.journal, data=data, instance=submitted_article)
    assert form.is_valid()


WORD_ABSTRACT = (
    '<p class="MsoNormal" style="margin: 0cm 0cm 8pt; font-family: Calibri, sans-serif;">'
    '<span style="font-size: 12pt;">Climate change communication encompasses multiple dimensions.</span></p>'
)
TINYMCE_ABSTRACT = (
    '<p><span style="color: #212529; font-family: Arial, sans-serif; font-size: 16px;">'
    "Climate change communication encompasses multiple dimensions.</span></p>"
)


def _make_candidate(
    article: Article,
    candidate: Article,
    state: str,
    stage: str | None = None,
    journal: Journal | None = None,
    same_section: bool = True,
) -> Article:
    """Give ``candidate`` the title and abstract of ``article`` and put it in the given workflow state."""
    candidate.title = article.title
    candidate.abstract = article.abstract
    if stage:
        candidate.stage = stage
    if journal:
        candidate.journal = journal
    candidate.section = (
        article.section if same_section else article.journal.section_set.exclude(pk=article.section.pk).first()
    )
    candidate.save()
    ArticleWorkflow.objects.filter(article=candidate).update(state=state)
    return candidate


def _is_unique(article: Article, abstract: str | None = None) -> bool:
    response_content = {"arxiv_id": None, "title": article.title, "abstract": abstract or article.abstract}
    return check_article_unique(response_content, article.journal, article.pk)


@pytest.mark.parametrize("same_section", (True, False))
@pytest.mark.django_db
def test_same_journal_not_suitable_blocks(article: Article, submitted_article: Article, same_section: bool):
    """A paper declared Not Suitable in the same journal blocks a new submission, whatever the article type."""
    _make_candidate(
        article,
        submitted_article,
        ArticleWorkflow.ReviewStates.NOT_SUITABLE,
        STAGE_REJECTED,
        same_section=same_section,
    )
    assert not _is_unique(article), "A Not Suitable paper of the same journal should block the submission"


@pytest.mark.django_db
def test_same_journal_rejected_blocks(article: Article, submitted_article: Article):
    """A rejected paper of the same journal blocks a new submission."""
    _make_candidate(article, submitted_article, ArticleWorkflow.ReviewStates.REJECTED, STAGE_REJECTED)
    assert not _is_unique(article), "A rejected paper of the same journal should block the submission"


@pytest.mark.parametrize(
    ("state", "stage", "current_step"),
    (
        (ArticleWorkflow.ReviewStates.WITHDRAWN, None, None),
        (ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, STAGE_UNSUBMITTED, None),
        (ArticleWorkflow.ReviewStates.INCOMPLETE_SUBMISSION, STAGE_UNSUBMITTED, 0),
    ),
)
@pytest.mark.django_db
def test_same_journal_not_blocking(
    article: Article, submitted_article: Article, state: str, stage: str | None, current_step: int | None
):
    """Withdrawn, unsubmitted and phantom (current_step=0) papers of the same journal do not block."""
    candidate = _make_candidate(article, submitted_article, state, stage)
    if current_step is not None:
        candidate.current_step = current_step
        candidate.save()
    assert _is_unique(article), f"A {state} paper should not block the submission"


@pytest.mark.parametrize(
    "state",
    (ArticleWorkflow.ReviewStates.NOT_SUITABLE, ArticleWorkflow.ReviewStates.REJECTED),
)
@pytest.mark.django_db
def test_other_journal_not_blocking(
    article: Article, submitted_article: Article, journal_factory: Callable, state: str
):
    """Not Suitable and rejected papers of other journals do not block."""
    _make_candidate(article, submitted_article, state, STAGE_REJECTED, journal=journal_factory("JCAP"))
    assert _is_unique(article), f"A {state} paper of another journal should not block the submission"


@pytest.mark.django_db
def test_other_journal_submitted_blocks(article: Article, submitted_article: Article, journal_factory: Callable):
    """A paper in progress in another journal blocks a new submission."""
    _make_candidate(
        article, submitted_article, ArticleWorkflow.ReviewStates.EDITOR_SELECTED, journal=journal_factory("JCAP")
    )
    assert not _is_unique(article), "A paper in progress in another journal should block the submission"


@pytest.mark.django_db
def test_same_journal_not_suitable_blocks_markup_only(article: Article, submitted_article: Article):
    """A Not Suitable paper whose abstract differs only in markup blocks the submission (wjs/specs#2973)."""
    article.abstract = WORD_ABSTRACT
    article.save()
    _make_candidate(article, submitted_article, ArticleWorkflow.ReviewStates.NOT_SUITABLE, STAGE_REJECTED)
    assert not _is_unique(article, abstract=TINYMCE_ABSTRACT), "Markup differences should not let the paper through"
