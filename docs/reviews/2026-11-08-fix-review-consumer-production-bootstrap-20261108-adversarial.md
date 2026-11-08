# Adversarial review: standalone review consumer startup

- Date: 2026-11-08
- preflight: ready
- review: completed
- Reviewer: fresh-context, read-only independent source reviewer.
- Scope: standalone worker bootstrap, dedicated Railway configuration and startup regression tests, against main f3e70b676e23fdbabb204d9493f1c73ba46cfcd3.
- Execution: source review only. Tests and tool execution run in Daytona; no credentials or evaluation corpus were provided to the reviewer.

## Findings and resolution

| Finding | Resolution |
|---|---|
| P2: deployment prerequisites omit Redis, although GitHub installation authentication requires its token cache | Add REDIS_URL to the required API references |
| P2: test Settings can inherit developer App credentials and dotenv values, invalidating the no-fallback assertion | Disable dotenv and explicitly empty both App fallback fields |

The reviewer found no additional lifecycle or session-volume ownership defects in the scoped changes. The source review covered database credential precedence, remote runner selection, signal shutdown, startup failure handling, the no-port worker config and the existing entrypoint's ownership handling.

## Executed validation and limits

Three original startup regression cases failed against the old worker: database-only App auth could not resolve, and setup failures did not reliably close resources. The corrected tests cover database-backed auth, setup/run failures, credential failure before consumer construction, and removal of the getter referencing the closed pool. The existing worker, session, dispatch/reaper/bridge and GitHub App auth tests are included in validation.

The initial minimal test environment lacked bcrypt and the pinned reviewer package; those infrastructure failures are preserved and repaired separately. A later config syntax post-check had a shell quoting error after all 48 tests passed. Final validation runs the config check from an uploaded script. No production credential or model request was used in tests.

GitNexus upstream impact resolves the worker module's entry point as one direct dependent, zero reported affected processes and LOW risk. Dynamic dispatch and deployment references can be absent from that graph. The new consumer has not been deployed, and no claim of end-to-end review or unattended authentication readiness follows from these source checks.
