"""
One-shot cleanup of the per-person EO attention conditions.

Run once after the wjs-help#207 deploy. Before it, EO attention conditions were also written once per EO person;
now they live on the EO system user only, with shared dismissal. This command deletes the old per-person rows
(in any status), except those that a current non-EO role of the person on the paper legitimately produces
(e.g. an EO person who is also the paper's editor). Before deleting, a personal dismissal is carried over to the
shared row when that row is still active, recording the most recent dismisser.

Idempotent: a second run finds nothing left to delete. Use ``--dry-run`` to only count the changes.

Note: the EO system user lookup is get-or-create, so even a dry run may create a missing EO system account.
"""

from django.core.management.base import BaseCommand
from plugins.wjs_review import ac_service


class Command(BaseCommand):
    help = (  # noqa: A003
        "Delete the personal EO attention conditions left from before EO ACs moved to the EO system user, "
        "carrying personal dismissals over to the shared rows."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Only count the changes (may still create a missing EO system account).",
        )

    def handle(self, **options):
        # Built-in option: run with `-v 0` to emit no output.
        dry_run = options["dry_run"]
        result = ac_service.cleanup_personal_eo_acs(dry_run=dry_run)
        if options["verbosity"]:
            if dry_run:
                message = (
                    f"Would delete {result.deleted} personal EO attention conditions "
                    f"and carry over {result.dismissals_carried} dismissals."
                )
            else:
                message = (
                    f"Deleted {result.deleted} personal EO attention conditions "
                    f"and carried over {result.dismissals_carried} dismissals."
                )
            self.stdout.write(self.style.SUCCESS(message))
