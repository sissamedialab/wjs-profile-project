## 2026-12-03 — Allow "Deploy to T1-T5" when tests fail
**What:** Added `needs: []` to `.deploy-to-test-template` in `wjs-profile-project`, `wjs-submission-project` and `wjs-themes`, so the manual T1-T5 deploy jobs can be started even when "Run tests" (or any earlier-stage job) fails.
**Why:** With default stage ordering a failed `test` stage blocks later-stage jobs, manual ones included; the team wants to verify a commit on a test server before tests are green.
**Decisions:** `needs: []` on the shared template (one line per repo, T1-T5 inherit via `extends`) rather than touching the test jobs. dev/pp/production deploys are unchanged. `janeway` was initially in scope by mistake and was explicitly excluded.
**Agent usage:**

| Stage | Agent/skill | Tokens | Time |
|---|---|---|---|
| Design | superpowers:brainstorming / writing-plans (inline) | ≈25k | ≈10m |
| Implementation | superpowers:executing-plans (inline) | ≈15k | ≈5m |
| Review | general-purpose reviewer subagent | ≈79k | ≈0.5m |
| Review | code-eval, doc-sync (inline) | ≈10k | ≈3m |

**Considered & dropped:** `needs` limited to the build job (extra coupling, deploys use `CI_COMMIT_SHA` over SSH); `allow_failure` on the test job (defined in shared includes).
**Follow-ups:** After pushing, confirm in a real pipeline with a failed `Run tests` that T1-T5 are playable (server-side CI lint and a pipeline run were not done). Comment wording says "tests" but `needs: []` also drops build/pre-commit dependencies (reviewer Minor).
Eval: 73% — artifacts/evaluations/2026-12-03-deploy-tx-despite-test-failures.md
**Refs:** wjs/specs#3523; commits 9e53d582 (wjs-profile-project), 8471236 (wjs-submission-project), dc0bcd9 (wjs-themes).
