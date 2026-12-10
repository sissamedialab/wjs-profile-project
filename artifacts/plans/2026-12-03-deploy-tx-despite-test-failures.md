# Deploy to T1-T5 despite test failures — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let `Deploy to T1`..`T5` be started manually even when "Run tests" (or any earlier-stage job) fails, in `wjs-profile-project`, `wjs-submission-project` and `wjs-themes`.

**Architecture:** Add `needs: []` to the existing `.deploy-to-test-template` in each repo's `.gitlab-ci.yml`. Jobs with an empty `needs` do not wait on earlier stages, so a failed test stage no longer blocks them. T1..T5 inherit via `extends`.

**Tech Stack:** GitLab CI YAML.

**Spec:** `artifacts/specs/2026-12-03-deploy-tx-despite-test-failures-design.md` (in `wjs-profile-project`)

## Global Constraints

- Only `.deploy-to-test-template` (T1..T5) changes; `Deploy to dev`, `Deploy to pp`, `Deploy to production` stay untouched.
- Keep `when: manual` on the template.
- No `allow_failure` on test jobs; no edits to the test jobs or included CI files. `janeway` is out of scope.
- Branch in all three repos: `feature/issue-3523-deploy-tx-despite-test-failures` (all based on `wjs-develop`; the first is already created).
- Commits and MR text in English; reference GitLab issue `wjs/specs#3523`.
- Nothing pushed without explicit user approval.

## Review Focus

- A repo whose template already has a `needs:` key: must not end up with a duplicate key (checked per repo before editing).
- `needs: []` also drops the build-stage dependency: deploy jobs must not rely on artifacts from earlier jobs (check `.deploy` script uses none; it only SSHes with `CI_COMMIT_SHA`).
- T1..T5 each still reach the template via `extends` (no job overrides `needs`/`when`).
- Pipelines with a green test stage keep working: deploy still manual and startable.
- Lint on an include-based pipeline: includes may be remote, so lint may need the project-level CI lint tool rather than a local parse.

---

### Task 1: wjs-profile-project

**Files:**
- Modify: `.gitlab-ci.yml:148-156` (`.deploy-to-test-template`)

Note: existing `needs:` at lines 92 and 113 belong to other jobs; leave them.

- [ ] **Step 1: Confirm no existing `needs:` in the template or in `Deploy to T1`..`T5`** — `grep -n "needs" .gitlab-ci.yml`; expected: no hits inside lines 148-195.
- [ ] **Step 2: Add `needs: []`** after `when: manual` in `.deploy-to-test-template`, with a one-line comment: `# Do not wait on earlier stages: allow deploying to test even if tests fail (specs#3523)`.
- [ ] **Step 3: Validate YAML** — `python3 -c "import yaml,sys; yaml.safe_load(open('.gitlab-ci.yml'))"` exits 0; then run project CI lint (`mcp__gitlab-sissa__validate_project_ci_lint` with the file content, or `glab ci lint`) and expect valid.
- [ ] **Step 4: Verify scope** — `git diff --stat` shows only `.gitlab-ci.yml`, +2 lines.

### Task 2: wjs-submission-project

**Files:**
- Modify: `.gitlab-ci.yml:167-175` (`.deploy-to-test-template`)

Note: this file already has `needs:` at lines 112 and 132 (other jobs); only the template is edited.

- [ ] **Step 1: Confirm template has no `needs:`** — read lines 165-210.
- [ ] **Step 2: Add `needs: []` plus the same comment** after `when: manual`.
- [ ] **Step 3: Validate YAML and CI lint** as in Task 1.
- [ ] **Step 4: Verify** `git diff --stat`: only `.gitlab-ci.yml`, +2 lines.

### Task 3: wjs-themes

**Files:**
- Modify: `.gitlab-ci.yml:108-116` (`.deploy-to-test-template`)

Note: existing `needs:` at lines 53 and 73 belong to other jobs; leave them.

- [ ] **Step 1: Confirm template has no `needs:`** — read lines 105-152.
- [ ] **Step 2: Add `needs: []` plus the same comment** after `when: manual`.
- [ ] **Step 3: Validate YAML and CI lint** as in Task 1.
- [ ] **Step 4: Verify** `git diff --stat`: only `.gitlab-ci.yml`, +2 lines.

### Task 4: Cross-repo check

- [ ] **Step 1:** In each repo run `git diff` and confirm the three diffs are identical in content (modulo line numbers) and nothing besides the template changed.
- [ ] **Step 2:** If a lint/pipeline preview is available, confirm T1..T5 appear as manual jobs in a pipeline where a test job is failed (manual verification once pushed; report as not verified if skipped).
