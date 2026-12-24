"""Views."""

import calendar
import csv
import json
import subprocess
from collections import namedtuple
from datetime import datetime, time, timedelta
from importlib import metadata as importlib_metadata
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from core.models import AccountRole
from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db import connection
from django.db.models import Count, Min, OuterRef, Q, Subquery
from django.db.models.functions import ExtractYear, Lower, TruncMonth
from django.http import FileResponse, Http404, HttpResponse
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.timezone import localtime, now
from django.views.generic import ListView, TemplateView, View
from django.views.generic.edit import FormView
from django_q.brokers import get_broker
from django_q.brokers.redis_broker import Redis as RedisBroker
from django_q.conf import Conf
from django_q.signing import SignedPackage
from django_q.status import Stat
from identifiers.models import CrossrefStatus, Identifier
from journal.models import Issue, Journal
from requests.auth import HTTPBasicAuth
from submission.models import Article, Keyword, KeywordArticle, Section
from typesetting.models import TypesettingAssignment
from utils.logger import get_logger

from wjs.jcom_profile import constants
from wjs.jcom_profile.models import StaffWorkloadParameters
from wjs.jcom_profile.permissions import has_admin_role

from .forms import FilterForm, TypesetterPaymentsForm
from .plugin_settings import GROUP_ACCOUNTING
from .wjapp_data import EDITORS_AND_KEYWORDS_BY_JOURNAL_CODE, PAPERS_BY_JOURNAL_CODE

Account = get_user_model()

# TODO: add specific permission to plugin and use PermissionRequiredMixin?
logger = get_logger(__name__)

try:
    from plugins.wjs_review.logic import states_when_article_is_considered_in_production
    from plugins.wjs_review.models import ArticleWorkflow, EditorDecision

    from .ta_papers import COLUMN_HEADERS as TA_PAPERS_COLUMN_HEADERS
    from .ta_papers import TAPaperRow
except ImportError:
    logger.warning("Plugin wjs-review not installed. Some stats not available; some links might break!")

# All "wjs" projects live in a single group in our forge.
WJS_FORGE_BASE_URL = "https://gitlab.sissamedialab.it/wjs"

# Max number of queued tasks to decode and show (the queue length is always shown in full).
QCLUSTER_QUEUE_MAX_SHOWN = 200


def _run_git(directory, *args):
    """Run a git command inside ``directory`` and return its stripped stdout (or None on failure)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _find_git_root(path):
    """Walk up from ``path`` until a directory containing a ``.git`` is found."""
    if path is None:
        return None
    path = Path(path)
    if path.is_file():
        path = path.parent
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _forge_project_from_url(url):
    """Extract the forge project name (last path component) from a git/forge URL on our forge."""
    if not url or "gitlab.sissamedialab.it" not in url:
        return None
    url = url.strip()
    if url.endswith(".git"):
        url = url[: -len(".git")]
    return url.rstrip("/").split("/")[-1] or None


def _wjs_package_info(dist):
    """Collect version and (git) commit information for a single installed distribution.

    We rely on PEP 610 ``direct_url.json`` metadata (written by pip):
    - packages installed from a VCS ref carry the ``commit_id`` directly;
    - editable installs (``pip install -e``) only record the source directory, so we ask
      git for the currently checked-out commit (this reflects the code actually running).
    """
    name = dist.metadata["Name"]
    info = {
        "name": name,
        "version": dist.version,
        "editable": False,
        "sha": None,
        "short_sha": None,
        "dirty": False,
        "project": None,
        "commit_url": None,
        "source": None,
    }

    vcs_info = None
    dir_url = None
    raw = dist.read_text("direct_url.json")
    if raw:
        data = json.loads(raw)
        vcs_info = data.get("vcs_info")
        info["editable"] = bool(data.get("dir_info", {}).get("editable"))
        url = data.get("url", "") or ""
        if url.startswith("file://"):
            dir_url = Path(unquote(urlparse(url).path))

    if vcs_info and vcs_info.get("commit_id"):
        # Non-editable install pinned to a VCS commit: pip recorded the sha for us.
        info["sha"] = vcs_info["commit_id"]
        info["project"] = _forge_project_from_url(data.get("url"))
    else:
        # Editable (or otherwise local) install: query the working copy directly.
        candidate = dir_url
        if candidate is None:
            try:
                candidate = Path(dist.locate_file("")).resolve()
            except Exception:  # noqa: BLE001 - metadata layout is not guaranteed
                candidate = None
        git_root = _find_git_root(candidate)
        if git_root:
            info["source"] = str(git_root)
            info["sha"] = _run_git(git_root, "rev-parse", "HEAD")
            info["dirty"] = bool(_run_git(git_root, "status", "--porcelain"))
            info["project"] = _forge_project_from_url(_run_git(git_root, "remote", "get-url", "origin"))

    if info["sha"]:
        info["short_sha"] = info["sha"][:12]
        if info["project"]:
            info["commit_url"] = f"{WJS_FORGE_BASE_URL}/{info['project']}/-/commit/{info['sha']}"

    return info


def get_wjs_packages():
    """Return info about every installed distribution whose name starts with "wjs".

    Similar to ``pip freeze | grep wjs``, but resolving the actual commit sha of the
    installed (possibly editable) code and a link to the commit page on the forge.
    """
    seen = set()
    packages = []
    for dist in importlib_metadata.distributions():
        name = dist.metadata["Name"] or ""
        if not name.lower().startswith("wjs"):
            continue
        info = _wjs_package_info(dist)
        # The same distribution can be discovered more than once (e.g. a stale egg-info
        # alongside a site-packages entry); collapse identical rows.
        key = (info["name"], info["sha"], info["source"])
        if key in seen:
            continue
        seen.add(key)
        packages.append(info)
    return sorted(packages, key=lambda p: p["name"].lower())


class Manager(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Just an index."""

    template_name = "wjs_stats/index.html"

    def test_func(self):
        """Verify that only staff can see statistics."""
        return self.request.user.is_staff


class MuninProxy(LoginRequiredMixin, UserPassesTestMixin, View):
    """Proxy to (internal) machine to retrieve images of munin graphs."""

    def test_func(self):
        """Verify that only staff can request a proxy to munin."""
        return self.request.user.is_staff

    def get(self, request, **kwargs):
        """Serve the requested image."""
        server = kwargs["server"]
        image = kwargs["image"]
        img_url = (
            "https://sissamedialab.it/munin-cgi/munin-cgi-graph/ud.sissamedialab.it/"
            f"{server}.ud.sissamedialab.it/{image}.png"
        )

        if auth := settings.WJS_MUNIN_AUTH:
            basic_auth = HTTPBasicAuth(*auth)
        else:
            basic_auth = None

        munin_response = requests.get(
            url=img_url,
            verify=True,
            auth=basic_auth,
        )
        response = FileResponse(BytesIO(munin_response.content))
        return response


class RecipientsCount(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Show a monthly and yearly count of newsletter recipients."""

    template_name = "wjs_stats/recipients_count.html"

    def test_func(self):
        """Verify that only staff can see recipients count."""
        return self.request.user.is_staff


class DOIsCount(LoginRequiredMixin, UserPassesTestMixin, ListView):
    """Show number of registered DOIs by journal by month."""

    template_name = "wjs_stats/dois_count.html"
    model = CrossrefStatus

    def test_func(self):
        """Only staff or memebers of the "Accounting" group."""
        return self.request.user.is_staff or self.request.user.groups.filter(name=GROUP_ACCOUNTING).exists()

    def get_queryset(self):
        """Group DOIs by their first registration date, as extracted from Crossrefdeposit.document."""
        return CrossrefStatus.objects.filter(
            identifier__article__journal__code=self.request.journal.code,
            identifier__id_type="doi",
            deposits__success=True,
        ).annotate(min_d=Min("deposits__date_time"))

    def get_context_data(self, **kwargs):
        """Add a count of DOIs and published papers per year-month."""
        context = super().get_context_data(**kwargs)
        qs = self.get_queryset()
        result = []
        now = timezone.now()
        oldest_publication_date = (
            Article.objects.filter(
                date_published__isnull=False,
                journal=self.request.journal,
            )
            .order_by("date_published")
            .values_list("date_published", flat=True)
            .first()
        )
        if oldest_publication_date is None:
            # Journal has not published anything yet: nothing to count.
            context["counts"] = []
            return context

        # I was not able to find the appropriate recipe of filter/annotate/aggregate to extract these infor directly
        # from the DB (see experiments in last comments of specs#428).  Shame on me!
        for year in range(now.year, oldest_publication_date.year - 1, -1):
            for month in range(12, 0, -1):
                if year == now.year and month > now.month:
                    continue
                if year == oldest_publication_date.year and month < oldest_publication_date.month:
                    continue
                # Let's pass along also a "note" indicating when the journal moved to Janeway
                note = ""
                if year == 2023:
                    if month == 3:
                        if self.request.journal.code == "JCOM":
                            note = "JCOM to Janeway"
                    elif month == 5:
                        if self.request.journal.code == "JCOMAL":
                            note = "JCOMAL to Janeway"

                published_papers = Article.objects.filter(
                    journal=self.request.journal,
                    date_published__year=year,
                    date_published__month=month,
                ).count()

                registered_dois = qs.filter(
                    min_d__month=month,
                    min_d__year=year,
                ).count()
                date = timezone.datetime(year, month, 1)
                result.append(
                    {
                        "date": date,
                        "month_end": date.strftime(f"%Y-%m-{calendar.monthrange(date.year, date.month)[1]}"),
                        "year_month": date.strftime("%Y-%m"),
                        "papers": published_papers,
                        "dois": registered_dois,
                        "note": note,
                    },
                )

        context["counts"] = result
        return context


class BaseStatsFormView(FormView):
    """Base for stats views."""

    template_name = "wjs_stats/articles.html"
    form_class = FilterForm
    success_url = reverse_lazy("wjs_stats_articles")

    def get_form(self, form_class=None):
        if form_class is None:
            form_class = self.get_form_class()
        form = super().get_form(form_class)

        # Select only issues from this journal
        form.fields["issues"].queryset = Issue.objects.filter(journal=self.request.journal)
        return form

    def get_initial(self):
        # Set initial data for the form
        initial = super().get_initial()
        initial["from_date"] = localtime(now()).date() - timedelta(days=30)
        initial["to_date"] = localtime(now()).date()
        try:
            initial["issues"] = Issue.objects.latest("id")
        except Issue.DoesNotExist:
            initial["issues"] = None
        return initial


class TypesettersStatsView(BaseStatsFormView):
    """Stats about typesetters."""

    template_name = "wjs_stats/typesetters.html"

    def form_valid(self, form):
        """Get stats for typesetters."""
        from_date = form.cleaned_data["from_date"]
        to_date = form.cleaned_data["to_date"]
        issues = form.cleaned_data["issues"]

        Result = namedtuple("Result", ["typesetter", "tic", "uploaded", "published"])
        results = []

        typesetters = Account.objects.filter(
            accountrole__journal=self.request.journal,
            accountrole__role__slug=constants.TYPESETTER_ROLE,
        )
        for typesetter in typesetters:
            # ### Taken in charge
            query = TypesettingAssignment.objects.filter(
                typesetter=typesetter,
                assigned__gte=from_date,
                assigned__lt=to_date,
                round__round_number=1,
            )
            if issues:
                query = query.filter(round__article__primary_issue__in=issues)
            tic = query.count()

            # ### Uploaded
            query = TypesettingAssignment.objects.filter(
                typesetter=typesetter,
                completed__gte=from_date,
                completed__lt=to_date,
            )
            if issues:
                query = query.filter(round__article__primary_issue__in=issues)
            uploaded = query.count()

            # ### Published
            query = TypesettingAssignment.objects.filter(
                typesetter=typesetter,
                round__article__date_published__gte=from_date,
                round__article__date_published__lt=to_date,
            ).distinct()
            if issues:
                query = query.filter(round__article__primary_issue__in=issues)
            published = query.count()

            results.append(Result(typesetter.full_name, tic, uploaded, published))

        context = self.get_context_data(form=form)
        context["results"] = results
        return self.render_to_response(context)


class BaseCounter:
    """Base class for article counters (submitted, accepted, ...)."""

    def __init__(self, form: forms.Form, journal: Journal):
        """Extract data from the form."""
        self.from_date = form.cleaned_data["from_date"]
        self.to_date = form.cleaned_data["to_date"]
        self.issues = form.cleaned_data["issues"]
        self.journal = journal

    def __call__():
        raise NotImplementedError()


class CounterSubmitted(BaseCounter):
    """Submitted articles.

    Use the date when the submission "finished" (i.e. date_submitted, not date_start).
    """

    def __call__(self):
        queryset = Section.objects.filter(journal=self.journal)
        filters = Q(article__date_submitted__gte=self.from_date) & Q(article__date_submitted__lt=self.to_date)
        # Warning: don't apply the filters to the queryset, because you'll loose sections that have no paper; i.e. your
        # results list will be shorter.

        if self.issues:
            filters &= Q(article__primary_issue__in=self.issues.values_list("pk", flat=True))

        # This does the "group-by"
        queryset = queryset.annotate(articles_count=Count("article", filter=filters))

        # keep the total at the beginning of our results list
        result = [
            0,
        ]
        for section in queryset.order_by("name"):
            result[0] = result[0] + section.articles_count
            result.append(section.articles_count)

        return result


class CounterAccepted(BaseCounter):
    """Accepted papers."""

    def __call__(self):
        queryset = Section.objects.filter(journal=self.journal)
        filters = (
            Q(article__articleworkflow__decisions__decision=ArticleWorkflow.Decisions.ACCEPT)
            # TBV: is is possible that a "decision" is created one day and modified another day?
            & Q(article__articleworkflow__decisions__created__gte=self.from_date)
            & Q(article__articleworkflow__decisions__created__lt=self.to_date)
        )
        if self.issues:
            filters &= Q(article__primary_issue__in=self.issues)

        queryset = queryset.annotate(articles_count=Count("article", filter=filters))

        result = [0]
        for section in queryset.order_by("name"):
            result[0] = result[0] + section.articles_count
            result.append(section.articles_count)

        return result


class CounterPublished(BaseCounter):
    """Published papers."""

    def __call__(self):
        queryset = Section.objects.filter(journal=self.journal)
        filters = (
            Q(article__date_published__gte=self.from_date)
            & Q(article__date_published__lt=self.to_date)
            & Q(journal=self.journal)
        )
        if self.issues:
            filters &= Q(article__primary_issue__in=self.issues)

        queryset = queryset.annotate(
            articles_count=Count(
                "article",
                filter=filters,
            )
        )

        result = [0]
        for section in queryset.order_by("name"):
            result[0] = result[0] + section.articles_count
            result.append(section.articles_count)

        return result


class CounterRejected(BaseCounter):
    """Rejected papers."""

    def __call__(self):
        queryset = Section.objects.filter(journal=self.journal)
        filters = (
            Q(article__articleworkflow__decisions__decision=ArticleWorkflow.Decisions.REJECT)
            & Q(article__articleworkflow__decisions__created__gte=self.from_date)
            & Q(article__articleworkflow__decisions__created__lt=self.to_date)
        )
        if self.issues:
            filters &= Q(article__primary_issue__in=self.issues)

        queryset = queryset.annotate(articles_count=Count("article", filter=filters))

        result = [0]
        for section in queryset.order_by("name"):
            result[0] = result[0] + section.articles_count
            result.append(section.articles_count)

        return result


class CounterNotSuitable(BaseCounter):
    """Not-suitable papers."""

    def __call__(self):
        queryset = Section.objects.filter(journal=self.journal)
        filters = (
            Q(article__articleworkflow__decisions__decision=ArticleWorkflow.Decisions.NOT_SUITABLE)
            & Q(article__articleworkflow__decisions__created__gte=self.from_date)
            & Q(article__articleworkflow__decisions__created__lt=self.to_date)
        )
        if self.issues:
            filters &= Q(article__primary_issue__in=self.issues)

        queryset = queryset.annotate(articles_count=Count("article", filter=filters))

        result = [0]
        for section in queryset.order_by("name"):
            result[0] = result[0] + section.articles_count
            result.append(section.articles_count)

        return result


class CounterWithdrawn(BaseCounter):
    """Withdrawn papers."""

    def __call__(self):
        queryset = Section.objects.filter(journal=self.journal)
        filters = (
            Q(article__articleworkflow__state=ArticleWorkflow.ReviewStates.WITHDRAWN)
            & Q(article__articleworkflow__latest_state_change__gte=self.from_date)
            & Q(article__articleworkflow__latest_state_change__lt=self.to_date)
        )
        if self.issues:
            filters &= Q(article__primary_issue__in=self.issues)

        queryset = queryset.annotate(articles_count=Count("article", filter=filters))

        result = [0]
        for section in queryset.order_by("name"):
            result[0] = result[0] + section.articles_count
            result.append(section.articles_count)

        return result


class CounterPending(BaseCounter):
    """Pending papers."""

    def __call__(self):
        # TODO: postponed to specs#1106
        # - date_created >= from
        # - decision != revision-request && decisions__created < to
        # - not withdrawn ??? state == withdrawn && latest_state_change >= to
        return ["NA"] * (Section.objects.filter(journal=self.journal).count() + 1)


class ArticlesStatsView(BaseStatsFormView):
    """Stats about articles."""

    def form_valid(self, form):
        counts = {}
        # TODO: see tables in https://gitlab.sissamedialab.it/wjs/specs/-/issues/644#note_28419

        counts["submitted"] = CounterSubmitted(form, self.request.journal)()
        counts["accepted"] = CounterAccepted(form, self.request.journal)()
        counts["published"] = CounterPublished(form, self.request.journal)()
        counts["rejected"] = CounterRejected(form, self.request.journal)()
        counts["not suitable"] = CounterNotSuitable(form, self.request.journal)()
        counts["withdrawn"] = CounterWithdrawn(form, self.request.journal)()
        counts["pending"] = CounterPending(form, self.request.journal)()

        context = self.get_context_data(form=form)
        context["counts"] = counts
        # build a list of section names e.g. ["article", "book review", ...]
        # NB: the order is the same as that used in the queries
        sections = Section.objects.filter(journal=self.request.journal).order_by("name").values_list("name", flat=True)
        context["sections"] = ["tot", *sections]

        # include a reference to each issue selected, so that the web page can point to the issue
        context["issues"] = Issue.objects.filter(id__in=form.cleaned_data["issues"])
        return self.render_to_response(context)


class DoubleAccountsView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Lists accounts with the same first and last name."""

    template_name = "wjs_stats/glitches.html"

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        """Find accounts with the same first and last name."""
        context = super().get_context_data(**kwargs)
        double_names = (
            Account.objects.values("first_name", "last_name")
            .order_by()
            .annotate(count=Count("pk"))
            .filter(count__gt=1)
            .exclude(first_name__in=["", "hidden"], last_name__in=["", "user"])
        )
        groups = []
        for name_group in double_names:
            accounts = Account.objects.filter(
                first_name=name_group["first_name"],
                last_name=name_group["last_name"],
            ).order_by("pk")
            groups.append(accounts)

        context["double_groups"] = groups
        return context


class SubmittedPublishedPerMonthTSV(LoginRequiredMixin, UserPassesTestMixin, View):
    """Return submitted and published paper counts per month as TSV for d3js."""

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get(self, request, **kwargs):
        """Serve a TSV with one row per month: month, submitted, published."""
        journal = request.journal

        if journal.code in PAPERS_BY_JOURNAL_CODE:
            return HttpResponse(
                PAPERS_BY_JOURNAL_CODE[journal.code],
                content_type="text/tab-separated-values",
            )

        submitted = (
            Article.objects.filter(journal=journal, date_submitted__isnull=False)
            .order_by()
            .annotate(month=TruncMonth("date_submitted"))
            .values("month")
            .annotate(count=Count("pk"))
        )
        published = (
            Article.objects.filter(journal=journal, date_published__isnull=False)
            .order_by()
            .annotate(month=TruncMonth("date_published"))
            .values("month")
            .annotate(count=Count("pk"))
        )

        per_month = {}
        for row in submitted:
            per_month.setdefault(row["month"].date(), [0, 0])[0] = row["count"]
        for row in published:
            per_month.setdefault(row["month"].date(), [0, 0])[1] = row["count"]

        lines = ["month\tsubmitted\tpublished"]
        for month in sorted(per_month):
            s, p = per_month[month]
            lines.append(f"{month.strftime('%Y-%m')}\t{s}\t{p}")

        return HttpResponse("\n".join(lines), content_type="text/tab-separated-values")


class EditorAndKeywordsPerJournalTSV(LoginRequiredMixin, UserPassesTestMixin, View):
    """Return per-journal counts of keywords and active section-editors as TSV for d3js."""

    YEAR_OF_INCEPTION = {
        "JHEP": 1997,
        "JCAP": 2002,
        "JCOM": 2002,
        "JSTAT": 2004,
        "JINST": 2006,
        "JCOMAL": 2018,
        "JQuant": 2026,
    }

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get(self, request, **kwargs):
        """Serve a TSV with one row per journal: journal, keywords, editors, year_of_inception."""
        keywords_per_journal = dict(Keyword.objects.order_by().values_list("journal__code").annotate(c=Count("pk")))
        editors_per_journal = dict(
            AccountRole.objects.filter(
                role__slug="section-editor",
                user__staffworkloadparameters__workload__gt=0,
            )
            .order_by()
            .values_list("journal__code")
            .annotate(c=Count("pk"))
        )
        all_editors_per_journal = dict(
            AccountRole.objects.filter(role__slug="section-editor")
            .order_by()
            .values_list("journal__code")
            .annotate(c=Count("pk"))
        )

        lines = ["journal\tkeywords\teditors\tall_editors\tyear_of_inception"]
        for journal in Journal.objects.all().order_by("code"):
            code = journal.code

            if code in EDITORS_AND_KEYWORDS_BY_JOURNAL_CODE:
                data = EDITORS_AND_KEYWORDS_BY_JOURNAL_CODE[code]
                keywords_count = data[0]
                editors_count = data[1]
                all_editors_count = data[2]
            else:
                keywords_count = keywords_per_journal.get(code, 0)
                editors_count = editors_per_journal.get(code, 0)
                all_editors_count = all_editors_per_journal.get(code, 0)
            year = self.YEAR_OF_INCEPTION.get(code, "")
            lines.append(f"{code}\t{keywords_count}\t{editors_count}\t{all_editors_count}\t{year}")

        return HttpResponse("\n".join(lines), content_type="text/tab-separated-values")


class JournalEditorsCSV(LoginRequiredMixin, UserPassesTestMixin, View):
    """Download the editors of the current journal as CSV, suitable for a mail-merge.

    The editors are selected with the same query used by wjs_review's JournalEditorsView
    (/plugins/wjs-review-articles/journal_editors/).
    """

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get_queryset(self):
        """Return the editors of the current journal (same as wjs_review's JournalEditorsView).

        Each editor is annotated with `enabled`, `workload` and `brake_on`, taken from their staff workload
        parameters for the journal; they are None for editors without parameters.
        """
        journal = self.request.journal
        parameters = StaffWorkloadParameters.objects.filter(user=OuterRef("pk"), journal=journal)
        return (
            Account.objects.filter(
                accountrole__journal=journal,
                accountrole__role__slug__in=(constants.EDITOR_ROLE, constants.SECTION_EDITOR_ROLE),
            )
            .distinct()
            .annotate(
                enabled=Subquery(parameters.values("enabled")[:1]),
                workload=Subquery(parameters.values("workload")[:1]),
                brake_on=Subquery(parameters.values("brake_on")[:1]),
            )
            .order_by("last_name", "first_name")
        )

    def get(self, request, **kwargs):
        """Serve a CSV with one row per editor: name, surname, email, journal, enabled, workload, brake_on.

        The last three columns are empty for editors without staff workload parameters for the journal.
        """
        if request.journal is None:
            raise Http404("The list of editors is available only at journal level.")
        response = HttpResponse(content_type="text/csv")
        filename = f"{request.journal.code}-editors-{localtime(now()).date().isoformat()}.csv"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        writer = csv.writer(response)
        writer.writerow(["name", "surname", "email", "journal", "enabled", "workload", "brake_on"])
        for editor in self.get_queryset():
            writer.writerow(
                [
                    editor.first_name,
                    editor.last_name,
                    editor.email,
                    request.journal.code,
                    editor.enabled,
                    editor.workload,
                    editor.brake_on,
                ]
            )
        return response


class SubmissionsAndPublicationsChart(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Render a d3js line chart of submissions and publications per month."""

    template_name = "wjs_stats/submissions_and_publications.html"

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff


class EditorsAndKeywordsChar(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Render a d3js chart of editors and keywords per journal."""

    template_name = "wjs_stats/editors_and_keywords.html"

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff


class KeywordsUsageChart(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Render a d3js matrix of monthly keyword usage in the last ten years.

    For each month, count how many published articles (by date_published) use each keyword.
    """

    template_name = "wjs_stats/keywords_usage.html"

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        """Build the keywords × months usage matrix."""
        context = super().get_context_data(**kwargs)
        journal = self.request.journal

        # The 120 months (10 years) ending with the current one, oldest first.
        today = localtime(now()).date()
        year, month = today.year, today.month
        months = []
        for _ in range(120):
            months.insert(0, {"year": year, "month": month})
            month -= 1
            if month == 0:
                year, month = year - 1, 12

        start = timezone.make_aware(timezone.datetime(months[0]["year"], months[0]["month"], 1))
        usage = (
            KeywordArticle.objects.filter(
                article__journal=journal,
                article__date_published__gte=start,
            )
            .order_by()
            .annotate(month=TruncMonth("article__date_published"))
            .values("keyword_id", "month")
            .annotate(count=Count("pk"))
        )
        counts = {(row["keyword_id"], (row["month"].year, row["month"].month)): row["count"] for row in usage}

        # All the journal's keywords, regardless of their usage count.
        keywords = list(journal.keywords.order_by(Lower("word")))
        matrix = [[counts.get((keyword.pk, (m["year"], m["month"])), 0) for m in months] for keyword in keywords]

        context["keywords"] = [keyword.word for keyword in keywords]
        context["months"] = months
        context["matrix"] = matrix
        # The maximum cell value for each look-back window (1 to 10 years),
        # so that the gray scale adapts to the period shown.
        context["max_count_by_years"] = [
            max((count for row in matrix for count in row[-years * 12 :]), default=0)  # noqa E203
            for years in range(1, 11)
        ]
        return context


class OrcidsStatsView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Shows statistics about accounts with and without ORCID fields."""

    template_name = "wjs_stats/orcids.html"

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        """Count accounts with and without ORCID fields."""
        context = super().get_context_data(**kwargs)

        with_orcid = Account.objects.filter(orcid__isnull=False).exclude(orcid="").count()
        without_orcid = Account.objects.filter(Q(orcid__isnull=True) | Q(orcid="")).count()
        total_accounts = Account.objects.count()

        # Calculate percentages
        with_orcid_percentage = (with_orcid * 100 / total_accounts) if total_accounts > 0 else 0
        without_orcid_percentage = (without_orcid * 100 / total_accounts) if total_accounts > 0 else 0

        context.update(
            {
                "with_orcid": with_orcid,
                "without_orcid": without_orcid,
                "total_accounts": total_accounts,
                "with_orcid_percentage": with_orcid_percentage,
                "without_orcid_percentage": without_orcid_percentage,
            },
        )

        return context


class PackageVersionsView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Show the installed versions and commit shas of all "wjs" packages (à la ``pip freeze | grep wjs``)."""

    template_name = "wjs_stats/package_versions.html"

    def test_func(self):
        """Verify that only staff can see installed package versions."""
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        """Add the list of installed "wjs" packages."""
        context = super().get_context_data(**kwargs)
        context["packages"] = get_wjs_packages()
        context["forge_base_url"] = WJS_FORGE_BASE_URL
        return context


def get_queued_tasks(broker, limit=QCLUSTER_QUEUE_MAX_SHOWN):
    """Return the first ``limit`` tasks waiting in a Redis broker's queue, decoded.

    Reading the list (LRANGE) does not consume it: the tasks stay queued.
    A task that cannot be decoded (bad signature, missing function module...) is
    reported with its error instead of breaking the whole page.
    """
    tasks = []
    for position, pack in enumerate(broker.connection.lrange(broker.list_key, 0, limit - 1)):
        try:
            task = SignedPackage.loads(pack)
        except Exception as e:  # noqa: BLE001 - unpickling can raise anything
            tasks.append({"position": position, "error": f"{type(e).__name__}: {e}"})
            continue
        task["position"] = position
        tasks.append(task)
    return tasks


class QClusterQueueView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Show the tasks waiting in the django-q Redis queue and the running clusters.

    Scheduled tasks (``Schedule`` objects) and finished tasks are already visible in the admin,
    but the tasks queued in Redis are not.
    """

    template_name = "wjs_stats/qcluster_queue.html"

    def test_func(self):
        """Verify that only staff can see the task queue."""
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        """Add queue length, queued tasks and cluster status."""
        context = super().get_context_data(**kwargs)
        broker = get_broker()
        context["sync"] = Conf.SYNC
        context["list_key"] = broker.list_key
        context["max_shown"] = QCLUSTER_QUEUE_MAX_SHOWN
        if not isinstance(broker, RedisBroker):
            context["error"] = f"Broker {type(broker).__name__} is not Redis: cannot list the queue."
            return context
        try:
            context["queue_size"] = broker.queue_size()
            context["tasks"] = get_queued_tasks(broker)
            context["clusters"] = Stat.get_all(broker=broker)
        except Exception as e:  # noqa: BLE001 - show any Redis problem on the page
            logger.exception("Cannot read django-q queue from Redis")
            context["error"] = f"Cannot read the queue from Redis: {type(e).__name__}: {e}"
        return context


# The raw SQL below groups dates by year and month in the site's time zone (``tz`` parameter), not in the
# DB session's UTC: a paper submitted on Jan 1st at 00:30 in Rome belongs to the new year.
# Bounds use make_timestamptz() in the same time zone, so the date columns are compared directly (index-friendly).
# State and decision values are passed as parameters (see general_stats_sql_params()), never written in the SQL.

FINAL_DECISION_CTE = """
final_decision AS (
    -- The "final" decision of each paper: its latest accept / reject / not-suitable decision
    -- (e.g. rejected, appealed and rejected again counts as one rejection, in the year of the last one).
    -- Withdrawn papers are left out.
    SELECT DISTINCT ON (w.article_id) w.article_id, d.decision, d.created AT TIME ZONE %(tz)s AS created
    FROM wjs_review_editordecision d
    JOIN wjs_review_articleworkflow w ON w.id = d.workflow_id
    JOIN submission_article a ON a.id = w.article_id
    WHERE a.journal_id = %(journal_id)s
      AND d.decision IN (%(accept)s, %(reject)s, %(not_suitable)s)
      AND w.state <> %(withdrawn)s
    ORDER BY w.article_id, d.created DESC
)
"""

GENERAL_STATS_SQL = (
    "WITH"
    + FINAL_DECISION_CTE
    + """,
submitted AS (
    -- First submissions: revisions and resubmissions reuse the same article, so date_submitted is the first one.
    SELECT extract(year FROM a.date_submitted AT TIME ZONE %(tz)s)::int AS year, count(*) AS n
    FROM submission_article a
    WHERE a.journal_id = %(journal_id)s AND a.date_submitted IS NOT NULL
    GROUP BY 1
),
published AS (
    SELECT extract(year FROM a.date_published AT TIME ZONE %(tz)s)::int AS year, count(*) AS n
    FROM submission_article a
    WHERE a.journal_id = %(journal_id)s AND a.date_published IS NOT NULL
    GROUP BY 1
),
decided AS (
    SELECT extract(year FROM created)::int AS year,
           count(*) FILTER (WHERE decision = %(accept)s) AS accepted,
           count(*) FILTER (WHERE decision IN (%(reject)s, %(not_suitable)s)) AS rejected
    FROM final_decision
    GROUP BY 1
)
SELECT y.year,
       coalesce(s.n, 0) AS submitted,
       coalesce(p.n, 0) AS published,
       coalesce(d.accepted, 0) AS accepted,
       coalesce(d.rejected, 0) AS rejected
FROM generate_series(%(from_year)s, %(to_year)s) AS y(year)
LEFT JOIN submitted s ON s.year = y.year
LEFT JOIN published p ON p.year = y.year
LEFT JOIN decided d ON d.year = y.year
ORDER BY y.year
"""
)


MONTHLY_SUBMITTED_SQL = """
SELECT extract(year FROM a.date_submitted AT TIME ZONE %(tz)s)::int AS year,
       extract(month FROM a.date_submitted AT TIME ZONE %(tz)s)::int AS month,
       count(*) AS n
FROM submission_article a
WHERE a.journal_id = %(journal_id)s
  AND a.date_submitted >= make_timestamptz(%(from_year)s, 1, 1, 0, 0, 0, %(tz)s)
  AND a.date_submitted < make_timestamptz(%(to_year)s + 1, 1, 1, 0, 0, 0, %(tz)s)
GROUP BY 1, 2
"""

MONTHLY_PUBLISHED_SQL = """
SELECT extract(year FROM a.date_published AT TIME ZONE %(tz)s)::int AS year,
       extract(month FROM a.date_published AT TIME ZONE %(tz)s)::int AS month,
       count(*) AS n
FROM submission_article a
WHERE a.journal_id = %(journal_id)s
  AND a.date_published >= make_timestamptz(%(from_year)s, 1, 1, 0, 0, 0, %(tz)s)
  AND a.date_published < make_timestamptz(%(to_year)s + 1, 1, 1, 0, 0, 0, %(tz)s)
GROUP BY 1, 2
"""

MONTHLY_ACCEPTED_SQL = (
    "WITH"
    + FINAL_DECISION_CTE
    + """
SELECT extract(year FROM created)::int AS year,
       extract(month FROM created)::int AS month,
       count(*) AS n
FROM final_decision
WHERE decision = %(accept)s
  AND created >= make_date(%(from_year)s, 1, 1)
  AND created < make_date(%(to_year)s + 1, 1, 1)
GROUP BY 1, 2
"""
)


def general_stats_sql_params(journal, from_year, to_year):
    """Return the parameters of the general-statistics SQL queries.

    Dates are grouped in the site's time zone (settings.TIME_ZONE), not in the timezone activated for the user, so
    that everybody sees the same numbers.
    """
    return {
        "journal_id": journal.pk,
        "from_year": from_year,
        "to_year": to_year,
        "tz": timezone.get_default_timezone_name(),
        "accept": ArticleWorkflow.Decisions.ACCEPT,
        "reject": ArticleWorkflow.Decisions.REJECT,
        "not_suitable": ArticleWorkflow.Decisions.NOT_SUITABLE,
        "withdrawn": ArticleWorkflow.ReviewStates.WITHDRAWN,
    }


class GeneralStatsView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Yearly submitted / published / rejected papers, growth and rejection rate of the current journal.

    Also monthly submitted, accepted and published papers per year.

    Only data in Janeway are used: years before a journal was imported from wjapp are incomplete, so they are not
    shown. The first complete year is taken from FIRST_COMPLETE_YEAR_BY_JOURNAL_CODE or, for journals not listed
    there, is the year after the first submission found in the DB.
    """

    template_name = "wjs_stats/general_stats.html"
    YEARS_SHOWN = 5
    # First year with complete data, for journals only partially imported from wjapp. Needed because a few old
    # (e.g. test) papers would otherwise move the start back to years with almost no data.
    # Journals not listed here start from the year after their first submission in the DB.
    FIRST_COMPLETE_YEAR_BY_JOURNAL_CODE = {
        # Example, for a journal whose papers before 2025 are not imported yet:
        # "JCAP": 2025,  # noqa: E800
    }

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def _get_year(self, name, default):
        try:
            return int(self.request.GET.get(name, default))
        except ValueError:
            return default

    @staticmethod
    def _monthly_rows(per_month, from_year, to_year):
        """One row per year: 12 monthly counts (None for months still to come) and the total."""
        today = localtime(now(), timezone.get_default_timezone())
        rows = []
        for year in range(from_year, to_year + 1):
            months = [
                None if (year, month) > (today.year, today.month) else per_month.get((year, month), 0)
                for month in range(1, 13)
            ]
            rows.append({"year": year, "months": months, "total": sum(n for n in months if n is not None)})
        return rows

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        journal = self.request.journal
        if journal is None:
            raise Http404("General statistics are available only on a journal site.")
        current_year = localtime(now(), timezone.get_default_timezone()).year

        first_complete_year = self.FIRST_COMPLETE_YEAR_BY_JOURNAL_CODE.get(journal.code)
        if first_complete_year is None:
            first_submission = Article.objects.filter(journal=journal, date_submitted__isnull=False).aggregate(
                first=Min("date_submitted"),
            )["first"]
            # The year of the first submission is (likely) partial: it is the import cut-off.
            first_complete_year = (
                localtime(first_submission, timezone.get_default_timezone()).year + 1
                if first_submission
                else current_year
            )

        to_year = min(self._get_year("to_year", current_year), current_year)
        from_year = max(self._get_year("from_year", to_year - self.YEARS_SHOWN + 1), first_complete_year)
        from_year = min(from_year, to_year)

        with connection.cursor() as cursor:
            # Include the year before the first one shown, to compute its growth.
            cursor.execute(GENERAL_STATS_SQL, general_stats_sql_params(journal, from_year - 1, to_year))
            columns = [col[0] for col in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]

            monthly_params = general_stats_sql_params(journal, from_year, to_year)
            monthly = []
            for key, title, sql in (
                ("submitted", "Monthly submitted papers", MONTHLY_SUBMITTED_SQL),
                ("accepted", "Monthly accepted papers", MONTHLY_ACCEPTED_SQL),
                ("published", "Monthly published papers", MONTHLY_PUBLISHED_SQL),
            ):
                cursor.execute(sql, monthly_params)
                per_month = {(year, month): n for year, month, n in cursor.fetchall()}
                monthly.append(
                    {
                        "key": key,
                        "title": title,
                        "rows": self._monthly_rows(per_month, from_year, to_year),
                    },
                )

        previous, years = rows[0], rows[1:]
        for row in years:
            # Growth vs. the previous year, only if that year is complete
            if row["year"] - 1 >= first_complete_year and previous["submitted"]:
                row["growth"] = round((row["submitted"] - previous["submitted"]) * 100 / previous["submitted"], 1)
            else:
                row["growth"] = None
            decisions = row["accepted"] + row["rejected"]
            row["rejection_rate"] = round(row["rejected"] * 100 / decisions, 1) if decisions else None
            previous = row

        context.update(
            {
                "years": years,
                "from_year": from_year,
                "to_year": to_year,
                "first_complete_year": first_complete_year,
                "current_year": current_year,
                "chart_data": [{k: row[k] for k in ("year", "submitted", "published", "rejected")} for row in years],
                "monthly": monthly,
                "month_names": list(calendar.month_abbr)[1:],
            },
        )
        return context


class ProductionPapersView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Papers of the current journal in production, with their access mode and state.

    For journals that need the publisher's green light before publication
    (WJS_JOURNALS_REQUIRING_PUBLISHER_CONFIRMATION, i.e. JCAP), also tell whether the EO already used the
    "Publisher confirmed paper is publishable" action, so that the EO can estimate how many papers can be published
    soon (wjs/wjs-help#244).
    """

    template_name = "wjs_stats/production_papers.html"
    CONFIRMED_FILTERS = {"yes": True, "no": False}

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        """Add the papers in production and a per-state summary."""
        journal = self.request.journal
        if journal is None:
            raise Http404("Production papers are available only in a journal")
        context = super().get_context_data(**kwargs)
        # Same "in production" as the rest of wjs_review (from Accepted to Ready for publication), in workflow order.
        states = states_when_article_is_considered_in_production
        requires_confirmation = journal.code in settings.WJS_JOURNALS_REQUIRING_PUBLISHER_CONFIRMATION

        in_production = ArticleWorkflow.objects.filter(article__journal=journal, state__in=states)

        # Summary on all the papers in production, before the "confirmed" filter of the list.
        counts = {
            row["state"]: row
            for row in in_production.order_by()
            .values("state")
            .annotate(total=Count("pk"), confirmed=Count("pk", filter=Q(production_flag_iop_ready=True)))
        }
        summary = [
            {
                "state": state.label,
                "total": counts.get(state.value, {}).get("total", 0),
                "confirmed": counts.get(state.value, {}).get("confirmed", 0),
            }
            for state in states
        ]

        workflows = in_production.select_related("article__submission_data__access_mode").annotate(
            preprintid=Subquery(
                Identifier.objects.filter(article=OuterRef("article"), id_type="preprintid")
                .order_by("pk")
                .values("identifier")[:1]
            )
        )
        confirmed_filter = self.request.GET.get("confirmed", "")
        if requires_confirmation and confirmed_filter in self.CONFIRMED_FILTERS:
            workflows = workflows.filter(production_flag_iop_ready=self.CONFIRMED_FILTERS[confirmed_filter])
        else:
            confirmed_filter = ""

        state_order = {state.value: position for position, state in enumerate(states)}
        papers = sorted(workflows, key=lambda workflow: (state_order[workflow.state], workflow.article_id))
        for workflow in papers:
            submission_data = getattr(workflow.article, "submission_data", None)
            workflow.access_mode = submission_data.access_mode if submission_data else None

        context.update(
            {
                "journal": journal,
                "requires_confirmation": requires_confirmation,
                "confirmed_filter": confirmed_filter,
                "summary": summary,
                "summary_total": sum(row["total"] for row in summary),
                "summary_confirmed": sum(row["confirmed"] for row in summary),
                "papers": papers,
            },
        )
        return context


# A paper counts once, when it is sent to the author for proofreading for the first time ever, and it is credited to
# the typesetter who sent it (GalleyProofing.manager, see wjs_review's RequestProofs). Uploads are not considered: the
# typesetter can upload many times before sending the proofs. See specs#3537.
TYPESETTER_PAYMENTS_SQL = """
WITH first_proof AS (
    -- The period must not be applied here, or later proofs could be mistaken for the first ones.
    SELECT DISTINCT ON (r.article_id) r.article_id, g.manager_id, g.assigned
    FROM typesetting_galleyproofing g
    JOIN typesetting_typesettinground r ON r.id = g.round_id
    ORDER BY r.article_id, g.assigned, g.id
)
SELECT f.manager_id AS typesetter_id,
       concat_ws(' ', t.first_name, t.last_name) AS typesetter,
       a.journal_id,
       a.id AS article_id,
       w.id AS workflow_id,
       a.title,
       f.assigned AS first_sent
FROM first_proof f
JOIN submission_article a ON a.id = f.article_id
JOIN journal_journal j ON j.id = a.journal_id
JOIN wjs_review_articleworkflow w ON w.article_id = a.id
LEFT JOIN core_account t ON t.id = f.manager_id
WHERE f.assigned >= %(start)s
  AND f.assigned < %(end)s
  AND (%(journal_id)s::int IS NULL OR a.journal_id = %(journal_id)s::int)
  AND (%(typesetter_id)s::int IS NULL OR f.manager_id = %(typesetter_id)s::int)
ORDER BY t.last_name, t.first_name, f.manager_id, j.code, f.assigned
"""


class TypesetterPaymentsView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Papers sent to the author for proofreading for the first time in a period, by typesetter.

    Used every month by the administration to pay the typesetters. Shows the current journal by default, but any
    other journal, or all of them together, can be selected.
    """

    template_name = "wjs_stats/typesetter_payments.html"
    # The count is due on this day of the month: by default show the month that ends on it.
    CLOSING_DAY = 20

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def _default_period(self):
        """Return the period that closes this month, e.g. Nov 21st - Dec 20th for any day of December."""
        to_date = localtime(now(), timezone.get_default_timezone()).date().replace(day=self.CLOSING_DAY)
        previous_month = to_date.replace(day=1) - timedelta(days=1)
        return {"from_date": previous_month.replace(day=self.CLOSING_DAY + 1), "to_date": to_date}

    @staticmethod
    def _get_papers(from_date, to_date, journal=None, typesetter=None):
        """Return the papers first sent to proofreading between the two dates (both included, site's time zone).

        Without a journal or a typesetter, papers of all journals or typesetters are returned.
        """
        tz = timezone.get_default_timezone()
        params = {
            "journal_id": journal.pk if journal else None,
            "start": datetime.combine(from_date, time.min, tzinfo=tz),
            "end": datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=tz),
            "typesetter_id": typesetter.pk if typesetter else None,
        }
        with connection.cursor() as cursor:
            cursor.execute(TYPESETTER_PAYMENTS_SQL, params)
            columns = [col[0] for col in cursor.description]
            papers = [dict(zip(columns, row)) for row in cursor.fetchall()]
        journals = Journal.objects.in_bulk({paper["journal_id"] for paper in papers})
        for paper in papers:
            paper_journal = journals[paper["journal_id"]]
            paper["journal"] = paper_journal.code
            paper["preprint_id"] = f"{paper_journal.code}_{paper['article_id']}"
            # Papers of other journals must be opened on their own site.
            paper["url"] = paper_journal.site_url(path=reverse("wjs_article_details", args=[paper["workflow_id"]]))
            # Show the same day used to select the paper, whatever the time zone of the user.
            paper["first_sent"] = localtime(paper["first_sent"], tz).date()
        return papers

    def get_context_data(self, **kwargs):
        """Add the papers and their count by typesetter and journal."""
        context = super().get_context_data(**kwargs)
        journal = self.request.journal
        if journal is None:
            raise Http404("Typesetter payments are available only on a journal site.")
        # An empty journal in the querystring means "all": only a missing one falls back to the current journal.
        form = TypesetterPaymentsForm({**self._default_period(), "journal": journal.pk, **self.request.GET.dict()})
        context["form"] = form
        if form.is_valid():
            papers = self._get_papers(**form.cleaned_data)
            totals = {}
            for paper in papers:
                total = totals.setdefault(
                    (paper["typesetter_id"], paper["journal_id"]),
                    {"typesetter": paper["typesetter"], "journal": paper["journal"], "papers": 0},
                )
                total["papers"] += 1
            context.update({"papers": papers, "totals": list(totals.values())})
        return context


class TAPapersView(LoginRequiredMixin, UserPassesTestMixin, ListView):
    """Accepted TA papers, with the data the EO copies into the spreadsheet shared with the publisher.

    Quick and dirty, waiting for wjs/specs#1962 (see wjs/specs#3578).
    """

    template_name = "wjs_stats/ta_papers.html"
    context_object_name = "workflows"

    def test_func(self):
        """Allow access only to EO (or staff)."""
        return has_admin_role(self.request.journal, self.request.user)

    def get_queryset(self):
        """Return the accepted TA papers of the journal, oldest acceptance first."""
        return (
            ArticleWorkflow.objects.accepted_transformative_agreement(self.request.journal)
            .select_related(
                "article__correspondence_author",
                "article__journal",
                "article__section",
                "article__submission_data__affiliation__organization",
            )
            .order_by("article__date_accepted", "pk")
        )

    def get_context_data(self, **kwargs):
        """Add the column headers and the rows."""
        context = super().get_context_data(**kwargs)
        context["column_headers"] = TA_PAPERS_COLUMN_HEADERS
        context["rows"] = [TAPaperRow.from_workflow(workflow) for workflow in context["workflows"]]
        return context


class NotSuitablePapersView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Papers of the current journal declared not suitable in a year, with their arXiv id (specs#3541).

    Like the general statistics, only the "final" decision of each paper counts: its latest accept / reject /
    not-suitable decision (e.g. a paper declared not suitable, appealed and then accepted is not listed). The year is
    the one of that decision, in the site's time zone. Withdrawn papers are left out.
    """

    template_name = "wjs_stats/not_suitable_papers.html"
    # Year links start from here: older years can still be seen with ?year=.
    FIRST_YEAR_SHOWN = 2024
    FINAL_DECISIONS = ["ACCEPT", "REJECT", "NOT_SUITABLE"]

    def test_func(self):
        """Verify that only staff can see this."""
        return self.request.user.is_staff

    def _not_suitable_workflows(self, journal):
        """Workflows whose final decision is "not suitable", annotated with the decision year and the arXiv id."""
        final_decision = EditorDecision.objects.filter(
            workflow=OuterRef("pk"),
            decision__in=[getattr(ArticleWorkflow.Decisions, name) for name in self.FINAL_DECISIONS],
        ).order_by("-created", "-pk")
        return (
            ArticleWorkflow.objects.filter(article__journal=journal)
            .exclude(state=ArticleWorkflow.ReviewStates.WITHDRAWN)
            .annotate(
                final_decision=Subquery(final_decision.values("decision")[:1]),
                decision_date=Subquery(final_decision.values("created")[:1]),
            )
            .filter(final_decision=ArticleWorkflow.Decisions.NOT_SUITABLE)
            .annotate(decision_year=ExtractYear("decision_date", tzinfo=timezone.get_default_timezone()))
        )

    def get_context_data(self, **kwargs):
        """Add the not-suitable papers of the selected year and the years with not-suitable papers."""
        journal = self.request.journal
        if journal is None:
            raise Http404("Not-suitable papers are available only in a journal")
        context = super().get_context_data(**kwargs)
        workflows = self._not_suitable_workflows(journal)

        counts_by_year = dict(
            workflows.order_by()
            .values("decision_year")
            .annotate(papers=Count("pk"))
            .values_list("decision_year", "papers")
        )
        current_year = localtime(now(), timezone.get_default_timezone()).year
        try:
            year = int(self.request.GET.get("year", current_year))
        except ValueError:
            year = current_year

        papers = list(
            workflows.filter(decision_year=year)
            .select_related("article")
            .annotate(
                preprintid=Subquery(
                    Identifier.objects.filter(article=OuterRef("article"), id_type="preprintid")
                    .order_by("pk")
                    .values("identifier")[:1]
                ),
                arxiv_id=Subquery(
                    Identifier.objects.filter(article=OuterRef("article"), id_type="arxiv")
                    .order_by("pk")
                    .values("identifier")[:1]
                ),
            )
            .order_by("decision_date", "pk")
        )
        for workflow in papers:
            workflow.decision_date = localtime(workflow.decision_date, timezone.get_default_timezone())

        context.update(
            {
                "journal": journal,
                "year": year,
                # From FIRST_YEAR_SHOWN on: every year with not-suitable papers, and the current one, with the number
                # of papers.
                "years": [
                    (y, counts_by_year.get(y, 0))
                    for y in sorted({*counts_by_year, current_year}, reverse=True)
                    if y >= self.FIRST_YEAR_SHOWN
                ],
                "papers": papers,
            },
        )
        return context
