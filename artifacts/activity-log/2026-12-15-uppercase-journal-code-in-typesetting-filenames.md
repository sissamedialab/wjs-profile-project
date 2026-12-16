## 2026-12-15 — Uppercase journal code in typesetting filenames
**What:** The typesetter's main TeX file, the stored "Final sources" zip and the typesetter's download archive are now
named after the uppercase journal code (`JQUANT_<id>.tex`, `JQUANT_<id>.zip`, `JQUANT_<id>_v<n>.zip`). The naming
rule lives in one helper, `utils.typesetting_file_stem()`, which every former inline `f"{journal.code}_{id}.tex"`
now uses (upload check, BeginPublication, synctex texdata, rebuild-galleys and translation APIs).
**Why:** Journal codes are not uniformly cased (JCOM, JCAP, but JQuant), so typesetting tools could not apply one rule
and JQuant uploads were refused unless named exactly `JQuant_<id>.tex` (wjs/specs#3536).
**Decisions:** Agreed with the team (note 85650): one uppercase canonical name, matched exactly. Archives already
uploaded with the old name get no transition fallback: they are few and the team fixes them by hand.
`ArticleWorkflow.preprint_id` (UI, emails, filters, IOP SFTP name) and the lowercase preamble name are untouched.
The translation API's OpenAPI description now names the uppercase convention.
**Gotcha:** the test journal code is "JCOM" (already uppercase), so tests need a mixed-case code: the `jquant_code`
fixture renames it to "JQuant". Janeway routes journals by path and `reverse()` reuses the last request's
script prefix (`/JCOM/`), so the fixture also syncs the prefix, otherwise API calls 404.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | superpowers:brainstorming + writing-plans (inline) | ≈60k | ≈30m |
| Implementation | superpowers:executing-plans (inline, TDD) | ≈120k | ≈90m (incl. ≈37m full suite run) |
| Review | superpowers:requesting-code-review (opus subagent) | ≈106k | ≈2m |
| Review | code-eval, doc-sync (inline) | ≈15k | ≈5m |

**Considered & dropped:** normalising the TeX name inside the zip at upload (Elia: `spawn.ini` declares the real file,
renaming may misalign them); case-insensitive lookup everywhere, with `spawn.ini` as the source of truth (superseded
by the team's single-rule decision); storing the inner TeX name in the DB (could drift from the archive).
**Follow-ups:** deferred review minors — the upload refusal message shows an `InMemoryUploadedFile` repr and no
casing hint (`utils.py:66`, pre-existing); the rebuild API refusal mixes `JQUANT_<id>.tex` and preprint id
`JQuant_<id>`; stale "refactor with utils.guess_tex_filename()" TODO on the preamble name. Tell JQuant typesetters/EO
about the new rule before deploy. wjs/specs#3398 (broader naming checks) can build on the helper.
E2e: skipped (backend-only diff; Playwright mode skip). Web quality audit: skipped (mode b, no pages changed).
Tests: `wjs_review` suite 2235 passed, 71 skipped, 4 xfailed.
Eval: 88% — artifacts/evaluations/2026-12-15-uppercase-typesetting-filenames.md
**Refs:** wjs/specs#3536; spec artifacts/specs/2026-12-15-uppercase-typesetting-filenames-design.md; plan
artifacts/plans/2026-12-15-uppercase-typesetting-filenames.md.
