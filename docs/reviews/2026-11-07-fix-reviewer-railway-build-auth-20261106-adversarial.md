# Adversarial review: private dependency build authentication

- Date: 2026-11-07
- preflight: ready
- review: completed
- Reviewers: two fresh-context, read-only independent source reviewers. The Codex CLI preflight was ready; the review used native independent readers, not a local model CLI or local test environment.
- Scope: PR 472, base `12b5bf4813feeb55c1a1abe3b33d153d054e53a7`, committed head `5b15128a185f170aa632b3878b4f68563ecf9bbf`, plus the telemetry guard and regression-test corrections present during the final read.

## Findings and resolution

The initial reviewer identified one P2: the CI production-image input filter omitted `alembic_telemetry.ini`, although Docker copies it. A PR deleting that file could skip the image check and fail only after merge. The filter now includes it. New tests exercise edits and deletion of an existing tracked telemetry configuration. Both cases failed against the previous guard, while the four existing guard cases passed.

The final independent review reported no actionable findings. Its static inspection covered 14 hostile input shapes and 25 supported credential/workflow shapes: Git credential protocol, exact host/repository routing, secret mount precedence, ARG fallback, builder/runtime separation, docs-only PRs, Docker input edits/deletions, main pushes, and fork exclusion. These counts describe source reasoning, not executed security tests.

| Concern | Initial reviewer | Final reviewer | Resolution |
|---|---|---|---|
| Telemetry configuration missing from image-input filter | P2 | Clear after correction | Fixed; edit and deletion regressions pass |
| Other actionable code defects | None | None | No retained findings |

## Validation and limits

All 26 targeted tests passed in Daytona, covering credential routing, the real workflow guard on fixture commits, and existing startup behavior. Ruff lint/format, shell syntax and actionlint passed. Test-function GitNexus impact had zero resolved callers and unknown risk; pytest dynamically discovers the test. No application function changed.

The original Docker/helper implementation also passed the full GitHub Actions production image build on `5b15128`. The follow-up leaves those Docker and helper blobs unchanged; CI must run again on the final published head. Reviewers performed source inspection only. Neither review established Railway recovery or deployment readiness.

Infisical `prod` remains the credential source of truth. Its reviewer key exists, but the stored value returned HTTP 401 when tested against the pinned private reviewer commit. No credential was copied to Railway, and no deployment was triggered. A usable reviewer-read credential and explicit rollout approval remain operational gates.
