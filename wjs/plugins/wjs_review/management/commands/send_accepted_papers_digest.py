"""Send the digest of the accepted papers to the press office (refs wjs/specs#1099)."""

import datetime
import logging

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from journal.models import Journal

from ...logic__press_digest import AcceptedPapersDigestService, DigestOutcome

logger = logging.getLogger(__name__)

# The period of a digest ends this long before the run. An acceptance whose transaction is still open when the digest
# queries the papers has a `date_accepted` before the run but is not visible yet: without this margin it would fall
# before `last_sent` and never be listed. With it, such a paper is listed in the next digest.
SETTLE_DELAY = datetime.timedelta(minutes=5)

# Outcomes where the run did nothing: reported only with `--verbosity 2` or more, so the daily cron job stays quiet on
# the days the journals are not scheduled (refs wjs/specs#3577).
QUIET_OUTCOMES = {DigestOutcome.NOT_SCHEDULED}


class Command(BaseCommand):
    """Run `AcceptedPapersDigestService` for every configured journal (or one, with `--journal`)."""

    help = (  # noqa: A003
        "Send to the press office the digest of the papers accepted since the previous digest, for each journal "
        "configured in WJS_ACCEPTED_PAPERS_PRESS_DIGEST, on the journal's configured weekdays. Meant to run daily. "
        "The first run for a journal sends nothing and only records the start of the first period. "
        "Output: nothing with -v0 (errors are still written to stderr); with -v1 (default) the outcome of each "
        "journal for which something happened; with -v2 also the journals not scheduled today."
    )

    def add_arguments(self, parser):
        parser.add_argument("--journal", help="Run only for the journal with this code.")
        parser.add_argument(
            "--force",
            action="store_true",
            help=(
                "Send even if today is not one of the journal's configured weekdays. The period is not reset: only "
                "papers accepted since the previous digest are listed, and the period is then closed as usual."
            ),
        )

    def handle(self, *args, **options):
        now = timezone.now() - SETTLE_DELAY
        if options["journal"]:
            try:
                journals = [Journal.objects.get(code=options["journal"])]
            except Journal.DoesNotExist:
                raise CommandError(f"Unknown journal {options['journal']}")
        else:
            journals = Journal.objects.filter(code__in=settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST.keys())
        for journal in journals:
            try:
                outcome = AcceptedPapersDigestService(journal=journal, now=now, force=options["force"]).run()
            except Exception:
                logger.exception(f"Accepted papers digest for {journal.code} failed; the period is kept.")
                self.stderr.write(f"{journal.code}: error")
                continue
            self._report(journal, outcome, options["verbosity"])

    def _report(self, journal: Journal, outcome: DigestOutcome, verbosity: int):
        """Write the outcome of `journal`'s digest to stdout, if `verbosity` asks for it."""
        if verbosity < 1 or (outcome in QUIET_OUTCOMES and verbosity < 2):
            return
        self.stdout.write(f"{journal.code}: {outcome.value}")
