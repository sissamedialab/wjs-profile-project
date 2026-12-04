"""Session snapshot of the editor list shown on the "Select new editor" page.

The list (with the figures of the default algorithm) is computed once, when the page is opened, and kept in the
session: later requests (htmx updates, POST) read it back instead of recomputing, so what the user chose from is
exactly what is audited.
"""

from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from submission.models import Article

from .events.assignment import ReplayCandidate, SharedKeyword

Account = get_user_model()

#: Shown by the htmx fragments when the snapshot is missing (expired session, page not opened).
SNAPSHOT_EXPIRED_MESSAGE = _("The editor list has expired, please reload the page.")
#: Notice when a confirm found no snapshot: nothing was assigned, the list was recomputed and shown again.
SNAPSHOT_REFRESHED_MESSAGE = _("The editor list has been refreshed, please review it and confirm again.")

SESSION_KEY_TEMPLATE = "wjs_review_editor_selection_snapshot_{article_pk}"
#: Article pks with a stored snapshot, oldest first.
SESSION_INDEX_KEY = "wjs_review_editor_selection_snapshot_index"
#: Snapshots kept per session; storing one more evicts the least recently stored.
MAX_SNAPSHOTS = 10


def _session_key(article: Article) -> str:
    return SESSION_KEY_TEMPLATE.format(article_pk=article.pk)


def _index_without(session, article_pk: int) -> list[int]:
    """Return the session's snapshot index without ``article_pk`` (an unusable index counts as empty)."""
    index = session.get(SESSION_INDEX_KEY)
    if not isinstance(index, list):
        return []
    return [pk for pk in index if pk != article_pk]


def _serialise(candidate: ReplayCandidate) -> dict:
    # ``selected`` is intentionally not persisted: the chosen editor is only known at POST.
    return {
        "editor": candidate.editor.pk,
        "reason": candidate.reason,
        "rank": candidate.rank,
        "keyword_score": candidate.keyword_score,
        "matching_keywords_count": candidate.matching_keywords_count,
        "shared_keywords": [
            {
                "word": keyword.word,
                "article_weight": keyword.article_weight,
                "editor_weight": keyword.editor_weight,
            }
            for keyword in candidate.shared_keywords
        ],
        "monthly_workload": candidate.monthly_workload,
        "workload_30d": candidate.workload_30d,
        "workload_cap": candidate.workload_cap,
    }


def store_snapshot(session, article: Article, candidates: list[ReplayCandidate]) -> None:
    """
    Keep the candidates, in the given order, in the session under a per-article key.

    At most ``MAX_SNAPSHOTS`` snapshots are kept: storing one refreshes the article's recency and evicts the least
    recently stored ones beyond the limit.
    """
    index = _index_without(session, article.pk) + [article.pk]
    for evicted_pk in index[:-MAX_SNAPSHOTS]:
        session.pop(SESSION_KEY_TEMPLATE.format(article_pk=evicted_pk), None)
    session[SESSION_INDEX_KEY] = index[-MAX_SNAPSHOTS:]
    session[_session_key(article)] = [_serialise(candidate) for candidate in candidates]
    # Django's SessionBase detects only top-level key changes; a plain dict has no such attribute.
    if hasattr(session, "modified"):
        session.modified = True


def load_snapshot(session, article: Article) -> list[ReplayCandidate] | None:
    """
    Return the candidates stored for the article, or None when there is no snapshot.

    Candidates whose account no longer exists are dropped. A payload without the stored shape (e.g. written by an
    older version) counts as no snapshot.
    """
    payload = session.get(_session_key(article))
    if payload is None or not isinstance(payload, list):
        return None
    try:
        editors = Account.objects.in_bulk([row["editor"] for row in payload])
        return [
            ReplayCandidate(
                editor=editors[row["editor"]],
                reason=row["reason"],
                rank=row["rank"],
                keyword_score=row["keyword_score"],
                matching_keywords_count=row["matching_keywords_count"],
                shared_keywords=[SharedKeyword(**keyword) for keyword in row["shared_keywords"]],
                monthly_workload=row["monthly_workload"],
                workload_30d=row["workload_30d"],
                workload_cap=row["workload_cap"],
            )
            for row in payload
            if row["editor"] in editors
        ]
    except (KeyError, TypeError, ValueError):
        return None


def clear_snapshot(session, article: Article) -> None:
    """Remove the article's snapshot from the session, if any."""
    session.pop(_session_key(article), None)
    session[SESSION_INDEX_KEY] = _index_without(session, article.pk)
