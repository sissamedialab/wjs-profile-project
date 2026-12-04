# Evaluation — deploy-tx-despite-test-failures

- **Date:** 2026-12-03
- **Branch:** feature/issue-3523-deploy-tx-despite-test-failures (wjs-profile-project 9e53d582; same change in wjs-submission-project 8471236 and wjs-themes dc0bcd9)
- **Task:** wjs/specs#3523
- **Coverage:** full (3 commits, +2 lines each; the server-side `deploy-tN-*` scripts and a real pipeline run were not covered)

## Priority findings
- Testing (2): no automated test and no real pipeline run; the only evidence is a YAML parse plus a static reviewer read. Server-side CI lint needs a pushed ref and was not run.

## Scores
| Dimension | Score | Weight | Key evidence |
|---|---|---|---|
| Functionality | 4 | 20 | `needs: []` in `.deploy-to-test-template` (profile `.gitlab-ci.yml:152-153`); T1-T5 inherit, none overrides; dev/pp/prod untouched. Pipeline behaviour not run |
| Testing | 2 | 15 | `yaml.safe_load` checks and pre-commit passed; no pipeline-level proof the jobs become playable after a test failure |
| Security | 4 | 15 | No secrets or new inputs; widens manual deploy to test envs only, `when: manual` kept |
| Code quality | 4 | 15 | Two-line diff, same in all repos; comment says "tests" while `needs: []` also drops build/pre-commit (reviewer Minor) |
| Maintainability | 4 | 15 | One change in the shared template; duplicated across three repos by design |
| Error handling | N/A | 10 | Declarative CI config, no failure paths |
| Documentation | 4 | 10 | Inline comment, spec and plan saved; changelog fragment still pending |

## Recommendations
- Testing: after pushing, confirm in a pipeline with a failed `Run tests` that T1-T5 show as playable.

## Total
**73%** — correct and minimal change, but not exercised in a real pipeline yet.
