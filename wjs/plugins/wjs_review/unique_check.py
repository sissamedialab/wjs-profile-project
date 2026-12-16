from django.db.models import Q
from journal.models import Journal
from plugins.wjs_submission.unique_check import get_articles_matching_signature
from submission.models import STAGE_UNSUBMITTED

from .models import ArticleWorkflow


def check_article_uniqueness_by_submission_status_and_section(
    response_content: dict, journal: Journal, article_id: int
) -> bool:
    """
    Check that article is unique by submission status in the same journal.

    Checks:
    Conditions within the same journal -
          article with same arxiv id (ignore version number) AND/OR same title and same abstract
          (ignoring markup, entities, whitespace and case)
    except
          articles in unsubmitted (ie: they have not completed step 8) / withdrawn state OR
          articles which have been created by arxiv id check (current_step=0) OR
          article with the same id (to avoid errors during submission continuation and revision)

    Rejected and Not Suitable articles block a new submission, whatever their section (article type): the
    "different section" exception of wjs/specs#1809 was dropped in wjs/specs#2973. The name of the function is kept
    because it is referenced in the SUBMISSION_UNIQUENESS_CHECK setting.

    :param response_content: A dictionary containing 'arxiv_id', 'title',
        and 'abstract' keys to filter candidate articles.
    :type response_content: dict
    :param journal: The Journal instance to filter candidates by.
    :type journal: Journal
    :param article_id: The Article id to filter candidates by.
    :type article_id: int
    :return: A boolean
    :rtype: bool
    """
    filtered_articles = get_articles_matching_signature(response_content, journal)
    filtered_articles = filtered_articles.exclude(
        Q(stage=STAGE_UNSUBMITTED)
        | Q(articleworkflow__state=ArticleWorkflow.ReviewStates.WITHDRAWN)
        # If current step is 0, it's an article which just have been created via ArxivMicroservice
        | Q(current_step=0)
    ).exclude(pk=article_id)
    return not filtered_articles.exists()


def check_article_uniqueness_by_submission_status_and_section_in_all_journals(
    response_content: dict, journal: Journal, article_id: int
):
    """
    Check that article is unique by submission status and section in all journals.

    Checks:
    Conditions among different journals -
        article with same arxiv id (ignore version number) AND/OR same title and same abstract
        (ignoring markup, entities, whitespace and case)
    except
        articles in unsubmitted (ie: they have not completed step 8) / rejected / not suitable / withdrawn state
        article with the same id (to avoid errors during submission continuation and revision)

    :param response_content: A dictionary containing 'arxiv_id', 'title',
        and 'abstract' keys to filter candidate articles.
    :type response_content: dict
    :param journal: The Journal instance to filter candidates by.
    :type journal: Journal
    :param article_id: The Article id to filter candidates by.
    :type article_id: int
    :return: A boolean
    :rtype: bool
    """
    # filtering without journal
    filtered_articles = get_articles_matching_signature(response_content)
    filtered_articles = filtered_articles.exclude(
        Q(stage=STAGE_UNSUBMITTED)
        | Q(
            articleworkflow__state__in=[
                ArticleWorkflow.ReviewStates.REJECTED,
                ArticleWorkflow.ReviewStates.NOT_SUITABLE,
                ArticleWorkflow.ReviewStates.WITHDRAWN,
            ]
        )
    ).exclude(pk=article_id)
    return not filtered_articles.exists()


def check_article_uniqueness_by_submission_status_and_section_in_all_journals_combined(
    response_content: dict, journal: Journal, article_id: int
):
    """
    Check that article is unique by submission status and section in all journals.

    Checks:
    Conditions within the same journal (see check_article_uniqueness_by_submission_status_and_section) -
          article with same arxiv id (ignore version number) AND/OR same title and same abstract
    except
          articles in unsubmitted (ie: they have not completed step 8) / withdrawn state OR
          articles which have been created by arxiv id check (current_step=0)

    AND
    Conditions among different journals -
        article with same arxiv id (ignore version number) AND/OR same title and same abstract
    except
        articles in unsubmitted (ie: they have not completed step 8) / rejected / not suitable / withdrawn state


    :param response_content: A dictionary containing 'arxiv_id', 'title',
        and 'abstract' keys to filter candidate articles.
    :type response_content: dict
    :param journal: The Journal instance to filter candidates by.
    :type journal: Journal
    :param article_id: The Article id to filter candidates by.
    :type article_id: int
    :return: A boolean
    :rtype: bool
    """
    return check_article_uniqueness_by_submission_status_and_section(
        response_content, journal, article_id=article_id
    ) and check_article_uniqueness_by_submission_status_and_section_in_all_journals(
        response_content=response_content, journal=journal, article_id=article_id
    )
