"""
URLs.

Remember that they are all relative to /plugins/wjs_stats/.
"""

from django.urls import path

from . import views
from .plugin_settings import MANAGER_URL

urlpatterns = [
    path("manager/", views.Manager.as_view(), name=MANAGER_URL),
    path("recipients-count/", views.RecipientsCount.as_view(), name="wjs_stats_recipients_count"),
    path("dois-count/", views.DOIsCount.as_view(), name="wjs_stats_dois_count"),
    path("munin-proxy/<str:server>/<str:image>/", views.MuninProxy.as_view(), name="wjs_stats_munin_proxy"),
    path("articles/", views.ArticlesStatsView.as_view(), name="wjs_stats_articles"),
    path("typesetters/", views.TypesettersStatsView.as_view(), name="wjs_stats_typesetters"),
    path(
        "double-accounts/",
        views.DoubleAccountsView.as_view(),
        name="wjs_stats_double_accounts",
    ),
    path("general-stats/", views.GeneralStatsView.as_view(), name="wjs_stats_general_stats"),
    path("production-papers/", views.ProductionPapersView.as_view(), name="wjs_stats_production_papers"),
    path("typesetter-payments/", views.TypesetterPaymentsView.as_view(), name="wjs_stats_typesetter_payments"),
    path("not-suitable-papers/", views.NotSuitablePapersView.as_view(), name="wjs_stats_not_suitable_papers"),
    path("orcids/", views.OrcidsStatsView.as_view(), name="wjs_stats_orcids"),
    path("package-versions/", views.PackageVersionsView.as_view(), name="wjs_stats_package_versions"),
    path("qcluster-queue/", views.QClusterQueueView.as_view(), name="wjs_stats_qcluster_queue"),
    path(
        "submissions-and-publications.tsv",
        views.SubmittedPublishedPerMonthTSV.as_view(),
        name="wjs_stats_submissions_and_publications_tsv",
    ),
    path(
        "submissions-and-publications/",
        views.SubmissionsAndPublicationsChart.as_view(),
        name="wjs_stats_submissions_and_publications",
    ),
    path(
        "editors-and-keywords-per-journal.tsv",
        views.EditorAndKeywordsPerJournalTSV.as_view(),
        name="wjs_stats_editors_and_keywords_per_journal_tsv",
    ),
    path(
        "journal-editors.csv",
        views.JournalEditorsCSV.as_view(),
        name="wjs_stats_journal_editors_csv",
    ),
    path(
        "editors-and-keywords/",
        views.EditorsAndKeywordsChar.as_view(),
        name="wjs_stats_editors_and_keywords",
    ),
    path(
        "keywords-usage/",
        views.KeywordsUsageChart.as_view(),
        name="wjs_stats_keywords_usage",
    ),
    path("ta-papers/", views.TAPapersView.as_view(), name="wjs-stats-ta-papers"),
]
