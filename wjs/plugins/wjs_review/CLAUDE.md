# CLAUDE.md — `wjs_review`

Guidance specific to this plugin. The repo-root `CLAUDE.md` and `.claude/rules/*.md` still apply — this file
only documents what's particular to `wjs_review`'s architecture and the conventions (and inconsistencies)
that have accumulated in this specific plugin. Don't repeat the generic Django/repo rules from
`.claude/rules/architecture-django.md` here; do check the "Known deviations" section at the bottom before
assuming this plugin follows them uniformly — several of the rules there are honored in most places but
violated in specific, documented spots.

## What this plugin is

The editorial pipeline (submission → editor assignment → peer review → decision → revision → typesetting
→ proofreading → publication), modeled as a `django-fsm` state machine on `ArticleWorkflow`. This is the
largest, most central piece of business logic in the repo (`models.py` ~2400 lines, `logic.py` ~4900 lines,
`views.py` ~4100 lines). Everything below assumes familiarity with the root `CLAUDE.md`'s "`wjs_review`: the
review-workflow engine" section.

## The state machine: `ArticleWorkflow` + `states.py`

### `ArticleWorkflow` (`models.py:393`)

`state = FSMField(default=ReviewStates.INCOMPLETE_SUBMISSION, choices=ReviewStates.choices, ...)`. 19 states
(`ReviewStates`, `models.py:394-413`): `EDITOR_TO_BE_SELECTED`, `EDITOR_SELECTED`, `SUBMITTED`,
`TO_BE_REVISED`, `WITHDRAWN`, `REJECTED`, `INCOMPLETE_SUBMISSION`, `NOT_SUITABLE`,
`PAPER_HAS_EDITOR_REPORT`, `ACCEPTED`, `TYPESETTER_SELECTED`, `PAPER_MIGHT_HAVE_ISSUES`, `PROOFREADING`,
`READY_FOR_TYPESETTER`, `PUBLISHED`, `READY_FOR_PUBLICATION`, `SEND_TO_EDITOR_FOR_CHECK`,
`PUBLICATION_IN_PROGRESS`, `UNDER_APPEAL`.

29 `@transition`-decorated methods (`models.py:844-1193`) drive movement between them. Every transition
passes a `permission=` callable from `permissions.py`; most carry a `# TODO: conditions=[]` comment — deferred,
not forgotten. Only two transitions (`typesetter_deems_paper_ready_for_publication`,
`author_deems_paper_ready_for_publication`) actually use `conditions=[can_be_set_rfp_wrapper]`. One transition
(`system_process_submission`) picks its target dynamically via `GET_STATE(process_submission, states=[...])`,
delegating the real decision to the module-level `process_submission()` function (`models.py:98-112`).

`ReviewComputedStates` (`models.py:456-468`) are **virtual, non-stored** sub-states (e.g.
`REQUESTED_MINOR_REVISION`, `WAITING_FOR_DECISION`, `IN_REVIEW`) computed by `ArticleWorkflow.state_value`
(`@cached_property`, `models.py:572-637`) from pending/completed assignments and revision requests — used
only for finer-grained display labels (`state_label`), never for `@transition` gating. While the paper is in
`TYPESETTER_SELECTED`, the latest `TypesettingRound` decides instead: `TAKEN_IN_CHARGE` (round 1, or no round)
or `BACK_TO_TYPESETTER` (round > 1, i.e. after the author's corrections or an EO send-back). Each computed
value also drives the badge colour through the `color-state-<state_value>` CSS class defined in wjs-themes.

**Raw state edit in the advanced admin.** The "Article workflows" page of the advanced admin
(`advanced_admin/admin.py::ArticleWorkflowAdmin`, on a proxy model) lets advanced-admin users set `state` directly, like
the stock Django admin already does (`FSMField` is not `protected`). This bypasses the transitions entirely: no
workflow log message, no notifications, no change to assignments, reminders or attention conditions, and
`latest_state_change` is not updated. The form says so; it's meant only to unstick a paper. Add and delete are
disabled. Search and filters are shared with the Articles page via wjs-themes' `ArticleSearchFilterMixin`.

**Report files in the advanced admin (wjs/specs#3433).** The reviewer report page
(`advanced_admin/admin.py::WorkflowReviewAssignmentAdmin`) and the editor report page (`EditorDecisionAdmin`)
show each attached file in a single row, with the name the site shows (`render_file_row`: site name, Open, Edit file
on the wjs-themes `core.File` page, and the filename when it differs); without a file, the row is the usual select
(`get_fields`). The LaTeX PDF's label is not used on the site. The reviewer page edits the
attachment title (`report_form_answers["author_file_title"]`). The editor page (`forms.EditorDecisionForm`) has
one "Shown to author" toggle, with Open and Edit file links, per completed review with a file in the decision's round
(`WorkflowReviewAssignmentQuerySet.shareable_files`); its initial value is
`WorkflowReviewAssignment.is_file_shared_with_author()` (`shared_report` and the author's secondary permission).
Changed toggles run `logic.SetReviewFileSharedWithAuthor`, the same path `HandleDecision` uses: it is a silent
edit (no message, no notification) and applies to the whole review round.

`Decisions` (`models.py:415-436`, `TextChoices`) re-uses Janeway's `review.const.EditorialDecisions` values
for the decisions that must interoperate with Janeway core (`minor_revisions`, `major_revisions`,
`technical_revisions`, `open_appeal`) and adds WJS-only ones (`accept`, `reject`, `not_suitable`,
`requires_resubmission`). `Decisions.decision_choices` (a `@classmethod`) filters out
`REQUIRES_RESUBMISSION`/`OPEN_APPEAL` for use in decision forms.

### `states.py` — state→action registry

**Pattern: one `BaseState` subclass per `ReviewStates` value**, named identically in CamelCase
(`ReviewStates.EDITOR_SELECTED` → `class EditorSelected(BaseState)`, 19 classes total, `states.py:672-1529`).
Lookup is **`globals()`-as-registry**, not an explicit dict:

```python
@classmethod
def get_state_class(cls, workflow: ArticleWorkflow) -> Type["BaseState"]:
    return globals()[workflow.state]
```

Each class exposes up to three tuples of dataclass instances, always **concatenated with the base**
(`BaseState.article_actions + (...)`), never overridden outright:
- `article_actions: tuple[ArticleAction, ...]` — whole-article actions (accept, reject, assign reviewer, ...).
- `article_buttons: tuple[ArticleButton, ...]` — generic UI buttons not tied to a transition.
- `review_assignment_actions: tuple[ReviewAssignmentAction, ...]` — actions scoped to one
  `ReviewAssignment`/`WorkflowReviewAssignment`.

Each dataclass (`ArticleButton` at `states.py:329`, `ArticleAction(ArticleButton)` at `states.py:395`,
`ReviewAssignmentAction` at `states.py:428`) carries `permission: Optional[Callable]` (a `permissions.py`
function) and `condition: Optional[Callable]` (a `conditions.py` function), ANDed together in
`.is_available(...)`:

```python
def is_available(self, workflow, user) -> bool:
    """Return true if permission and condition are both met."""
    return self._has_permission(workflow, user) and self._condition_is_met(workflow, user)
```

**Never hardcode state-based UI logic in views/templates** — always go through
`BaseState.get_state_class(workflow)` for the tuple appropriate to the *current* state, then filter with
`.is_available()`. Two consumption points: template tags `get_article_actions`/`get_article_buttons`
(`templatetags/wjs_review.py:145-183`), and `WorkflowReviewAssignment.get_actions_for_user`
(`models.py:1896-1905`) for review-scoped actions. `views__production.py:472` is the one place a view calls
`get_state_class` directly (server-side gating), rather than only templates.

`BaseState.article_requires_attention(cls, article, user)` no longer computes anything: it returns the message of
the most urgent active row of the materialized `AttentionCondition` table (see "Attention conditions" below).

## Attention conditions (ACs)

ACs are **materialized** in `AttentionCondition` (`models.py`): one reused row per `(article, user, code)`
(`unique_together`), never deleted. `ac_service.py` is the only writer; `ACStateEvaluator.evaluate_all()` (called
from logic classes, from the message read toggles and from the nightly `rebuild_attention_conditions`) re-evaluates
the codes of the article's current state.

**Statuses and lifecycle:**
- `ACTIVE` → the condition applies. `DISMISSED` → it applies, but its user set it aside (wjs/specs#3272).
  `RESOLVED` → it no longer applies. `EXPIRED`/`SUPPRESSED` are unused.
- `upsert_ac()` creates a row ACTIVE; on an existing row it refreshes message/priority, **keeps DISMISSED**, and
  turns any other status ACTIVE. So a dismissal survives re-evaluations while the condition holds, and a RESOLVED row
  raised again is a new, active AC (AC-4 of the wiki `Review/AttentionConditions`): a "new AC" means the code stopped
  applying and applied again, not a different trigger of the same code.
- All resolvers (`resolve_ac`, `resolve_all_for_article`, `resolve_all_for_user_on_article`, `resolve_ac_batch`,
  `resolve_for_role_batch`) resolve ACTIVE and DISMISSED rows, so a dismissal does not outlive its condition.
- `HAS_UNREAD_MESSAGE` is never dismissible; it is written only by the event-driven `sync_unread_message_ac*`
  functions and `rebuild_unread_message_acs()`.
- Known gaps: `rebuild_attention_conditions` does not heal rows left over from a previous state (only time-based
  codes), and `resolve_for_role` reaches only the current role holders, so a user who loses a role keeps their row
  (and a dismissal comes back with the role). Both predate dismissal; they are to be audited separately.

**Production export send failure (wjs/specs#2972, #3450):** `PRODUCTION_EXPORT_SEND_FAILED` is raised for the EO
by `SendProductionXMLToPublisher.run()` when the zip delivery to the publisher fails; the failure is swallowed on
purpose (it must not block ACCEPTED → READY_FOR_TYPESETTER) and exposed as `send_error`. The EO retries with
`logic__production.ResendProductionXMLToPublisher` ← `ResendProductionXMLToPublisherView`
(`wjs-resend-production-zip`, POST) ← `states.RESEND_PRODUCTION_ZIP_ACTION`. The button
(`conditions.can_resend_production_zip`) and the logic (`_check_requirements`) share one check,
`conditions.production_zip_resend_blocker`: a production state (`conditions.RESEND_PRODUCTION_ZIP_STATES`,
ReadyForTypesetter, TypesetterSelected, Proofreading only; a test keeps it in sync with the states declaring the
action), a journal with a send function, and `ac_service.production_export_send_failed()` (ACTIVE or DISMISSED row).
The resend locks the workflow row, so of two simultaneous resends the second is refused. It wraps the sender, so a
good resend logs the EO message and resolves every row of the AC (also those of users who are no longer EO), and a
failed one refreshes the AC and raises `ValidationError` *after* the transaction, so the refreshed message is not
rolled back. The export mappers accept only
`STAGE_ACCEPTED`, so the resend sets the article's stage to accepted in memory while building the zip and restores it
(never saved), as `export_production_zip --force-accepted` does.

**Production-readiness hold for an incomplete affiliation (wjs/specs#3496):** the JCAP acceptance check
(`events/checks_after_acceptance.jcap_production_readiness_not_confirmed`) holds a paper in ACCEPTED (and raises
`ACCESS_MODE_TO_CHECK` for the EO) when it is TA, imported from wjapp, or when
`conditions.corresponding_author_affiliation_is_incomplete` is true, i.e. the corresponding author's
affiliation lacks institution, city or country. For the corresponding author the mapper uses
`submission_data.affiliation` only, in every access mode, with no fallback to the author's own record. The same
predicate refuses `ConfirmProductionReadiness` (`ValidationError`, for journals with a
`WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS` entry) and the resend (`conditions.production_zip_resend_blocker`), so no
path sends an empty affiliation. The wjapp import replay (`release_production_readiness_hold`) calls the transition
directly and is deliberately not guarded. EO how-to: specs wiki page `Specifications/EO-incomplete-affiliation` (https://gitlab.sissamedialab.it/wjs/specs/-/wikis/Specifications/EO-incomplete-affiliation).

**EO ACs (wjs-help#207):** every AC of the "eo" role is a single row owned by the journal's EO system user
(`get_eo_user`); `_get_users_for_role(article, "eo")` returns only that user, never the individual EO people. The
office is treated as a whole. Dismissal is therefore **shared** for these rows and **personal** for everyone else.
`AttentionCondition.dismissed_by` (migration 0027) records who dismissed the row (set on dismiss, cleared on restore,
`SET_NULL` when the account is deleted); the attention panel shows "Dismissed by <name>" to everybody except the
dismisser.

**Visibility (`AttentionConditionQuerySet.visible_to`):** everybody sees their own rows. EO people also see the EO system user's
rows of the article's journal on article pages, and of the current journal on listings (listings that span journals,
e.g. the typesetter lists for EO, show only the current journal's shared EO ACs: known limitation accepted for
wjs-help#207), with these rules: all of them for `HAS_UNREAD_MESSAGE`, and any other code only when they have no
displayable row of their own with that code on the article. So an EO person who is also the paper's editor, a
director or a typesetter keeps their personal row of that role in place of the shared copy.

**Dismissal (write path):** `ac_service.can_toggle_dismissal(ac, user)` is the single permission check: the owner
always may, and any EO person may toggle the EO system user's rows. `logic.ToggleAttentionConditionDismissal`
(`dismiss` is an explicit target state, so a stale request is a no-op and never flips the row back; not
`HAS_UNREAD_MESSAGE`; only ACTIVE <-> DISMISSED, `ValidationError` otherwise; row locked with `select_for_update`)
<- `forms.ToggleAttentionConditionDismissalForm` (carries the `action` field: `dismiss` or `restore`) <-
`ToggleAttentionConditionDismissalView` (`toggle-attention-condition`, POST, HTMX). The view re-renders
`details/sections/attention_panel.html` (container `#attention-panel`), echoing the `show_all` POST value.

**Cleanup of the old per-person EO rows:** before wjs-help#207, EO ACs were also written once per EO person. The
one-shot command `cleanup_eo_attention_conditions [--dry-run]` (`ac_service.cleanup_personal_eo_acs`, returning an
`EOCleanupResult`) **deletes** those rows (any status, EO codes, user other than the journal's EO system user),
keeping a row only when the user's current role on the article (`compute_role_for_article`, normalised to a key role
of `STATE_ROLE_AC_MAP`) maps the same code. Before deleting, it carries personal dismissals over: if an EO person had
dismissed their copy and the shared row is still ACTIVE, the shared row becomes DISMISSED with the most recent
dismisser as `dismissed_by` (an already dismissed shared row keeps its dismisser; a resolved one is left alone).
It runs in one transaction and is idempotent. `get_eo_user` is get-or-create, so even a dry run may create a missing
EO system account.

**Read path:** `ac_service.ArticleAttentionConditions` (`active`, `dismissed`, `unread`, `has_active`, `has_any`,
`legacy_message`; each normal AC carries `dismissible`, true for the user's own rows and, for EO people, the shared
EO rows), built by `get_article_attention_conditions()` or, for a page of a listing,
`get_articles_attention_conditions()` (one query). Templates use the `article_attention_conditions` filter; listing
views attach `_prefetched_attention_conditions` to the page's workflows, the detail view puts `attention` in the
context.
The legacy single-message filter (`article_requires_attention_tt` + `_prefetched_acs`) is now used only for the
row highlight and bold cells of the listings (`lists/elements/*/table_item.html`, `corresponding_author.html`) and
in `details/sections/metadata.html`; `details/sections/attention.html` is no longer included anywhere. The listing
icons (`lists/elements/attention.html`) and the article page panel (`details/sections/attention_panel.html`) use
`article_attention_conditions` (#3272/#3367).

**List filter "View only with Action Required" (wjs/specs#3482):** a server-side filter over the whole list, the
`action_required` GET parameter (`1` = only papers with an AC for the user, `0` = all; any other value makes the
filterset invalid, so no filter is applied) defined on `BaseArticleWorkflowFilter` and driven by the two submit buttons
of `lists/elements/filters_visibility.html` (a hidden input in the same file carries the current choice through Search
and Enter; the lists with `show_filters = False`, i.e. author and reviewer Pending, have no buttons). The rule is
`AttentionCondition.objects.active().visible_to(user, journal)` correlated on the article (`ArticleWorkflowQuerySet._active_ac_exists`),
so it matches the row highlight: an active AC, unread messages included, dismissed ones excluded. `ArticleWorkflowBaseMixin.get_queryset`
always annotates the rows with `has_ac` (`ArticleWorkflowQuerySet.with_has_ac`); the filter reuses it, and
`lists/elements/attention.html` skips `article_attention_conditions` for rows with `has_ac is False`. On `EOPending` an EO
with a workload gets `eo_in_charge` (as a pk, so sort and pagination links keep it) and `action_required=1` by default;
a non-empty `search` or any `action_required` in the querystring means the user has chosen and no default is applied.

## Business logic layer: `@dataclass` + `run()`

The pattern from `.claude/rules/architecture-django.md` ("Business logic architecture") is followed with high
consistency across **65 classes** (`logic.py`: 38, `logic__production.py`: 18, `logic__visibility.py`: 9).
Constructor holds all context (article/workflow/request/user/form_data); `run()` wraps the mutation in
`transaction.atomic()` and returns the primary affected model instance:

```python
@dataclasses.dataclass
class AssignToEditor:
    editor: Account
    article: Article
    request: HttpRequest
    workflow: Optional[ArticleWorkflow] = None
    ...

    def run(self) -> WjsEditorAssignment:
        with transaction.atomic():
            self._create_workflow()
            if not self._check_conditions():
                raise ValueError("Invalid state transition")
            self.assignment = BaseAssignToEditor(...).run()
            self._update_state()
        return self.assignment
```

`HandleDecision.run()` (`logic.py:2332-2947`) is one of the **very few classes** (with
`ToggleAttentionConditionDismissal`) that use `select_for_update()` (`logic.py:2937`, to serialize concurrent decisions against double-click races) — many
other classes doing read-check-write on shared rows (`AssignToEditor`, `AssignToReviewer`, `AssignTypesetter`,
`BeginPublication`) don't, which is a judgment call rather than a rule violation, but worth knowing before
assuming every `run()` is race-safe.

### File split (a real conceptual split, not an arbitrary size cut)

- **`logic.py`** — the core review workflow: round creation, editor/reviewer assignment & invite, review
  evaluate/submit, revision requests (`AuthorHandleRevision` + `PopulateRevisionStep1/4/5/6/7`), decisions
  (`HandleDecision`), messaging (`HandleMessage`), editor deassignment/appeal/withdrawal, plus PDF/LaTeX
  report generation (`YakuninClient`, `ConvertEditorLatexReport`/`ConvertReviewerLatexReport`).
- **`logic__production.py`** — everything downstream of acceptance: `VerifyProductionRequirements`,
  `AssignTypesetter`, `RequestProofs`, `TypesettedFilesUpload`, supplementary/annotated file handling,
  `AttachGalleys`, `ReadyForPublication`, `BeginPublication`, `FinishPublication`.
- **`logic__visibility.py`** — a different concern entirely: **who can see what**, not workflow mutation.
  Classes implement `check()`/`check_default()`, not `run()`. `PermissionChecker` (`logic__visibility.py:579`)
  is the one genuine registry in the permission system — see "Permissions & visibility" below.

### Editor candidate ranking

Editor candidates are ranked by `keyword_score` (weighted keyword coverage, see
`users.py::_keyword_score_expression`, highest first, no shared keyword ranks last), then the
shared-keyword count (`num_shared_kwds`/`matching_keywords_count`, breaks exact score ties, e.g. all-zero editor weights),
then `available_workload_30d`, then `id`. The same order is used by automatic assignment
(`events/assignment.py::rank_editor_parameters`) and by the manual Select new editor page, which shows the score.
`max_matching_keyword_weight` is still annotated but no longer orders anything.

### Invocation

Forms call `self.get_logic_instance(cleaned_data)` to build the logic object, then `save()` calls
`.run()` inside try/except, re-raising `ValidationError` as a non-field form error (per
architecture-django.md's documented pattern — e.g. `forms.py:335-351` `AssignToReviewer`, `forms.py:799-821`
`HandleDecision`). **Deviation**: `logic__production.py` classes are invoked from `views__production.py`, and
some button-only production views (no form data at all) call `.run()` directly from a plain `View.post()`,
bypassing the form layer — e.g. `TypesetterTakeInCharge.post()` (`views__production.py:612-646`). Treat this
as an accepted exception for parameterless actions, not a pattern to copy for anything with form data.

Shared behavior between logic classes is composed via `Base*` dataclasses (`BaseAssignToEditor`,
`BaseDeassignEditor`), not mixins — matching the "extract to a mixin/helper, don't subclass one business
logic class from another" rule in spirit if not literally. **Deviation**: `BasePopulateRevisionStep` →
`PopulateRevisionStep1/4/5/6/7` and `BaseConvertLatexReport` → `ConvertEditorLatexReport`/
`ConvertReviewerLatexReport` genuinely subclass one business-logic class from another (template-method style)
— an intentional exception in these two spots, not the general pattern to follow for new code.

**Known correctness-adjacent deviations worth knowing before writing new logic classes here:**
- Most condition-check failures raise plain `ValueError`, not `django.core.exceptions.ValidationError` as the
  architecture rule specifies — only a minority of classes actually raise `ValidationError`
  (`logic.py:1175,1286,2407,2409,2411,3075,3303,3409`; `logic__production.py:502,511`). Callers compensate by
  catching `except (ValueError, ValidationError)` everywhere. This is systemic, not accidental — but don't
  assume catching only `ValidationError` is safe anywhere in this plugin.
- A handful of `run()` methods have no `transaction.atomic()` at all (`PressNotificationHandler`,
  `ConvertManuscriptToPdf`, `BaseConvertLatexReport`, `AccessModeSpecialRequestNotification` in `logic.py`;
  `HandleDownloadRevisionFiles`, `AttachGalleys`, `TypesetterTestsGalleyGeneration` in
  `logic__production.py`) — some are legitimately I/O-only, but `AttachGalleys` does write to the DB
  (galley creation) without one.

## Forms & views

CBV-heavy (`ListView`/`DetailView`/`UpdateView`/`CreateView`/`FormView`/`DeleteView`/`View`,
`django_filters.views.FilterView`), 89 view classes across `views.py`/`views__production.py`/
`views__visibility.py`, 43 form classes across `forms.py`/`forms__production.py`/`forms__visibility.py`. The
same `<module>.py` / `<module>__production.py` / `<module>__visibility.py` split used for `logic.py` is
applied consistently to `forms.py` and `views.py` too.

### Mixins

`mixins.py` defines exactly 5: `EditorRequiredMixin`, `ReviewerRequiredMixin`, `AuthenticatedUserPassesTest`
(login + `UserPassesTestMixin` + a `load_initial()` hook, base for most non-list views),
`OpenReviewMixin` (`DetailView` for `WorkflowReviewAssignment`, access-code **or** logged-in-user lookup —
encapsulates editor/typesetter/EO visibility rules in `get_queryset()`), `ArticleAssignedEditorMixin`.
`HtmxMixin`/`PaginatedViewMixin` come from the shared `wjs.jcom_profile.mixins` (cross-plugin, not
`wjs_review`-local). **Note**: `BaseRelatedViewsMixin` (views.py:175) and `ArticleWorkflowBaseMixin`
(views.py:256) are genuine cross-view mixins used by ~25+ subclasses each (the whole
role-×-lifecycle pending/archived list grid), but live inline in `views.py` rather than in `mixins.py` —
check there too, `mixins.py` alone doesn't show the full mixin surface.

### Form → logic pattern

```python
def get_logic_instance(self, cleaned_data):
    return AssignToReviewer(reviewer=cleaned_data["reviewer"], workflow=self.instance, ...)

def save(self, commit=True):
    try:
        self.get_logic_instance(self.cleaned_data).run()
    except ValidationError as e:
        self.add_error(None, e)
        raise
    return self.instance
```
matching `EvaluateReviewForm.save` (`forms.py:582-600`) and its view `EvaluateReviewRequest.form_valid`
(`views.py:1541-1552`) almost verbatim against the documented sample in architecture-django.md.

**Deviation — forms that skip the logic class and mutate models directly in `save()`**: `MessageForm.save()`
(`forms.py:1141-1186`, wraps its own `transaction.atomic()` and does attachment/recipient/notification work
inline despite `HandleMessage` existing in `logic.py`), `UserPermissionsForm.save()`
(`forms__visibility.py:82-96`, raw `PermissionAssignment.objects.update_or_create(...)`),
`SectionOrderForm.save()`/`move_up`/`move_down` (`forms__production.py:282-334`). Don't take these as the
model to copy for a new form with side effects — prefer the logic-class pattern above.

### Naming conventions

- Forms: 100% consistent `...Form`/`...FormSet` suffix, with `Base<X>Form` abstract bases
  (`BaseInviteSelectReviewerForm` → `SelectReviewerForm`/`InviteUserForm`).
- Views: **inconsistent** — only 26/89 end in `View`; most use bare descriptive names
  (`EditorPending`, `ArticleDecision`, `DeselectReviewer`). Don't assume a `View` suffix is required for new
  views in this plugin; match whichever neighboring view you're extending.
- A strong **role × lifecycle-stage** naming grid drives the pending/archived/production list views:
  `EditorPending`/`EditorArchived`, `EOPending`/`EOArchived`/`EOProduction`/`EOWorkOnAPaper`,
  `DirectorPending`/`DirectorArchived`/`DirectorProduction`/`DirectorWorkOnAPaper`, `AuthorPending`/
  `AuthorArchived`, `ReviewerPending`/`ReviewerArchived`, `TypesetterPending`/`TypesetterWorkingOn`/
  `TypesetterArchived` — all subclass `ArticleWorkflowBaseMixin`, overriding only `_apply_base_filters`/
  `role`/`title`. Follow this grid when adding a new role×stage list rather than inventing a new base.
- Logic-class names mirror form names 1:1 (`AssignToReviewer` ↔ its form, `HandleDecision` ↔ `DecisionForm`).

### URL naming — known, acknowledged violation

`.claude/rules/code-style-django.md` requires hyphenated URL names/paths (`my-list` / `/my-list/`). **This
plugin's `urls.py` almost entirely uses underscores instead** (~93 of ~97 `name=` values, ~28 of ~32 path
segments) — e.g. `path("select_reviewer/<int:pk>/", ..., name="wjs_select_reviewer")`. Only a handful of
recently-added entries near the end of the file use hyphens
(`name="toggle-issue-batch"`, `name="elaborate-latex-report"`). There's a standing `# TODO: rethink naming of
views` comment (`urls.py:263-264`) acknowledging the inconsistency. **When adding a new URL here, prefer the
hyphenated house style from `code-style-django.md`** — don't propagate the underscore convention just because
it's the local majority; the plugin is already drifting toward hyphens for new entries.

### Other known deviations (fat views / missing error handling)

- `ArticleDecision.form_valid` (`views.py:2007-2033`) runs a service class directly in the view instead of
  through the form.
- `SelectReviewerView` (`views.py:963-1146`) hand-rolls pagination for a side queryset instead of using
  django-filter/a queryset method.
- `ArticleDetails.get_current_review_assignment`/`pending_proofs_version` (`views.py:1310-1344`) and all of
  `EditUserPermissions` (`views__visibility.py:34-302`, ~170 lines of cross-model query/filter logic) put
  non-trivial domain logic in the view rather than a queryset method or logic class.
- `DeselectReviewer` (`views.py:3363-3437`) has no `form_valid` override even though
  `DeselectReviewerForm.save()` can raise `ValidationError` — an unhandled `ValidationError` here surfaces as
  a raw 500 instead of a form error. **When adding `form_valid` to a new view, always catch
  `(ValueError, ValidationError)`** per the working examples (`EvaluateReviewRequest`, `TypesetterUploadFiles`),
  not per `DeselectReviewer`.

## Permissions & visibility

Two independent layers — don't confuse them:

1. **Button/action visibility** (`permissions.py` + `conditions.py`, consumed by `states.py`): `permissions.py`
   defines ~40 plain predicate functions `fn(instance, user) -> bool` (e.g. `is_article_editor`,
   `has_eo_role_by_article`); OR-composition is just Python `or` inside a function body, there's no
   combinator class. `conditions.py` defines business-state predicates (`reviewer_is_late`, `review_done`,
   `pending_revision_request`, ...). Both are wired into `states.py`'s `ArticleAction`/`ArticleButton`/
   `ReviewAssignmentAction` dataclasses via `permission=`/`condition=` fields, ANDed in `.is_available()`
   (see "states.py" above). This is **not** the registry pattern despite the naming — it's direct function
   references passed as dataclass field values.

2. **Per-object visibility override** (`PermissionAssignment` model + `logic__visibility.PermissionChecker`):
   `PermissionAssignment` (`models.py:2019-2126`) is a generic-FK, DB-backed grant
   (`user` × `content_type`/`object_id` → `permission: all|no_names|deny` +
   `permission_secondary: all|deny`), unique per `(user, content_type, object_id)`. Any model that can be a
   grant's target implements duck-typed `permission_label`/`permission_subject` properties (`ArticleWorkflow`,
   `EditorDecision`, `EditorRevisionRequest`, `WorkflowReviewAssignment` all do). **This is the one place in
   the whole permission subsystem that matches the repo's "prefer registries over direct imports" rule
   literally**: `PermissionChecker._permission_classes` (`logic__visibility.py:584-592`) is a dict of
   `permissions.py` predicate → role-specific `BasePermissionChecker` subclass
   (`SuperUserPermissionChecker`, `DirectorPermissionChecker`, `EditorPermissionChecker` →
   `SpecialIssueEditorPermissionChecker`, `TypesetterPermissionChecker`, `AuthorPermissionChecker`,
   `ReviewerPermissionChecker`); `PermissionChecker.__call__` iterates it, ORing in every role the user
   actually has (so a director who's also a reviewer gets the union). Each checker's `.check()` queries
   `PermissionAssignment` and falls back to a hardcoded `.check_default()` when no explicit grant exists.
   `ArticleWorkflow.get_review_versions()`/`get_production_versions()` and the `ArticleDetails` view's
   `test_func` both go through `PermissionChecker`, never `PermissionAssignment` directly.

**`role_cache.py`** caches the computed `role_for_article(user, article)` string (`EDITOR_ROLE`,
`REVIEWER_ROLE`, `AUTHOR_ROLE`, `TYPESETTER_ROLE`, `DIRECTOR_ROLE`, ...) per `(user_id, article_id)`, key
`wjs_review:role_for_article:v{ROLE_CACHE_VER}:{user_id}:{article_id}` (`ROLE_CACHE_VER`/`ROLE_CACHE_TTL`
overridable via settings, 15-day default TTL). Invalidation is mostly **refresh-in-place** (recompute and
overwrite specific entries) triggered from `signals.py` receivers on `Article`/`AccountRole`/assignment models,
always deferred via `transaction.on_commit`; `invalidate_role_cache_for_user` uses Redis's
`delete_pattern` for a full per-user wildcard clear (requires Redis-backed cache — see the root CLAUDE.md's
note on `CACHES` staying Redis-backed) and `events/handlers.py:clear_cache` does a blunt `django_cache.clear()`
on `ON_ARTICLE_PUBLISHED`.

## Events & per-journal pluggable functions

`WjsReviewConfig.ready()` (`apps.py:10-63`) registers/unregisters handlers on Janeway's `events.logic.Events`
bus (see root CLAUDE.md) and defines a custom event, `ReviewEvent.ON_ARTICLEWORKFLOW_SUBMITTED`
(`events/__init__.py:16-17`), raised manually from inside `sync_article_articleworkflow`.

The **per-journal pluggable-function pattern** (three settings dicts in `wjs/defaults/settings.py`:
`WJS_REVIEW_CHECK_FUNCTIONS`, `WJS_ARTICLE_ASSIGNMENT_FUNCTIONS`, `WJS_ARTICLE_EO_ASSIGNMENT_FUNCTIONS`,
`WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS`) always resolves the same way: journal-code lookup with a
`None`-keyed fallback, then `django.utils.module_loading.import_string(fn_path)(article)` — functions are
referenced by dotted path in settings (not imported directly), which *is* the plugin's registry-style
indirection for this case, just settings-backed rather than a Python dict of callables. Call sites:
`events/handlers.py:dispatch_checks`, `events/assignment.py:dispatch_assignment`/`dispatch_eo_assignment`,
`logic__production.py:VerifyProductionRequirements._perform_checks`. When adding a new per-journal behavior,
add a function to the relevant `events/*.py` module and wire it into the journal-keyed settings dict — don't
branch on journal code inline (this is also the repo-wide "Multi-journal configuration pattern" from the root
CLAUDE.md, applied concretely here).

`apps.py.ready()` also monkeypatches ~18 methods (`filter_reviewers`, `annotate_is_author`,
`annotate_is_active_reviewer`, `annotate_worked_with_me`, `annotate_ordering_score`, ...) onto **both**
Janeway's core `AccountManager` and `AccountQuerySet` (deliberately both, per the comment at `apps.py:16-19`,
so the method works as `Account.objects.filter_reviewers()` and `Account.objects.all().filter_reviewers()`),
implemented in `users.py`.

## Messaging & Reminders

- **`Message`/`MessageRecipients`/`MessageThread`** (`models.py:1387-1708`): `Message` targets an `Article` or
  `Journal` via a `GenericForeignKey`; recipients are M2M through `MessageRecipients` (per-recipient `read`/
  `protected` flags); `related_messages` M2M-through-self via `MessageThread` (`FORWARD`/`REPLY`) handles
  threading. `verbosity` (`FULL`/`TIMELINE`/`EMAIL`) controls whether a message shows in the in-app timeline,
  goes out by email, or both. `emit_notification()` sends per-recipient email respecting `verbosity`/
  `message_type`/the `NO_NOTIFICATION` setting. The central creation helper used everywhere else in the plugin
  is `communication_utils.log_operation(...)`, not constructing `Message` by hand — use it for any new
  notification/audit-trail write.
- **Who sees which messages**: `communication_utils.get_messages_related_to_me(user, article=|journal=)` is the
  single source of truth (timeline, journal-wide list, write view); keep `MessageAttachmentDownloadView.test_func`
  consistent with it. EO/superusers: all messages but other users' notes, plus EO notes. Directors: all messages but
  notes, plus their own notes; papers they authored are hidden unless they are actor/recipient. Everybody else:
  messages they wrote or received. Everybody: generic messages (no recipients). Typesetters (role on the journal,
  not only the assigned one — wjs/specs#3491) additionally see EO notes on every paper of the journal and can
  download their attachments; for a director-typesetter this wins over the authored-papers exclusion (EO notes
  only); a typesetter who is an author sees EO notes on their own paper (accepted: typesetters are staff).
- **Who can write to whom**: `HandleMessage.allowed_recipients_for_actor(actor, article)` (`logic.py`) is the single
  source of recipient rules (by role, EO system user always included). It feeds the recipient dropdown, `MessageForm`
  validation, reply default recipients, `can_write_to()` and `HandleMessage.run`, so a new rule belongs there, not
  in a view or template. On top of the role rules, `HandleMessage.blocked_recipients_for_actor()` removes the
  corresponding author ↔ editor-in-charge pair (either direction, whatever role added them) while the paper is in
  `BLOCKED_MESSAGING_STATES` (Rejected, Not suitable, Under appeal); EO is never blocked. Enabled per journal by
  `settings.WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS` (off for JCOM/JCOMAL). The article messages page
  hides "Reply" on messages from the same blocked users (`blocked_reply_actors` context var, computed once per page).
  See wjs/specs#3413.
- **`Reminder`** (`models.py:2129-2374`): generic-FK target (`ReviewAssignment`/`WjsEditorAssignment`/
  `Article`), `ReminderCodes` (fine-grained, numbered per occurrence, e.g.
  `REVIEWER_SHOULD_EVALUATE_ASSIGNMENT_1/2/3`) grouped into `ReminderClasses` families for escalation.
  Subject/body are rendered once at creation time (not re-rendered later, so template edits don't retroactively
  change already-created reminders). Actual due-date/template logic lives in `reminders/settings.py`'s
  `ReminderManager`, imported lazily inside `Reminder`'s methods to avoid circularity — the model itself only
  stores state and exposes thin wrappers (`update_due_date`, `create_message`).

## Managers / querysets

Per the repo's "no `.objects.filter()` shortcuts" rule, all three plugin-specific models expose their
filtering exclusively through custom querysets in `managers.py`:

| QuerySet (`managers.py`) | Model | Notable methods |
|---|---|---|
| `ArticleWorkflowQuerySet` | `ArticleWorkflow` | `get_article_with_latest_round(mode)`, `with_unread_messages(user, other_users_messages=False)`, `with_pending_reviews()`, `waiting_for_decision()`, `submitted_re()`, `with_has_ac(user, journal)` (annotation), `requiring_attention(user, journal)` (filter) |
| `WjsEditorAssignmentQuerySet` | `WjsEditorAssignment` | `get_current(article)`, `get_all(article)`, `get_final_reviews_in_timeframe(...)`, `get_pending_reviews_in_timeframe(...)` |
| `WorkflowReviewAssignmentQuerySet` | `WorkflowReviewAssignment` | `by_current_round`, `not_withdrawn`/`declined_or_withdrawn`/`not_declined_or_withdrawn`, `active` (= `not_declined_or_withdrawn`), `pending`, `completed`, `valid` (= `active().by_current_round(...)`) |

`Account`/`AccountQuerySet` filtering extensions (`filter_reviewers`, `annotate_*`) live in `users.py` and are
monkeypatched onto Janeway's core manager rather than defined in `managers.py` — same pattern, different
attachment point, because the target model belongs to Janeway core, not this plugin.

## Galleys from jcomassistant & the publication bundle

- **Every galley produced by jcomassistant (JA) is saved through `JAGalleySaver`** (`logic__production.py`), one
  `save_<format>` method per `expected_galleys` format (`pdf`, `epub`, `html`, `xml`); PDF/EPUB/XML share
  `_save_simple_galley()`, HTML adds body processing and image handling. `AttachGalleys` (proofs, publication, `/zip/`
  API) and `PublicationBundle` compose a saver: don't add galley-saving code anywhere else.
- **Every JA zip answer must carry exactly one service log** (`galleys-output.srvc_log`): `check_ja_service_log()`
  fails on a missing log, on more than one, and on any `ERROR`/`CRITICAL` line. Only the service log is read, not the
  per-format logs.
- **Publication bundle (IOP journals, wjs/specs#3192).** A journal listed in
  `settings.WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS` (JCAP) does not use `expected_galleys` at publication:
  `PublicationBundle` asks JA's `/api/v2/iop_bundle` (sources + `build_esms_zip()`), saves the bundle's PDF and XML as
  galleys, stores the rest as a `core.File` labelled "Publication bundle" (without PDF, XML and ESMs; looked up only
  through `PublicationBundle.get_stored_file()` — a documented deviation from the queryset rule, see D5 in
  `docs/superpowers/plans/2026-11-10-iop-publication-bundle.md`), and sends the full bundle via SFTP
  (`final-files`, under the name JA chose). The JA answer is nested: answer zip → `<name>.zip` (sent as it is) →
  `<name>ej.zip` (PDF, XML, `images/`, ESMs).
- **Order and failure handling.** `FinishPublication.run()`: generate → `update_state()` → send → EO "bundle
  delivered" message (`log_delivery()`, already read by the EO) → `_log_operation()`, all in one transaction. A
  failed generation or send rolls everything back; the exception is caught *outside* the transaction, the files
  written to disk are removed (`discard_written_files()`), and the operator is emailed. The `/zip/` API
  (`api/logic.py`) does the same on a correction and answers 502.

## Tests (`tests/`, plugin-specific conventions)

Beyond the repo-wide rules in `.claude/rules/tests.md`:

- **`conftest.py` builds a fixture chain mirroring `ReviewStates` progression**: `submitted_article` →
  `assigned_article` → `assigned_article_with_reviewer` → `accepted_article` → `rejected_article` →
  `under_appeal_article` → `appeal_submitted_article` → `ready_for_typesetter_article` →
  `assigned_to_typesetter_article` → `stage_proofing_article` → `rfp_article`. Each public `@pytest.fixture`
  has a matching private `_foo_article(...)` helper doing the actual state mutation, callable directly when a
  test needs custom parameters (e.g. to skip email side effects between setup steps). When a test needs an
  article in a given workflow state, reach for the existing fixture in this chain before hand-rolling setup.
- **JA is mocked twice over.** Part of the article fixture chain (up to `rfp_article`) pulls in
  `mock_jcomassistant_post`, which patches `requests.post` for the *whole* test (any JA call answers the galley mock
  zip); the session-wide dummy server `http_server` (`tests/test_helpers.py`, routes `/galleys`, `/iop_bundle`,
  `/pubdata`, ...) is only reached by tests outside that chain (e.g. `published_article` in `test_api.py`). When a test
  needs a specific JA answer, patch the `JcomAssistantClient` method directly. `create_mock_zip()` and
  `create_mock_publication_bundle_zip()` build answers shaped like JA's.
- **Factory-fixture pattern**: several fixtures return a callable rather than a fixed object
  (`create_note`/`create_user_message`/`zip_with_tex_with_query`) — `def _foo(...): ...` +
  `@pytest.fixture def foo(): return _foo`, letting tests call the fixture with custom args.
  `wjs.jcom_profile.tests.conftest` is star-imported, so fixtures are layered across two apps.
- **File cleanup**: `cleanup_own_article_files` deletes only the files (and history files) of the test database's
  own `File` rows, so it is safe under `-n`; the older `cleanup_test_files_from_folder_files` globs every test file
  under `files/` and can delete another worker's files. Prefer the former for new tests that write article files.
- **`--run-academic` custom pytest option** (registered in this plugin's `conftest.py`) gates slow/expensive
  tests (`test_academic.py`, parts of `test_attentionconditions.py`/`test_crossref.py`) behind
  `@pytest.mark.skipif("not config.getoption('--run-academic')")` — pass `--run-academic` explicitly to include
  them; they're skipped by default.
- Test files map roughly one-per-module (`test_logic.py` ↔ `logic.py`, `test_production.py` ↔
  `logic__production.py`, `test_visibility.py` ↔ `logic__visibility.py`, `test_actions.py` ↔ `states.py`,
  `test_permissions.py` ↔ `permissions.py`, `test_managers.py` ↔ `managers.py`), as flat `def test_xxx(...)`
  functions, not one test class per production class.

## Known deviations — quick reference

A consolidated list of places this plugin's code doesn't match `.claude/rules/architecture-django.md` /
`code-style-django.md` to the letter. Documented so you don't "fix" them as drive-by cleanup without being
asked, and so you don't copy them into new code either:

| Area | Deviation | Where |
|---|---|---|
| Business logic | `ValueError` instead of `ValidationError` on most condition failures | Most of `logic.py`/`logic__production.py`; only a handful of spots use `ValidationError` |
| Business logic | Subclassing one logic class from another instead of composition | `BasePopulateRevisionStep`→`PopulateRevisionStep1/4/5/6/7`, `BaseConvertLatexReport`→its two subclasses |
| Business logic | `run()` with no `transaction.atomic()` | `PressNotificationHandler`, `ConvertManuscriptToPdf`, `BaseConvertLatexReport`, `AccessModeSpecialRequestNotification`, `AttachGalleys`, `TypesetterTestsGalleyGeneration` |
| Business logic | `select_for_update()` used in very few classes | `HandleDecision`, `ToggleAttentionConditionDismissal` |
| Views | Business logic run directly in a view, bypassing the form | `ArticleDecision.form_valid`, `TypesetterTakeInCharge.post()` |
| Views | Hand-rolled pagination instead of django-filter/queryset method | `SelectReviewerView` |
| Views | Domain query/filter logic living on the view, not a queryset | `ArticleDetails`, `EditUserPermissions` |
| Views | Missing `form_valid` `ValidationError` catch | `DeselectReviewer` |
| Forms | `save()` mutates models directly, no logic class | `MessageForm`, `UserPermissionsForm`, `SectionOrderForm` |
| Mixins | Two widely-used mixins live in `views.py`, not `mixins.py` | `BaseRelatedViewsMixin`, `ArticleWorkflowBaseMixin` |
| URLs | Underscore names/paths instead of the required hyphenated style | Almost all of `urls.py`; only a few recent entries use hyphens — prefer hyphens for anything new |

## Automatic assignment audit & replay

- Every automatic editor assignment (`default_assign_editors_to_articles`, `jcom_assign_editors_to_articles` in
  `events/assignment.py`) writes one append-only `AutomaticAssignmentAudit` row via
  `record_automatic_assignment_audit`, in the same transaction as `BaseAssignToEditor.run()`. The row is not linked
  to `WjsEditorAssignment` (which is hard-deleted on reassignment). On the default path the audit records
  `matched_by_keyword` (the winner shares at least one keyword), the keyword count, weight and `keyword_score` when matched,
  `workload_available`/`workload_cap` from the monthly window (`available_workload_month`, which excludes over-cap
  editors) and `workload_available_30d` (the ranking tie-break). Special-issue and JCOM assignments record
  `get_selected_editor_by_workload`'s open-articles numbers instead.
- On the default (non-special-issue) path the audit also keeps a snapshot of the candidates, as
  `AutomaticAssignmentCandidate` rows (`audit.candidates`): one per editor sharing a keyword with the article, with
  rank, outcome reason, keyword score, shared keywords and workloads, evaluated by
  `explain_default_assignment_candidates` *before* the assignment changes any workload. It is the same explanation
  the replay's candidates CSV uses (the helpers live in `events/assignment.py`, which the replay imports).
  Audits written before the snapshot existed, and special-issue/JCOM audits, have no candidates.
- EO/directors browse it at `wjs-automatic-assignment-audit` (`AutomaticAssignmentAuditList`). Its columns follow the
  Editor Selection table: Date, Manuscript (the preprint ID `<journal code>_<article id>` only, linking to
  `wjs-automatic-assignment-audit-article`, `AutomaticAssignmentAuditArticle`: every audit of the article, newest first,
  with its candidates, keeping the list's GET filters), Rank (`selected_rank`, a `Subquery` over the selected
  candidate, a dash when the round has no selected or no ranked candidate), Editor, Selection (`is_manual`: Manual or
  Automatic), then the keyword and workload figures. The filters are editor, preprint ID (`preprint_id`, through
  `filters.filter_by_article_identifiers`, shared with the workflow lists' identifier search: identifier substring or
  exact article id, after stripping the journal code), from and to date; there are no algorithm or matched-by-keyword
  filters. The article status page has its own "Article page" button. Neither page is in `related_views`: the
  navigation link is added manually.
  Both pages include `automatic_assignment_audit/elements/scores_help.html`: a button opening the base modal
  (`wjs_review/base/elements/modal.html`) that explains every score shown in the list columns and the candidates
  table (body in `elements/scores_help_body.html`, following the Editor Selection logic spec).
  Both views are for EO and directors only (`has_eo_or_director_role`: plain staff, editors and anonymous users are
  refused). The article page links to the article audit, after the editor's other controls, through
  `{% user_can_view_assignment_audit %}` (same permission, and only when an audit exists for the article's
  current editor).
- `manage.py replay_automatic_assignment` (everything replay-specific lives in the `replay/` subpackage: `logic.py`,
  `command.py` and `tests/`; `management/commands/replay_automatic_assignment.py` is a one-line shim, because Django only
  finds commands there. To remove the replay, delete `replay/` and that shim) is DESTRUCTIVE and meant only for an
  imported copy of production, with outgoing email and the Q-cluster/cron (reminders) disabled first — the
  replay creates reminders dated at historical submission times and leaves any pre-existing ones orphaned. It
  resets the selected articles, replays them by `date_submitted` under `freezegun`, and writes a CSV of
  original vs new editor (with the winner's `matching_keywords`) plus a candidates CSV (`--candidates-file`,
  default `<output>_candidates.csv`): one row per section editor sharing a keyword with the article, with rank,
  `selected` and a `reason` (constants `REASON_*` in `events/assignment.py`), default non-special-issue path only.
  The candidates are explained by `explain_default_assignment_candidates`, right before `dispatch_assignment` under
  the same frozen time, reusing the helpers `default_assign_editors_to_articles` is built from
  (`get_default_section_editors`, `exclude_article_authors`, `rank_default_candidates`, ...) — keep it that way, do
  not restate the selection rules. Articles that reached typesetting, and articles that never had an editor
  assigned historically (nothing to compare against), are skipped and left untouched; skipped articles are not in
  either CSV but listed on stdout (`Skipped <id>: <reason>`). The "original editor" recorded for
  comparison is the first editor ever assigned to the article, not the current or latest one. Articles already
  replayed on this instance are also skipped — re-import the database if you need to replay them again.
  Known limitations: replayed articles stay `EDITOR_SELECTED` for the rest of the batch, so the open-articles
  metric (the special-issue and JCOM paths only) only ever grows across the replay — historically those
  articles were eventually decided and freed capacity back up, and that metric also sees today's states of
  articles outside the batch. On the default path the monthly/30-day windows count assignments by date, and the
  WITHDRAWN exclusion uses the article's current state. The replay also uses today's `StaffWorkloadParameters` (workload,
  brake_on, enabled, vacancies), today's role memberships and today's editor keywords, not the historical ones in
  effect at submission time.
