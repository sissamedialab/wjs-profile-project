# Allow "Deploy to T1-T5" when "Run tests" fails — design

Date: 2026-12-03

## Intent and why
Test-environment deploys (`Deploy to T1`..`T5`) are manual jobs in the `deploy`
stage. With default GitLab stage ordering, a failed job in the `test` stage keeps
later-stage jobs from starting, manual ones included. The team wants to be able to
deploy a commit to a test server even when tests fail (e.g. to verify a fix
on a real environment before tests are green).

## Goals
- `Deploy to T1`..`T5` can be started manually regardless of the outcome of any
  earlier-stage job (tests, builds), for any failure reason and on any branch.
- Same behaviour in three repos: `wjs-profile-project`, `wjs-submission-project`, `wjs-themes`.

## Non-goals / anti-goals
- `Deploy to dev`, `Deploy to pp`, `Deploy to production` are NOT changed (they
  keep their current gating).
- No change to the test jobs or the included CI files.
- Tests are not made non-blocking (no `allow_failure` on test jobs): a red test
  stage still shows red, deploys are merely not gated by it.

## Constraints
- Tracking: GitLab issue wjs/specs#3523.
- In `wjs-profile-project` the `Run tests` job is defined in `.gitlab-ci.yml` (extending `.run-tests`);
  it is left untouched, the fix is on the deploy side. `janeway` is explicitly out of scope.
- `.deploy-to-test-template` already exists in all three `.gitlab-ci.yml` files.

## Approaches
1. **`needs: []` on `.deploy-to-test-template`** (chosen by the user): the job has no
   dependencies, so it starts immediately/manually and ignores all earlier stages,
   including image builds. One line per repo.
2. `needs` limited to the build job (`optional: true`): keeps the build dependency
   but adds coupling and complexity; not needed as deploys use `CI_COMMIT_SHA` over SSH.
3. Override the test job with `allow_failure: true`: impossible/fragile since the
   test jobs are shared via includes.

## Design
In each repo's `.gitlab-ci.yml`, add to `.deploy-to-test-template`:

```yaml
  needs: []
```

T1..T5 inherit it via `extends`. `when: manual` stays.

## Left to the builder
- Exact placement/comment wording in each file.
- Validate each file with the GitLab CI lint (`validate_project_ci_lint`) or equivalent.
- Per-repo branches, commits and MRs (three separate git repos).
