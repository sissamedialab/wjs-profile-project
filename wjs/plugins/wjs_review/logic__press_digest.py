"""Digest of the accepted papers sent to the press office on fixed weekdays (refs wjs/specs#1099).

Each configured journal (see `settings.WJS_ACCEPTED_PAPERS_PRESS_DIGEST`) gets one email listing the papers
accepted since its previous digest. The end of the last digest's period is stored in
`JournalExtension.accepted_papers_digest_last_sent`.

Unlike `logic__production`, this module is not *-imported into `logic.py`: it imports from it.
"""

import dataclasses
import datetime
import enum

import html2text
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from journal.models import Journal
from utils.setting_handler import get_setting

from wjs.jcom_profile.models import JournalExtension
from wjs.jcom_profile.utils import (
    create_rich_fake_request,
    render_template_from_setting,
)

from .models import ArticleWorkflow


class DigestOutcome(enum.Enum):
    """What a digest run did for one journal."""

    NOT_CONFIGURED = "not_configured"
    FIRST_RUN = "first_run"
    NOT_SCHEDULED = "not_scheduled"
    EMPTY = "empty"
    SENT = "sent"


@dataclasses.dataclass
class AcceptedPapersDigestService:
    """Send the digest of the papers accepted in `journal` since its previous digest.

    `now` is the upper bound of the period and becomes the new `JournalExtension.accepted_papers_digest_last_sent`.
    It must be captured once by the caller, so that a paper accepted while the digest is being built falls in the next
    period.

    `force` skips the weekday check only: the period still starts at the previous digest.
    """

    journal: Journal
    now: datetime.datetime
    force: bool = False

    def _config(self) -> dict | None:
        return getattr(settings, "WJS_ACCEPTED_PAPERS_PRESS_DIGEST", {}).get(self.journal.code)

    def _is_scheduled(self, weekdays: tuple[int, ...]) -> bool:
        return self.force or timezone.localtime(self.now).weekday() in weekdays

    def _send(self, workflows: list[ArticleWorkflow], recipients: tuple[str, ...]) -> None:
        request = create_rich_fake_request(journal=self.journal, settings=settings, user=None)
        context = {"journal": self.journal, "workflows": workflows}
        subject = render_template_from_setting(
            setting_group_name="email_subject",
            setting_name="accepted_papers_press_digest_subject",
            journal=self.journal,
            request=request,
            context=context,
        )
        body = render_template_from_setting(
            setting_group_name="email",
            setting_name="accepted_papers_press_digest_body",
            journal=self.journal,
            request=request,
            context=context,
        )
        send_mail(
            subject=subject,
            message=html2text.html2text(body),
            from_email=get_setting("general", "from_address", self.journal).processed_value,
            recipient_list=recipients,
            html_message=body,
        )

    def run(self) -> DigestOutcome:
        """Send the digest if due; close the period unless the run fails or is skipped.

        The first run (no digest sent yet) only records `now`. Exceptions raised while rendering or sending propagate
        and the period is not closed: the next run covers it again.
        """
        config = self._config()
        if not config:
            return DigestOutcome.NOT_CONFIGURED
        extension, __ = JournalExtension.objects.get_or_create(journal=self.journal)
        last_sent = extension.accepted_papers_digest_last_sent
        if last_sent is None:
            self._close_period(extension)
            return DigestOutcome.FIRST_RUN
        if not self._is_scheduled(config["weekdays"]):
            return DigestOutcome.NOT_SCHEDULED
        workflows = list(ArticleWorkflow.objects.accepted_between(self.journal, last_sent, self.now))
        if workflows:
            self._send(workflows, config["recipients"])
        self._close_period(extension)
        return DigestOutcome.SENT if workflows else DigestOutcome.EMPTY

    def _close_period(self, extension: JournalExtension) -> None:
        extension.accepted_papers_digest_last_sent = self.now
        extension.save(update_fields=["accepted_papers_digest_last_sent"])
