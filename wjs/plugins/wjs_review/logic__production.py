"""
Logic classes for production-related actions & co.

This module should be *-imported into logic.py


Materialized Attention Conditions (#2602):
    Production logic classes now call ac_service to maintain the materialized
    AttentionCondition table for typesetting and proofreading ACs.

    See logic.py module docstring for the general approach.
    See 260318-SISSA-Specifications-for-attention-conditions.md for AC specifications.

"""

import dataclasses
import datetime
import json
import os
import shutil
import tempfile
import traceback
import zipfile
from io import BytesIO
from itertools import permutations
from pathlib import Path
from typing import Callable, Optional, Tuple
from urllib.parse import urlencode
from zipfile import ZipFile

import lxml.html
import requests
from core.files import save_file_to_article
from core.models import File as JanewayFile
from core.models import Galley, SupplementaryFile
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _
from django_fsm import can_proceed, has_transition_perm
from django_q.tasks import async_task
from events import logic as events_logic
from identifiers.logic import get_dois_for_articles
from identifiers.models import Identifier
from journal.models import Issue
from lxml.html import HtmlElement
from plugins.wjs_submission.step7.views import get_article_fundings
from production.logic import save_galley, save_galley_image
from submission.models import (
    STAGE_ACCEPTED,
    STAGE_PROOFING,
    STAGE_READY_FOR_PUBLICATION,
    STAGE_TYPESETTING,
    Article,
    Keyword,
)
from typesetting.models import GalleyProofing, TypesettingAssignment, TypesettingRound
from utils.logger import get_logger
from utils.management.commands.test_fire_event import create_fake_request
from utils.setting_handler import get_setting

from wjs.jcom_profile import import_utils
from wjs.jcom_profile.import_utils import (
    decide_galley_label,
    evince_language_from_filename_and_article,
    process_body,
)
from wjs.jcom_profile.permissions import has_eo_role
from wjs.jcom_profile.templatetags.wjs_tags import how_to_cite
from wjs.jcom_profile.utils import (
    create_rich_fake_request,
    get_eo_user,
    render_template,
    render_template_from_setting,
)

from . import communication_utils
from .metadata_export.service import build_production_export_zip
from .metadata_export.sftp import SFTPSendError
from .models import ArticleWorkflow, LatexPreamble, Message
from .permissions import (
    has_typesetter_role_by_article,
    is_article_author,
    is_article_supervisor,
    is_article_typesetter,
)
from .utils import (
    get_tex_source_file_path_from_archive,
    guess_typesetted_texfile_name,
    tex_file_has_queries,
)

logger = get_logger(__name__)
Account = get_user_model()


@dataclasses.dataclass
class VerifyProductionRequirements:
    """The system (generally), verifies that the article is ready for tyepsetter."""

    articleworkflow: ArticleWorkflow

    def _check_conditions(self) -> bool:
        # TODO: do we have any other conditions to check?
        return self._perform_checks()

    def _perform_checks(self) -> bool:
        """Apply functions that verify if an accepted article is ready for typs.

        A check function that returns False holds the article in ACCEPTED: it must notify the EO itself
        (e.g. the JCAP check in ``events/checks_after_acceptance.py``), since nothing else is sent here
        (specs#3176). The EO also gets the ACCESS_MODE_TO_CHECK attention condition.
        """
        journal = self.articleworkflow.article.journal.code
        checks_functions = settings.WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS.get(
            journal,
            settings.WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS.get(None, []),
        )
        for check_function in checks_functions:
            if not import_string(check_function)(self.articleworkflow.article):
                return False
        return True

    def log_ready_for_typesetter(self, actor: Optional[Account] = None) -> Message:
        """Log on the timeline that the article moved from ACCEPTED to READY_FOR_TYPESETTER.

        Logging only: the caller is responsible for checking that the transition is allowed.

        :param actor: the user who confirmed production readiness; None when the system verified
            the production requirements automatically (the system user is then the actor)
        """
        article = self.articleworkflow.article
        context = {"article": article, "actor": actor}
        message_subject = render_template(
            get_setting(
                setting_group_name="wjs_review",
                setting_name="ready_for_typesetter_subject",
                journal=article.journal,
            ).processed_value,
            context,
        )
        message_body = render_template(
            get_setting(
                setting_group_name="wjs_review",
                setting_name="ready_for_typesetter_body",
                journal=article.journal,
            ).processed_value,
            context,
        )
        return communication_utils.log_operation(
            article=article,
            message_subject=message_subject,
            message_body=message_body,
            actor=actor,
            recipients=[get_eo_user(article)],
            verbosity=Message.MessageVerbosity.TIMELINE,
            flag_as_read=True,
            flag_as_read_by_eo=True,
        )

    def run(self) -> ArticleWorkflow:
        with transaction.atomic():
            if not self._check_conditions():
                # Here we do not raise an exception, because doing so would prevent an editor from accepting an
                # article. The check function that held the article has already notified the EO.

                # -- Materialized AC updates --
                from . import ac_service

                # Paper held in Accepted: the EO must check it before production.
                # ACCESS_MODE_TO_CHECK is event-based: this is its creation point;
                # ConfirmProductionReadiness resolves it on the way out.
                evaluator = ac_service.ACStateEvaluator(
                    state=self.articleworkflow.state, article=self.articleworkflow.article
                )
                evaluator._evaluate_code(ac_service.ACCESS_MODE_TO_CHECK)
            else:
                self.articleworkflow.system_verifies_production_requirements()
                self.articleworkflow.save()
                self.log_ready_for_typesetter()
            return self.articleworkflow


@dataclasses.dataclass
class ConfirmProductionReadiness:
    """EO manually confirms that an accepted article is ready for the typesetter.

    Used for journals where the acceptance checks hold the article in ACCEPTED
    pending an out-of-band confirmation by the EO (e.g. JCAP TA and imported papers).
    """

    workflow: ArticleWorkflow
    user: Account

    def _check_conditions(self) -> bool:
        """Check that the user can move the article to READY_FOR_TYPESETTER."""
        return has_transition_perm(self.workflow.system_verifies_production_requirements, self.user)

    def _check_affiliation_is_complete(self) -> None:
        """Raise if the corresponding author's affiliation would be sent to the publisher incomplete (specs#3496).

        Only for journals that send the production zip to a publisher: the transition below sends it.
        """
        # Local import: conditions imports logic, which imports this module.
        from .conditions import corresponding_author_affiliation_is_incomplete

        article = self.workflow.article
        if article.journal.code not in settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS:
            return
        if corresponding_author_affiliation_is_incomplete(article):
            raise ValidationError(
                "The affiliation of the corresponding author is incomplete (institution, city and country are "
                "required by the publisher): check the corresponding author and the affiliation of the article "
                "(its organization needs a location) before confirming production readiness.",
            )

    def run(self) -> ArticleWorkflow:
        with transaction.atomic():
            if not self._check_conditions():
                raise ValueError("This article cannot transition to Ready for Typesetter in its current state.")
            self._check_affiliation_is_complete()
            self.workflow.system_verifies_production_requirements()
            self.workflow.save()
            VerifyProductionRequirements(self.workflow).log_ready_for_typesetter(actor=self.user)

            # -- Materialized AC updates --
            from . import ac_service

            # EO confirmed production readiness: the paper left ACCEPTED, the AC
            # no longer applies to anyone (not only to the current EO members).
            ac_service.resolve_all_for_article(self.workflow.article, codes=[ac_service.ACCESS_MODE_TO_CHECK])

        return self.workflow


@dataclasses.dataclass
class SendProductionXMLToPublisher:
    """Generate an accepted article's production export zip and send it to the publisher.

    No-op for any journal without a configured send function in
    ``settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS``: there is no sensible default publisher
    integration, so a journal must be a key in that setting for anything (zip generation,
    sending, message logging) to happen at all.
    """

    articleworkflow: ArticleWorkflow
    send_error: Optional[str] = dataclasses.field(default=None, init=False)
    """Message of the delivery failure swallowed by the last non-silent ``run()``, if any."""

    def _get_send_function(self) -> Optional[Callable[[Article, bytes], None]]:
        """Return the configured per-journal zip-send function, or None if unsupported."""
        journal_code = self.articleworkflow.article.journal.code
        function_path = settings.WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS.get(journal_code)
        if function_path is None:
            return None
        return import_string(function_path)

    def _log_operation(self):
        """Log that the production XML was sent to the publisher."""
        context = {"article": self.articleworkflow.article}
        journal = self.articleworkflow.article.journal
        message_subject = render_template(
            get_setting(
                setting_group_name="wjs_review",
                setting_name="xml_sent_to_publisher_subject",
                journal=journal,
            ).processed_value,
            context,
        )
        message_body = render_template(
            get_setting(
                setting_group_name="wjs_review",
                setting_name="xml_sent_to_publisher_body",
                journal=journal,
            ).processed_value,
            context,
        )
        communication_utils.log_operation(
            article=self.articleworkflow.article,
            message_subject=message_subject,
            message_body=message_body,
            actor=None,
            recipients=[get_eo_user(self.articleworkflow.article)],
            verbosity=Message.MessageVerbosity.FULL,
            flag_as_read_by_eo=True,
        )

    def _handle_send_failure(self, exc: SFTPSendError) -> None:
        """Flag delivery failure for EO instead of blocking the ready-for-typesetter transition."""
        from . import ac_service

        ac_service.upsert_for_role(
            self.articleworkflow.article,
            "eo",
            ac_service.PRODUCTION_EXPORT_SEND_FAILED,
            message=str(exc),
            priority=ac_service.PRODUCTION_EXPORT_SEND_FAILED_PRIORITY,
        )

    def run(self, *, silent: bool = False) -> ArticleWorkflow:
        """Send the article's production export zip to the publisher, if the journal is configured for it.

        A delivery failure (SFTPSendError) is flagged as an EO attention condition rather than
        raised: blocking the ACCEPTED -> READY_FOR_TYPESETTER transition over a transient
        network/SFTP-server issue would be worse than a flagged manual follow-up. XML/zip
        generation failures still propagate unchanged -- those are real bugs, not transient
        conditions. An incomplete corresponding-author affiliation is stopped before the transition, by
        the acceptance check and by ``ConfirmProductionReadiness`` (specs#3496), not here: this method sends
        whatever the mapper produces.

        silent=True skips every side effect below (AC creation/resolution, EO message logging) -- used by
        the export_production_zip management command so a manual test send doesn't pollute the EO's message inbox or
        attention-condition dashboard. The zip build and the actual send call still happen; only
        the bookkeeping around them is skipped. Without that bookkeeping there is no attention
        condition or message to surface a failure through, so silent=True re-raises
        SFTPSendError instead of swallowing it -- the direct, synchronous caller that opted into
        silent needs the exception itself to know the send failed.
        """
        from . import ac_service

        send_function = self._get_send_function()
        if send_function is None:
            return self.articleworkflow
        # zip-building is DB reads only (plus a pdfinfo shell-out) -- no writes, so it does not
        # need a transaction of its own. This method opens no transaction around the network call,
        # but it cannot guarantee there is none: the send is synchronous (the caller needs the
        # outcome immediately) and both real callers (VerifyProductionRequirements,
        # ConfirmProductionReadiness) invoke it from inside their own transaction.atomic(). That is
        # accepted: the send is bounded by the transport's timeouts, and a rollback after a
        # successful send only means the (idempotent, same-name) upload is repeated on retry.
        zip_bytes = build_production_export_zip(self.articleworkflow.article)
        try:
            send_function(self.articleworkflow.article, zip_bytes)
        except SFTPSendError as exc:
            if silent:
                raise
            self.send_error = str(exc)
            with transaction.atomic():
                self._handle_send_failure(exc)
            return self.articleworkflow
        if not silent:
            with transaction.atomic():
                self._log_operation()
                ac_service.resolve_for_role(
                    self.articleworkflow.article,
                    "eo",
                    ac_service.PRODUCTION_EXPORT_SEND_FAILED,
                )
        return self.articleworkflow


@dataclasses.dataclass
class ResendProductionXMLToPublisher:
    """Resend the production export zip to the publisher after a failed delivery (wjs/specs#3450).

    Only possible when ``conditions.production_zip_resend_blocker`` finds nothing in the way: a production
    state, a journal with a send function and a ``PRODUCTION_EXPORT_SEND_FAILED`` attention condition that still
    applies. The same check drives the visibility of the EO action.

    The send itself is delegated to ``SendProductionXMLToPublisher``, so a good resend logs the EO message and
    resolves every row of the attention condition (also those of users who are not EO anymore), and a failed one
    refreshes the attention condition with the new error. The workflow row is locked, so of two simultaneous
    resends the second one finds the failure resolved and is refused.

    The export only supports accepted articles, but the resend can happen after typesetting started: the
    article's stage is set to accepted in memory while the zip is built, and restored afterwards.

    ``run()`` must be the outermost transaction: the failure is raised after it commits, so that the refreshed
    attention condition is not rolled back. A caller wrapping it in its own ``atomic()`` and letting the
    ``ValidationError`` propagate would lose the refresh.
    """

    articleworkflow: ArticleWorkflow

    def _check_requirements(self) -> None:
        """Raise ValidationError unless a resend makes sense for the article.

        Same check that drives the visibility of the resend action, so the button and the logic never disagree.
        """
        # Local import: conditions imports logic, which imports this module.
        from . import conditions

        blocker = conditions.production_zip_resend_blocker(self.articleworkflow)
        if blocker is not None:
            raise ValidationError(blocker)

    def run(self) -> ArticleWorkflow:
        """Resend the zip, or raise ValidationError if the requirements are not met or the delivery fails again."""
        from . import ac_service

        article = self.articleworkflow.article
        with transaction.atomic():
            # Two simultaneous resends are serialised: the second one finds the failure resolved and is refused.
            locked = ArticleWorkflow.objects.select_for_update().get(pk=self.articleworkflow.pk)
            self.articleworkflow.state = locked.state
            self._check_requirements()
            sender = SendProductionXMLToPublisher(articleworkflow=self.articleworkflow)
            # The export only supports accepted articles, but the resend can happen after typesetting started.
            # The stage is forced in memory only (as export_production_zip --force-accepted does) and restored.
            original_stage = article.stage
            article.stage = STAGE_ACCEPTED
            try:
                sender.run()
            finally:
                article.stage = original_stage
            if sender.send_error is None:
                # Also the rows of users who are not EO anymore, which the sender does not reach.
                ac_service.resolve_all_for_article(article, codes=[ac_service.PRODUCTION_EXPORT_SEND_FAILED])
        # Raised outside the transaction: the sender has already refreshed the attention condition with
        # the new error, and a rollback here would erase it.
        if sender.send_error is not None:
            raise ValidationError(sender.send_error)
        return self.articleworkflow


# https://gitlab.sissamedialab.it/wjs/specs/-/issues/667
@dataclasses.dataclass
class AssignTypesetter:
    """Assign a typesetter to an article.

    This can be used either when
    - typesetter takes a paper in charge
    - system automagically assigns a typesetter
    """

    article: Article
    typesetter: Account
    request: HttpRequest
    assignment: Optional[TypesettingAssignment] = None

    def is_user_typesetter(self) -> bool:
        return self.request.user == self.typesetter

    @staticmethod
    def check_article_conditions(article: Article) -> bool:
        """Check that the article has no pending typesetting assignments."""
        if not article.typesettinground_set.exists():
            return True

        pending_assignments = article.typesettinground_set.filter(
            typesettingassignment__completed__isnull=True,
            typesettingassignment__cancelled__isnull=True,
        ).exists()
        return not pending_assignments

    def _check_conditions(self) -> bool:
        """Check if the conditions for the assignment are met."""
        if self.request.user is None:
            state_conditions = can_proceed(self.article.articleworkflow.system_assigns_typesetter)
        elif self.is_user_typesetter():
            state_conditions = can_proceed(self.article.articleworkflow.typesetter_takes_in_charge)
        else:
            state_conditions = can_proceed(self.article.articleworkflow.typesetter_takes_in_charge)
            logger.error(
                f"Unexpected user {self.request.user}"
                f" attempting to assign typesetter {self.typesetter}"
                f" onto article {self.article.pk}."
                " Checking anyway...",
            )

        typesetter_is_typesetter = has_typesetter_role_by_article(self.article.articleworkflow, self.typesetter)
        article_conditions = self.check_article_conditions(self.article)
        return state_conditions and typesetter_is_typesetter and article_conditions

    def _create_typesetting_round(self):
        self.article.stage = STAGE_TYPESETTING
        self.article.save()
        # TODO: please comment on why we use get_or_create();
        #       IIC, get() should be sufficient.
        typesetting_round, _ = TypesettingRound.objects.get_or_create(
            article=self.article,
        )
        return typesetting_round

    def _update_state(self):
        """Run FSM transition."""
        if self.request.user is None:
            self.article.articleworkflow.system_assigns_typesetter()
        elif self.is_user_typesetter():
            self.article.articleworkflow.typesetter_takes_in_charge()
        else:
            self.article.articleworkflow.typesetter_takes_in_charge()
            logger.error(
                f"Unexpected user {self.request.user}"
                f" assigning typesetter {self.typesetter}"
                f" onto article {self.article.pk}."
                " Proceeding anyway...",
            )
        self.article.articleworkflow.save()

    def _assign_typesetter(self) -> TypesettingAssignment:
        assignment = TypesettingAssignment.objects.create(
            round=self._create_typesetting_round(),
            typesetter=self.typesetter,
            # at the moment we assume that the typesetter automatically accepts the assignment
            # both when he takes in charge (naturally), but also when the system assigns him
            accepted=timezone.now(),
            due=timezone.now() + timezone.timedelta(days=settings.TYPESETTING_ASSIGNMENT_DEFAULT_DUE_DAYS),
        )
        return assignment

    def _get_message_context(self):
        """Get the context for the message template."""
        return {
            "article": self.article,
            "typesetter": self.typesetter,
        }

    def _log_operation(self, context) -> Message:
        """Log the operation."""
        message_subject = get_setting(
            setting_group_name="email_subject",
            setting_name="subject_typesetter_notification",
            journal=self.article.journal,
        ).processed_value
        message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="typesetter_notification",
            journal=self.article.journal,
            request=self.request,
            context=context,
            template_is_setting=True,
        )
        message = communication_utils.log_operation(
            article=self.article,
            message_subject=message_subject,
            message_body=message_body,
            recipients=[
                self.typesetter,
            ],
            verbosity=Message.MessageVerbosity.TIMELINE,
            flag_as_read=self.is_user_typesetter(),
            flag_as_read_by_eo=True,
        )
        return message

    def save_supplementary_files_at_acceptance(self):
        """We have an archival model in ArticleWorkflow to save supplementary files at Typesetter acceptance."""
        self.article.articleworkflow.supplementary_files_at_acceptance.set(self.article.supplementary_files.all())

    def run(self) -> TypesettingAssignment:
        with transaction.atomic():
            if not self._check_conditions():
                raise ValueError("Invalid state transition")
            self.assignment = self._assign_typesetter()
            self._update_state()
            context = self._get_message_context()
            self._log_operation(context=context)
            self.save_supplementary_files_at_acceptance()

            # No AC update here: the assignment is created in this same run()
            # with a future due date, so TYPESETTER_LATE cannot hold yet; it is
            # a time-based AC, created only by the evaluator (nightly rebuild).

            return self.assignment


@dataclasses.dataclass
class RequestProofs:
    """The typesetter completes a typesetting round and requires proofreading from the author."""

    # Roughly equivalent Janeway's "Typesetting task completed"
    # (do not confuse with "typesetting complete", that moves the article to pre-publication)

    workflow: ArticleWorkflow
    request: HttpRequest
    assignment: TypesettingAssignment
    typesetter: Account
    article: Article = dataclasses.field(init=False)  # just a shortcut

    def __post_init__(self):
        """Find the source files."""
        self.article = self.workflow.article

    def _check_conditions(self) -> Tuple[bool, Optional[str]]:
        """Check if the conditions for the assignment are met."""
        if not has_typesetter_role_by_article(self.workflow, self.typesetter):
            return (False, "User attempting action is not the paper's typesetter")
        if not can_proceed(self.workflow.typesetter_submits):
            return (False, "Invalid transition")
        # Not enforcing any check on galleys in order to permit typ to ask proofs in any condition. This allows, for
        # instance, to request proofs right away (before the typ does any work), to meet author's request to upload a
        # "corrected" version (sometimes non-English authors have their paper checked for English by professionals, but
        # only after acceptance).
        return (True, None)

    def _update_state(self):
        """Run FSM transition."""
        self.workflow.typesetter_submits()
        self.workflow.save()
        self.article.stage = STAGE_PROOFING
        self.article.save()
        self.assignment.completed = timezone.now()
        self.assignment.save()

    def _create_proofing_assignment(self):
        self.proofreader = self.article.correspondence_author
        if self.assignment.round.round_number == 1:
            due = timezone.localdate() + datetime.timedelta(
                days=settings.PROOFING_ASSIGNMENT_MAX_DUE_DAYS,
            )
        else:
            due = timezone.localdate() + datetime.timedelta(
                days=settings.PROOFING_ASSIGNMENT_MIN_DUE_DAYS,
            )
        proofing_assignment = GalleyProofing.objects.create(
            round=self.assignment.round,
            proofreader=self.proofreader,
            accepted=timezone.now(),
            due=due,
            manager=self.typesetter,
        )
        proofing_assignment.proofed_files.set(self.assignment.galleys_created.all())
        return proofing_assignment

    def _get_message_context(self):
        """Get the context for the message template."""
        return {
            "article": self.article,
            "author": self.proofreader,
        }

    def _log_operation(self, context) -> Message:
        """Log the operation."""
        message_subject = get_setting(
            setting_group_name="wjs_review",
            setting_name="proofreading_request_subject",
            journal=self.article.journal,
        ).processed_value
        message_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="proofreading_request_body",
            journal=self.article.journal,
            request=self.request,
            context=context,
            template_is_setting=True,
        )
        message = communication_utils.log_operation(
            article=self.article,
            message_subject=message_subject,
            message_body=message_body,
            recipients=[
                self.proofreader,
            ],
            actor=self.typesetter,
            verbosity=Message.MessageVerbosity.FULL,
            flag_as_read=False,
            flag_as_read_by_eo=True,
        )
        return message

    #   - with multi-template message? (see US ID:NA row:260 order:235)
    #     - similar to editor-selects-reviewer but with more template messages to choose from

    def run(self) -> GalleyProofing:
        """Move the article state to PROOFREADING and notify the author."""
        with transaction.atomic():
            green_light, reason = self._check_conditions()
            if not green_light:
                raise ValueError(reason)
            self._update_state()
            proofing_assignment = self._create_proofing_assignment()
            self._log_operation(context=self._get_message_context())

            # -- Materialized AC updates --
            from . import ac_service

            # Typesetting complete: clear typesetter late ACs.
            # No AUTHOR_PROOFING_LATE upsert: the proofing assignment is created
            # in this same run() with a future due date; time-based ACs are
            # created only by the evaluator (nightly rebuild).
            ac_service.resolve_ac(self.article, self.typesetter, ac_service.TYPESETTER_LATE)
            ac_service.resolve_for_role(self.article, "eo", ac_service.TYPESETTER_LATE)

            return proofing_assignment


def typesettertestsgalleygeneration_wrapper(
    assignment_id: int,
    source_file_id: Optional[int] = None,
):
    """Wrap the call to :py:class:`TypesetterTestsGalleyGeneration` to allow for async processing.

    `source_file_id` is optional only for the tasks enqueued before it was introduced (see specs#3256).
    """
    # See also logic__production.finishpublication_wrapper().
    assignment = get_object_or_404(TypesettingAssignment, pk=assignment_id)
    request = create_fake_request(user=assignment.typesetter, journal=assignment.round.article.journal)

    try:
        logic_instance = TypesetterTestsGalleyGeneration(
            assignment=assignment,
            request=request,
            source_file_id=source_file_id,
        )
        logic_instance.run()
    except Exception as e:
        # TypesetterTestsGalleyGeneration handles the failures of the generation itself, deciding under lock whether
        # the paper can be touched. Anything reaching here is unexpected: just notify and leave the paper alone.
        msg = str(e)
        msg += "\n\n"
        msg += traceback.format_exc()
        msg = msg.replace("\n", "<br>")
        communication_utils.notify_async_event(
            message_subject="Galleys generation error",
            message_body=msg,
            recipients=[assignment.typesetter],
            article=assignment.round.article,
        )


@dataclasses.dataclass
class TypesettedFilesUpload:
    """Allow the typesetter to upload typesetted files."""

    typesetter: Account
    request: HttpRequest
    assignment: TypesettingAssignment
    file_to_upload: File
    do_create_galleys: bool = True

    VALID_FILE_TYPES = ["application/zip", "application/x-zip-compressed"]

    def _check_typesetter_condition(self):
        return is_article_typesetter(self.assignment.round.article.articleworkflow, self.request.user)

    def _check_state_condition(self):
        return self.assignment.round.article.articleworkflow.state == ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED

    def _check_file_condition(self):
        return self.file_to_upload and self.file_to_upload.content_type in self.VALID_FILE_TYPES

    def _remove_file_from_assignment(self):
        """Empty the files_to_typeset field of TypesettingAssignment."""
        self.assignment.files_to_typeset.clear()

    def _delete_core_files_record(self):
        """Delete the current source files and reset the flag to galleys-untested."""
        file_record = self.assignment.files_to_typeset.get()
        file_record.delete()
        self.assignment.round.article.articleworkflow.production_flag_galleys_ok = (
            ArticleWorkflow.GalleysStatus.NOT_TESTED
        )
        self.assignment.round.article.articleworkflow.save()

    def _update_typesetting_assignment(self, uploaded_file):
        """Create the relation in files_to_typeset field of TypesettingAssignment."""
        self.assignment.files_to_typeset.add(uploaded_file)

    def _look_for_queries_in_archive(self):
        """Check if there are any queries in the archive's source tex file."""
        filename = guess_typesetted_texfile_name(self.assignment.round.article)
        tmpdir = get_tex_source_file_path_from_archive(self.file_to_upload, filename)
        tex_file = os.path.join(tmpdir, filename)
        self.assignment.round.article.articleworkflow.production_flag_no_queries = not tex_file_has_queries(tex_file)
        self.assignment.round.article.articleworkflow.save()
        shutil.rmtree(tmpdir)

    def run(self):
        """Execute the file upload logic."""
        with transaction.atomic():
            if not self._check_typesetter_condition():
                raise ValueError("Invalid actor")
            if not self._check_state_condition():
                raise ValueError("Invalid article state")
            if not self._check_file_condition():
                raise ValueError("Invalid file upload")
            if self.assignment.round.article.articleworkflow.galley_generation_in_progress():
                # A new upload would start a second galley generation, racing with the running one (see specs#3256)
                raise ValidationError(
                    _(
                        "The galleys of the sources uploaded previously are still being generated."
                        " Please wait for the email notifying that they are ready before uploading new sources."
                    )
                )
            # Check if there are any files already associated
            if self.assignment.files_to_typeset.exists():
                self._delete_core_files_record()
                self._remove_file_from_assignment()

            uploaded_file = save_file_to_article(
                self.file_to_upload,
                self.assignment.round.article,
                self.typesetter,
                label=f"Production v{self.assignment.round.round_number} sources",
            )
            try:
                self._update_typesetting_assignment(uploaded_file)
                self._look_for_queries_in_archive()
                self._log_operation(context=self._get_message_context())
            except Exception as e:
                raise ValidationError(str(e)) from e
        if self.do_create_galleys:
            try:
                async_task(
                    typesettertestsgalleygeneration_wrapper,
                    self.assignment.pk,
                    uploaded_file.pk,
                    task_name="test-galley-generation",
                )
            except Exception as e:
                raise ValidationError(str(e)) from e
        return self.assignment.round.article

    def _get_message_context(self):
        """Get the context for the message template."""
        return {
            "article": self.assignment.round.article,
            "authors": self.assignment.round.article.author_accounts,
        }

    def _log_operation(self, context) -> Message:
        """Log the operation."""
        message_subject = get_setting(
            setting_group_name="wjs_review",
            setting_name="subject_typesetter_uploaded_typeset_preprint",
            journal=context["article"].journal,
        ).processed_value
        message_body = render_template_from_setting(
            setting_group_name="wjs_review",
            setting_name="typesetter_uploaded_typeset_preprint",
            journal=context["article"].journal,
            request=self.request,
            context=context,
            template_is_setting=True,
        )
        message = communication_utils.log_operation(
            article=context["article"],
            message_subject=message_subject,
            message_body=message_body,
            recipients=[get_eo_user(context["article"]), self.request.user],
            verbosity=Message.MessageVerbosity.TIMELINE,
            flag_as_read=True,
            flag_as_read_by_eo=True,
        )
        return message


@dataclasses.dataclass
class HandleDownloadRevisionFiles:
    """Handle download of revision files."""

    workflow: ArticleWorkflow
    request: HttpRequest

    def _gather_files(self):
        """Gather all files to download."""
        self.workflow.rename_manuscript_files()
        self.workflow.rename_source_files()
        manuscript_files = list(self.workflow.article.manuscript_files.all())
        data_figure_files = list(self.workflow.article.data_figure_files.all())
        supplementary_files = [supp.file for supp in self.workflow.article.supplementary_files.all()]
        source_files = list(self.workflow.article.source_files.all())

        all_files = manuscript_files + data_figure_files + supplementary_files + source_files
        return all_files

    @staticmethod
    def _generate_automatic_preamble(article: Article) -> (str, str):
        try:
            automatic_preamble_text = LatexPreamble.objects.get(journal=article.journal).preamble
        except LatexPreamble.DoesNotExist:
            logger.error(f"Missing preamble template for {article.journal.code}.")
            automatic_preamble_text = (
                f"Missing preamble template for {article.journal.code}\nPlease contact assistance.\n"
            )
        context = {
            "journal": article.journal,
            "article": article,
            "articles_fundings": get_article_fundings(article),
        }
        rendered_preamble = HandleDownloadRevisionFiles.render_latexpreamble(automatic_preamble_text, context)
        # TODO: refactor with utils.guess_tex_filename()
        preamble_name = f"{article.journal.code.lower()}-{article.id}-preamble.tex"
        return rendered_preamble, preamble_name

    @staticmethod
    def render_latexpreamble(preamble: str, context: dict) -> str:
        r"""
        Render the latex preamble, applying pre- and post-processing due to curly braces.

        In a template for latex code, we can have fragments such as
        \author{{{ account.fullname }}}
        where the first "{" is for the tex macro
        and the next two "{{" are for the template variable.

        Same for
        \keywords{{% for ... {% endfor %}}

        These fragments cannot be parsed/rendered,
        so we replace the outer curly brace with a placeholder
        to be removed after the rendering.
        """
        preamble = preamble.replace("{{{", "🙂{{").replace("}}}", "}}🙁").replace("{{%", "🙂{%").replace("%}}", "%}🙁")
        preamble = render_template(preamble, context)
        return preamble.replace("🙂", "{").replace("🙁", "}")

    def _create_archive(self, files):
        """Create a ZIP archive from the given files."""
        in_memory = BytesIO()
        with ZipFile(in_memory, "w") as archive:
            for file in files:
                file_path = file.self_article_path()
                # This is a workaround for local development when working with databases dumped from production / dev
                # to avoid the need to have the actual files on the local machine.
                if getattr(settings, "WJS_TYPESET_REVISION_MOCK_FILE", None):
                    archive.write(settings.WJS_TYPESET_REVISION_MOCK_FILE, arcname=file.original_filename)
                else:
                    archive.write(file_path, arcname=file.original_filename)

            automatic_preamble, preamble_name = HandleDownloadRevisionFiles._generate_automatic_preamble(
                self.workflow.article,
            )
            archive.writestr(preamble_name, automatic_preamble)

        in_memory.seek(0)
        return in_memory

    def run(self):
        """Serve the archive for download."""
        files = self._gather_files()
        archive = self._create_archive(files)

        return archive.getvalue()


@dataclasses.dataclass
class HandleCreateSupplementaryFile:
    """Handle the creation and upload of supplementary files."""

    file: File
    article: Article
    user: Account
    label: str | None

    def _create_file_instance(self):
        file_instance = save_file_to_article(self.file, self.article, self.user, self.label)
        return file_instance

    def _check_typesetter_condition(self):
        return is_article_typesetter(self.article.articleworkflow, self.user) or is_article_supervisor(
            self.article.articleworkflow, self.user
        )

    def run(self):
        with transaction.atomic():
            if not self._check_typesetter_condition():
                raise ValueError("Invalid state transition")

            file_instance = self._create_file_instance()
            file_instance.save()

            supplementary_file = SupplementaryFile(file=file_instance)
            supplementary_file.save()

            self.article.supplementary_files.add(supplementary_file)

        return self.article


@dataclasses.dataclass
class HandleDeleteSupplementaryFile:
    """Handle the deletion of supplementary files."""

    supplementary_file: SupplementaryFile
    article: Article
    user: Account

    def _check_typesetter_condition(self):
        return is_article_typesetter(self.article.articleworkflow, self.user) or is_article_supervisor(
            self.article.articleworkflow, self.user
        )

    # We don't check for archival model references, we disassociate the file from the article. In the article's status
    # page we still show a list of supplementary files at acceptance.
    def run(self):
        with transaction.atomic():
            if not self._check_typesetter_condition():
                raise ValueError("Invalid state transition")
            self.supplementary_file.file.unlink_file()
            self.article.supplementary_files.remove(self.supplementary_file)
        return


def check_annotated_file_conditions(user: Account, galleyproofing: GalleyProofing) -> bool:
    """Check if annotated files (proofed files) can be created or deleted.

    This check is used in HandleCreateAnnotatedFile and HandleDeleteAnnotatedFile.
    """
    article = galleyproofing.round.article
    article_author = galleyproofing.proofreader == user
    check_state = (
        article.articleworkflow.state == ArticleWorkflow.ReviewStates.PROOFREADING and article.stage == STAGE_PROOFING
    )
    last_galleyproofing = (
        galleyproofing
        == GalleyProofing.objects.filter(
            round__article=article,
            proofreader=user,
        )
        .order_by("round__round_number")
        .last()
    )
    result = article_author and check_state and last_galleyproofing
    if not result:
        logger.warning(
            f"Annotated file action denied for user {user} on galleyproofing {galleyproofing.pk}"
            f" (article {article.pk}, state {article.articleworkflow.state}, stage {article.stage}):"
            f" article_author={article_author}, check_state={check_state}, last_galleyproofing={last_galleyproofing}.",
        )
    return result


@dataclasses.dataclass
class HandleCreateAnnotatedFile:
    """
    Handle the creation and upload of proof/annotated files.
    When a paper is in stage "proofing", the author can add some files indicating corrections.
    """

    file: File
    galleyproofing: GalleyProofing
    user: Account

    def _create_file_instance(self):
        file_instance = save_file_to_article(
            self.file,
            self.galleyproofing.round.article,
            self.galleyproofing.proofreader,
        )
        return file_instance

    def run(self):
        with transaction.atomic():
            if not check_annotated_file_conditions(self.user, self.galleyproofing):
                raise ValidationError("Cannot create files. Please contact the editorial office.")

            file_instance = self._create_file_instance()
            file_instance.save()

            self.galleyproofing.annotated_files.add(file_instance)

        return self.galleyproofing


@dataclasses.dataclass
class HandleDeleteAnnotatedFile:
    """Handle the deletion of proof/annotated files."""

    file_id: int
    galleyproofing: GalleyProofing
    user: Account

    def run(self):
        with transaction.atomic():
            if not check_annotated_file_conditions(self.user, self.galleyproofing):
                raise ValidationError("Cannot delete files. Please contact the editorial office.")
            self.file = get_object_or_404(JanewayFile, pk=self.file_id)
            self.galleyproofing.annotated_files.remove(self.file)
            self.file.delete()
        return


@dataclasses.dataclass
class AuthorSendsCorrections:
    """The author sends a request for corrections. The article goes back to the typesetter."""

    user: Account
    old_assignment: TypesettingAssignment
    request: HttpRequest

    def _check_data_provided(self):
        """At least one file or a note must be provided."""
        self.galleyproofing = self.old_assignment.round.galleyproofing_set.first()
        return self.galleyproofing.annotated_files.exists() or self.galleyproofing.notes

    def _check_conditions(self):
        """Check if the conditions for the assignment are met."""
        self.article = self.old_assignment.round.article
        author_is_author = is_article_author(self.article.articleworkflow, self.user)
        state_conditions = can_proceed(self.article.articleworkflow.author_sends_corrections)
        return author_is_author and state_conditions

    def _create_typesetting_round(self):
        typesetting_round, _ = TypesettingRound.objects.get_or_create(
            article=self.article,
            round_number=self.old_assignment.round.round_number + 1,
        )
        return typesetting_round

    def _assign_typesetter(self) -> TypesettingAssignment:
        typesetting_assignment = TypesettingAssignment.objects.create(
            round=self._create_typesetting_round(),
            typesetter=self.old_assignment.typesetter,
            accepted=timezone.now(),
            due=timezone.now() + timezone.timedelta(days=settings.TYPESETTING_ASSIGNMENT_DEFAULT_DUE_DAYS),
        )
        return typesetting_assignment

    def _update_state(self):
        """Run FSM transition."""
        self.article.articleworkflow.author_sends_corrections()
        # we assume that, if the author sends back the paper to the typesetter (instead of sending it directly to
        # ready-for-publication), then some change is necessary and it is ok for us to reset the flag
        self.article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.NOT_TESTED
        self.article.articleworkflow.save()
        self.article.stage = STAGE_TYPESETTING
        self.article.save()
        self.galleyproofing.completed = timezone.now()
        self.galleyproofing.save()

    def _get_message_context(self):
        """Get the context for the message template."""
        return {
            "article": self.article,
            "typesetter": self.old_assignment.typesetter,
        }

    def _log_operation(self, context) -> Message:
        """Log the operation."""
        message_subject = get_setting(
            setting_group_name="email_subject",
            setting_name="subject_notify_typesetter_proofing_changes",
            journal=self.article.journal,
        ).processed_value
        message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="notify_typesetter_proofing_changes",
            journal=self.article.journal,
            request=self.request,
            context=context,
            template_is_setting=True,
        )
        message = communication_utils.log_operation(
            article=self.article,
            message_subject=message_subject,
            message_body=message_body,
            actor=self.user,
            recipients=[
                self.old_assignment.typesetter,
            ],
            verbosity=Message.MessageVerbosity.FULL,
            flag_as_read=False,
            flag_as_read_by_eo=True,
        )
        return message

    def run(self) -> TypesettingAssignment:
        with transaction.atomic():
            if not self._check_conditions():
                raise ValidationError("Invalid state transition")
            if not self._check_data_provided():
                raise ValidationError("Data not provided")
            assignment = self._assign_typesetter()
            self._update_state()
            context = self._get_message_context()
            self._log_operation(context=context)

            # -- Materialized AC updates --
            from . import ac_service

            # Author sent corrections: clear proofing late ACs.
            # No TYPESETTER_LATE upsert: the new assignment is created in this
            # same run() with a future due date; time-based ACs are created
            # only by the evaluator (nightly rebuild).
            ac_service.resolve_for_role(self.article, "eo", ac_service.AUTHOR_PROOFING_LATE)

            return assignment


@dataclasses.dataclass
class TogglePublishableFlag:
    workflow: ArticleWorkflow

    def _check_conditions(self):
        return self.workflow.state in [
            ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED,
            ArticleWorkflow.ReviewStates.PROOFREADING,
        ]

    def _toggle_publishable_flag(self):
        self.workflow.production_flag_no_checks_needed = not self.workflow.production_flag_no_checks_needed
        self.workflow.save()

    def run(self):
        with transaction.atomic():
            if not self._check_conditions():
                raise ValueError("Invalid state transition")
            self._toggle_publishable_flag()
        return self.workflow


@dataclasses.dataclass
class SetPublisherConfirmedFlag:
    """EO records (or revokes) the publisher's green light for publication (wjs/specs#2914).

    The requested value is explicit (not a toggle): a click from a stale page asking for the value already stored is
    refused, so a "Revoke" button can never end up confirming the paper.
    """

    workflow: ArticleWorkflow
    confirmed: bool

    def _check_conditions(self) -> bool:
        return self.workflow.requires_publisher_confirmation() and self.workflow.state in [
            ArticleWorkflow.ReviewStates.READY_FOR_TYPESETTER,
            ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED,
            ArticleWorkflow.ReviewStates.PROOFREADING,
            ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION,
        ]

    def _set_flag(self):
        self.workflow.production_flag_iop_ready = self.confirmed
        # Write only the flag: other production flags of the same row can be updated concurrently (e.g. galley tests).
        self.workflow.save(update_fields=["production_flag_iop_ready"])

    def run(self) -> ArticleWorkflow:
        with transaction.atomic():
            if not self._check_conditions():
                raise ValueError("The publisher confirmation cannot be changed for this paper now.")
            self.workflow.refresh_from_db(fields=["production_flag_iop_ready"])
            if self.workflow.production_flag_iop_ready == self.confirmed:
                if self.confirmed:
                    raise ValueError("The publisher confirmation is already recorded.")
                raise ValueError("The publisher confirmation is already revoked.")
            self._set_flag()
        return self.workflow


def check_ja_service_log(unpack_dir: Path) -> None:
    """
    Check the service log of an unpacked jcomassistant response, and re-emit its messages in our log.

    Every zip that jcomassistant returns (galleys and publication bundle alike) carries exactly one service log
    (``galleys-output.srvc_log``), next to the per-format logs (``*.epub_log``, ``*.html_log``, ...) that we do
    not read. So a missing log, or more than one, means that something went wrong upstream (specs#3192).

    The log is expected to contain log-formatted lines such as ``DEBUG From: ...``.

    Raises:
        ValueError: if there is no service log, more than one, or if it reports any error or critical.

    """
    srvc_log_files = list(unpack_dir.glob("galley*.srvc_log"))
    if not srvc_log_files:
        raise ValueError("No service log in the jcomassistant response.")
    if len(srvc_log_files) > 1:
        names = sorted(path.name for path in srvc_log_files)
        raise ValueError(f"Found {len(srvc_log_files)} service logs in the jcomassistant response: {names}.")

    has_error_or_critical = False
    with open(srvc_log_files[0]) as log_file:
        for line in log_file:
            if line.startswith("INFO"):
                logger.info(f"JA {line[11:-1]}")
            elif line.startswith("WARNING"):
                logger.warning(f"JA {line[14:-1]}")
            elif line.startswith("ERROR"):
                logger.warning(f"JA {line[12:-1]}")
                has_error_or_critical = True
            elif line.startswith("CRITICAL"):
                logger.warning(f"JA {line[15:-1]}")
                has_error_or_critical = True
            elif line.startswith("DEBUG"):
                logger.debug(f"JA {line[12:-1]}")
    if has_error_or_critical:
        raise ValueError("Errors found in the jcomassistant service log.")


def unpack_ja_zip(archive: bytes) -> Path:
    """
    Unpack a zip received from jcomassistant into a new temporary folder, and return the folder.

    The caller should clean up if necessary.
    """
    path = Path(tempfile.mkdtemp())
    with zipfile.ZipFile(BytesIO(archive)) as zip_archive:
        # Note that we don't fear zip slip here, even with python < 3.12,
        # because the archive comes from a trusted source
        zip_archive.extractall(path)  # noqa: S202 - false positive: this is not tarfile.extractall()!
    logger.debug(f"...jcomassistant processed files are in {path}.")
    return path


@dataclasses.dataclass
class JAGalleySaver:
    """Save the files found in an unpacked jcomassistant response as galleys of an article.

    Every galley produced by jcomassistant is saved through here, whatever the flow, with one method per format:
    ``save_<format>`` (e.g. ``save_pdf``). Formats are the ones of the ``expected_galleys`` setting.

    For HTML, scrape the source for <img> tags and look for the
    src files (as in <img src=...>) inside `unpack_dir`.
    """

    article: Article
    request: HttpRequest

    unpack_dir: Path
    "Where the files received from jcomassistant have been unpacked"

    public_galley: bool = False
    """Control the public flag of the galleys.

    Galleys have a "public" flag, that, together with the "article" FK, control if the galley should be visible in the
    paper's landing page.

    """

    def can_save(self, galley_format: str) -> bool:
        """Say whether we know how to save a galley of the given format."""
        return callable(getattr(self, f"save_{galley_format}", None))

    def save(self, galley_format: str) -> Galley:
        """
        Save the galley of the given format.

        Raises:
            ValueError: if we don't know how to save a galley of the given format.

        """
        if not self.can_save(galley_format):
            raise ValueError(f"Cannot process galley {galley_format} for {self.article.id}.")
        return getattr(self, f"save_{galley_format}")()

    def store_galleyimage(self, image_pathname: Path, galley: Galley) -> JanewayFile:
        """Get the image from the processed archive, save it, and link it to the galley.

        Raises:
            FileNotFoundError: if the given path does not exist.

        """
        if not image_pathname.exists():
            archive_content = [str(p) for p in self.unpack_dir.rglob("*")]
            msg = (
                f"Img {image_pathname.absolute()} does not exist"
                f" (article {self.article.id}; {'📁-'.join(archive_content)})"
            )
            logger.error(msg)
            raise FileNotFoundError(msg)
        image_name = image_pathname.name
        image_file = File(open(image_pathname, "rb"), name=image_name)
        new_file: JanewayFile = save_galley_image(
            galley=galley,
            request=self.request,
            uploaded_file=image_file,
            label=image_name,  # [*]
        )
        # [*] I tryed to look for some IPTC metadata in the image
        # itself (Exif would probably be useless as it is mostly related
        # to the picture technical details) with `exiv2 -P I ...`, but
        # found 3 maybe-useful metadata on ~1600 files and abandoned
        # this idea.
        return new_file

    def mangle_images(self, galley: Galley):
        """Download all <img>s in the galley and adapt the "src" attribute."""
        galley_file: JanewayFile = galley.file
        galley_string: str = galley_file.get_file(self.article)
        html: HtmlElement = lxml.html.fromstring(galley_string)
        images = html.findall(".//img")
        for image_element in images:
            # We expect the "src" attribute to contain a relative pathname
            img_src = self.unpack_dir.joinpath(image_element.attrib["src"])
            img_obj = self.store_galleyimage(img_src, galley)
            # Remember that, in the HTML galley, the `src` attribute is relative to the article's URL
            image_element.attrib["src"] = img_obj.label

        Path(galley_file.self_article_path()).write_bytes(lxml.html.tostring(html, pretty_print=False))

    def _get_singlegalley_path(self, suffix: str) -> Path:
        """
        Look in the processed archive and return the first galley with the given suffix.

        Raises:
            RuntimeError: if no galley with the given suffix can be found, because this should have already been
            verified by the caller

        """
        candidates = [f for f in self.unpack_dir.iterdir() if f.suffix == suffix]
        if len(candidates) < 1:
            msg = f"No galley with suffix {suffix} for {self.article.id}! This should have already been checked."
            raise RuntimeError(msg)
        if len(candidates) > 1:
            # Not really an error, but this is not expected to happen and I don't want to miss it if it happens
            logger.error(f"Found {len(candidates)} files with suffix {suffix} for {self.article.id}")
        return candidates[0]

    def save_html(self) -> Galley:
        """Set the first html file as HTML galley.

        Process it to adapt to our web page (drop how-to-cite, etc.)
        and deal with possible images.
        """
        html_galley_filename = self._get_singlegalley_path(suffix=".html")
        html_galley_text = open(html_galley_filename).read()

        galley_language = evince_language_from_filename_and_article(str(html_galley_filename), self.article)
        processed_html_galley_as_bytes = process_body(
            html_galley_text, journal=self.article.journal.code, lang=galley_language
        )

        name = "body.html"
        html_galley_file = File(BytesIO(processed_html_galley_as_bytes), name)
        label = "HTML"
        galley = save_galley(
            article=self.article,
            request=self.request,
            uploaded_file=html_galley_file,
            is_galley=True,
            label=label,
            save_to_disk=True,
            public=self.public_galley,
        )
        self._check_html_galley_mimetype(galley)
        self.mangle_images(galley)
        logger.debug(f"HTML galley {label} set onto {self.article.id}")
        return galley

    def _check_html_galley_mimetype(self, galley: Galley):
        expected_mimetype = "text/html"
        acceptable_mimetypes = [
            "text/plain",
        ]
        if galley.file.mime_type != expected_mimetype:
            if galley.file.mime_type not in acceptable_mimetypes:
                logger.warning(f"Wrong mime type {galley.file.mime_type} for {galley}")
            galley.file.mime_type = expected_mimetype
            galley.file.save()

    def _save_simple_galley(self, suffix: str, file_mimetype: str) -> Galley:
        """Set the first file with the given suffix as galley, as it is, labelled after its mime type."""
        galley_filename = self._get_singlegalley_path(suffix=suffix)
        galley_file = File(open(galley_filename, "rb"), name=galley_filename.name)
        label, _language = decide_galley_label(file_name=str(galley_filename), file_mimetype=file_mimetype)
        galley = save_galley(
            article=self.article,
            request=self.request,
            uploaded_file=galley_file,
            is_galley=True,
            label=label,
            save_to_disk=True,
            public=self.public_galley,
        )
        logger.debug(f"{suffix} galley {label} set onto {self.article.id}")
        return galley

    def save_epub(self) -> Galley:
        """Set the first epub file as EPUB galley."""
        return self._save_simple_galley(suffix=".epub", file_mimetype="application/epub+zip")

    def save_pdf(self) -> Galley:
        """Set the first pdf file as PDF galley."""
        return self._save_simple_galley(suffix=".pdf", file_mimetype="application/pdf+zip")

    def save_xml(self) -> Galley:
        """Set the first xml file as XML galley (e.g. the IOP front/back-matter XML, specs#3192)."""
        return self._save_simple_galley(suffix=".xml", file_mimetype="application/xml")


@dataclasses.dataclass
class AttachGalleys:
    """Attach some galley files to an Article.

    Unpack the jcomassistant response, check it, and save the expected galleys through a `JAGalleySaver`.
    """

    archive_with_galleys: bytes
    "Usually a zip/tar.gz file containing the raw galley files processed by jcomassistant"

    article: Article
    request: HttpRequest

    expected_galleys: list[str]
    "The galleys that we should process"

    public_galley: bool = False
    """Control the public flag of the galleys.

    Galleys have a "public" flag, that, together with the "article" FK, control if the galley should be visible in the
    paper's landing page.

    """

    path: Path = dataclasses.field(init=False)
    "Path of the tmpdir where the upack-method unpacked the received files"

    galley_saver: JAGalleySaver = dataclasses.field(init=False)
    "Saves the galleys found in `path`"

    def _check_conditions(self):
        """
        Ensure we can proceed:
        - check for errors in the JA log files
        - check that all galleys have been created (the log file should report any issue, but still...👾)
        - check that we know how to process every galley

        Raises:
            ValueError: if there were any errors upstream or if se don't know how to process some galley

            FileNotFoundError: if any of the expected file could not be found

        """
        # NB: self.path is set in the run() method after unpacking the processed files received from jcomassistant
        try:
            check_ja_service_log(self.path)
        except ValueError as exception:
            # We do not log any message, because it is common to have some errors in the initial phases of typesetting
            raise ValueError(f"Galley generation failed for {self.article.id}. {exception}") from exception

        for expected_galley in self.expected_galleys:
            extension = expected_galley
            if not any(self.path.glob(f"*.{extension}")):
                msg = f"Missing galley with extension {extension} for {self.article.id}."
                # If this happens there might be some kind of miss-understanding with upstream:
                # if any file is missing, some error should have been reported!
                logger.error(msg)
                raise FileNotFoundError(msg)

            if not self.galley_saver.can_save(expected_galley):
                msg = f"Cannot process galley {expected_galley} for {self.article.id}."
                raise ValueError(msg)

    def _save_all_galleys(self) -> list[Galley]:
        """Save all galleys created by JA."""
        return [self.galley_saver.save(expected_galley) for expected_galley in self.expected_galleys]

    def run(self):
        # TODO: review me with specs#774: missing management of multilingual papers and PDF compilation
        try:
            self.path = unpack_ja_zip(self.archive_with_galleys)
            self.galley_saver = JAGalleySaver(
                article=self.article,
                request=self.request,
                unpack_dir=self.path,
                public_galley=self.public_galley,
            )
            self._check_conditions()
            galleys_created = self._save_all_galleys()

        except Exception as e:
            # This logic is generally called asynchronously, so we don't
            # raise an exception here, but directly notify the typesetter.
            #
            # Errors should should have already been logged when they have happened.
            self.article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_FAILED
            # Save only the flag: the workflow might be an old copy (e.g. loaded when an async task started)
            self.article.articleworkflow.save(update_fields=["production_flag_galleys_ok"])
            galleys_created = self.save_japrocessed_result()
            message_subject = "Galleys generation error"
            message_body = f"""Please check
<a href="{self.article.articleworkflow.url}">{self.article.id}</a>
<br><br>
Error:
<pre>
{e}
</pre>
"""
        else:
            self.article.articleworkflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
            self.article.articleworkflow.save(update_fields=["production_flag_galleys_ok"])
            message_subject = "Galleys are ready"
            message_body = f"""Dear {self.request.user.full_name()},
<br><br>
Galleys for the {self.article.section.name} {self.article.pk} are ready.
<br>
Please go to the <a href="{self.article.articleworkflow.url}">web page</a>
"""

        communication_utils.notify_async_event(
            message_subject=message_subject,
            message_body=message_body,
            recipients=[self.request.user],
            article=self.article,
        )

        shutil.rmtree(self.path)
        return galleys_created

    def save_japrocessed_result(self) -> list[Galley]:
        """
        We save the given archive even if it has errors.

        We save it in the filesystem among the other article files and return it as a Galley object, so that
        our caller can process it easily (generally it will be linked to the TA or in the Article.galleys)
        """
        jcomassistant_response_content = File(
            BytesIO(self.archive_with_galleys),
            # TODO: review in issue specs#2541
            name="jcomassistant_response.tar.gz",
        )
        processed_archive_as_galley = save_galley(
            article=self.article,
            request=self.request,
            uploaded_file=jcomassistant_response_content,
            is_galley=False,
            label="JA processed",
            save_to_disk=True,
            public=self.public_galley,
        )
        # detach galley from article
        # refactor with TypesetterTestsGalleyGeneration?
        processed_archive_as_galley.article = None
        processed_archive_as_galley.save()

        # TODO: ensure that files on the filesystem are deleted/unlinked also!
        ta = self.article.articleworkflow.get_latest_typesetting_assignment(only_completed=False)
        ta.galleys_created.add(processed_archive_as_galley)
        return [processed_archive_as_galley]


@dataclasses.dataclass
class TypesetterTestsGalleyGeneration:
    """Generate galleys for an article."""

    assignment: TypesettingAssignment
    request: HttpRequest  # Used in Janeway's save_galley, in log_operation and maybe in _check_conditions
    source_file_id: Optional[int] = None
    "The sources to compile, as they were when the generation was requested. None means the current ones."

    expected_galleys: list[str] = dataclasses.field(init=False)
    "The galleys that should be generated for this journal"

    def __post_init__(self):
        """Find out what are the galleys that we should expect to find in the JA response."""
        self.expected_galleys = get_setting(
            setting_group_name="wjs_review",
            setting_name="expected_galleys",
            journal=self.assignment.round.article.journal,
        ).processed_value

    def _check_user_conditions(self):
        """Check if the user is article's typesetter."""
        return is_article_typesetter(self.assignment.round.article.articleworkflow, self.request.user)

    def _check_files_conditions(self):
        """Check if there are files to typeset."""
        return self.assignment.files_to_typeset.exists()

    def _check_conditions(self):
        """Check if the conditions for the galley generation are met."""
        return self._check_user_conditions() and self._check_files_conditions()

    def _clean_galleys(self) -> None:
        """
        Clean existing galleys.

        This allows for several tests/uploads in the same typesetting round.
        """
        [g.unlink_files() for g in self.assignment.galleys_created.all()]
        self.assignment.galleys_created.all().delete()
        self.assignment.round.article.render_galley = None
        # Save only the changed field: the article might be an old copy, loaded when the (async) task started
        self.assignment.round.article.save(update_fields=["render_galley"])
        self.assignment.round.article.galley_set.all().delete()

    def _jcom_assistant_client(self, source_file: JanewayFile) -> bytes:
        assistant = JcomAssistantClient(
            archive_with_files_to_process=source_file,
            user=self.assignment.typesetter,
            galleys_to_request=self.expected_galleys,
        )
        response = assistant.ask_jcomassistant_to_process()
        return response.content

    def _mock_jcom_assistant_client(self, path_to_mock_file) -> bytes:
        """
        Return a mock JCOM Assistant response read from a file.

        This allows to run the galley generation without access to JCOM Assistant endpoint.
        """
        with open(path_to_mock_file, "rb") as f:
            return f.read()

    def _get_galleys_archive(self, source_file: JanewayFile) -> bytes:
        """
        Use Jcom Assistant to render the galleys.

        If settings.JCOMASSISTANT_MOCK_FILE is set, use the path as a mock response file instead of contacting
        the JCOM Assistant service.
        """
        if settings.JCOMASSISTANT_MOCK_FILE:
            return self._mock_jcom_assistant_client(settings.JCOMASSISTANT_MOCK_FILE)
        return self._jcom_assistant_client(source_file)

    def _save_galleys(self, archive_with_galleys: bytes):
        """Attach the galleys rendered by Jcom Assistant to the typesetting assignment."""
        galleys_created = AttachGalleys(
            archive_with_galleys=archive_with_galleys,
            article=self.assignment.round.article,
            request=self.request,
            public_galley=False,
            expected_galleys=self.expected_galleys,
        ).run()
        # Detach the galleys from the article:
        # A.galley_set should contain only publication-ready galleys
        Galley.objects.filter(id__in=[g.id for g in galleys_created]).update(article=None)

        # Attach the gallyes to the TA
        self.assignment.galleys_created.set(galleys_created)

    def _get_discarded_reason(self, workflow: ArticleWorkflow, source_file_id: int) -> str | None:
        """
        Return why the result of the galley generation must be discarded, or None if it can be used.

        The generation is asynchronous and takes some time (and the task might wait in the queue or be retried):
        meanwhile the paper might have moved on (e.g. the typesetter sent it for proofreading or to the editor for
        check, or, for a task re-run by django-q after a timeout, even deemed it ready for publication) or new sources
        might have been uploaded. In these cases the result refers to something that does not exist anymore and
        saving it would mess up the paper (see specs#3256). Pass a fresh (and possibly locked) workflow.
        """
        if self.assignment.completed:
            return "The typesetting assignment has been completed in the meantime."
        if workflow.state != ArticleWorkflow.ReviewStates.TYPESETTER_SELECTED:
            return f'The paper has moved to state "{workflow.get_state_display()}" in the meantime.'
        # The replaced sources are deleted, so we check the relation by id
        if not self.assignment.files_to_typeset.filter(pk=source_file_id).exists():
            return "New sources have been uploaded in the meantime."
        return None

    def _notify_discarded(self, reason: str, error: str | None = None) -> None:
        article = self.assignment.round.article
        message_body = f"""The galleys generation for
<a href="{article.articleworkflow.url}">{article.id}</a>
has been discarded: no galleys have been attached to the paper and the paper has not been changed.
<br><br>
{reason}
"""
        log_message = f"Discarding galley generation of TA {self.assignment.pk} (paper {article.id}): {reason}"
        if error is not None:
            message_body += "<br><br>The generation had failed anyway with this error:<br><br>"
            message_body += error.replace("\n", "<br>")
            log_message += f" The generation had failed with: {error}"
        logger.warning(log_message)
        communication_utils.notify_async_event(
            message_subject="Galleys generation result discarded",
            message_body=message_body,
            recipients=[self.request.user],
            article=article,
        )

    def _notify_failed_to_start(self) -> None:
        msg = f"""Galley generation failed to start
        article: {self.assignment.round.article.id}
        user: {self.request.user} is good: {self._check_user_conditions()}
        source files exist: {self._check_files_conditions()}
        """
        logger.error(msg.replace("\n", "  "))

        communication_utils.notify_async_event(
            message_subject="Galley generation failed to start",
            message_body=msg,
            recipients=[self.request.user],
            article=self.assignment.round.article,
        )

    def _notify_error(self, error: str) -> None:
        communication_utils.notify_async_event(
            message_subject="Galleys generation error",
            message_body=error.replace("\n", "<br>"),
            recipients=[self.request.user],
            article=self.assignment.round.article,
        )

    @staticmethod
    def _format_error(e: Exception) -> str:
        """Describe the exception being handled. Must be called in the except block."""
        return f"{e}\n\n{traceback.format_exc()}"

    def _lock_and_refresh(self) -> ArticleWorkflow:
        """
        Lock the workflow until the end of the transaction and refresh the objects that we use.

        Must be called inside a transaction.
        """
        workflow = self.assignment.round.article.articleworkflow
        ArticleWorkflow.objects.select_for_update().get(pk=workflow.pk)
        workflow.refresh_from_db()
        self.assignment.refresh_from_db()
        return workflow

    def run(self) -> None:
        """
        Generate the galleys and "attach" them.

        - check if the business logic allows the generation (_check_conditions)
        - then check if something changed after the async task was enqueued (the first _get_discarded_reason)
        - perform the generation (_get_galleys_archive)
        - lock and re-check:
          - did something change while we were generating the galleys (the second _get_discarded_reason)?
          - was there any error during the generation (network error, timeout,...)?
          - save the generated galleys (_save_galleys)
          - was there any error while saving the galleys?
        """
        if not self._check_conditions():
            self._notify_failed_to_start()
            return

        source_file_id = self.source_file_id or self.assignment.files_to_typeset.first().pk
        workflow = self.assignment.round.article.articleworkflow

        # Pre-check: the task might start long after it was enqueued or be a retry of a task killed by the Q_CLUSTER
        # timeout. If the paper has moved on, or the sources have been replaced, don't make jcomassistant compile
        # something that we would discard anyway.
        if discarded_reason := self._get_discarded_reason(workflow, source_file_id):
            self._notify_discarded(discarded_reason)
            return

        error = None
        try:
            archive_with_galleys = self._get_galleys_archive(self.assignment.files_to_typeset.get(pk=source_file_id))
        except Exception as e:
            # Whether the failure can be recorded on the paper is decided below, under lock
            error = self._format_error(e)

        # Lock the workflow while we save the result (or the failure), so that the paper cannot move on in the meantime
        with transaction.atomic():
            workflow = self._lock_and_refresh()
            if discarded_reason := self._get_discarded_reason(workflow, source_file_id):
                self._notify_discarded(discarded_reason, error)
                return
            if error is None:
                try:
                    # Savepoint: if saving fails, we still hold the lock to record the failure
                    with transaction.atomic():
                        self._clean_galleys()
                        self._save_galleys(archive_with_galleys)
                    return
                except Exception as e:
                    error = self._format_error(e)
            workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_FAILED
            workflow.save(update_fields=["production_flag_galleys_ok"])
        self._notify_error(error)


@dataclasses.dataclass
class JcomAssistantClient:
    """Client for JCOM Assistant."""

    archive_with_files_to_process: File  # Usually a zip/tar.gz file object containing the TeX source files to process
    user: Account
    galleys_to_request: list[str]
    "The galleys that we should expect"

    def _archive_path(self) -> Path:
        """
        Return the path of the archive to send.

        Raises:
            NotImplementedError: if WJS is unable to process the file/path.

        """
        # TODO: please decide what you want!
        if isinstance(self.archive_with_files_to_process, JanewayFile):  # File???
            return Path(self.archive_with_files_to_process.self_article_path())
        if isinstance(self.archive_with_files_to_process, Path):
            return self.archive_with_files_to_process
        raise NotImplementedError(
            f"Don't know how to open {type(self.archive_with_files_to_process)} for jcomassistant processing!",
        )

    def _check_response(self, response: requests.Response) -> requests.Response:
        """
        Return the response if it is OK, otherwise notify the user.

        Raises:
            ValueError: if the server does not return 200/OK code.

        """
        if response.status_code != 200:
            article = self.archive_with_files_to_process.article
            communication_utils.notify_async_event(
                message_subject="Unexpected status code from jcomassistant",
                message_body=f"Please check JCOMAssistant service status.\n{response.content}\n{article.url}",
                recipients=[self.user],
                article=article,
            )
            logger.error(f"Unexpected status code {response.status_code} from jcomassistant for {article}.")
            raise ValueError(f"Unexpected status code {response.status_code}.")
        return response

    def ask_jcomassistant_to_process(self) -> requests.Response:
        """
        Send the given zip file to jcomassistant for galley processing.

        Returns:
            Response: usually a zip file from the server.

        Raises:
            ValueError: if the server does not return 200/OK code.
            NotImplementedError: if WJS is unable to process the file/path.

        """
        file_path = self._archive_path()
        galley_list: list[tuple[str, str]] = [("generate", galley) for galley in self.galleys_to_request]
        url = f"{settings.JCOMASSISTANT_URL}galleys?{urlencode(galley_list)}"
        files = {"file": (file_path.name, file_path.open("rb"), "application/zip")}
        logger.debug(f"Contacting jcomassistant service at {url}...")
        response = requests.post(url=url, files=files)  # noqa: S113 (consciuosly disabling timeout)
        return self._check_response(response)

    def ask_jcomassistant_for_publication_bundle(self, esms_zip: Optional[bytes]) -> requests.Response:
        """
        Send the given zip file, and the ESMs if any, to jcomassistant to build the publication bundle (specs#3192).

        :param esms_zip: a zip with the ESMs (see `build_esms_zip`), or None when the paper has none: then the
            ``esms`` field is left out, as JA expects.

        Returns:
            Response: a zip with the service log, the per-step logs and the bundle.

        Raises:
            ValueError: if the server does not return 200/OK code.
            NotImplementedError: if WJS is unable to process the file/path.

        """
        file_path = self._archive_path()
        url = f"{settings.JCOMASSISTANT_URL}iop_bundle"
        with file_path.open("rb") as archive:
            # JA refuses any upload that is not named *.zip and sent as application/zip
            files = {"file": (file_path.name, archive, "application/zip")}
            if esms_zip is not None:
                files["esms"] = ("esms.zip", esms_zip, "application/zip")
            logger.debug(f"Contacting jcomassistant service at {url}...")
            response = requests.post(url=url, files=files)  # noqa: S113 (consciuosly disabling timeout)
        return self._check_response(response)


def build_esms_zip(article: Article) -> Optional[bytes]:
    """
    Zip every ESM (supplementary file) of the article, each named by its original file name (specs#3192).

    All of them are sent: they are all published. The typesetter ensures that their names are unique, do not clash
    with the galleys and have no odd characters; JA reports in its service log if they do.

    :return: the zip, or None when the article has no ESM.

    Raises:
        FileNotFoundError: if the file of an ESM is not on disk.

    """
    supplementary_files = list(article.supplementary_files.select_related("file"))
    if not supplementary_files:
        return None
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as esms_zip:
        for supplementary_file in supplementary_files:
            esm_file = supplementary_file.file
            esm_path = esm_file.self_article_path()
            if not esm_path or not Path(esm_path).exists():
                raise FileNotFoundError(f"File of ESM {esm_file.original_filename} (pk {esm_file.pk}) not found.")
            esms_zip.write(esm_path, arcname=esm_file.original_filename)
    return archive.getvalue()


PUBLICATION_BUNDLE_LABEL = "Publication bundle"
"Label of the `core.File` where we keep what we sent to the publisher (specs#3192)."


class PublicationBundleError(Exception):
    """The publication bundle could not be built or attached (specs#3192)."""

    def __init__(self, message: str, service_log: str = ""):
        super().__init__(message)
        self.service_log = service_log
        "The jcomassistant service log, if any, to help understanding what went wrong."


def get_publication_bundle_send_function(journal) -> Optional[Callable[[Article, bytes, str], None]]:
    """
    Return the function that sends the publication bundle to the journal's publisher, or None.

    A journal with such a function takes the publication-bundle path at publication (and on API regeneration);
    see ``settings.WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS``.
    """
    function_path = settings.WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS.get(journal.code)
    if function_path is None:
        return None
    return import_string(function_path)


@dataclasses.dataclass
class PublicationBundle:
    """
    The publication bundle of an article: generate it, attach it, and send it to the publisher (specs#3192).

    A helper composed by `FinishPublication` and by the API regeneration, which run its steps in their own
    transaction (publication changes the state between generation and sending). Its steps raise; the caller decides
    what to do, and, after a rollback, calls `discard_written_files()`, since files are written to disk before the
    transaction commits.

    The answer of jcomassistant is nested (see `generate_iop_zip_galley()` in jcomassistant):

    - the answer: the service log, the per-step logs and the bundle ``<name>.zip``;
    - the bundle (sent to the publisher as it is): ``<name>info.xml`` and ``<name>ej.zip``;
    - ``<name>ej.zip``: ``<name>.pdf``, ``<name>.xml``, ``images/`` and the ESMs.

    PDF and XML become the article's galleys. The bundle is stored as a "Publication bundle" file *without* PDF,
    XML and ESMs, which are already stored elsewhere: so it is incomplete on purpose.
    """

    workflow: ArticleWorkflow
    user: Account
    "Who is publishing; owns the stored bundle and is notified if jcomassistant does not answer."

    request: HttpRequest
    "Janeway's ``save_galley()`` needs a request object."

    remote_name: str = dataclasses.field(init=False, default="")
    "File name of the bundle, as chosen by jcomassistant; it is sent under this name."

    bundle: bytes = dataclasses.field(init=False, default=b"")
    "The full bundle, as it is sent to the publisher."

    written_paths: list[Path] = dataclasses.field(init=False, default_factory=list)
    "Files written to disk, to be removed if the caller's transaction is rolled back."

    @property
    def article(self) -> Article:
        """Shortcut to the workflow's article."""
        return self.workflow.article

    @staticmethod
    def get_stored_file(article: Article) -> Optional[JanewayFile]:
        """
        Return the stored publication bundle of the article, if any.

        NB: this is the only place where the publication bundle is looked up. `core.File` is Janeway's and has no
        custom queryset where this filter could live, so it goes here, against the architecture rules (see D5 in
        docs/superpowers/plans/2026-11-10-iop-publication-bundle.md).
        """
        return (
            JanewayFile.objects.filter(article_id=article.pk, label=PUBLICATION_BUNDLE_LABEL).order_by("-pk").first()
        )

    def generate_and_attach(self) -> list[Galley]:
        """
        Get the bundle from jcomassistant, save PDF and XML as galleys, and store the rest of the bundle.

        Any previous "Publication bundle" is replaced. The galleys are not linked to the article: that's up to the
        caller, as for `AttachGalleys`.

        :return: the PDF and XML galleys.

        Raises:
            PublicationBundleError: if anything goes wrong.

        """
        try:
            esms_zip = build_esms_zip(self.article)
            esm_names = self._esm_names(esms_zip)
            response = JcomAssistantClient(
                archive_with_files_to_process=self.workflow.publication_galleys_source_file,
                user=self.user,
                galleys_to_request=[],
            ).ask_jcomassistant_for_publication_bundle(esms_zip=esms_zip)
        except (ValueError, NotImplementedError, FileNotFoundError) as exception:
            raise PublicationBundleError(
                f"Publication bundle not generated for {self.article.pk}. {exception}"
            ) from exception

        answer_dir = unpack_ja_zip(response.content)
        try:
            return self._attach(answer_dir, esm_names)
        except (ValueError, FileNotFoundError, RuntimeError, KeyError, zipfile.BadZipFile) as exception:
            raise PublicationBundleError(
                f"Publication bundle not generated for {self.article.pk}. {exception}",
                service_log=self._read_service_log(answer_dir),
            ) from exception
        finally:
            shutil.rmtree(answer_dir)

    @staticmethod
    def _esm_names(esms_zip: Optional[bytes]) -> set[str]:
        """Return the names of the ESMs that we send to jcomassistant."""
        if esms_zip is None:
            return set()
        with ZipFile(BytesIO(esms_zip)) as archive:
            return set(archive.namelist())

    @staticmethod
    def _read_service_log(answer_dir: Path) -> str:
        """Return the content of the service log(s) of the answer, for the operator."""
        return "\n".join(path.read_text(errors="replace") for path in sorted(answer_dir.glob("galley*.srvc_log")))

    def _attach(self, answer_dir: Path, esm_names: set[str]) -> list[Galley]:
        """Check the unpacked answer of jcomassistant, save the galleys and store the bundle."""
        check_ja_service_log(answer_dir)

        bundles = list(answer_dir.glob("*.zip"))
        if len(bundles) != 1:
            raise ValueError(f"Expected one bundle in the jcomassistant answer, found {len(bundles)}.")
        bundle_path = bundles[0]
        name = bundle_path.stem
        self.remote_name = bundle_path.name
        self.bundle = bundle_path.read_bytes()

        ej_name = f"{name}ej.zip"
        galley_names = (f"{name}.pdf", f"{name}.xml")
        galleys_dir = answer_dir / "galleys"
        galleys_dir.mkdir()
        with ZipFile(BytesIO(self.bundle)) as bundle_zip:
            ej = bundle_zip.read(ej_name)
        with ZipFile(BytesIO(ej)) as ej_zip:
            for galley_name in galley_names:
                # Extract them alone, by name: ESMs (at the same level) may be PDF or XML files too
                (galleys_dir / galley_name).write_bytes(ej_zip.read(galley_name))

        saver = JAGalleySaver(article=self.article, request=self.request, unpack_dir=galleys_dir, public_galley=True)
        galleys = []
        for galley_format in ("pdf", "xml"):
            galley = saver.save(galley_format)
            self.written_paths.append(Path(galley.file.self_article_path()))
            galleys.append(galley)

        self._store(self._strip(ej_name, drop=set(galley_names) | esm_names))
        self.workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED
        self.workflow.save(update_fields=["production_flag_galleys_ok"])
        return galleys

    def _strip(self, ej_name: str, drop: set[str]) -> bytes:
        """Return a copy of the bundle whose ``ej`` zip lacks the given files."""
        stripped = BytesIO()
        with ZipFile(BytesIO(self.bundle)) as bundle_zip, ZipFile(stripped, "w", zipfile.ZIP_DEFLATED) as new_bundle:
            for item in bundle_zip.infolist():
                content = bundle_zip.read(item)
                if item.filename == ej_name:
                    content = self._zip_without(content, drop)
                new_bundle.writestr(item, content)
        return stripped.getvalue()

    @staticmethod
    def _zip_without(archive: bytes, drop: set[str]) -> bytes:
        """Return a copy of the given zip without the given files."""
        result = BytesIO()
        with ZipFile(BytesIO(archive)) as source, ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
            for item in source.infolist():
                if item.filename not in drop:
                    target.writestr(item, source.read(item))
        return result.getvalue()

    def _store(self, stripped_bundle: bytes) -> JanewayFile:
        """Store the stripped bundle as the article's "Publication bundle", replacing the previous one."""
        previous = self.get_stored_file(self.article)
        stored = save_file_to_article(
            File(BytesIO(stripped_bundle), name=self.remote_name),
            self.article,
            self.user,
            label=PUBLICATION_BUNDLE_LABEL,
            description="What was sent to the publisher, without PDF, XML and ESMs (stored elsewhere)",
        )
        self.written_paths.append(Path(stored.self_article_path()))
        if previous is not None:
            previous_path = previous.self_article_path()
            # A queryset delete does not go through `core.File.delete()`, which would unlink the file right away:
            # unlink it only once the caller's transaction is committed, so that a rollback finds it still there.
            JanewayFile.objects.filter(pk=previous.pk).delete()
            if previous_path:
                transaction.on_commit(lambda: Path(previous_path).unlink(missing_ok=True))
        return stored

    def send_to_publisher(self):
        """
        Send the full bundle to the journal's publisher.

        Raises:
            SFTPSendError: if the delivery fails.

        """
        send_function = get_publication_bundle_send_function(self.article.journal)
        send_function(self.article, self.bundle, self.remote_name)

    def log_delivery(self):
        """Tell the EO that the bundle has been sent: information, not a task, so already read (#298)."""
        context = {"article": self.article, "bundle_name": self.remote_name}
        journal = self.article.journal
        message_subject = render_template(
            get_setting(
                setting_group_name="wjs_review",
                setting_name="publication_bundle_sent_to_publisher_subject",
                journal=journal,
            ).processed_value,
            context,
        )
        message_body = render_template(
            get_setting(
                setting_group_name="wjs_review",
                setting_name="publication_bundle_sent_to_publisher_body",
                journal=journal,
            ).processed_value,
            context,
        )
        communication_utils.log_operation(
            article=self.article,
            message_subject=message_subject,
            message_body=message_body,
            actor=None,
            recipients=[get_eo_user(self.article)],
            verbosity=Message.MessageVerbosity.FULL,
            flag_as_read_by_eo=True,
        )

    def discard_written_files(self):
        """Remove the files written by `generate_and_attach()`: call it after the caller's transaction rolled back."""
        for path in self.written_paths:
            path.unlink(missing_ok=True)
        self.written_paths = []


@dataclasses.dataclass
class ReadyForPublication:
    """Bring a paper in RFP state."""

    workflow: ArticleWorkflow
    user: Account

    def _check_conditions(self) -> bool:
        """
        Check that the FSM allows the transaction.

        Take the operator into consideration.

        Raises:
          ValueError: if the user is not the author or the typesetter.

        """
        # TODO: might want to verify some of the checks of specs#791 here
        if is_article_author(self.workflow, self.user):
            return can_proceed(self.workflow.author_deems_paper_ready_for_publication)
        if is_article_typesetter(self.workflow, self.user):
            return can_proceed(self.workflow.typesetter_deems_paper_ready_for_publication)
        raise ValueError(f"Unexpected user attempting the transaction ({self.user=}).")

    def _update_state(self):
        """
        Run FSM transition.

        Raises:
          ValueError: if the user is not the author or the typesetter.

        """
        ta: TypesettingAssignment = self.workflow.get_latest_typesetting_assignment(only_completed=False)
        if is_article_author(self.workflow, self.user):
            self.workflow.author_deems_paper_ready_for_publication()
            if not ta.completed:
                logger.error(f"Programming error: TA {ta.id} should already result completed when author deems RFP!")
        elif is_article_typesetter(self.workflow, self.user):
            self.workflow.typesetter_deems_paper_ready_for_publication()
            if ta.completed:
                logger.error(f"Programming error: TA {ta.id} should not result completed when typesetter deems RFP!")
            ta.completed = timezone.now()
            ta.save()
        else:
            # should never be able to get here because _check_conditions is run berfore
            raise ValueError(f"Unexpected user attempting the transaction ({self.user=}). Possible programming error!")
        self.workflow.save()

        self.workflow.article.stage = STAGE_READY_FOR_PUBLICATION
        self.workflow.article.save()

    def _log_operation(self):
        """Add operation to timeline."""
        subject = get_setting(
            setting_group_name="email_subject",
            setting_name="subject_production_complete",
            journal=self.workflow.article.journal,
        ).processed_value
        body = get_setting(
            setting_group_name="email",
            setting_name="production_complete",
            journal=self.workflow.article.journal,
        ).processed_value
        message = communication_utils.log_operation(
            article=self.workflow.article,
            message_subject=subject,
            message_body=body,
            actor=self.user,
            recipients=[get_eo_user(self.workflow.article)],
            verbosity=Message.MessageVerbosity.TIMELINE,
            flag_as_read=True,
            flag_as_read_by_eo=True,
        )
        return message

    def run(self):
        with transaction.atomic():
            if not self._check_conditions():
                raise ValueError("Paper not yet ready for publication. For assistance, contact the EO.")
            self._update_state()
            self._log_operation()

            # -- Materialized AC updates --
            from . import ac_service

            # Paper moved to RFP: clear typesetter and proofing late ACs
            ac_service.resolve_for_role(self.workflow.article, "eo", ac_service.TYPESETTER_LATE)
            ac_service.resolve_for_role(self.workflow.article, "eo", ac_service.AUTHOR_PROOFING_LATE)

            # Evaluate RFP-specific ACs. MISSING_* codes are event-based (the
            # nightly rebuild skips them), so entry to RFP is their creation
            # point; HandleEOSendBackToTypesetter resolves them on the way back.
            evaluator = ac_service.ACStateEvaluator(state=self.workflow.state, article=self.workflow.article)
            evaluator._evaluate_code(ac_service.MISSING_SOCIAL_MEDIA)
            evaluator._evaluate_code(ac_service.MISSING_ENGLISH_CONTENT)

        return self.workflow


@dataclasses.dataclass
class HandleEOSendBackToTypesetter:
    workflow: ArticleWorkflow
    user: Account
    old_assignment: TypesettingAssignment
    body: str
    subject: str

    def _check_conditions(self) -> bool:
        is_user_eo = has_eo_role(self.user)
        check_state = self.workflow.state == ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION
        return is_user_eo and check_state

    def _update_state(self):
        """Run FSM transition."""
        self.workflow.admin_sends_back_to_typ()
        self.workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.NOT_TESTED
        self.workflow.save()
        self.workflow.article.stage = STAGE_TYPESETTING
        self.workflow.article.save()

    def _create_typesetting_round(self):
        """Create a new typesetting round."""
        typesetting_round, _ = TypesettingRound.objects.get_or_create(
            article=self.workflow.article,
            round_number=self.old_assignment.round.round_number + 1,
        )
        return typesetting_round

    def _create_typesetting_assignment(self):
        """Create a new typesetting assignment."""
        TypesettingAssignment.objects.create(
            round=self._create_typesetting_round(),
            typesetter=self.old_assignment.typesetter,
            accepted=timezone.now(),
            due=timezone.now() + timezone.timedelta(days=settings.TYPESETTING_ASSIGNMENT_DEFAULT_DUE_DAYS),
        )

    def _log_operation(self) -> Message:
        """Log the operation."""
        message = communication_utils.log_operation(
            article=self.workflow.article,
            message_subject=self.subject,
            message_body=self.body,
            actor=None,
            recipients=[
                self.old_assignment.typesetter,
            ],
            message_type=Message.MessageTypes.SYSTEM,
            flag_as_read=True,
            flag_as_read_by_eo=True,
        )
        return message

    def run(self):
        with transaction.atomic():
            if not self._check_conditions():
                raise ValueError("Invalid state transition")
            self._update_state()
            self._create_typesetting_assignment()
            self._log_operation()

            # -- Materialized AC updates --
            from . import ac_service

            # EO sends back to typesetter: clear RFP ACs
            ac_service.resolve_for_role(self.workflow.article, "eo", ac_service.MISSING_SOCIAL_MEDIA)
            ac_service.resolve_for_role(self.workflow.article, "eo", ac_service.MISSING_ENGLISH_CONTENT)

            return self.workflow


# FIXME: Move this constant somewhere
PUBLISHER_CONFIRMATION_MISSING_MESSAGE = (
    "Please ensure that the publisher confirmed that this paper can be published "
    "(and click on the appropriate action)"
)


@dataclasses.dataclass
class BeginPublication:
    """Begin the publication process.

    The publication process is comprised of two steps:
    - begin publication
      - set the identifiers and publication date
      - adapt the source files with the identifiers
    - finish publication
      - generate the galleys
      - bump the article stage

    The second stage might be long (galley generation can last for even a minute) and could crash (most probably for
    some infrastructure temporary issue).

    Here we deal with the first stage and demand the second to another part of the logic.
    """

    workflow: ArticleWorkflow
    user: Account  # this user will be contacted is somwthing goes wrong during galley generation
    request: HttpRequest  # we'll end-up calling Janeway's save_galley_image(), that needs a request obj
    assignment: TypesettingAssignment = dataclasses.field(init=False)
    source_files: Path = dataclasses.field(init=False)
    # Collected once (see set_article_identifiers()), so that pubid, eid and TeX data cannot disagree
    publication_data: Optional[dict[str, str]] = dataclasses.field(init=False, default=None)

    def __post_init__(self):
        """Find the source files."""
        self.assignment = self.workflow.get_latest_typesetting_assignment(only_completed=True)
        # The source files for the galley are in the latest typesetting assignment
        # Even if the field is a m2m, we alway set at most one item.
        self.source_files = Path(self.assignment.files_to_typeset.get().self_article_path())

    def lock(self):
        """Lock the article's issue and workflow until the end of the transaction.

        The eid/pubid counter is computed by counting the papers already published in the same issue: without the
        lock, two papers of the same issue published at the same time would both count N papers and get the same
        pubid. The same holds if the same paper is published twice at the same time (e.g. a double click).

        Must be called inside a transaction (see run()).
        """
        # Always lock the issue before the workflow, to avoid deadlocks.
        if self.workflow.article.primary_issue_id:
            Issue.objects.select_for_update().get(pk=self.workflow.article.primary_issue_id)
        locked_workflow = ArticleWorkflow.objects.select_for_update().get(pk=self.workflow.pk)
        # While we were waiting for the lock, a concurrent publication of the same paper might have changed its state.
        self.workflow.state = locked_workflow.state

    def check_conditions(self) -> Tuple[bool, Optional[str]]:
        if self.workflow.state not in [
            ArticleWorkflow.ReviewStates.READY_FOR_PUBLICATION,
        ]:
            return (False, "Paper not in expected state")
        if not self.workflow.can_be_set_rfp():
            return (False, "Paper not ready. Please check galleys or queries in the sources.")
        if self.workflow.article.primary_issue is None:
            return (False, "Paper has not issue associated.")
        # The section code goes into the TeX source (see _prepare_source()): without it the compilation fails.
        section = self.workflow.article.section
        if section is None:
            return (False, "Paper has no section associated.")
        if not hasattr(section, "wjssection") or not section.wjssection.pubid_and_tex_sectioncode:
            return (False, f'Section "{section}" has no PUBID code. Please correct from the admin interface.')
        if self.workflow.publisher_confirmation_missing():
            return (False, PUBLISHER_CONFIRMATION_MISSING_MESSAGE)
        return (True, None)

    def ensure_doi(self) -> None:
        """
        Ensure DOI exists.

        DOIs are generated by Janeway at acceptance.
        If our article does not yet have a DOI, log an error and create it.
        """
        if not Identifier.objects.filter(id_type="doi", article=self.workflow.article).exists():
            logger.error(f"No DOI for {self.workflow.article.id}. Please check article's history!")
            get_dois_for_articles(articles={self.workflow.article}, create=True)

    def set_article_identifiers(self):
        """Set DOI and pubid and publication date."""
        if not self.workflow.article.date_published:
            self.workflow.article.date_published = timezone.now()
            self.workflow.article.save()
        self.ensure_doi()
        self.publication_data = self.workflow.collect_publication_data()
        self.workflow.set_pubid(publication_data=self.publication_data)

    def prepare_source_files(self):
        """Apply identifiers and publication date to source files.

        We assume that the article already has pubid and DOI, and that its publication data have already been
        collected (see set_article_identifiers()).
        Here we add these (and the publication date) to the TeX source.

        The prepared source files are then (saved to the filesystem) and linked to the
        article's source-files.
        """
        try:
            source_file = self._get_source_file()
            prepared_source_file = self._prepare_source(source_file, publication_data=self.publication_data)
            # TODO: save "historical" version of such file (see Janeway's file history) before modification
            self._store_prepared_source(prepared_source_file)
        except Exception as exception:
            raise ValueError(
                "Preparation of source files for final galley generation failed. Publication aborted."
                " You may want to send the paper back to the typesetter.\n"
                f" {exception}",
            )

    def _store_prepared_source(self, file_data: BytesIO, file_name: str = None):
        """
        Include the given file into the article source files zip, under the given file-name.

        Defaults to replacing the tex source file (i.e. the file name will be something like JCOM_123.tex).
        """
        # TODO: talk with Elia about the opportunity of buildind a "texfile utils" library with similar functions
        # TODO: refactor with utils.guess_tex_filename()
        file_name = (
            f"{self.workflow.article.journal.code}_{self.workflow.article.id}.tex" if file_name is None else file_name
        )
        _tempfiledesc, tempfilename = tempfile.mkstemp(dir=self.source_files.parent)
        originalfile_was_in_archive = False
        with zipfile.ZipFile(self.source_files, "r") as original_zip:
            with zipfile.ZipFile(tempfilename, "w") as new_zip:
                for item in original_zip.infolist():
                    if item.filename != file_name:
                        new_zip.writestr(item, original_zip.read(item.filename))
                    else:
                        originalfile_was_in_archive = True
                new_zip.writestr(zinfo_or_arcname=file_name, data=file_data.read())

        # Sanity check: we usually expect to replace a file that already exists in the sources archive
        if not originalfile_was_in_archive:
            logger.warning(
                f"Cannot find {file_name} in archive {self.source_files} for article {self.workflow}."
                " File added to archive and hoping for the best.",
            )

        # Keep the files we have just modified in ArticleWorkflow.publication_galleys_source_file
        final_sources: JanewayFile = save_file_to_article(
            file_to_handle=File(open(tempfilename, "rb"), name=file_name.replace(".tex", ".zip")),
            article=self.workflow.article,
            owner=self.user,
            label="Final sources",
            description="Source files for final galleys",
            replace=None,
        )
        if self.workflow.publication_galleys_source_file:
            # Note that core.File.delete() also unlinks the related filesystem file
            self.workflow.publication_galleys_source_file.delete()
        self.workflow.publication_galleys_source_file = final_sources
        self.workflow.save()
        os.unlink(tempfilename)

    def _prepare_source(self, source_file: BytesIO, publication_data: dict[str, str]) -> BytesIO:
        r"""
        Set pubid, DOI and publication date into the given file and return it.

        The publication data are those already used for the pubid (see set_article_identifiers()): collecting them
        anew could give a different counter, if another paper of the same issue was published in the meantime.

        Placeholders are expected as follow:
        \published{???}
        \publicationData{00}{00}{A}{00}
        \publicationDoi{10.22323/0.00000000}

        Raises:
          ValueError: if expected macros cannot be found in the given file.

        """
        article = self.workflow.article
        doi = article.get_doi()
        if not doi:
            raise ValueError(f"DOI for {article.id} shold already exist at begin-publication!")

        # NB: the eid may already include the section code (e.g. "A01", "E002001"), but we also send the section
        # code separately.
        injection_data = json.dumps(
            {
                "publication_data": {
                    "date_published": publication_data["date_published"],
                    "year": publication_data["year"],
                    "volume": publication_data["volume"],
                    "issue": publication_data["issue"],
                    "eid": publication_data["eid"],
                    "section": publication_data["section"],
                    "counter": publication_data["counter"],
                    "doi": doi,
                },
            }
        )

        file_with_data = self._jcom_assistant_injection(source_file=source_file, data=injection_data)
        return BytesIO(file_with_data.encode("utf-8"))

    def _jcom_assistant_injection(self, source_file: BytesIO, data: str) -> str:
        """
        Call the injection service for putting the publication data in TeX file.

        Raises:
            HTTPError: if a not 200 has been returned by the service.

        """
        url = f"{settings.JCOMASSISTANT_URL}pubdata"
        file_name = f"{self.workflow.article.journal.code}_{self.workflow.article.id}.tex"
        files = {"file": (file_name, source_file, "text/plain")}
        data_payload = {"data": data}
        logger.debug(f"Contacting jcomassistant service at {url}...")
        response = requests.post(url=url, files=files, data=data_payload, timeout=15)
        if response.status_code != 200:
            msg = f"Unexpected status code {response.status_code} from jcomassistant for {url}."
            raise requests.exceptions.HTTPError(msg)
        return response.text

    def _get_source_file(self) -> BytesIO:
        """
        Extract the source file of the article galleys.

        Return the main TeX file, the one that contains the LaTeX preamble.
        """
        # TODO: talk with Elia on the opportunity of buildind a "texfile utils" library with similar functions
        # TODO: refactor with utils.guess_tex_filename()
        tex_source_name = f"{self.workflow.article.journal.code}_{self.workflow.article.id}.tex"
        # TODO: ask Elia: is zip-file correct? should it be tar.gz? maybe both?
        with zipfile.ZipFile(self.source_files) as zip_file:
            if tex_source_name not in zip_file.namelist():
                raise FileNotFoundError(
                    f"Cannot read {tex_source_name} from archive {self.source_files} for article {self.workflow}",
                )
            return BytesIO(zip_file.read(tex_source_name))

    def update_state(self):
        """Bump the state (but not the stage)."""
        self.workflow.begin_publication()

    def trigger_galley_generation(self):
        """Trigger an async process for the galley generation."""
        async_task(
            finishpublication_wrapper,
            workflow_pk=self.workflow.pk,
            user_pk=self.user.pk,
            task_name="finish-publication__automatic-trigger",
        )

    def run(self):
        with transaction.atomic():
            self.lock()
            green_light, reason = self.check_conditions()
            if not green_light:
                raise ValueError(f"Paper cannot be published. {reason}")
            self.set_article_identifiers()
            self.prepare_source_files()
            self.update_state()
        # We bump the state _before_ triggering the galley generation,
        # because once the article is in publication-in-progress,
        # the galley generation can always be triggered.
        #
        # Also, we keep the trigger outside the transition, else
        # risk re-winding the transaction if the trigger fails.
        #
        # If we do vice-versa (trigger and then bump) and the bump fails,
        # the transaction can be re-winded, but the
        # galley generation has already been started and is proceeding.
        self.trigger_galley_generation()
        return self.workflow


class MissingIssueError(ValueError):
    """The paper is not associated to any issue, so its publication data (pubid, eid, ...) cannot be computed."""


@dataclasses.dataclass
class SimulatePublicationIdentifiers:
    """Compute the pubid and the how-to-cite that the paper would get if it were published now.

    Nothing is saved: the computation runs on a fresh copy of the workflow, inside a transaction that is always
    rolled back. Repeated runs can give different results if something changes in the meantime (e.g. if another
    paper of the same issue gets published).
    """

    workflow: ArticleWorkflow

    def run(self) -> dict[str, str]:
        """Return the simulated pubid, eid and how-to-cite (and the DOI, that might be missing).

        Raises:
          MissingIssueError: if the paper is not associated to any issue.
          ValueError, NotImplementedError: if the publication data cannot be computed for other reasons.

        """
        with transaction.atomic():
            # Work on a private copy, so that the in-memory changes below cannot leak to our caller's objects
            workflow = ArticleWorkflow.objects.select_related("article").get(pk=self.workflow.pk)
            article = workflow.article
            if not article.primary_issue:
                raise MissingIssueError(f"Paper {article.pk} is not associated to any issue")
            # The same values that BeginPublication.set_article_identifiers() would set (but we don't save them)
            if not article.date_published:
                article.date_published = timezone.now()
            pubid = workflow.compute_pubid()
            article.page_numbers = workflow.compute_eid()
            simulation = {
                "pubid": pubid,
                "eid": article.page_numbers,
                "doi": article.get_doi(),
                "how_to_cite": how_to_cite(article),
            }
            # Belt and braces: whatever happened above, nothing must reach the DB
            transaction.set_rollback(True)
        return simulation


@dataclasses.dataclass
class FinishPublication:
    """Conclude the publication process.

    This mean
    - generate the galleys
    - bump the state/stage
    - notify who needs to be notified.

    Journals with a publication-bundle send function (``settings.WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS``)
    get their galleys out of the publication bundle instead (see `PublicationBundle`), and the bundle is sent to the
    publisher after the state change: if that fails, the whole publication is rolled back (specs#3192).
    """

    workflow: ArticleWorkflow
    user: Account  # this user will be contacted is somwthing goes wrong during galley generation
    request: HttpRequest  # we'll end-up calling Janeway's save_galley_image(), that needs a request obj

    expected_galleys: list[str] = dataclasses.field(init=False)
    "The galleys that should be generated for this journal (not used on the publication-bundle path)"

    publication_bundle: Optional[PublicationBundle] = dataclasses.field(init=False)
    "Set only for journals that send a publication bundle to their publisher"

    def __post_init__(self):
        """Find out what are the galleys that we should expect to find in the JA response."""
        if get_publication_bundle_send_function(self.workflow.article.journal) is not None:
            self.publication_bundle = PublicationBundle(workflow=self.workflow, user=self.user, request=self.request)
            self.expected_galleys = []
            return
        self.publication_bundle = None
        self.expected_galleys = get_setting(
            setting_group_name="wjs_review",
            setting_name="expected_galleys",
            journal=self.workflow.article.journal,
        ).processed_value

    def check_conditions(self) -> Tuple[bool, Optional[str]]:
        if self.workflow.state not in [
            ArticleWorkflow.ReviewStates.PUBLICATION_IN_PROGRESS,
        ]:
            return (False, "Paper not in expected state")
        return (True, None)

    # TODO: refactor with TypesetterTestsGalleyGeneration methods
    def _jcom_assistant_client(self) -> requests.Response:
        assistant = JcomAssistantClient(
            archive_with_files_to_process=self.workflow.publication_galleys_source_file,
            user=self.user,
            galleys_to_request=self.expected_galleys,
        )
        response = assistant.ask_jcomassistant_to_process()
        return response

    # TODO: refactor with TypesetterTestsGalleyGeneration methods
    # here I've changed some variables names and the mail message
    def generate_final_galleys(self):
        """
        Generate the final galleys and attach them to the article; return whether it worked.

        Raises:
            PublicationBundleError: on the publication-bundle path, if the bundle could not be generated.

        """
        if self.publication_bundle is not None:
            galleys = self.publication_bundle.generate_and_attach()
            self.workflow.article.galley_set.set(galleys)
            return True

        response = self._jcom_assistant_client()
        galleys_created = AttachGalleys(
            archive_with_galleys=response.content,
            article=self.workflow.article,
            request=self.request,
            public_galley=True,
            expected_galleys=self.expected_galleys,
        ).run()
        self.workflow.article.galley_set.set(galleys_created)

        # The "galleys-ok" flag is set by AttachGalleys that we have just run
        if self.workflow.production_flag_galleys_ok == ArticleWorkflow.GalleysStatus.TEST_SUCCEEDED:
            if html_galleys := [g for g in galleys_created if g.label == "HTML"]:
                self.workflow.article.render_galley = html_galleys[0]
                self.workflow.article.save()
            return True
        else:
            communication_utils.notify_async_event(
                message_subject="Final galley generation failed",
                message_body=f"""Please note that the generation has been attempted on the article sources,
and this have been automatically derived from the latest typesetted files.

This is usually related to some temporary issue with the infrastructure.

Please retry and contact assistance is the problem persists.

{self.workflow.url}
""",
                recipients=[self.request.user],
                article=self.workflow.article,
            )
            return False

    def update_state(self):
        """Bumb state and stage."""
        self.workflow.finish_publication()
        # TODO: in import_utils, we verify the article's issue's date against the article publication date. This makes
        # sense in the context of setting some metadata on the issue that we did not have before, but does it makes
        # sense here also?

        # ... if article.date_published < article.issue.date_published:
        # ...   article.issue.date = article.date_published

        # i.e. when the identifiers are set.
        import_utils.publish_article(self.workflow.article)

        self._trigger_workflow_event()
        self._trigger_on_article_published_event()

    def _trigger_workflow_event(self):
        """Trigger the ON_WORKFLOW_ELEMENT_COMPLETE event to comply with upstream review workflow."""
        workflow_kwargs = {
            "handshake_url": "wjs_review_list",
            "request": self.request,
            "article": self.workflow.article,
            # Stage is already set to STAGE_PUBLISHED by import_utils.publish_article
            "switch_stage": False,
        }
        events_logic.Events.raise_event(
            events_logic.Events.ON_WORKFLOW_ELEMENT_COMPLETE,
            task_object=self.workflow.article,
            **workflow_kwargs,
        )

    def _trigger_on_article_published_event(self):
        """
        Trigger ON_ARTICLE_PUBLISHED event.
        """
        kwargs = {
            "article": self.workflow.article,
            "request": self.request,
        }
        events_logic.Events.raise_event(
            events_logic.Events.ON_ARTICLE_PUBLISHED, task_object=self.workflow.article, **kwargs
        )

    def _get_context(self):
        """Return a context suitable to render the notification message."""
        return {
            "article": self.workflow.article,
        }

    def _log_operation(self, context) -> Message:
        """Log the operation."""
        message_subject = get_setting(
            setting_group_name="email_subject",
            setting_name="subject_author_publication",
            journal=self.workflow.article.journal,
        ).processed_value
        message_body = render_template_from_setting(
            setting_group_name="email",
            setting_name="author_publication",
            journal=self.workflow.article.journal,
            request=self.request,
            context=context,
            template_is_setting=True,
        )
        message = communication_utils.log_operation(
            article=self.workflow.article,
            message_subject=message_subject,
            message_body=message_body,
            actor=None,
            recipients=[
                self.workflow.article.correspondence_author,
            ],
            verbosity=Message.MessageVerbosity.FULL,
            flag_as_read=True,
            flag_as_read_by_eo=True,
        )
        return message

    def _handle_publication_bundle_failure(self, exception: Exception):
        """
        Clean up after a failed publication-bundle path, and tell the operator.

        Called after the transaction has been rolled back: galleys, stored bundle and state change are gone, but the
        files written to disk are not, and our in-memory workflow still has the state it reached.
        """
        self.publication_bundle.discard_written_files()
        self.workflow.refresh_from_db()
        self.workflow.article.refresh_from_db()
        if isinstance(exception, PublicationBundleError):
            self.workflow.production_flag_galleys_ok = ArticleWorkflow.GalleysStatus.TEST_FAILED
            self.workflow.save(update_fields=["production_flag_galleys_ok"])
            message_subject = "Final galley generation failed"
            what_happened = "The publication bundle could not be generated."
            service_log = exception.service_log
        else:
            message_subject = "Publication failed: bundle not delivered to the publisher"
            what_happened = "The publication bundle could not be sent to the publisher: the paper was not published."
            service_log = ""
        logger.error(f"Publication of {self.workflow.article.pk} failed: {exception}")
        communication_utils.notify_async_event(
            message_subject=message_subject,
            message_body=f"""{what_happened}

The paper is still "publication in progress": please retry, and contact assistance if the problem persists.
<pre>
{exception}
</pre>
<pre>
{service_log}
</pre>

{self.workflow.url}
""",
            recipients=[self.request.user],
            article=self.workflow.article,
        )

    def run(self):
        try:
            with transaction.atomic():
                green_light, reason = self.check_conditions()
                if not green_light:
                    raise ValueError(f"Final falley generation cannot be started. {reason}")
                if self.generate_final_galleys():
                    self.update_state()
                    if self.publication_bundle is not None:
                        # Next-to-last: anything that fails from here on rolls back the publication, and a retry
                        # sends the bundle again, which is accepted (specs#3192).
                        self.publication_bundle.send_to_publisher()
                        self.publication_bundle.log_delivery()
                    self._log_operation(self._get_context())
        except (PublicationBundleError, SFTPSendError) as exception:
            self._handle_publication_bundle_failure(exception)
        return self.workflow


def finishpublication_wrapper(workflow_pk: int, user_pk: int):
    """Wrap the call to FinishSubmission to allow for async processing."""
    # Please note that we cannot directly use the real request object because
    # cannot pickle '_io.BufferedReader' object
    user = Account.objects.get(pk=user_pk)
    workflow = ArticleWorkflow.objects.get(pk=workflow_pk)
    request = create_rich_fake_request(journal=workflow.article.journal, settings=settings, user=user)

    FinishPublication(
        workflow=workflow,
        user=user,
        request=request,
    ).run()


def reunite_divided_kwds(kwds: QuerySet[Keyword]) -> tuple[list[int], list[int]]:
    """
    Given some kwds, return the correct ones.

    If any permutation of the given kwds exists as a whole kwd,
    consider the member of the permutation as "bad" kwds, and the combined one as a "good" one.

    Raises:
      ValueError: if we find more than one kwd with a certain "combined-word" in the DB.

    """
    good: list[int] = []
    bad: list[int] = []
    unprocessed_kwds = list(kwds.values_list("id", "word"))  # e.g. [(12, 'a, b'), (13, 'a'), ...
    r = len(unprocessed_kwds)
    while True:
        if r < 2:
            break
        if len(unprocessed_kwds) < 2:
            break
        for permutation in permutations(unprocessed_kwds, r):
            joined_word = ", ".join([k[1] for k in permutation])
            kwds_for_joined_word = Keyword.objects.filter(word=joined_word)
            if kwds_for_joined_word.count() > 1:
                msg = f"{kwds_for_joined_word.count()} matches for {joined_word}. Expected max 1!"
                raise ValueError(msg)
            if kwds_for_joined_word.count() == 1:
                good.append(kwds_for_joined_word.values_list("id", flat=True).get())
                for k in permutation:
                    bad.append(k[0])
                    unprocessed_kwds.remove(k)
                r -= 1
                break  # we can safely assume that if "a, b" exists, then "b, a" does not
        r -= 1
    good.extend([k[0] for k in unprocessed_kwds])
    return (good, bad)
