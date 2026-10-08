---
doc_id: reference.deployment-plane
title: Deployment plane foundation contract
section: reference
type: reference
doc_kind: reference
status: active
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-07'
last_updated: '2026-10-07'
last_reviewed_at: '2026-10-07'
review_due_at: '2027-01-05'
review_cadence: 90d
human_summary: Typed append-only release and deployment evidence contracts, authenticated API and module integration boundaries.
machine_summary: Deployment plane v1 models, exact manifest identity, project-scoped SQL signatures, endpoint payloads, trust boundary and disabled scheduler hooks.
source_of_truth: markdown_frontmatter
generated_from: null
audiences: [engineer, agent, operator]
systems: [deployment-plane, database]
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: [runbooks.deployment-plane]
disclosure_group: reference
source_paths:
  md: docs/reference/deployment-plane.md
metadata_quality:
  state: needs_human_review
  inferred_from: [implementation]
  review_required_fields: [owners]
changelog:
- date: '2026-10-07'
  author: devin
  change_type: created
  summary: Documented implemented foundation and module integration contract.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Deployment plane foundation

Advisory evidence storage, **not a CI/CD engine**. No provider fetch, deploy,
promotion, rollback, feature mutation, business write or canary schedule exists in
this package. Empty/unbound snapshots report `unknown`. Railway `success` remains
a deployment receipt, never readiness or runtime acceptance. Provider-reported
commit and runtime-observed commit have different fields and payload kinds.

## Sources and ownership

- [Typed contract](../../src/neura/deployment_plane/models.py): frozen Pydantic
  models, `extra="forbid"`, discriminated `ObservationPayload`.
- [SQL repository](../../src/neura/db/repositories/deployment_plane_repo.py): main
  `DatabasePool`, `%s` SQL, active stored membership on every public operation.
- [Dataclass mirrors](../../src/neura/db/models/deployment_plane.py): row shapes.
- [Router](../../src/neura/deployment_plane/api.py): dedicated auth and bounded
  bodies; registered by [create_app](../../src/neura/main.py).
- [Isolated settings](../../src/neura/deployment_plane/settings.py):
  `DeploymentPlaneSettings.COLLECTION_ENABLED: bool = False`, environment variable
  `DEPLOYMENT_PLANE_COLLECTION_ENABLED`; available as
  `app.state.deployment_plane_settings`. No shared `Settings` change.
- [Main migration 080](../../src/neura/db/migrations/versions/080_deployment_plane.py)
  follows `079_comment_objective_v2`; [root config](../../alembic.ini) points to
  `src/neura/db/migrations`, not telemetry or legacy raw SQL trees.

Foundation-reserved files are all the above and the two foundation test files.
Independent modules may add `deployment_plane/providers.py` (or `providers/`),
`canary.py`, `dependencies.py`, `policy.py` and their own tests. UI belongs in
`frontend/` in a separate workstream. Do not edit foundation/router to consume
one of the already-supported observation kinds.

## Complete Pydantic contract

All types below inherit `PlaneModel` (frozen, rejects extra fields). Tuple fields
serialize to JSON arrays. Optional fields default to `None` unless specified.
`Identifier` is 1–128 ASCII alphanumeric/underscore/dot/colon/hyphen characters.
`RepositoryName` is lowercase `owner/repo`, maximum 201 characters. `CommitSHA`
is exactly 40 lowercase hexadecimal characters; no branch/short-SHA identity.
`Environment` is `preview | preprod | production`.
`Verdict` is `pass | fail | unknown | insufficient | conflicting`.
`ObservationKind` is the nine payload-kind Literals below; `TrustLevel` is
`operator_reported | provider_authenticated | runtime_probe | derived`.
`SafeURL` is HTTPS, ≤2048 characters, no userinfo, query, fragment, non-443 port,
IP-literal, localhost, single-label, `.local` or `.internal` host. URLs are stored,
not fetched by this package; collectors must additionally defend DNS/rebinding.
All timestamps are timezone-aware; original observed time is retained.

| Class | Complete fields (required unless default/optional shown) |
|---|---|
| `RepositoryCommit` | `repository: RepositoryName`, `commit_sha: CommitSHA` |
| `EvidenceTarget` | inherits RepositoryCommit; `service: Identifier`, `environment: Environment` |
| `ReleaseManifest` | `schema_version: Literal[1]=1`, `repositories: tuple[RepositoryCommit,...]` (1–50), `services: tuple[EvidenceTarget,...]` (1–100) |
| `ReleaseInput` | `name: Identifier`, `manifest: ReleaseManifest` |
| `ProviderSyncPayload` | `kind="provider_sync"`, `provider: github\|railway`, `outcome: complete\|partial\|unavailable\|unauthorized\|rate_limited`, `records_seen: int=0` (0–10000), `error_code: Identifier?` |
| `DeploymentPayload` | `kind="deployment"`, `provider="railway"`, `deployment_id: Identifier`, `provider_project_id: UUID?`, `provider_environment_id: UUID?`, `provider_service_id: UUID?`, `status: queued\|building\|deploying\|success\|failed\|removed\|unknown`, `reported_commit_sha: CommitSHA?`, `url: SafeURL?` |
| `CIPayload` | `kind="ci"`, `provider="github"`, `run_id: Identifier`, `attempt: int=1` (1–1000), `workflow: Identifier`, `status: queued\|in_progress\|completed\|unknown`, `conclusion: success\|failure\|cancelled\|skipped\|neutral\|timed_out\|action_required\|stale\|unknown = unknown`, `reported_commit_sha: CommitSHA?`, `url: SafeURL?` |
| `RuntimeVersionPayload` | `kind="runtime_version"`, `endpoint: SafeURL`, `readiness: ready\|not_ready\|unknown = unknown`, `observed_commit_sha: CommitSHA?`, `http_status: int?` (100–599), `duration_ms: int?` (0–120000) |
| `CanaryStep` | `step: sign_in\|feed_tickets\|fixture_ticket`, `verdict: Verdict`, `duration_ms: int?` (0–120000), `error_code: Identifier?` |
| `CanaryPayload` | `kind="canary"`, `journey="sign_in_feed_fixture_read"`, `run_id: Identifier`, `verdict: Verdict`, `steps: tuple[CanaryStep,...]` (≤3), `fixture_reference: Identifier`, `identity_reference: Identifier`, `read_only: Literal[True]=True` |
| `FeaturePayload` | `kind="feature"`, `feature_key: Identifier`, `enabled: bool?`, `expected_enabled: bool?` |
| `DependencyPayload` | `kind="dependency"`, `dependency_id: Identifier`, `availability: available\|unavailable\|unknown = unknown`, `observed_version: Identifier?`, `version_source: runtime\|provider_reported\|unknown = unknown`, `endpoint: SafeURL?` |
| `ApprovalPayload` | `kind="approval"`, `gate_id: Identifier`, `configured: bool?`, `effective: bool?`, `used: bool?`, `run_id: Identifier?` |
| `RuleResult` | `rule_id: Identifier`, `verdict: Verdict`, `reason_code: Identifier`, `evidence_ids: tuple[UUID,...]=()` (≤100) |
| `ShadowPayload` | `kind="shadow"`, `policy_id: Identifier`, `verdict: Verdict`, `rules: tuple[RuleResult,...]` (≤100), `shadow_only: Literal[True]=True` |
| `ObservationInput` | `schema_version: Literal[1]=1`, `release_id: UUID?`, `target: EvidenceTarget?`, `source_id: Identifier`, `source_event_id: Identifier`, `observed_at: AwareDatetime`, `payload: ObservationPayload` |
| `ProducerIdentity` | `producer_id: Identifier`, `trust: operator_reported\|provider_authenticated\|runtime_probe\|derived`, `actor_user_id: str` (1–36) |
| `ServiceBinding` | `service: Identifier`, `environment: Environment`, `repository: RepositoryName`, `railway_project_id: UUID?`, `railway_environment_id: UUID?`, `railway_service_id: UUID?`, `readiness_url: SafeURL?`, `version_url: SafeURL?` |
| `DependencyRequirement` | `dependency_id: Identifier`, `category: database\|saas\|runtime\|infrastructure`, `required: bool=True`, `expected_version: Identifier?`, `endpoint: SafeURL?` |
| `CanaryConfig` | `schedule_enabled: bool=False`, `identity_reference: Identifier?`, `fixture_reference: Identifier?`, `cadence_seconds: int?` (60–86400); enabled configurations require all three references/cadence |
| `DeploymentPlaneConfig` | `schema_version: Literal[1]=1`, `collection_enabled: bool=False`, `services: tuple[ServiceBinding,...]=()` (≤100), `dependencies: tuple[DependencyRequirement,...]=()` (≤100), `canary: CanaryConfig=CanaryConfig()`, `observation_retention_days: int=90` (30–3650), `freshness_seconds: int=900` (60–86400), `network_timeout_seconds: int=10` (1–30) |
| `ReleaseRecord` | `id: UUID`, `project_id: str`, `name: Identifier`, `manifest_hash: str`, `manifest: ReleaseManifest`, `created_by: str`, `created_at: AwareDatetime` |
| `ObservationRecord` | `id: UUID`, `project_id: str`, `receipt: ObservationInput`, `producer: ProducerIdentity`, `idempotency_key: str`, `content_hash: str`, `ingested_at: AwareDatetime`, `expires_at: AwareDatetime` |
| `ConfigRecord` | `id: UUID?`, `project_id: str`, `config: DeploymentPlaneConfig`, `created_by: str?`, `ingested_at: AwareDatetime?` |
| `ReleasePage` | `items: tuple[ReleaseRecord,...]`, `next_before: int?` |
| `ObservationPage` | `items: tuple[ObservationRecord,...]`, `next_before: int?` |
| `ReleaseDetail` | `release: ReleaseRecord`, `observations: ObservationPage`, `posture: Literal["advisory"]="advisory"`, `readiness: Literal["unknown"]="unknown"` |
| `PlaneSnapshot` | `schema_version: Literal[1]=1`, `config: ConfigRecord`, `releases: ReleasePage`, `observations: ObservationPage`, `posture="advisory"`, `readiness="unknown"`, `dependency_coverage="unknown"` (last three are single-value Literals) |

`ObservationPayload` is the union of the nine `*Payload` models discriminated by
`kind`. No generic provider dictionaries, raw logs, auth data, CI payloads or
`deployment.meta` are accepted. Labels are stable normalized identifiers, not
unbounded provider display names. Passing canaries need all three unique passing
steps. Dependency versions need explicit provenance; never invent a SaaS internal
version. Config inventories reject duplicate service/environment or dependency IDs.
Non-unknown CI conclusions require a completed run. Passing shadow verdicts require
nonempty passing rules with evidence IDs; missing evidence cannot form a passing verdict.

Release repositories are unique; service/environment pairs are unique; every
service commit must equal its manifest repository commit. Methods:
`ReleaseManifest.canonical_json(self) -> str` sorts repositories and services;
`ReleaseManifest.digest(self) -> str` SHA256-hashes that exact manifest.
`canonical_json(value: object) -> str` uses stable JSON serialization.

Receipts are ≤32 KiB, observed time is no more than five minutes in the future,
and release/target must appear together. A reported candidate SHA mismatch is
rejected; an observed runtime mismatch is retained as evidence (not acceptance).
Unbound receipts are project operational observations, never candidate evidence.

## SQL, identity and temporal semantics

Four tables: `deployment_plane_releases`, `deployment_plane_targets`,
`deployment_plane_observations`, `deployment_plane_configs`. Releases are immutable
and deduplicated by `(project_id, manifest_hash)`; first name/creator wins.
Service targets are normalized child rows. Composite FKs prevent cross-project or
non-manifest candidate references. Observation kind/provenance/time/target are
normalized columns; only validated type-specific payload/config/manifest are JSONB.

Observation idempotency SHA256 hashes project, producer ID, source ID, source event
ID, kind, exact release/target and UTC observed timestamp. Content hash includes
the entire typed receipt and server-selected producer identity. Exact retry returns
the original row/time; same identity with changed content is `ReceiptConflictError`
(HTTP 409). New observed time appends a transition, never updates the previous row.
Collectors must supply stable source event IDs and timestamps, not poll-time IDs.

`as_of` limits original observed time; `known_at` limits ingestion time (and release
creation/config ingestion). Both default to now. History is ordered by immutable
ingestion sequence descending, not branch head or latest observed status. Pass fixed
time boundaries on successive keyset pages for stable historical reads. Rows past
retention expiry are excluded even in historical reads. SQL triggers reject UPDATE
and non-expired DELETE; only bounded explicit `prune_expired` can remove expired
observations. Release/target/config history is durable, not automatically purged.

Frozen dataclass mirrors have these complete row fields:

```text
DeploymentRelease(seq:int, id:UUID, project_id:str, name:str, manifest_hash:str,
                  manifest:ReleaseManifest, created_by:str, created_at:datetime)
DeploymentTarget(project_id:str, release_id:UUID, repository:str, commit_sha:str,
                 environment:Environment, service:str)
DeploymentObservation(seq:int, id:UUID, project_id:str, release_id:UUID|None,
    repository:str|None, commit_sha:str|None, environment:Environment|None, service:str|None,
    kind:ObservationKind, source_id:str, source_event_id:str, producer_id:str, trust:TrustLevel,
    actor_user_id:str, observed_at:datetime, ingested_at:datetime, expires_at:datetime,
    payload:ObservationPayload, idempotency_key:str, content_hash:str)
DeploymentConfig(seq:int, id:UUID, project_id:str, config:DeploymentPlaneConfig,
                 created_by:str, ingested_at:datetime)
```

### Complete public repository signatures

All methods below are `async` on `DeploymentPlaneRepository(db: DatabasePool)`:

```python
authorize(project_id: str, actor_user_id: str, *, write: bool = False) -> None
create_release(project_id: str, actor_user_id: str, release: ReleaseInput) -> ReleaseRecord
get_release(project_id: str, actor_user_id: str, release_id: UUID,
            *, known_at: datetime | None = None) -> ReleaseRecord
list_releases(project_id: str, actor_user_id: str, *, limit: int = 50,
              before: int | None = None, known_at: datetime | None = None) -> ReleasePage
append_config(project_id: str, actor_user_id: str, config: DeploymentPlaneConfig) -> ConfigRecord
get_config(project_id: str, actor_user_id: str,
           *, known_at: datetime | None = None) -> ConfigRecord
append_observation(project_id: str, actor_user_id: str, receipt: ObservationInput,
                   *, producer: ProducerIdentity) -> ObservationRecord
list_observations(project_id: str, actor_user_id: str, *, release_id: UUID | None = None,
    limit: int = 50, before: int | None = None, as_of: datetime | None = None,
    known_at: datetime | None = None) -> ObservationPage
prune_expired(project_id: str, actor_user_id: str, *, limit: int = 100) -> int
```

`limit` is 1–100, `before` a positive sequence cursor. Exceptions:
`PlaneAccessDeniedError`, `PlaneNotFoundError`, `ReceiptConflictError`, `ValueError`.
Every operation needs an active `users` row and `project_members` row. Reads allow
any member. Writes require project `owner` or stored user `admin` **plus membership**.
There is no global admin bypass. Producer actor must match the authenticated actor.
Shadow-rule evidence references must belong to this exact project/release/target,
be unexpired and observed no later than the shadow evaluation.

## HTTP and UI payload

Base: `/api/projects/{project_id}/deployment-plane`. Bearer required. Accept personal
API tokens (revocation/active-user checks) or shared proxy bearer **with** dedicated
`PROXY_IDENTITY_SIGNING_KEY`, distinct from bearer, and valid signed `X-User-Id`.
Only stored primary key/operator-set `auth_user_id` mapping resolves identity.
Unsigned email, claimed role, auto-created user, shared-key-signing fallback and
missing DB/membership fallback are not accepted. Missing DB is 503; missing identity
401; denied membership/ownership or IDOR 404; invalid input 422; conflicts 409;
oversized body 413; rate limit 429 (100/60s per authenticated actor, in-memory).
Error responses do not echo raw payloads or credentials.

| Method/path | Input | Response |
|---|---|---|
| GET `/snapshot` | `known_at?`, `as_of?` | `PlaneSnapshot` (50 releases + 50 observations, continuation cursors) |
| GET `/releases` | `limit=50`, `before?`, `known_at?` | `ReleasePage` |
| POST `/releases` | JSON `ReleaseInput` | 201 `ReleaseRecord` |
| GET `/releases/{release_id}` | `known_at?`, `as_of?` | `ReleaseDetail` (first 50 observations) |
| GET `/releases/{release_id}/history` | `limit=50`, `before?`, `known_at?`, `as_of?` | `ObservationPage` |
| GET `/observations` | `release_id?`, `limit=50`, `before?`, `known_at?`, `as_of?` | `ObservationPage` |
| POST `/observations` | JSON `ObservationInput` | 201 `ObservationRecord` |
| GET `/config` | `known_at?` | `ConfigRecord` (default disabled config if unbound) |
| PUT `/config` | JSON `DeploymentPlaneConfig` | `ConfigRecord` (append a new revision) |

All HTTP receipts are stamped `producer_id="operator:<actor>"`,
`trust="operator_reported"`, `actor_user_id=<actor>` server-side. Trust is not an
input field. Neither owner nor admin can self-assert provider/runtime authority over
HTTP. All request bodies including chunked requests are limited to 64 KiB before
JSON decoding; config JSON also has a 64 KiB persistence bound. UUID path inputs
and timezone-aware query boundaries are validated. OpenAPI exposes exact schemas.

The UI should consume `PlaneSnapshot`, `ReleaseDetail` and `ObservationPage`, render
typed fields by `receipt.payload.kind`, and paginate using `next_before`. Never show
raw JSON to end users. Foundation aggregate readiness/coverage are intentionally
unknown; independent policy observations can supply shadow verdicts without changing
the router. Operator-reported, missing, stale, unbound or conflicting observations
must never render as proven healthy. Freshness uses project config and observed time;
retention uses ingestion time. A preview deployment/CI receipt does not become a
production gate. Do not infer external dependency completeness from service success.

## Module wiring (final integrator owns scheduling)

1. Instantiate `DeploymentPlaneRepository(ctx.db_pool)` and use the signatures above.
   Bind each run to a stored active service actor with project membership and owner
   or admin permission; do not use a naked shared bearer to manufacture observations.
2. Providers normalize allowlisted GitHub/Railway fields into `CIPayload`,
   `DeploymentPayload`, `ApprovalPayload` and `ProviderSyncPayload`; runtime probes
   alone emit `RuntimeVersionPayload`. Require exact manifest target equality.
3. Trusted in-process collectors may pass `ProducerIdentity` with
   `provider_authenticated` or `runtime_probe`; derived policy uses `derived` and
   exact receipt IDs in `RuleResult`. This trust is a server-code boundary, not a
   claim accepted over HTTP. Never upgrade an operator receipt's trust after storage.
4. Canary module emits `CanaryPayload` only for controlled fixtures/read-only steps.
   Schedule configuration defaults false; enabling requires identity, fixture and cadence.
   Dependency module consumes explicit `DependencyRequirement` inventory and emits
   observed receipts with known provenance; lack of inventory/receipt is unknown.
5. The registered `deployment_evidence` v1 automation reuses the existing runner,
   tick and queue; there is no separate scheduler. Collection requires independent
   process `DEPLOYMENT_PLANE_COLLECTION_ENABLED`, project `collection_enabled`,
   and automation input `operator_enabled` gates. All default false. Canary additionally
   requires process `DEPLOYMENT_PLANE_CANARY_ENABLED`, schedule configuration and an
   immutable canary registration whose identity/fixture match that configuration.
   Execution additionally requires `DEPLOYMENT_PLANE_EXECUTION_GRANTS`, an empty-default
   typed process allowlist binding project, stored actor and action. Canary grants
   pin registration and the complete definition/digest, including identity, fixture,
   credential references, origins and topology. Provider grants pin integration
   ID/config digest; GitHub pins account, installation and repository; Railway pins
   the exact partition and credential reference/kind. Owner bindings and input opt-ins
   cannot grant credential access. Policy automation requires a registration-bound grant.
   Only preprod/production definitions are valid; preview remains CI/deployment-only.
   A project/environment/service advisory lock and stored-definition cadence prevent
   overlap. No automation, credential or production schedule is activated by this change.
6. Keep network timeouts ≤project `network_timeout_seconds`, restrict endpoint
   hosts/DNS/redirects, load credentials only from Infisical/injected environment,
   and never read provider variable values or persist provider payloads/logs.
7. Foundation does not authorize external state changes. UI work must preserve
   semantic design tokens, mobile, accessibility and light/dark behavior separately.

## Durable definitions and aggregate assessment contract

`DeploymentProvenanceRepository` extends the project-scoped repository with
immutable `source`, `canary`, `dependency`, `approval`, and `policy` registrations.
Registration identity is `(project, kind, key, version)` plus canonical definition
digest; replay is idempotent, changed content conflicts. Main migration 081 creates
registrations and assessments with append-only triggers and composite scope FKs.

- `POST /registrations`: `RegistrationInput(kind,key,version,name,definition)`;
  owner/admin plus membership; returns 201 `RegistrationRecord`.
- `GET /registrations`: member; bounded `limit`, `before`, `known_at`; returns
  `RegistrationPage(items,next_before)`.
- `POST /releases/{release_id}/assessments`: `EvaluationInput(registration_id,
  evaluated_at?,known_at?)`; immutable policy registration required; returns 201
  `AssessmentRecord`. Omitted knowledge time defaults to evaluation time.
- `GET /assessments`: member; optional `release_id`, `known_at`, `as_of` evaluation
  bound, bounded `limit`/`before`; returns `AssessmentPage(items,next_before)`.

Aggregate rows preserve policy identity/version/digest/source, manifest digest,
evaluation and knowledge times, input evidence IDs/digest and every target decision.
They are not collapsed to a service. Separate derived `ShadowPayload` receipts
reference aggregate/registration identities and include only same-target rule IDs.
Shadow provenance fields are all-or-none, with `known_at <= evaluated_at`.

Canary payloads add paired `definition_version`/`definition_digest` and
`runtime_versions` (up to 100): exact repository/service/full observed SHA and
`request_correlation == run_id`. Duplicated services are rejected. Policy matches
immutable definitions and checks required same-run service proofs. A passing
journey without definition/runtime proof cannot establish runtime acceptance.

Approval payloads represent exactly one configured/effective/used phase. Optional
`tenant_id`/`runtime_cohort` are paired; scoped effective/used facts require
`observed_commit_sha`, and `run_id` appears iff used is recorded. Human-readable
`tenant_name`/`runtime_cohort_name` and registered source names do not change scope
or trust. Unscoped facts do not establish tenant/runtime propagation.

Railway receipts retain only allowlisted normalized `reported_repository`,
`reported_ref`, `provider_created_at`, `provider_updated_at`,
`provider_status_updated_at`, existing status/binding/full-SHA and safe URL fields.
Raw `meta`, author/message, plans, logs and provider manifests are not retained.
Original provider timestamps remain separate from ingestion and collection time.
Credentials resolve only through exact project integration bindings: GitHub App
installations, or an injected Railway environment reference plus explicit token
kind. No global personal-token fallback exists.

The dashboard validates and pages aggregate assessments separately from target
evidence. `would_allow` is historical advisory policy output, never readiness or
deployment permission. Source labels preserve exact source and producer IDs.

## Verification evidence

`tests/test_deployment_plane_models.py` validates strict shapes/identity/URL boundaries.
`tests/test_deployment_plane_db.py` creates disposable local schemas, runs real
080/081 DDL and repository/API calls, then drops only those schemas. It refuses remote
DSNs; enable with `DEPLOYMENT_PLANE_TEST_DSN`. Tests cover parallel retries,
conflict/transition history, membership/IDOR, shadow-reference binding, timestamps,
pagination, config history, revoked tokens, disabled defaults and migration rollback.

No DB RLS is introduced: project safety is enforced in this repository and dedicated
auth layer, with composite FK integrity in SQL. Trusted server code and privileged
direct SQL remain a separate operator boundary. Retention cleanup is explicit and
unscheduled. Aggregate policy computation, provider ingestion, live readiness,
production canaries and UI are not implemented or verified by this foundation.
