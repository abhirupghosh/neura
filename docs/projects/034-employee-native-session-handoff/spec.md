---
doc_id: projects.034-employee-native-session-handoff
title: '034 — Employee Native Session Handoff'
section: projects
type: spec
doc_kind: project_spec
status: in-progress
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-07'
last_updated: '2026-10-13'
last_reviewed_at: '2026-10-07'
review_due_at: '2027-01-05'
review_cadence: 90d
human_summary: 'Continue actual colleague coding history in an independent native fork, or explicitly continue the same authorized hosted Devin session.'
machine_summary: 'Bounded version-one session wire contracts, provider allowlists, credential rejection, encrypted-state primitives, immutable provenance and detached exact-SHA worktree preparation; integrations remain parent-owned.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- employee-cli
- native-session-handoff
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/projects/034-employee-native-session-handoff/spec.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - assigned employee native-session handoff contract
  review_required_fields:
  - owners
  - related_docs
changelog:
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: 'Second review of PR #457: a finalize verdict is remembered only under the admission identity of the worker that reached it (migration 086_native_finalize_admission, returned in the failed finalize payload), never the reporting API''s header; the admission identity now covers every module of neura.sessions; the identity check runs at most every 5 minutes whatever its outcome, and refusals are dropped when the server names no identity. Inline uploads refuse Claude Workflow sidecars (object uploads only), and child metadata (GET /v2/{id}/children, MCP get) needs the child-session capability too. Only neura sessions continue restores sub-agent threads (--with-subagents, on by default through one constant), says how many it pulls first, leaves out any thread whose pull fails or that would pass 1 GiB together, and shows each restored thread''s own labels.'
  content_changed: true
  reviewers: []
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: 'Review of PR #457: a remembered server refusal is bound to the admission identity of the server that issued it (Neura-Session-Admission, a digest of its models, security and provider checks, stamped on every answer) and honored only while the server still answers with it, so a deploy, a rollback or an older server never leaves a stale verdict; a server without the header is never remembered; invalid_snapshot is no longer permanent; refusals live 24 hours (ledger rejections_version 2). Child-shaped rows (a declared parent, an INTERRUPTED TOOL CALLS gap, carried Claude Workflow sidecars) are offered only to clients that send Neura-Session-Features: child-sessions-1; others get client_upgrade_required before any audit row and never see them listed. The sub-agent nickname is carried only in Codex''s own nickname shape and shown quoted and attributed; agent_message counts as conversation only in a rollout that names a parent, and only when well formed. Continuing a Codex session restores the newest snapshot of each of its sub-agent threads (and theirs) into the same isolated home; a Claude Workflow run record''s scriptPath is pointed at the recipient workspace or removed.'
  content_changed: true
  reviewers: []
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Upload preflight and remembered refusals: every capture the server is not known to hold now passes the server''s own ProviderSessionCheck (capture.preflight_capture) before anything about it is sent, so a session finalize would refuse is a capture gap (<provider>: <code>, counted as skipped, no network call) instead of upload_failed; permanent server refusals (incomplete_snapshot, external_history, missing_dependency, unsafe_state, unsupported_schema, payload_too_large, invalid_snapshot) are remembered by exact fingerprint for 7 days in a separate, versioned ledger section, so an unchanged refused session is not uploaded again and never takes a capture slot; --rescan clears them. Codex tool calls without a recorded result are carried with an exact INTERRUPTED TOOL CALLS gap (Codex answers each with "aborted" on resume and fork); sub-agent and workflow sessions (Codex sub-agent rollouts with a server-derived parent in the new employee_session_lineage table, migration 085; Claude sub-agents and Workflow runs carried inside their parent) are uploaded but listed only inside their parent (GET /v2/{id}/children, MCP get, neura sessions show), never in discovery or text search (founder decision).'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Repeat backfills and watcher restarts no longer re-send POST /v2/uploads for every session on disk: the CLI keeps a private upload ledger (~/.neura/native-uploads/ledger.json, 0700/0600, never followed through a symlink) of server-confirmed capture fingerprints, scoped by API origin and a one-way token digest, that seeds the acknowledged set at startup; captures it does not know are checked in batches through the new owner-scoped, wire-2-only POST /v2/uploads/exists (up to 500 owner-bound snapshot IDs, one indexed query, sub-limit EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE 30/60 s) before any begin; an old server without the route falls back to begin silently. publish/backfill/sync gain --rescan and --no-ledger.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Adversarial review of PR #454: Codex skips an undecodable session_meta and promotes the next decodable one, so every session_meta (row 0 and copies) must now decode exactly as Codex 0.161 decodes SessionMetaLine, including dynamic_tools in Codex''s strict canonical-or-legacy schema (unsupported_schema otherwise); history_base is refused (external_history) in any session_meta; dynamic tools in the TUI''s own codex_tui namespace are refused (unsafe_state; codex_app, the desktop app''s namespace, stays carried), as are default-namespace names Codex registers after dynamic tools (exec, wait, tool_search, web_search; unsupported_schema). The launcher forces --no-daemon for resume and fork, so the embedded app server no longer depends on the -c override incidentally excluding the daemon.'
  content_changed: true
  reviewers: []
  related_pr: '454'
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Codex sessions that reference source-only state are carried and labelled instead of refused as missing_dependency (founder decision, the way Git LFS files are handled): session_meta dynamic_tools (DYNAMIC TOOLS label; Codex 0.161 re-registers them on fork and every call fails in the embedded TUI), attachment entries in past MCP tool results (ATTACHMENTS; the whole MCP result is opaque server output and is no longer walked for references) and compacted.mcp_resource_origins (MCP RESOURCES). Counts live in metadata.source_only_dependencies (wire 2 only, recomputed by client and server, unset otherwise so identities are unchanged). history_base stays refused, now with its own code external_history.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Adversarial review of PR #451: filter drivers are now enumerated, read back and populated from the new worktree itself (worktree add --no-checkout, then reset --hard there), so includeIf gitdir/gitdir/i drivers that only match linked worktrees are disabled; the empty driver name ([filter ""]) is disabled and counted; any filter.* key naming no driver refuses with unsafe_git_filters; Git 2.41+ also populates with GIT_ATTR_SOURCE set to the empty tree (raw checkout, new GIT ATTRIBUTES label); a failure after registration removes the worktree; continue prepares before its confirmation so the labels show first; the GIT FILTERS label mentions .lfsconfig.'
  content_changed: true
  reviewers: []
  related_pr: '451'
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'prepare_worktree no longer refuses a repository with configured Git filter drivers (Git LFS configures one on most machines, so nearly every recipient was refused with the misleading unsafe_state). Every filter driver Git can see is disabled for the checkout only (GIT_CONFIG_COUNT overrides: empty smudge/process/clean, required=false; GIT_LFS_SKIP_SMUDGE=1), read back before use; a Git that ignores the overrides refuses with unsafe_git_filters. Pull and continue label files checked out unfiltered (GIT FILTERS).'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Claude file-history and worktree paths outside the recorded cwd (auto-memory files under the provider home, /tmp, sibling repositories) no longer reject the whole session as unsafe_state. Admission counts distinct such paths by class into metadata.out_of_workspace_file_history (source_home, provider_home = auto-memory files under projects/<project>/memory/, other; wire 2 only, recomputed by client and server); malformed paths and non-finite numbers (1e400 included) still fail closed. Import rewrites the restored transcripts so rewind stays inside the recipient workspace and isolated home: in-workspace paths become relative, auto-memory paths are remapped under the isolated home, all others (every other provider-home file included) are dropped, every worktree key is removed, and every kept realParentDir is derived from the recipient target; a failed rewrite is unsupported_schema (or payload_too_large past the per-record cap) and removes the isolated home it created. Every surface shows a FILE HISTORY label.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: 'Adversarial-review fixes for the backfill-throughput change: concurrent completes of one artifact run a single verification (per-artifact lock, re-checked), at most 4 objects are verified at once per process with decrypt and hash on dedicated threads; begin parses and validates its manifest off the event loop; begin and complete get per-employee sub-limits (120 and 600 per 60 s); all publisher attempts of one snapshot share the 600 s throttle budget and throttle waits count against the finalize deadline; a resume within an hour of the 3-day ceiling starts a fresh upload; an unsafe native-root parent fails with its own code, unsafe_native_root_parent.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-11'
  author: claude
  change_type: updated
  summary: 'Backfill throughput: the employee-session routes get their own per-employee rate limit (EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE, default 1200/60 s) instead of the shared 100/60 s bucket, and every API 429 carries Retry-After; the CLI waits out rate limiting per call (Retry-After or jittered backoff, at most 60 s per wait, 180 s per call, 600 s per upload or pull) and never retries upload_quota_exceeded within a run; a watcher prints a rate-limited summary of upload-failure codes; a resumed pending upload never lives past 3 days after creation.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-11'
  author: claude
  change_type: updated
  summary: 'Production fix: object reads go through aiobotocore''s StreamingBody (every artifact complete had failed with a TypeError swallowed into 503 object_storage_unavailable); storage failures while verifying are logged with type and S3 code only; a retry of a pending snapshot resumes its upload instead of counting against the 16-upload cap; the CLI names the constant error code on upload_failed.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Round-two review fixes: the no-repository dedupe lookup requires a wire-2 server, stops at the session''s newest no-repository record and uploads past its page bound; key holds last at most 14 days past expiry, a resumed one gets a fresh TTL, and a hold the API key cannot unwrap is dropped; tool-grant summaries keep high-risk grants first and drop key-shaped names; zstandard is imported lazily; an over-long CODEX_HOME is a constant error.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Carried Claude skill/command tool grants are summarized into metadata.tool_grants (bounded, normalized, secret-looking patterns omitted), recomputed and required at both trust boundaries and labeled TOOL GRANTS on every surface; a no-repository capture whose exact native content an earlier Git-bound snapshot already holds is skipped as already_captured_with_repository, while grown history uploads as workspace none.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Compressed Codex rollouts (`.jsonl.zst`, written after 7 cold days) are discovered and captured as their decompressed JSONL under the canonical `.jsonl` path (bounded streaming zstd, zip-bomb ratio and size caps, plain sibling wins, identity unchanged by compression); `zstandard==0.25.0` added to the app and the employee CLI lock. Codex launches only through a generated recipient-policy launcher at `<CODEX_HOME>/bin/codex`; a fork records recipient settings at creation, so later resumes of the fork keep them (verified against openai/codex rust-v0.161.0).'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Wire negotiation (Neura-Session-Wire) keeps pre-version-two CLIs on records they parse; startup readiness signal for the finalize root key and object storage; uploads released for a worker key problem are kept and resumable.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Founder decisions: sessions without a usable Git repository upload with workspace none and continue in an empty private scratch directory labeled NO REPOSITORY STATE; Claude permission modes (and skill tool grants) are carried as recorded, bound into metadata and shown before launch; Codex policy records (turn_context, thread_settings_applied, world_state) and newer record kinds are carried and overridden at launch by explicit recipient policy flags (verified against openai/codex rust-v0.161.0); paginated Codex history admitted; subagent rollouts admitted with their inherited prefix; symlinked recorded cwds resolved for Git probes.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Finalize streams each object once through the shared ProviderSessionCheck (no second whole-file pass); one 16 MiB per-record constant for capture, client and server; finalize peak 8 MiB above baseline for a 62 MiB artifact. Review fixes: finalize claim fencing token, claim extends expiry, wrong worker key releases instead of failing, released fully verified uploads resume, download presign bound to a recent audited pull, 16 live uploads per owner, Claude file-history/worktree paths contained to source_cwd, newest recorded Claude version bound.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Server hardening: streaming in-memory finalize (no plaintext on disk), asynchronous finalize via the arq worker with client polling, abandoned/orphan object cleanup jobs, R2 lifecycle backstop caveat, migration 084.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Claude multi-file sessions (subagents, tool-results) end to end; unknown record tags carried with known-dangerous ones rejected; exact version pins replaced by recipient floors plus source major.minor; streaming record-by-record validation with a 16 MiB per-record cap.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: 'Backfill unblock: caps 2048 files / 64 MiB / 512 MiB, version-two object transport with client-side envelope encryption, Codex unknown turn_context keys accepted, content secret scanning removed.'
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-07'
  author: devin
  change_type: created
  summary: Define native-session wire contracts, safe artifact admission and local preparation boundaries.
  content_changed: true
  reviewers: []
  related_pr: null
---

# 034 — Employee Native Session Handoff

## Resolving a transcript link

`neura sessions resolve https://neura.abhirupghosh.com/transcripts/<telemetry-session-uuid>`
uses the recipient's personal token to read transcript metadata, then lists native
snapshots matching the exact owner, provider and provider session ID. It returns
metadata only: the transcript UUID is not assumed to be a native snapshot UUID.
Select a returned record's `id` for `sessions show`, `pull` or `continue`.

Resolution reports matching metadata, including completeness; it does not validate or
download native bytes. Pull/continuation validation still rejects incomplete native state.

`pull` and `continue` also accept a transcript URL when exactly one snapshot
matches. Multiple matches require explicit snapshot selection; no match requires
safe native-state backfill by the owner, never digest/transcript replay. Only the
official HTTPS transcript origin is accepted, with no credentials, query or fragment.
The CLI never fetches the supplied URL or sends the personal token to its host.

## Resolving a provider session ID or transcript path

`resolve`, `show`, `pull` and `continue` also accept a provider session ID (the
Claude/Codex transcript UUID, matched against `metadata.external_session_id`) or a
native transcript path (`~/.claude/projects/<project>/<uuid>.jsonl`, Codex
`rollout-<ts>-<uuid>.jsonl`; the path is never read, only its file name). A value
that is a server session ID is used as one first; a 404 falls back to the
external-ID lookup over the listed sessions. When several records match (re-uploads
of one native session), `resolve` prints them all and `show`/`pull`/`continue`
refuse and list each record's server UUID, owner, source host and `captured_at` on
stderr to choose from. "No session has this server ID" (404) and "Neura refused
access" (403) are reported separately; neither means the session is hidden from you.

## Personal token discovery

The CLI reads `NEURA_API_TOKEN`, else `~/.config/neura/api-token`, which must be a
regular file you own with no group/other access (mode 600; symlinks are refused).
The missing-token error names both places. The workbench MCP provisioning in
agent-skills (`scripts/provision.md` §3) stores the same kind of personal bearer as
`NEURA_BEARER` in `~/.neura/neura.env`; the CLI does not read that file or name.
Export `NEURA_API_TOKEN="$NEURA_BEARER"` or write the token to
`~/.config/neura/api-token` to use it here.

Skill sync and machine provisioning are separate. Check the managed executable at
`~/.local/share/code-telemetry/neura-cli/bin/neura` if it is absent from PATH; install
the approved hash-pinned offline bundle only on a separate explicit install request.

## Problem

Telemetry text and summary prompts do not preserve native session history. Employees need
actual provider continuation without inheriting a colleague’s credentials, permissions,
machine configuration or dirty workspace files. Telemetry parsers are not proof of resumability.
One founder-decided exception (2026-10-10): a resumed **Claude** session may run with the
permission mode the source recorded (see *Permission and policy state*); every surface shows
that mode before launch.

## Goal

Every verified **active** Neura employee can pull another employee’s validated session and
deliberately continue with their **own provider account** on macOS/Linux: an independent
native-history fork for Claude Code, Codex CLI or Grok Build, or explicitly labeled
**SAME-HOSTED-SESSION** continuation for Devin using recipient authorization.

## Non-goals

- Summaries/new prompts pretending to be forks, cross-provider conversion, Windows or auto-launch.
- Arbitrary remote cloning; source credentials, auth files, hooks, MCP/policy configuration,
  file-history/workspace backups or dirty-file synchronization.
- Live shared takeover except explicitly labeled Devin mode; overwriting recipient files/checkouts.
- New context/memory products. The CLI includes sessions **and existing context, memory,
  claims and evidence through the existing workbench MCP**.
- Real provider operations, infrastructure provisioning, deployment or production-session reads
  during this implementation/verification.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| API | Shared version-one wire contracts, artifact-free list metadata | `src/neura/sessions/models.py` |
| Backend | Bounded integrity/schema/security admission and authenticated encryption primitives | `src/neura/sessions/security.py` |
| Frontend | No frontend change here; CLI warning and local confirmation belong to integration | Parent CLI workstream |
| Data | Immutable snapshots in **main app Postgres**, raw-SQL `BaseRepository`, Alembic migrations; never telemetry DB | Parent repository/migration workstream |
| Ops | Dedicated Infisical `SESSION_STATE_ENCRYPTION_KEY`; fail closed | Parent service/deployment integration |
| Local | New detached exact-SHA worktree from existing caller-supplied repository | `src/neura/sessions/workspace.py` |

The implementation registers employee REST routes and workbench MCP tools, encrypts immutable
snapshots, audits cross-employee pulls, captures local native state automatically, restores exact
Git state, and prepares provider-specific continuation. Launch remains an explicit local action;
the server and MCP tools never execute a provider.

### Complete wire contracts

Models forbid extra fields, hide validation inputs in error text and are frozen. Tuple fields
serialize as JSON arrays. `LaunchPlan.env` remains a dictionary: do not mutate plans; revalidate
at execution. Artifact bytes are hidden from representations, but present in explicit snapshot
exports. Never log snapshots or raw Pydantic `.errors()`; use safe `SnapshotError` boundaries.

| Model | Exact fields |
|---|---|
| `NativeArtifact` | `path: str`, `data_base64: str`, `sha256: lower-case 64-hex str` |
| `GitBinding` | `repo_url: str`, `commit_sha: lower-case exact 40/64-hex str`, `branch: str\|null = null`, `dirty: bool`, `source_cwd: str` |
| `NoWorkspace` | `kind: "none"`, `reason: cwd_missing\|not_a_repository\|no_commits`, `source_cwd: str` |
| `ToolGrants` | `tools: str[]` (1–16, sorted, distinct, normalized), `truncated: bool` |
| `OutOfWorkspaceFileHistory` | `source_home: str` (normalized absolute provider home, not `/`), `provider_home: int`, `other: int` (strict, 0–10000 distinct paths each, a count at the cap meaning "at least"; together at least 1) |
| `SourceOnlyDependencies` | `dynamic_tools: int`, `mcp_attachments: int`, `mcp_resource_origins: int` (strict, 0–10000 each, a count at the cap meaning "at least"; together at least 1) |
| `SnapshotMetadata` | `provider: claude\|codex\|grok\|devin`, `external_session_id: str`, `provider_version: str`, `captured_at: aware UTC datetime`, `git: GitBinding\|null = null`, `workspace: NoWorkspace` (omitted when unset), `permission_mode: str` (Claude only, omitted when unset), `tool_grants: ToolGrants` (Claude only, omitted when unset), `out_of_workspace_file_history: OutOfWorkspaceFileHistory` (Claude only, omitted when unset), `source_only_dependencies: SourceOnlyDependencies` (Codex only, omitted when unset), `complete: bool`, `gaps: str[] = []`, `schema_version: 1 = 1`, `source_hostname: str`, `source_active: bool` |
| `SessionSnapshot` | All `SnapshotMetadata` fields plus required `artifacts: NativeArtifact[]` |
| `SessionRecord` | `id: UUID`, `owner_user_id: opaque Neura user ID`, `snapshot_id: lower-case 64-hex str`, `metadata: SnapshotMetadata`, `created_at: aware UTC datetime` |
| `LaunchPlan` | `argv: str[]`, `cwd: str`, `env: object = {}`, `mode: fork\|same_hosted`, `warnings: nonempty str[]`, `source_session_id: str` |

A native (Claude/Codex/Grok) snapshot has exactly one of `git` or `workspace`; Devin has
neither requirement. `workspace`, `permission_mode`, `tool_grants`, `out_of_workspace_file_history` and `source_only_dependencies` are omitted from every
dump when unset, so snapshot identities stored before they existed are unchanged (pinned by a golden test).
Older CLIs reject records that carry them (`extra="forbid"`, Git required), so the server
never sends them to a client that did not negotiate wire 2 (see *Wire negotiation*). A recorded cwd (`git.source_cwd` or
`workspace.source_cwd`) is absolute, never `/`, and has no `.`/`..` segment, since Claude path
containment is measured from it. Flags are strict JSON booleans. Timestamps require zero
UTC offset; naive/local timestamps fail. Session IDs are ASCII letters/digits/`_`/`-`, at most
128 characters. Repository identities accept credential-free HTTPS, `ssh://git@host/path` or
`git@host:path`, normalize host case and `.git`, and preserve path case. Passwords, HTTPS
userinfo, queries/fragments, local/file URLs, ports and traversal fail; no remote is fetched.

Employee actor/owner IDs follow `users.id` (`VARCHAR(36)`): 1–36 ASCII letters/digits/`_`/`-`,
preserved exactly, including case. UUID-shaped legacy IDs remain valid; Better Auth IDs must
not be parsed or normalized as UUIDs. Authenticated actor matching, active/non-agent checks,
and employee-domain verification apply unchanged. Native record IDs and cursor IDs remain UUIDs.

Migration `082_merge_sessions_plane` joins the independently merged native-session and
deployment-provenance branches, restoring one main-DB `head` without additional schema changes.
Migration `083_native_session_objects` (single parent `082_merge_sessions_plane`) adds the
version-two object transport described below.
Migration `084_native_session_finalize` (single parent `083_native_session_objects`) adds
the asynchronous finalize states (`finalizing`, `failed`), the claim timestamp and a
constant-code `finalize_error` to the mutable uploads table only.

### Version-two object transport (2026-10-10)

Measured on three employee machines, `neura sessions backfill` uploaded 0 of ~2,000 sessions
(payload_too_large ~570, secret_detected ~325, unsupported_schema ~250). Claude p95 is 382 files
/ 150 MiB (max file p95 19.5 MiB); Codex rollout p99 is 10.9 MiB. Inline base64 inside one 6 MiB
JSON body cannot carry that, so large native bytes moved to object storage.

| Model | Exact fields |
|---|---|
| `ArtifactRef` | `path: str`, `sha256: lower-case 64-hex str`, `size_bytes: int 0..64 MiB` |
| `SnapshotManifest` | All `SnapshotMetadata` fields plus `artifacts: ArtifactRef[]` (at most 2048) |

Flow, all under the same verified-employee personal-token authorization:

1. `POST /api/employee/sessions/v2/uploads` with a manifest (no bytes). The server validates
   bounds, paths and metadata, computes the owner-bound identity, and returns either
   `{"status":"exists","record":...}` (dedup, no bytes move) or a pending upload: random v4
   `upload_id`, the per-snapshot data key, and per-artifact exact ciphertext sizes.
2. Per artifact: `.../v2/uploads/<id>/artifacts/<i>/presign` returns a 5-minute presigned PUT
   whose signature covers the exact `Content-Length`; the CLI streams client-side ciphertext
   from its private spool file; `.../complete` makes the server stream the object back,
   decrypt and verify length and plaintext SHA-256. Mismatched objects are deleted.
   Concurrent completes of one artifact run one verification (the others wait on a
   per-artifact lock, then re-read the upload and find it verified); an already verified
   artifact is answered without reading storage. Each API process verifies at most 4
   objects at once, with the decrypt and hash on 2 dedicated threads, never on the event
   loop. `begin` likewise parses (up to 4 MiB) and validates its manifest (up to 2048
   artifacts) on worker threads, two at a time.
3. `POST .../v2/uploads/<id>/finalize` is an idempotent claim: it returns `202
   {"status":"finalizing"}` and enqueues the `process_native_session_finalize` arq job, or
   `200` with the outcome (`finalized` + record, or `failed` + constant code). `GET` on the
   same path polls. The job streams each object back, decrypts and re-verifies it,
   re-runs full content/provider validation **in memory** (see *Finalize* below), then
   appends the immutable record and its `upload` audit row in one transaction. Repeated
   requests while a claim is fresh (30 minutes, the job timeout) never start a second
   job; a stale claim is re-claimed. Each claim's `finalize_requested_at` is a fencing
   token carried by its job: every job write (release, fail, finalize) is bound to it, so
   a job that outlived its lease cannot touch a newer claim. A claim also extends the
   upload's expiry to at least the lease. Content verdicts are recorded as `failed` (and
   the upload expired so cleanup reclaims it); storage or worker-configuration trouble
   (including a worker whose root key cannot unwrap the server-wrapped data key)
   releases the claim back to `pending` with `retry_code`, and the client asks again.
   A release for a worker key problem (`encryption_unavailable`) is a key hold: cleanup
   keeps the upload, and the owner can resume it past expiry, for up to 14 days after
   expiry (then it is an ordinary abandoned upload). A resumed key-held upload gets a fresh
   24 h TTL. Before resuming one, the API checks that its own root key unwraps the data key;
   if not (the keys were aligned to the worker's value), no key ever will, so the hold is
   dropped (expired, reclaimable) and a fresh upload starts.
   The CLI polls with backoff (1 s doubling to 15 s) until a deadline of
   300 s + 1 s per MiB (512 MiB is about 13.5 minutes), at most 3 requests; on
   `finalize_timeout` the next run's `v2/uploads` returns `{"status":"finalizing"}` for
   the in-flight (or released, fully verified) upload of the same snapshot, so the client
   resumes with a finalize request instead of re-uploading. A retry of a snapshot whose
   upload is still `pending` (not every artifact verified) resumes that upload: the same
   `upload_id`, the data key unwrapped from its stored wrapped key, the same per-artifact
   entries and a refreshed 24 h TTL (never past 3 days after the upload was created, so
   an upload that is resumed forever and never completes still expires and frees its slot;
   one within an hour of that ceiling is expired to cleanup instead and a fresh upload is
   started), so the client re-uploads and completes it. Only an
   upload of the same owner, snapshot and artifact manifest (same order) is resumed, under
   the owner's advisory lock; if the API's root key cannot unwrap the stored key, that
   upload is expired to cleanup and a fresh one starts. One owner holds at most 16
   live (pending or finalizing) uploads; a resume never counts against that cap, and a
   new snapshot past it returns 429 `upload_quota_exceeded`. `SESSION_FINALIZE_ASYNC=false` finishes finalize inside the request.
   A storage failure while verifying an artifact is logged as
   `native_session.artifact_verify_failed` (finalize reads: `native_session.finalize_object_read_failed`)
   with only the exception type and S3 error code. The CLI's `upload_failed` line names
   the constant error code, the server's when it sent one (for example
   `upload_failed (object_storage_unavailable)`). A watcher prints no per-session lines;
   instead it prints `upload_failed summary: <code>=<count> ...` to stderr, counts by
   constant code only, at most once every 5 minutes (counts accumulate in between) and at
   most 8 codes (the rest folded into `other`).

**Rate limits.** Every `/api/employee/sessions` route (v1 and v2: upload, list, show,
resolve paging, pull, prepare, download) spends a per-employee bucket of its own,
`EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE` (default 1200 per 60 s), not the shared 100/60 s
API bucket the same personal token spends on telemetry uploads. A version-two upload is
2N + 3 calls or more (N artifacts, plus finalize polls) and a backfill publishes sessions
back to back, so the shared bucket throttled about 40% of a production backfill. Its 429
says `{"detail": {"code": "rate_limited", ...}}` and, like every API limiter's 429, carries
`Retry-After` (whole seconds until the caller's sliding window frees a slot). The CLI treats
a 429 that is not `upload_quota_exceeded` as "repeat this exact call later" (the limiter
refuses before any handler runs): each wait honors `Retry-After` (at least 1 s, plus up to
1 s of jitter) or backs off exponentially with jitter, no wait exceeds 60 s, a call stops
before its waits pass 180 s and an upload or pull before all of its waits pass 600 s. After
that the session fails for this run (a watcher retries it next poll) and is not retried
again inside the run. The 600 s spans every attempt the publisher makes for one snapshot
(it repeats transient failures up to 3 times), and finalize's throttled waits also count
against its deadline: a throttled wait or poll that would pass it ends in
`finalize_timeout`. `upload_quota_exceeded` is never retried within a run: only finished
or expired uploads free a slot. Inside that bucket the two costly upload calls also spend
smaller per-employee buckets: `POST .../v2/uploads` (once per session)
`EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE` (default 120 per 60 s) and
`.../artifacts/<i>/complete` (once per artifact, streams and verifies the object)
`EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE` (default 600 per 60 s), with the same
429 shape. The batch existence check `POST .../v2/uploads/exists` spends
`EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE` (default 30 per 60 s; see *Upload ledger
and batch existence check*).
4. `POST .../v2/<record>/pull` is the audited pull: inline rows return the snapshot as before;
   object rows return the manifest and data key. `.../v2/<record>/artifacts/<i>/download`
   returns a 5-minute presigned GET, only to an actor with their own audited `pull` of
   that record in the last hour (so every ciphertext download is covered by a recent
   audit row); the CLI decrypts into a private spool, verifies every
   hash, validates, restores into the new isolated provider home, then deletes the spool.

Objects are keyed `employee-sessions/<owner>/<upload-uuid>/<index>`: disjoint per owner,
unguessable, no native path in the key. Pending uploads are owner-only (another employee's
upload ID is indistinguishable from a missing one) and expire after 24 hours. Presigned URLs
appear only in authorized response bodies and are never logged or printed by the CLI; the
object HTTP client never carries the Neura token, follows no redirects and ignores proxies.

**Encryption at rest.** Version one stores Fernet ciphertext of the whole snapshot in Postgres
under `SESSION_STATE_ENCRYPTION_KEY`. Version two keeps that key as the root: the server mints
a random 32-byte data key per upload and stores only its Fernet-wrapped form in Postgres. The
CLI encrypts each artifact before upload with AES-256-GCM in 1 MiB chunks (STREAM
construction: HKDF-SHA256 per-artifact subkey bound to upload ID, index and path; nonce is a
random 7-byte prefix plus chunk counter plus final flag), so object storage only ever holds
ciphertext and chunks cannot be reordered, truncated, extended or swapped between artifacts.
Reading plaintext needs the bucket object AND the database row AND the Infisical root key.
The data key travels over TLS only to the uploading owner and to verified employees on an
audited pull, the same people already authorized to read the plaintext. Missing or invalid
root key still fails closed.

**Wire compatibility.** Version one stays: `POST /snapshots` (inline, 6 MiB body) and
`POST /<id>/pull` keep working for inline rows, so already-deployed CLIs keep uploading small
sessions and pulling inline snapshots. A version-one pull of an object-stored snapshot fails
explicitly with HTTP 409 `transport_upgrade_required` and writes no audit row; it never
returns a partial snapshot. The new CLI always uploads through version two (one code path) and
always pulls through `/v2/<id>/pull`, which serves both row kinds. Devin metadata-only
snapshots stay on the inline path. The MCP `publish_native_snapshot`/`pull_native_session`
tools remain inline (version one). Deploy the server before shipping the new CLI.

**Wire negotiation (2026-10-10).** The CLI built before version two (`25a76608`,
installed on employee machines) forbids unknown fields and requires a Git binding, so
it cannot parse `workspace`, `permission_mode`, `tool_grants`, `out_of_workspace_file_history` or `source_only_dependencies`. The new CLI and its workbench MCP
bridge send `Neura-Session-Wire: 2` on every request; a request without it is wire 1.
For wire 1, the server lists only inline records with none of the wire-2 metadata
fields (`neura.sessions.wire.WIRE2_METADATA_FIELDS`, filtered in SQL so pages and
cursors stay exact) and answers a by-ID read, pull or prepare of anything else with
409 `client_upgrade_required` (wire-2 fields) or `transport_upgrade_required`
(object rows), before any audit row; it never sends a stripped record, which would
hide state the recipient inherits. MCP results for wire 1 carry no `labels`. Every
employee-session REST response carries `Neura-Session-Wire: 2`, so the new CLI turns
an old server's unstamped `/v2` 404 into `server_upgrade_required` instead of "not
found"; the backfill dedupe lookup (a metadata list before a no-repository upload)
also requires the stamp on its success response and reports `server_upgrade_required`
without it, since such a server cannot take that upload anyway. Release order and rollback: `docs/runbooks/native-session-v2-release.md`.

Neither side holds a whole snapshot (or a whole artifact) in memory: capture spools native
files to a private local directory in 1 MiB chunks, validation parses one record at a time,
uploads and downloads stream 1 MiB chunks, and the server decrypts, hashes and validates
streams chunk by chunk.

**Finalize (server, no plaintext on disk).** One streaming pass per object, in memory
(`sessions/streaming.py`): each ciphertext object is streamed from R2 exactly once,
decrypted chunk by chunk (authenticated AES-256-GCM, fails closed), and handed to the
canonical `validate_manifest` entry point with the streaming `ProviderSessionCheck`
(security admission plus provider depth, the same checker the CLI runs at capture and
before upload). `validate_manifest` hashes and length-checks every chunk and feeds it
to the checker, which validates JSONL record by record and keeps only per-session state
(Claude lineage, pending tool calls, Codex first-row `session_meta`, Grok counts); the
decryptor also verifies length and plaintext SHA-256 at the end of each object. The
object view refuses whole-file reads. A single record (JSONL line or whole `.json`
document) over **16 MiB** (`security.MAX_RECORD_BYTES`, one constant shared by capture,
client validation and finalize) is refused as `payload_too_large` before it is buffered.
Peak is one ciphertext piece, one decrypted chunk and one record: measured on a
synthetic Claude transcript, finalize peak RSS above baseline is 8 MiB for both a 48 MiB
and a 62 MiB artifact (tracemalloc peak 6.9 / 7.5 MiB), down from 99 / 127 MiB with the
earlier two-pass design over the streaming validators and 208 / 272 MiB with the
whole-file validators. Two finalizes run per process.

Object storage failures (including mid-object) are reported as storage errors (never as
a content verdict), so a transient outage never marks an upload `failed`.

**Object lifecycle.** Pending uploads expire after 24 hours. Worker jobs (see
`docs/runbooks/native-session-object-cleanup.md`) reclaim objects nobody will read:
hourly, uploads expired more than 1 hour ago (longer than any presigned PUT) and
referenced by no snapshot (abandoned, failed finalize, or a finalize that lost the
duplicate-snapshot race) are taken with `FOR UPDATE SKIP LOCKED`, their exact upload
prefix is listed and deleted, then the row; daily, objects older than 7 days whose upload
ID has neither an upload row nor a snapshot reference are deleted, resuming from a Redis
cursor. Only keys matching the exact `employee-sessions/<owner>/<uuid>/<NNNN>` grammar are
ever deleted. Snapshot rows are immutable and cannot be deleted (trigger), so there is no
snapshot-deletion path whose objects could leak; if retention is ever introduced, its
upload rows become unreferenced and the same jobs reclaim the objects. An R2 lifecycle
rule is a backstop only with care: pending and finalized objects share the prefix and R2
rules filter by prefix and age only, so an age-based expiration on `employee-sessions/`
would delete finalized snapshots. The safe rule today is aborting incomplete multipart
uploads after 1 day; an expiry backstop needs a separate pending prefix first. No rule is
applied to any bucket by this project.

`external_session_id`/`source_session_id` identifies the **logical provider conversation**.
`snapshot_id` is SHA-256 of sorted canonical JSON metadata plus a sorted `{path, sha256}`
artifact manifest. File hashes bind the unchanged native bytes. Different capture timestamps
or provenance yield different immutable snapshot identities. Server assigns record/owner IDs,
never trusts upload ownership, and appends captures without rewriting source snapshots.

### Upload ledger and batch existence check (2026-10-12)

Before this, the CLI's memory of which captures the server already holds (the
acknowledged fingerprint set and the watch-mode signature cache in `capture.py`) lived
only in the process. Every `backfill` run and every restart of `sync --watch` (the
code-telemetry daemon restarts it) sent `POST /v2/uploads` for every native session on
disk, about 1000 per machine, only to hear `exists`, paced by the 120/60 s `begin`
sub-limit to about 2 a second.

**Ledger.** `~/.neura/native-uploads/ledger.json` (`src/neura/sessions/ledger.py`), the
CLI's existing private state root next to `native-imports` and `native-scratch`. An
entry is written only after the server confirmed a capture (finalized, `exists` from
`begin`, a batch existence answer, or `already_captured_with_repository`) and holds the
capture fingerprint (`capture_fingerprint`: SHA-256 of the metadata and the sorted
`(path, sha256)` artifact list, without `captured_at`/`source_active`, the same key the
in-memory set uses), the owner-bound snapshot ID when known, provider, external session
ID and a timestamp; never native content, paths or secrets. Entries are grouped by
scope: API origin plus the first 128 bits of a domain-separated SHA-256 of the personal
token (one-way, never a credential), so another server or account never inherits them;
the scope also keeps the caller's owner user ID once learned. At startup the scope's
fingerprints seed the acknowledged set: an unchanged session is captured locally (to
compute its fingerprint) and skipped with no request; any change to native bytes or
bound metadata is a new fingerprint and is checked again. Not covered: the ledger has
no server epoch, so a server that loses records under the same origin is detected only
by `--rescan`; and since the fingerprint ignores `source_active`, a capture uploaded
while active is not uploaded again once settled (the same as the in-memory set). Bounds: the newest 4 entries
per session, 20,000 entries and 8 scopes per file, 16 MiB read cap. Writes are
debounced (64 entries or 15 s, plus the end of every poll), atomic (exclusive 0600
temp file, fsync, rename, directory fsync) under an advisory lock, and carry only the
confirmations this process made since its last write, merged into what the file holds
then (entries read at startup only seed the process, so a file deleted under a running
watcher is not restored from its memory). A failed write is retried with backoff (15 s
doubling to 5 minutes) and logged once per streak. The directory is created 0700 and must be owned by the
user and private (its parent not group/world writable); neither is ever opened through
a symlink. A file that is missing, malformed, oversized, a symlink, not the user's or
group/world accessible is ignored and replaced on the next write; an unusable directory
means no ledger for the run (`ledger_unavailable` on stderr). Every failure mode means
more checks with the server, never a skipped capture. `--rescan` clears this scope's
entries on disk when it starts (the owner ID is kept) and writes back only what the
server confirms during the run, so a rescan that stops part-way leaves no unchecked
claim; `--no-ledger` neither reads nor writes.

**Batch existence check.** `POST /api/employee/sessions/v2/uploads/exists`, body
`{"snapshot_ids": [...]}` (0 to `MAX_EXISTENCE_CHECK_IDS` = 500 distinct lower-case
64-hex owner-bound IDs, 64 KiB body cap), answers `{"owner_user_id": <caller>,
"existing": [<the subset the caller holds as records, in request order>]}` with one
query on the `(owner_user_id, snapshot_id)` unique index. It requires the verified
personal employee token like every route here, is wire 2 only (no
`Neura-Session-Wire: 2` is `409 client_upgrade_required`), writes nothing and audits
nothing, and spends its own sub-limit `EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE`
(default 30 per 60 s, 15,000 IDs a minute) inside the session bucket. IDs are
owner-bound, so another employee's records are never matched and the answer is always
a subset of the question. An empty list only returns the caller's user ID, which the
CLI needs to compute owner-bound IDs (it is then kept in the ledger scope).

Until one poll has had an answer (a backfill run, a watcher's start), a capture the
ledger does not know is deferred (its spool deleted) and checked in a batch; held ones
are acknowledged and recorded, the rest are captured again and uploaded through
`begin` (a failure of that second capture counts as a failed upload, so a one-shot run
exits non-zero). Batches start at 32 and double while at least half of a batch already
exists; under a quarter held overall stops the checking, so a machine whose sessions
are genuinely new re-reads at most 32 of them before uploading directly; later watcher
polls go straight to `begin` (they only see sessions that changed). A failure of the
check uploads that poll's captures through `begin`, silently: an old server's unstamped
404 (`server_upgrade_required`) or an unexpected owner ID ends the checking for the
process, any other failure (offline, throttled, 5xx) pauses it until the next poll. Measured on
a synthetic store of 40 already-uploaded sessions
(`tests/test_native_session_upload_ledger.py`): before, 40 `begin` calls per run; with
the ledger, 0 requests; with the ledger lost, 0 `begin` and 3 existence calls.

### Upload preflight and remembered refusals (2026-10-12)

Measured on one machine: about 155 of every 1000 captures per backfill run ended as
`upload_failed (incomplete_snapshot)` and 25 to 30 as `upload_failed (external_history)`.
The client already ran the provider check before `begin` (in `_upload_objects`), but only
after a capture had been deferred, named in an existence check and captured again, and it
reported the refusal as a failed upload; nothing remembered it, so every run repeated the
work and a one-shot run always exited non-zero. On that machine's Codex store (6,876
rollouts), 1,020 are multi-agent v2 sub-agent threads, 142 sub-agent rollouts have a
single conversation message (the `incomplete_snapshot` bulk) and only 4 root sessions
have a tool call without its output; of the 300 newest rollouts, 41 are v2 sub-agent
threads, including all 5 `external_history` refusals.

**Preflight.** Every capture the server is not known to hold (not in the acknowledged set,
not a remembered refusal) passes `capture.preflight_capture` before anything about it is
sent: the server's own `ProviderSessionCheck`, as `providers.CaptureSessionCheck`, over
the spool in one streaming pass, completed with the declarations capture makes (the same
`_declared` helper builds them in both). A refusal is a capture gap (`<provider>: <code>`,
counted as skipped, never offered, never deferred, no request), with the exact code the
server's finalize would record. The server check stays authoritative and unchanged in
strength. Cost, measured on this machine's largest sessions: an unchanged session the
ledger skips pays nothing (the check runs only after the fingerprint is known to be new);
for a new upload the preflight pass costs about one capture (105% of capture time for
Codex), and the client's own pre-`begin` validation dropped from two passes (security,
then provider) to one, because the provider check already includes the security
admission: total client time for a new upload rose about 14% for Codex (5 sessions, 27
to 52 MiB: 6.61 s to 7.55 s) and 4% for Claude (3 sessions, 41 to 473 MiB). Running the
check inside capture's own pass instead was measured too and rejected: it made every
capture 25 to 45% slower for Codex, including the unchanged sessions a repeat run only
fingerprints. A refused session now costs one capture plus the check instead of
two captures, an existence check and two validation passes.

**Interrupted Codex tool calls.** openai/codex rust-v0.161.0 persists a tool call when
the model emits it and its output only when the tool finishes, so a killed process or an
interrupt slower than the 100 ms drain (`core/src/tasks/mod.rs`
`GRACEFULL_INTERRUPTION_TIMEOUT_MS`) leaves a call without an output. Resume and fork
replay the rollout unchanged and, before every model request, insert an `aborted` output
after each call that has none, wherever it is in the history, and drop outputs whose call
never appears (`core/src/context_manager/normalize.rs` `ensure_call_outputs_present`,
`remove_orphan_outputs`; `history.rs` `normalize_history`). Such a session is therefore
carried, labelled: the rollout bytes are unchanged and `gaps` carries exactly
`models.interrupted_tool_calls_gap(n)` (`INTERRUPTED TOOL CALLS: ...`, shown among the
handoff labels). The provider check recomputes the count: undeclared it keeps the
earlier `incomplete_snapshot`, a wrong count or a label without such calls is
`unsupported_schema`. `gaps` already exists on wire 2, so there is no new field, no wire
bump and no identity change for any other session; older CLIs still refuse such a
session before upload, and an older CLI is never offered one (see *Older clients*
below). An output without its call (or a second output for one call) stays refused.
The label says only that no output was recorded when the snapshot was captured (the
call may have stopped or may still have been running), and the import shows the
active-source warning for such a session as well. The client does not label a
session it captured while active (`source_active`, written in the last five minutes):
its call is most likely still running, so the preflight refuses it as a transient
`incomplete_snapshot` gap (never remembered) and it uploads, labelled, once it has been
quiet for five minutes. That rule is client only; the server's verdict does not depend
on `source_active`, which the fingerprint ignores. A local read failure of the spool
during the preflight is not a verdict: the capture is offered undeclared and the
upload's own validation counts a persistent failure as a failed upload.

**Child sessions (founder decision, 2026-10-12).** Sub-agent and workflow sessions are
uploaded, but shown only inside their parent session, never on their own in discovery
or text search; the parent's detail lists them. Kinds are the telemetry session
graph's (`neura.telemetry.chat_network.SessionKind`: `spawned_subagent`,
`workflow_run`, `workflow_agent`; a test pins `models.CHILD_KINDS` to it).

- *Codex.* Every sub-agent is its own rollout whose `session_meta.source` is a
  `SubAgent` naming its parent (`thread_spawn.parent_thread_id`, else
  `parent_thread_id`, as telemetry resolves Codex parents). On this machine all 1,403
  sub-agent rollouts name one: 1,020 `thread_spawn` children (multi-agent v2), 350
  `guardian`, 33 `review`. Each uploads as its own snapshot declaring
  `metadata.parent_session` (`session_id`, `kind`, `role`, `depth`; wire 2, listed in
  `WIRE2_METADATA_FIELDS`). `role` is sender-written text shown to recipients, so it
  is carried only in Codex's own nickname shape (`models.SUBAGENT_ROLE_PATTERN`: a
  name, optionally with Codex's reuse suffix such as `Newton the 2nd`, from
  `core/src/agent/registry.rs` `format_agent_nickname`; all 1,403 local nicknames
  match) and is otherwise unset; the label shows it quoted and attributed
  (`source-recorded nickname: "..."`). The provider
  check recomputes it from row 0 and requires exactly the declared value; an
  undeclared one (older CLIs) is admitted. The server never trusts the declaration
  for visibility: it derives the parent from the stored bytes itself (finalize's
  validation pass, or row 0 of an inline body) and records it in
  `employee_session_lineage` (migration `085_native_session_lineage`, insert-only,
  immutable, a NULL parent marking a checked root). Discovery excludes every snapshot
  with a parent lineage row (and, redundantly, any with a declared parent). Children
  are matched to a parent at read time by (owner, Codex, parent external session ID),
  newest snapshot per child, so a child stored first appears once its parent exists,
  and another employee's child never joins my parent. Codex counts
  `response_item/agent_message` (`ResponseItem::AgentMessage`, an API message the
  model sees on resume) as conversation in a rollout that names a parent, and only
  when its content is well formed (`input_text` with text, or `encrypted_content`), so
  a child whose task arrived from its parent is not refused as incomplete while a root
  rollout of agent messages alone still is. Of the 300 newest rollouts, 36 children upload; the 5
  fork-spawned children that reference their parent's history by `history_base` stay
  refused (`external_history`).
- *Claude.* Sub-agents and Workflow runs live in the parent session's own directory,
  which is where Claude Code keeps and reads them (2.1.29x: agent transcripts at
  `<session>/subagents/[<subdir>/]agent-<id>.jsonl`, run journal at
  `<session>/subagents/workflows/<run>/journal.jsonl`, run record at
  `<session>/workflows/<run>.json`); no Claude child has a session ID of its own (no
  native transcript on this machine names a parent session). So they travel inside the
  parent's snapshot: Agent-tool sub-agents already did, and Workflow runs, their
  journals and their agents' transcripts and `.meta.json` are now carried too (scripts,
  cached prompt prefixes and anything unknown there are not read; the gap text now says
  so). The workflow sidecars never cost the parent: if they would exceed the transfer
  limits, the session with them fails validation (a journal line Python's strict
  parser refuses, a workflow transcript the provider check refuses), a workflow file is
  a link or special file, or a running workflow keeps changing them through every
  capture retry, the session is captured as before without them and a gap says why;
  unknown entries there are omitted, never a failure. On this machine (167 Claude
  sessions; 1,641 Agent-tool, 151 Workflow-run and 4,037 workflow-agent files on disk):
  1,303 Agent-tool sub-agents, 99 Workflow runs and 2,561 workflow agents are
  carried; one session's workflow sidecars fail validation and one exceeds the limits,
  and no session that passed before fails now. The parent's detail lists them from its
  server-verified artifact paths (IDs and kinds only; names stay encrypted). A run
  record's `scriptPath` is rewritten at import: Claude Code turns a record into a task
  and asks the model to resume a paused run with `Workflow({scriptPath,
  resumeFromRunId})`, which loads and runs the file at that path (2.1.296 bundle), and
  the script files are not transferred. A path inside the workspace is kept as the
  recipient checkout's file; any other path is removed (Claude then offers no resume of
  that run). The embedded `script` text stays as data: Claude shows and hashes it but
  runs a workflow only from a file it loads or a named bundled workflow.
- *Surfaces.* `GET /api/employee/sessions/v2/{id}/children` (wire 2) returns
  `{session_id, parent, children}`; `get_native_session` (MCP) and `neura sessions
  show` include them. A child is still read, pulled, prepared and continued by ID like
  any session. An exact lookup by one owner's external session ID (a transcript
  reference, the no-repository dedupe) passes `include_children=true`: `text` must
  then be a whole external session ID and matches only that session's snapshots (never
  a substring search, so it is not a way to browse children); an older server refuses
  the filter and the client repeats the lookup without it. A child whose parent never
  uploads is reachable only by ID or such an exact lookup.
- *Older clients.* A CLI built before child sessions (wire 2, but no
  `Neura-Session-Features: child-sessions-1`) cannot parse `parent_session` and refuses
  an interrupted rollout or carried workflow paths only after an audited pull. So a row
  with a declared parent, an `INTERRUPTED TOOL CALLS` gap or a `/workflows/wf_` artifact
  path is never offered to it: listings exclude it in SQL (`repository._PRE_CHILD_ROWS`)
  and a by-ID read, pull or prepare answers `409 client_upgrade_required` before any
  audit row (`_child_shaped`, the same rule in Python), the way `_LEGACY_WIRE_ROWS`
  gates wire-1 clients. Child metadata (`GET /v2/{id}/children`, the children in MCP
  `get_native_session`) is likewise only for capable clients. An inline (transport 1)
  row keeps no plaintext artifact manifest, so the gate could not see Workflow paths
  there: inline uploads (v1 `POST /api/employee/sessions`, MCP
  `publish_native_snapshot`) refuse any `/workflows/wf_` path as `unsafe_path`, and
  Workflow sidecars travel only by object upload. The REST client, the workbench MCP
  bridge and MCP requests carry the capability (`wire.child_capable`,
  `scope_child_capable`).
- *Resume.* Codex (rust-v0.161.0) indexes every rollout in CODEX_HOME's `sessions`
  and `archived_sessions` into its state DB, with its thread-spawn edge
  (`rollout/src/metadata.rs` 263-264 and 329, `state/src/runtime/threads.rs`
  `insert_thread_spawn_edge_from_source_if_absent`). Resuming a parent there restores
  v2 children's identities and loads them lazily from those rollouts
  (`core/src/thread_manager.rs` 2201-2209, `core/src/agent/control/spawn.rs` 191-270)
  and resumes v1 open children eagerly (`spawn.rs` 1266-1338); a fork attaches none
  (`thread_manager.rs` 2657-2663), but `resume_agent` reopens a sub-agent by thread ID
  from its rollout (`core/src/agent/control/resume.rs`,
  `tools/handlers/multi_agents/resume_agent.rs`). So `neura sessions continue` of a
  Codex session (not `pull`: no audited pull the user did not choose) also finds the
  sub-agent threads the server lists inside it, and theirs (breadth-first, same owner,
  naming its parent in its own metadata, at most 64; `cli._discover_subagents`, metadata
  only), prints how many it will pull, and pulls each newest snapshot under one shared
  throttle budget and at most 1 GiB together (`cli._pull_subagents`; a thread whose pull
  fails for any reason, a full disk included, is left out and counted). This is
  `--with-subagents`, on by default through `cli.CONTINUE_RESTORES_SUBAGENTS` (founder
  decision on the default pending; `--no-with-subagents` skips it). The importer
  restores each one
  that passes the recipient's provider check, names this session or an accepted
  sub-agent as parent and adds only rollout files, into the same isolated home
  (`providers._codex_subagents`). Anything else is left out and counted, never fatal.
  The launch plan stays a fork, which starts with no sub-agent running; a reopened one
  takes the approval policy, sandbox and permission profile of the thread that reopens
  it (`core/src/agent/child_config.rs`), so the recipient policy. Continue prints
  `Sub-agent threads: N restored ...`, says they are resumed too, and shows each
  restored thread's own handoff labels (TOOL GRANTS, source-only dependencies,
  INTERRUPTED TOOL CALLS, ...) and a repository state other than the parent's. A child continued on its own is not reconnected
  to its parent (its label says so). Claude's carried sidecars are restored with the
  parent at the same relative paths, as Agent-tool transcripts always were.
- *Older rows.* `scripts/backfill_native_session_lineage.py` links Codex snapshots
  stored before revision 085 from row 0 of their stored bytes (decrypting an inline
  row, or streaming the first authenticated chunks of an object), once per row.
  Until it runs, those older children are still listed on their own.

**Remembered refusals.** A server refusal with a content verdict a retry cannot change
(`incomplete_snapshot`, `external_history`, `missing_dependency`, `unsafe_state`,
`unsupported_schema`, `payload_too_large`, from a 4xx `begin` answer or a failed
finalize) is remembered by exact capture fingerprint, in memory and in a separate,
versioned section of the upload ledger (`rejections_version` 2; the confirmed section
keeps version 1 so older CLIs keep reading it, and their next write only drops the
refusals). `invalid_snapshot` is not remembered: it is also what a server answers for a
field it does not know, so a newer CLI against an older server would otherwise
remember a version skew. Transient, throttling, quota, integrity, authorization and
local errors are never remembered. Each refusal is bound to the admission identity of
the build that reached it: every employee-session answer carries
`Neura-Session-Admission` (`wire.admission_identity()`, the first 128 bits of a SHA-256
over every module of `neura.sessions`, by name and content). The whole package rather
than a hand-bumped version constant or a module list: a constant or list fails in the
dangerous direction when someone forgets it (old verdicts stay honored), the package
digest only in the safe one (an unrelated edit retires refusals, one upload attempt
each). A `begin` verdict is the answering API's; a finalize verdict is the worker's,
stored with the failure (`employee_session_uploads.finalize_admission`, migration
`086_native_finalize_admission`) and returned as `admission` in the failed finalize
payload, never taken from the reporting API's header, since API and worker run
different builds during a deploy. A pass honors only entries whose identity the server
answers with now: the latest answer's, or one empty existence check at most every
`ADMISSION_REFRESH_SECONDS` (5 minutes) whatever its outcome; a server that answers
without an identity can never honor one, so the refusals are dropped from memory
instead of asked about again. A deploy, a rollback or an older server or worker
therefore never inherits another build's verdict, and a verdict whose build is not
named is never remembered. An unchanged refused session is then
a capture gap with no upload and never takes one of the poll's `MAX_CAPTURES_PER_POLL`
slots (only offers do); any change is a new fingerprint and is uploaded again. A
refusal lives 24 hours (`REJECTION_TTL_SECONDS`), is dropped once the same fingerprint
is confirmed, keeps the ledger's scoping, atomic merge-on-write and bounds (newest 2 per
session, 4096 per file), and `--rescan` clears it with the scope's confirmations. Preflight refusals are not persisted: a
fingerprint needs the same full read the check does, so a stored verdict would save
nothing, and recomputing it means a CLI upgrade that admits a shape takes effect at once.

### Exact path/format allowlist

Paths are relative to the **provider home**, not the worktree or Neura root, shared by Python,
Go, HTTP and MCP. Portable paths use ASCII letters/digits, `_`, `.`, `-`, `%`, `/`: no absolute
paths, empty segments, `.`, `..`, backslashes or controls. `<uuid>` is lower-case UUID syntax;
path IDs must match the snapshot ID. Project/CWD encodings are opaque directory segments,
**never URL-decoded**. No whole-directory archives are accepted.

| Home | Allowed files and minimum native shapes |
|---|---|
| Claude `~/.claude` | `projects/<project>/<uuid>.jsonl` plus exactly two sibling directories under the same project and session: `<uuid>/subagents/agent-<id>.jsonl` with optional adjacent `agent-<id>.meta.json` (`agentType: str`; a meta file needs its transcript), and `<uuid>/tool-results/<id>.txt` (opaque bytes, never parsed) or `<id>.json` (strict JSON content blocks, structurally scanned). Every subagent transcript gets the main transcript's per-record checks: well-formed type tag, matching `sessionId`, UUID-shaped `uuid`/`parentUuid`, parseable timestamps, `message` with matching role and structural content blocks (inline base64 media only), `isSidechain` true exactly in subagent files and `agentId` matching the file. Main-transcript parents must all be present; the first recorded `cwd` is the bound `source_cwd` and `provider_version` must be the newest recorded version (by major.minor; capture binds the newest, not the last). Unknown well-formed record tags are carried; `worktree-state` and `relocated` (rebind the session's directory) fail closed. Paths a resumed session may act on (`file-history-snapshot` tracked paths and `file-history-delta` `trackingPath`, which rewind restores or deletes, backups never shipped; `worktreePath`/`inheritedWorktreePath` on records and subagent `.meta.json`) must be well formed (a non-empty string, no NUL or backslash, no leading `~`, no `..` segment after dropping empty and `.` segments; `realParentDir` likewise), else `unsafe_state`. Paths outside the recorded cwd (`git.source_cwd`, or `workspace.source_cwd` for a session without repository state) are carried, counted and contained at import (see *Out-of-workspace Claude file history*). `mode` records and `permissionMode` (on `permission-mode` and `user` records) are carried with any well-formed token (founder decision, see *Permission and policy state*); `permission_mode` must equal the newest recorded value. Previewed tool output whose file the source already lost is not forced to resolve. Summary/compaction records stay inside native transcripts. |
| Codex `~/.codex` | `sessions/YYYY/MM/DD/rollout-YYYY-MM-DDTHH-MM-SS-<uuid>.jsonl` or `archived_sessions/rollout-YYYY-MM-DDTHH-MM-SS-<uuid>.jsonl`, copied byte for byte. A rollout Codex compressed to `<same name>.jsonl.zst` is the same artifact: it is captured as its decompressed JSONL under the `.jsonl` path (see *Compressed Codex rollouts*). First row `session_meta`, matching `payload.id`, `cwd` equal to the recorded cwd, `session_id` (the root thread ID) a UUID, a `source` Codex decodes (`cli`, `vscode`, `exec`, subagent objects), `history_mode` `legacy` or `paginated`; every payload is an object, and every `session_meta` (row 0 and copies) must decode exactly as Codex 0.161 decodes it (see *Codex policy is carried but never inherited*). Paginated history is the same single JSONL with an integer `ordinal` on every record; a subagent rollout must contain its inherited prefix (final ordinal at least `subagent_history_start_ordinal - 1`, as Codex itself requires). Source-policy records `turn_context`, `event_msg/thread_settings_applied` and `world_state`, and newer kinds (`custom_tool_call`, `item_completed`, `token_usage_record`, `compacted`, ...) are carried after the structural scan and enforced at launch (see *Permission and policy state*). Real dependencies still fail closed: `history_base` (an ancestor rollout in another file, `external_history`), attachments outside MCP tool results, local image paths. Dynamic tools, MCP result attachments and MCP resource origins are carried and labelled (see *Codex source-only dependencies*); tool calls without a recorded output are carried with the exact `INTERRUPTED TOOL CALLS` gap, and sub-agent rollouts declare their parent and are shown only inside it (see *Upload preflight and remembered refusals*). Native compactions stay in the rollout. |
| Grok `~/.grok` | `sessions/<encoded-cwd>/<uuid>/summary.json`, `updates.jsonl`, `chat_history.jsonl` (all required); optional `compaction_checkpoints/<checkpoint-uuid>.json` in the same session. Summary: matching `info.id`, `chat_format_version: 1`. Updates: disk `{timestamp, method, params}` envelopes with `method: session/update\|_x.ai/session/update`, matching `params.sessionId`, tagged `params.update.sessionUpdate`. Checkpoints: `schema_version: 1`, matching `checkpoint_id`, `compacted_history: array`; referenced files must exist. |
| Devin | **No native artifacts**. Empty `artifacts` identifies hosted continuation, not a fork or a source-auth export. |

Grok supported update tags are exactly `user_message_chunk`, `agent_message_chunk`,
`agent_thought_chunk`, `tool_call`, `tool_call_update`, `plan`, `usage_update`,
`current_mode_update`, `available_commands_update`, `compaction_checkpoint`,
`auto_compact_started`, `auto_compact_completed`, `auto_compact_failed`. Chat-format-one tags
are `system`, `user`, `assistant`, `tool_result`, `backend_tool_call`, `reasoning`.
Unknown variants, legacy raw updates and legacy chat-format zero fail closed.

Excluded: auth/settings/config, plugins/hooks/MCP/policies, `.git`, `file-history`, backups,
terminal recordings, caches/downloads and workspace files. Claude session sidecars that
`--resume` does not need are never read and are reported as a gap: `custom-title.json`,
`workflows/` (run records and scripts), `subagents/workflows/` and `subagents/*.prefix.json`.
Any other entry under `<uuid>/` rejects the session. Grok `plan.json`,
`rewind_points.jsonl`, `signals.json`, `feedback.jsonl`, `subagents/` are outside this
foundation’s allowlist; dependent sessions require a verified adapter extension or rejection.

**Generic admission is not deep provider completeness.** `provider_version` is provenance,
not automatic version certification: capture admits any well-formed recorded version whose
records validate. At launch the recipient's installed CLI must be at least the provider floor
(Claude 2.1.293, Codex 0.161.0, Grok 1.0.45) and at least the source version's major.minor;
otherwise it fails with `provider_version_unsupported`, never a transcript replay. Adapters verify supported installed versions, native
parent/child chains, compaction ancestry/inner schemas, attachments, externalized outputs,
auxiliary dependencies, referenced-file membership and safe restore. Metadata or an
allowlisted filename alone is not proof. Reject missing dependencies/unsupported formats;
do not advertise a summary/new prompt or an incomplete snapshot as a full native fork.

### Capture, storage and access

- Every employee machine automatically captures state, not per-session opt-in. Backfill only
  while original native state exists and validates. Active captures are stable timestamped
  snapshots: adapters compare the **whole file set** before/after and retry/reject changes.
- `read_native_artifact` uses no-follow descriptors, single-link regular files, bounded reads
  and before/after size/mtime/ctime. This is per-file stability, not multi-file atomicity.
- `validate_snapshot` runs **again server-side**, revalidates unchecked model copies and checks
  SHA-256, base64, duplicates, UTF-8/JSON/JSONL, trailing newline, paths, minimum schemas,
  and dependencies. Native bytes are never rewritten.
  Duplicate JSON keys, non-finite numbers, excessive nesting and unsafe policy/backup data fail.
- **Content is not secret-scanned** (founder decision, 2026-10-10). Transcripts and tool
  results routinely quote token-shaped strings; scanning dropped ~325 sessions and redaction
  would rewrite native state. Protection is encryption at rest plus verified-employee
  authorization and audit. Provider credential/auth stores (Codex `auth.json`, Claude/Grok
  credential and OAuth files, settings/config) are excluded **by path**: only the allowlisted
  native files below are ever read. Symlink, hard-link and unsafe-path checks are unchanged.
- Limits: **2048 files**, **64 MiB/file**, **512 MiB decoded total**, bounded metadata/path
  fields. Inline (version-one) bodies stay capped at 6 MiB **before parsing**; larger state
  uses the version-two object transport. The daemon's Go checks need the same caps.
- Validation streams: capture copies each native file to the private spool in 1 MiB chunks
  while hashing, and every validator (`NativeSessionCheck`, `ProviderSessionCheck`) consumes
  files chunk by chunk and JSONL record by record. One record (JSONL line or JSON sidecar
  document) is capped at 16 MiB; no whole artifact is held in memory (62 MiB artifact: peak
  RSS 404/306 MiB for Claude/Codex before, 47/44 MiB after). Server finalize runs the same
  checker over the same constant (`security.MAX_RECORD_BYTES`).
- **Compressed Codex rollouts.** openai/codex rust-v0.161.0 compresses rollouts whose
  mtime is at least 7 days old to a sibling `<name>.jsonl.zst` (zstd level 3, mtime and
  permissions preserved, plain file removed) in both `sessions/` and `archived_sessions/`;
  the startup pass is behind the `local_thread_store_compression` feature, and the
  app-server `rollout/compress` request runs it ungated (`rollout/src/compression.rs`
  `compress_rollout_if_cold_blocking`, `MIN_ROLLOUT_AGE`; `core/src/thread_manager.rs`;
  `app-server/src/request_processors/rollout.rs`). Codex treats the two files as one logical
  rollout: lookup by ID, resume and fork read either form transparently, the plain file
  wins when both exist, paginated byte offsets address the decompressed JSONL, and
  appending materializes the plain file again (`RolloutFile::from_path`,
  `should_skip_compressed_sibling`, `open_rollout_line_reader`, `seekable_reader.rs`,
  `materialize_rollout_for_append`; `exec/tests/suite/resume.rs` resumes from a
  `.jsonl.zst`-only home). Capture therefore discovers `.jsonl.zst` with the same
  no-follow, single-link and path rules, skips a `.zst` whose plain sibling exists, and
  uploads the **decompressed JSONL under the canonical `.jsonl` path**: the recipient
  restores the form Codex prefers and needs no zstd, the server's checks are unchanged,
  and because compression preserves the bytes and the mtime (`captured_at`), a session
  captured before and after compression has the same artifact hash, capture fingerprint
  and `snapshot_id`, so it is never uploaded twice. Decompression streams with hard
  bounds: compressed input is fed 64 bytes per decoder call (at most about 2 MiB out per
  call), output is capped at 64 MiB and at 1000 times the compressed bytes read (after
  the first MiB), the decoder window at 16 MiB; truncated frames (including a cut that
  ends on a record boundary), trailing bytes, empty files and oversized windows fail as
  `unsupported_schema`, bombs as `payload_too_large`. The decompressed JSONL then passes
  the same streaming `NativeSessionCheck`/`ProviderSessionCheck` as any rollout. The
  employee CLI depends on `zstandard==0.25.0` (cp312 wheels for manylinux x86_64 and
  macOS arm64); `employee-cli/requirements.lock` is regenerated with
  `uv pip compile employee-cli/pyproject.toml --generate-hashes --no-header --no-annotate
  --python-version 3.12 -c <current pins>`, so the release owner must approve the new
  bundle digest.
- Codex records, including `turn_context`, **accept unknown keys**: every value still passes
  the structural unsafe-state scan (hooks, MCP, environment, execution policy, backups).
- `complete: false` fails. `gaps` explains safe omissions, never missing necessary native state.
  Preserve native chat/tool output/code snippets, not arbitrary workspace/file-history blobs.
- Nonempty structured hooks/MCP/environment/profile/backup fields fail for every provider.
  Policy values are handled per provider (next section); Grok and metadata admit only the inert
  safe strings `default`, `plan`, `read-only`, `on-request`, `untrusted`.

- Dirty state is metadata only. Exact committed SHA **cannot reproduce uncommitted edits**;
  recipients must see that warning. No dirty file content is transferred.
- Store native state encrypted: inline ciphertext or wrapped data keys and manifests in **main
  app Postgres** (raw-SQL `BaseRepository`, Alembic, never telemetry DB); version-two artifact
  ciphertext in object storage. Repository/worktree files stay **only in Git**.
- Fernet authenticated encryption uses only the dedicated Infisical
  `SESSION_STATE_ENCRYPTION_KEY`, URL-safe base64 of 32 random bytes (44 characters).
  Missing/invalid key fails closed; no fallback key or plaintext. Explicit key injection is
  for configuration/tests, not source-provider keys. Rotation/retention are service responsibilities.
- Upload, pull and continuation preparation resolve a real verified active employee;
  shared/service tokens and unverified/inactive users fail. Any verified active employee may
  pull another employee’s valid snapshot. Audit actor, owner, provider, snapshot/record identity,
  timestamp and outcome, **never native bytes, rejected input or secret-bearing error text**.
  `SnapshotError(code)` exposes only constant catalog `code`/`message`.

### Out-of-workspace Claude file history (2026-10-12)

Claude Code tracks every file a session edits, wherever it is: its own auto-memory files
under the provider home (`~/.claude/projects/<encoded-cwd>/memory/*.md`, or under
`CLAUDE_CONFIG_DIR`), `/tmp`, sibling repositories. Rejecting such a session rejected every
session that ever wrote auto-memory. The locked security goal is unchanged: **a resumed
session's rewind never writes outside the recipient's fresh workspace or the isolated native
home.**

- **Admission.** Each tracked or worktree path is classified (`classify_claude_path`):
  `workspace` (relative, or absolute under the recorded cwd), `provider_home` (an auto-memory
  file: `projects/<one segment>/memory/<at least one segment>` under the provider home the
  session was captured from; tracked paths only) or `other` (everything else, including every
  other file under that provider home, such as `.credentials.json`, `settings.json` or
  `CLAUDE.md`, and every worktree value outside the cwd). Distinct paths per class are
  counted during the streaming security pass (digests only, capped at 10000) into
  `metadata.out_of_workspace_file_history` (`source_home`, `provider_home`, `other`). Capture
  binds it from the native store it read; the client before upload and the server at finalize
  (and on the inline path) recompute it with `ProviderSessionCheck` against the declared
  `source_home`: an undeclared outside path fails `unsafe_state`, different counts
  `unsupported_schema`. A session with no outside path keeps the field unset and its
  identity unchanged. The field is wire 2 only (`WIRE2_METADATA_FIELDS`).
- **Import.** Claude Code 2.1.29x stores a file under the session's original cwd as a
  relative path and anything else as absolute; resume re-relativizes absolute paths under the
  new cwd and resolves relative ones against it; rewind refuses a file whose parent's real path
  differs from the recorded `realParentDir`. Restore rewrites the transcripts in the isolated
  home (streamed record by record; untouched records are copied byte for byte, rewritten ones
  are compact JSON): `workspace` paths become relative (an absolute source path would address
  the source checkout's location on the recipient's machine), `provider_home` (auto-memory)
  paths are remapped to the same relative path under the isolated home, `other` paths are
  removed from `trackedFileBackups` and their delta records dropped. Remapping only
  auto-memory matters: a source could otherwise track the home's own credentials or settings
  as "did not exist", and a recipient rewind would delete them from the isolated home. Every kept backup's `realParentDir` is
  derived from the recipient target's parent (workspace and isolated home contain no
  symlinks), never trusted from the source, so rewind refuses a path that resolves through a
  symlink elsewhere. Worktree keys (`worktreePath`, `inheritedWorktreePath`, in records and
  subagent `.meta.json`) are always removed: worktrees are never transferred (a
  `worktree-state` record is already refused), so a remapped one names a directory missing on
  the recipient, or, for a value equal to the source cwd or home, the root of the workspace or
  isolated home; without the key Claude uses the session cwd, the recipient workspace.
  Records spelled with `\u` escapes are parsed too. The source bytes are hash-verified
  before the rewrite; the rewritten files are local to the isolated home. Admission refuses
  non-finite numbers, including out-of-range literals such as `1e400` that parse to
  infinity, so every admitted record can be re-encoded; a record the rewrite still cannot
  parse or re-encode fails `unsupported_schema`, and a rewritten record that would exceed the
  16 MiB per-record cap (remapped paths can be longer) fails `payload_too_large`, since the
  fork could never be captured from that home again. A failed restore removes the isolated
  home it created (it is created exclusively, so nothing else is ever removed).
- **Labels.** `show`, `resolve`, `list`, `pull` output, MCP records, the launch plan and the
  confirmation prompt show `FILE HISTORY: ...; n paths outside the workspace are dropped at
  import, so rewind cannot touch them; m paths in the source's Claude auto-memory
  (projects/<project>/memory/) are remapped into the isolated home.`
- **Not guaranteed.** Remapped auto-memory paths can still be rewound (restored or deleted)
  inside the isolated home's `projects/<project>/memory/` directories. Backups are never shipped, so
  rewind cannot restore earlier contents on the recipient; it can only delete files the
  history says did not exist yet, inside the two recipient roots. Verified offline with
  Claude Code 2.1.296: a rewritten transcript loads and forks under `--print` from the
  recipient cwd's project directory (`--print` resolves `--resume <id>` only there, with or
  without the rewrite; the interactive resume, which finds the kept source project
  directory, runs a connectivity check first and could not be exercised offline).

### Permission and policy state (founder decisions, 2026-10-10)

- **Claude permission modes are carried as-is.** `permissionMode` on `permission-mode` and
  `user` records and `mode` records upload with any well-formed token (`default`, `plan`,
  `acceptEdits`, `bypassPermissions`, `auto`, `dontAsk`, ...), as do skill/slash-command tool
  grants: a string-list `allowedTools` only inside a `command_permissions` attachment or a
  Skill result carrying `commandName`. Other key spellings and positions still fail. Resume restores whatever Claude restores; nothing forces a safe mode. **A
  recipient resuming such a session may run with the source's recorded permission mode.** This
  supersedes the earlier "recipient configuration governs execution" wording for Claude
  permission mode. When the main transcript records any mode beyond `default`/`plan`, capture
  binds its newest mode into `permission_mode`, and client and server require exactly that
  (an earlier `bypassPermissions` cannot hide behind a trailing `default`); a session that only
  recorded `default`/`plan` stays unbound, so its identity is unchanged. `show`, `resolve`, `list`, `pull` output, MCP records and the interactive
  confirmation prompt all show `PERMISSION MODE: ... '<mode>'` before launch.
- **Carried tool grants are surfaced the same way.** A recipient resuming the session may
  inherit the skill/command grants too, so every `allowedTools` entry admission carries, in
  any Claude file of the snapshot (main transcript, subagent transcripts, sidecar documents),
  is summarized into `tool_grants`. The summary is computed during the same streaming
  security pass (`models.ToolGrantCollector`, fed by the scan exactly where `_carried`
  admits a grant): each entry is normalized (`normalize_tool_grant`) to the tool name as
  recorded plus its pattern only when the pattern is at most 64 printable ASCII characters
  with no token-shaped run (24+ of `[A-Za-z0-9_+=-]`) and no credential word (token, secret,
  password, api key, bearer, authorization, credential, private key, cookie, signature);
  otherwise the pattern is shown as `<omitted>`, and an entry with no recognizable tool name,
  or a name with a key-shaped segment (20+ mixed letters and digits), as
  `<unrecognized grant>`. The 16 most important distinct entries are kept (first `Bash`,
  `Edit`, `MultiEdit`, `NotebookEdit`, `Write`, `WebFetch`, `WebSearch`; then `mcp__*`,
  wildcard and unrecognized entries; then the rest; text breaks ties), with `truncated` set when more
  exist, so the result depends only on the set of grants, never on file or record order,
  and padding a transcript with harmless grants cannot hide a high-risk one. The label
  lists high-risk grants first. Metadata is stored unencrypted for listing, which is why
  nothing beyond names and short, non-secret-looking patterns enters it. Capture binds the
  summary; the client before upload and the server at finalize (and on the inline path)
  recompute it with `ProviderSessionCheck` and require exactly it: undeclared grants fail
  `unsafe_state`, a different summary `unsupported_schema`. The normalization lives with the
  wire models, not a shared secret detector, so a client and server of the same contract
  always agree. A session with no grant keeps `tool_grants` unset and its identity unchanged.
  Every surface shows `TOOL GRANTS: ...` (bounded to one 512-character warning) right after
  the permission mode.
- **Codex policy is carried but never inherited.** openai/codex rust-v0.161.0 restores the
  approval policy, approvals reviewer and active permission profile from the newest
  `turn_context`/`thread_settings_applied` on fork and resume unless the request carries an
  explicit override (`app-server/src/request_processors/thread_processor.rs`
  `restore_approval_policy`, `has_permission_override`; `persisted_resume_settings.rs`), and
  those restored values outrank `config.toml` (`core/src/config/mod.rs`). So the records travel
  unchanged and every Codex fork launches with explicit recipient policy:
  `<CODEX_HOME>/bin/codex fork --sandbox workspace-write --ask-for-approval on-request -c approvals_reviewer="user" --no-daemon <id>`.
  Stripping the records was rejected: paginated rollouts are addressed by ordinal and byte
  offset, and flags are the documented precedence. Approved command prefixes are never in the
  rollout as policy (`world_state.permissions` is a model-visible comparison snapshot; "allow
  always" persists to `rules/*.rules`, which is never transferred), and the isolated
  `CODEX_HOME` holds only the rollout, a generated `config.toml` (`[tui] resume_cwd`) and the
  launcher. Later `session_meta` rows (copied fork or inherited subagent history) are
  copies. Codex decodes every rollout line strictly and **skips** one that fails
  (`rollout/src/recorder.rs` `load_rollout_items`, `rollout/src/list.rs`
  `read_session_meta_line`); the first `SessionMeta` that decodes is the rollout's own
  (thread ID, cwd, history mode, `history_base` lineage), and `dynamic_tools` come from the
  first decodable one that sets them. So every `session_meta`, row 0 and each copy, must
  decode exactly as Codex 0.161 decodes `SessionMetaLine` (`protocol/src/protocol.rs`):
  string `timestamp` on the line; `id` and any `session_id`, `forked_from_id`,
  `parent_thread_id` UUIDs; string `timestamp`, `cwd`, `originator`, `cli_version`; typed
  optionals; `source` a valid `SessionSource` (`custom`/`internal`/`subagent` need their
  value, `thread_spawn` needs `parent_thread_id` and an `i32` `depth`, an `agent_path` is a
  valid agent path); `history_mode` absent or `legacy`/`paginated` (never `null`);
  `selected_capability_roots` absent or empty; `base_instructions`, `history_base`,
  `context_window`, `multi_agent_version`, `git` well-formed; `dynamic_tools` in Codex's
  strict schema (next item); and valid UTF-8 (serde_json rejects a lone surrogate escape
  that Python accepts). Anything else is `unsupported_schema`
  (`security.codex_session_meta`), so row 0 really is the meta Codex uses and no copy is
  skipped ahead of the one whose tools are counted. Found by adversarial review of PR #454
  and reproduced with the real `codex app-server` 0.161: with row 0 undecodable, `thread/fork`
  took a copied meta's cwd and restored its tools (no label), or followed its
  `history_base`. `local_shell_call` pairs with its `function_call_output`.
- **Codex source-only dependencies (founder decision, 2026-10-12).** A rollout may
  reference state only the source machine's own clients served. Such a session is
  allowed, the way Git LFS files that were never fetched are handled: the history is
  carried byte for byte, the recipient simply lacks the state, and every surface says
  so. Verified against openai/codex rust-v0.161.0:
  - `session_meta.dynamic_tools` (function or namespace specs a client such as the
    desktop app or an IDE registered at thread start). On fork the request carries no
    tools, so Codex restores them from the first `SessionMeta` that sets them
    (`core/src/session/mod.rs`, `history/src/lib.rs` `get_dynamic_tools`), registers
    them for the model (`core/src/tools/spec_plan.rs`; an unconvertible spec is skipped
    with a log line, a duplicate name is ignored with a warning) and records them in the
    fork's own `session_meta`. A call is sent to the client. The launcher always passes
    `--no-daemon`, which pins the TUI to its embedded app server (`tui/src/daemon_startup.rs`
    `exclusion`; refusing `--remote` alone does not: the `daemon_auto_start` feature is
    stable and on by default, and only the `-c approvals_reviewer` override incidentally
    excluded the shared background server before). The embedded server answers every such
    call with a failure ("TUI dynamic tools require an active external task",
    `tui/src/app/app_server_events.rs`), so nothing runs on the recipient and nothing
    hangs. Two kinds are refused instead of carried: the namespace the TUI serves itself
    (`codex_tui`, `tui/src/dynamic_tools.rs`), which a TUI attached to a shared or remote
    server would answer on the recipient (`unsafe_state`; defense in depth behind
    `--no-daemon`), and a default-namespace name Codex registers after
    dynamic tools (`exec`, `wait`, `tool_search`, the hosted `web_search`, or a namespace
    named `tool_search`; `core/src/tools/spec_plan.rs` `finalize_tool_router`), which would
    replace the restored tool or fail the turn (`unsupported_schema`). The schema is
    Codex's own (`protocol/src/dynamic_tools.rs` `deserialize_dynamic_tool_specs`): all
    canonical (`function` with string `name`/`description` and an `inputSchema`, a boolean
    `deferLoading` if present; `namespace` with string `name`/`description` and `function`
    tools) or all legacy (flat functions, optional `namespace`), never mixed; a legacy
    entry is one tool. `codex_app` (the desktop app's namespace, most carried tools on a
    measured machine) is not refused: no TUI or core code serves it, the TUI only parses
    its past delegation outputs. Carrying the specs was chosen over stripping them because Codex tolerates them
    and the rollout stays byte-identical (no rewrite, no ordinal or offset bookkeeping).
    The specs are opaque tool definitions (input schemas name arbitrary properties) and
    are not walked for references; they still pass the security scan. Label:
    `DYNAMIC TOOLS: the source session used N tools served by its own client; they are not
    available here (Codex still lists them to the model, and every call fails).`
  - Attachments in past MCP tool results. Measured shapes sit inside the MCP server's own
    output (`item_completed` `McpToolCall.result.structuredContent...attachments`, for
    example a mail connector's attachment metadata; the legacy `mcp_tool_call_end.result`
    has the same `CallToolResult`). Codex treats `CallToolResult` content,
    `structuredContent` and `_meta` as opaque JSON that it shows or serializes into the
    model's history (`protocol/src/models.rs` `as_function_call_output_payload`) and never
    opens anything named in it. So the whole result is no longer walked for references
    (a drive `file_id` there is the server's identifier, not a file beside the rollout);
    it still passes the security scan. Every other position keeps the rule, including
    the call's `arguments` and an `attachments` key on the item itself. Attachment entries
    in results are counted. Label: `ATTACHMENTS: the content of N attachments listed in
    past MCP tool results exists only on the source side and was not transferred; ...`.
  - `compacted.mcp_resource_origins`: the bounded provenance of MCP app widgets
    (`call_id`, `tool`, `connector_id`, `link_id`, `uri`). Codex restores it into memory
    on resume and rebuilds the same data from the `item_completed`/`mcp_tool_call_end`
    events already carried (`codex-mcp/src/resource_origin.rs`). It is consulted only
    when a client asks to read a widget resource for a past call, and then only through
    the recipient's own current `codex_apps` binding with a matching connector and link
    (the TUI never asks). Distinct origins (call and URI) are counted. Label: `MCP
    RESOURCES: the source history records N MCP app resources from past tool calls; no
    resource content was transferred, and opening one again goes through your own app
    connections.`
  - Counts are kept in `metadata.source_only_dependencies` (wire 2 only, capped at 10000
    each). The security pass counts them at capture, on the client before upload and on
    the server at finalize (`CodexSourceOnlyCollector`); the provider check requires the
    declared counts exactly (`unsupported_schema` otherwise) and refuses an undeclared one
    with `missing_dependency`, the verdict every earlier release gave it. A session with
    none keeps the field unset and its identity unchanged.
  - `history_base` stays refused, now with its own code `external_history`, on **any**
    `session_meta` (not only row 0): the rollout's earlier history is a prefix of another
    rollout file (a paginated fork made by reference), and restoring without it would
    silently truncate the conversation. With every meta decodable a copy's `history_base`
    is unreachable; it is refused anyway so the guarantee does not rest on that one check.
  - Verified with the real `codex` 0.161.0 in an isolated `CODEX_HOME` with no network: a
    synthetic rollout carrying all three imported through `import_native_snapshot`, `codex
    fork` through the launcher loaded it ("Thread forked from ..."), and the fork's own
    `session_meta` recorded the restored dynamic tools; the first turn then stopped at the
    network.
- **Recipient-policy launcher (2026-10-10).** Verified alternatives, rust-v0.161.0:
  a policy in the home's `config.toml` is **not** honored over restored values (restored
  approval policy and reviewer become typesafe overrides above every config layer; a
  restored permission-profile ID is selected ahead of `default_permissions`,
  `core/src/config/mod.rs`), so it is not written. Enforcing `requirements.toml` is read
  only from system, MDM and cloud layers, never `CODEX_HOME` (`config/src/loader/mod.rs`).
  `codex fork` takes only a session UUID (`cli/src/main.rs` `ForkCommand`), resolved inside
  `CODEX_HOME`, and a paginated fork references its source by `history_base`, so the source
  rollout cannot be kept outside the home. What does hold: a fork persists
  `thread_settings_applied` with its effective settings at creation, before any turn ("so
  a cold resume cannot observe inherited settings as the latest value",
  `core/src/session/mod.rs` `InitialHistory::Forked`), and a resume checkpoints the same
  way. So import writes a POSIX `sh` launcher at `<CODEX_HOME>/bin/codex` (mode 0500)
  that pins `CODEX_HOME`, resolves the real `codex` from `PATH` (skipping its own
  directory, refusing to re-enter itself), always injects the recipient flags into
  `resume` and `fork` (including `--no-daemon`), accepts only the exact recipient values
  for policy options and `--no-daemon` (dropped, since it is always injected and clap
  refuses a repeated flag; so the printed plan runs as is), `--last`, `--all`, `--include-non-interactive`,
  `--no-alt-screen`, `--search`, `-m/--model`, positional IDs and prompts (anything after
  `--`), and passes `login`, `logout`, `help` and `--version` through; every other option
  (other policy values, `--yolo`/`--dangerously-bypass-*`, `--approve-for-me`, `-c`,
  `--profile`, `--remote`, `--cd`, `--add-dir`, feature toggles) and every other
  subcommand (`exec`, `app-server`, `sandbox`, ...) is refused with exit 2. The launch plan
  runs and prints the launcher path; the provider version check runs through it.
  **Guaranteed:** the prepared continuation, and every `resume`/`fork` started through
  `<CODEX_HOME>/bin/codex`, of any thread in that home (the fork, the imported source or
  a picker choice), runs with workspace-write sandbox, on-request approval and the user
  reviewer; the fork records those settings when it starts, so a later plain `codex
  resume <fork-id>` from any client also restores the recipient policy unless the
  recipient changes it inside the session. **Not guaranteed:** another `codex` executable
  pointed at this home (`CODEX_HOME=<home> codex resume <source-id>`, `codex fork
  <source-id>` without flags, or a picker choice of the source) restores the source's
  recorded settings; a fork that crashes before Codex persists its first record; and
  anything the recipient deliberately approves or changes inside a session. The launch
  plan warning states this.

### Workspace and launch

`prepare_worktree` takes an existing local repo root, a **new absolute destination** and
verified binding. It compares credential-free origin identity, requires the exact existing
commit, reserves the destination exclusively, and registers it with argv-only
`git worktree add --no-checkout --detach -- <destination> <sha>` (no files written, no
`post-checkout` hook), then populates it from inside with `git reset --hard
--no-recurse-submodules <sha>`. No clone/fetch or branch reuse. It disables
hooks/fsmonitor/recursive submodules/network protocols, removes inherited Git override
variables (system and global config are never read) and verifies resulting HEAD.
**Checkout filters are disabled, not refused (2026-10-12).** The commit's `.gitattributes`
select which configured `filter.<driver>` runs on checkout, and a smudge/process command is a
program; Git LFS configures one on most machines, so refusing such repositories refused nearly
every recipient. Every `filter.*` driver in the config the populating checkout reads is
overridden for that checkout only, through `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n`
(`-c` splits at the first `=` and would miss a driver named `a=b`): empty `smudge`, `process`
and `clean` run nothing and `required=false` turns the skipped filter into a no-op instead of a
failure; `GIT_LFS_SKIP_SMUDGE=1` is also set. The drivers are enumerated and read back from the
new, still empty worktree with the exact environment the populate step uses, because that is
the config the checkout sees: the worktree's own gitdir (`.git/worktrees/<name>`), so an
`includeIf "gitdir:"`/`"gitdir/i:"` section matching only linked worktrees, the worktree's
`config.worktree`, local and included config all count; enumerating from the main checkout
missed those (adversarial review, PR #451). The empty driver name counts too (`[filter ""]` is
`filter..smudge`, selected by `filter=`). A Git that ignores the overrides (older than 2.31),
any driver left enabled after the read-back, or any `filter.*` key that names no driver refuses
with `unsafe_git_filters`. Not covered: config a hostile local writer changes between the
read-back and the checkout (outside this trust boundary, as below).
**No commit attributes at all on Git 2.41+.** The populate step also sets `GIT_ATTR_SOURCE`
(Git 2.41, `git --attr-source`; Git 2.40 only had `check-attr --source`) to the empty tree, so
the commit's `.gitattributes` are not read and cannot select any driver even if one were
missed; the recipient's own `$GIT_DIR/info/attributes` still applies, under the same overrides.
The cost is a raw checkout: `eol=crlf` files keep the blob's LF endings,
`working-tree-encoding` files stay in the blob's UTF-8 (and `git status` reports an encoding
error for them until fixed), and `ident` is not expanded. Older Git ignores the variable, so
there it is not set and attributes apply as usual, with the overrides alone disabling drivers.
**Labels.** After preparation, pull and continue read the checked-out `.gitattributes` (the
commit's own, written byte for byte) with `check-attr`, which runs nothing, and show (stderr,
and `labels` in pull's JSON): `GIT FILTERS: N files use git filters (e.g. Git LFS) and were
checked out unfiltered; run `git lfs checkout` (or your filter) in the workspace if you trust
it. Git LFS then also reads the commit's .lfsconfig (e.g. its lfs.url).` (counting paths whose
`filter` names a driver, the empty name included) and, on Git 2.41+, `GIT ATTRIBUTES: N files
have line-ending, encoding or ident attributes that the checkout did not apply (it ignores the
commit's .gitattributes); run `git read-tree --empty && git reset --hard` in the workspace to
apply them, which also runs your git filters.` (paths with `eol=crlf`, a
`working-tree-encoding` value or `ident`; a recipient `core.eol=crlf` on `text` paths is not
counted). `continue` prepares exactly as `pull` does and asks for the launch confirmation only
afterwards, so these labels are on screen first; declining leaves what `pull` leaves, and
nothing launches unconfirmed. Caller owns nonsymlink parent directories and serializes
preparation; hostile concurrent local filesystem writers are outside this trust boundary. A
failure once the worktree is registered (refusal, populate or HEAD check) removes it with
`git worktree remove --force` (only the new directory and its registration; `--force` skips the
status check that could run clean filters, and nothing is pruned). A failure before
registration leaves the new empty directory. Recipient state is never auto-deleted.

**No repository state (founder decision, 2026-10-10).** A session whose recorded cwd no
longer exists, is not inside a Git work tree, or is a repository without a commit uploads with
`workspace: {"kind":"none","reason":...,"source_cwd":...}` instead of failing. Any other Git
failure (Git missing or timing out, a repository Git refuses such as dubious ownership, no
`origin`, credential-bearing or local remote, missing native commit) still rejects: only Git's
own untranslated "not a git repository" answer classifies as `not_a_repository`. A watching
capture whose acknowledged, unchanged native files lose their checkout keeps the Git-bound
record instead of re-uploading the same bytes without a binding.
A recorded cwd reached through a symlink is resolved for capture's read-only Git probes; the
binding keeps the transcript's own path. Pull/continue never create a worktree for such a
session: they create a fresh, empty, private (0700) scratch directory, `--scratch-dir <new
path>` or a new directory under `~/.neura/native-scratch`, and refuse `--repo`/`--workspace`
(`no_repository_state`). Restore re-checks that the directory is real, recipient-owned,
private and empty.

**A checkout deleted after a Git-bound capture.** A watching capture keeps its acknowledged
record (above), but a later `backfill`/`publish` run (or a restarted watcher) has no memory
and would classify the same native files as `workspace: none`, uploading a second,
binding-less snapshot of the same session. Before uploading any no-repository capture, the
CLI lists metadata for the same provider and `external_session_id` and recomputes, locally,
each Git-bound record's owner-bound identity from that record's own metadata plus this
capture's artifacts (version two binds path, SHA-256 and size; version one, for rows under
the 6 MiB inline cap, the bytes). Only a record whose `snapshot_id` is reproduced, i.e. one
that stored byte-identical native files, matches; the capture is then skipped with the
non-error reason `already_captured_with_repository`, acknowledged like an upload (so a
watcher stops re-checking it), and the Git-bound snapshot stays authoritative. The lookup is
metadata-only (no pull, no write, no native bytes sent); a failed lookup fails that session
for this run rather than risk the duplicate. Records list newest first, so the lookup stops
at the session's first no-repository record (native history only grows, so nothing older can
hold these bytes; an active no-repository session therefore costs one page per new capture)
and after 20 pages of 100, where it uploads: a labeled possible duplicate beats a session
that can never upload again. The CLI has no self-identity
endpoint, so the match is not filtered by owner; it is bound to the record's own owner
through the identity hash.

If the native session grew after the Git-bound capture, the new snapshot uploads as
`workspace: none`. Inheriting the earlier binding was rejected: the new turns ran in a
checkout nobody observed, which may have moved to other commits before it was deleted, and
the locked rule is never to present an unobserved commit as proven historical state. Both
snapshots then exist; `resolve` lists both (only the newer one labeled `NO REPOSITORY
STATE`), and a transcript URL is ambiguous, so `pull`/`continue` require choosing a snapshot
UUID: the Git-bound one for the exact-commit worktree, or the newer one for the full history
in an empty scratch directory. CLI warnings, `show`/`resolve`/`list`/`pull` output, MCP records and the
launch plan's first warning say `NO REPOSITORY STATE: ...; none of the original files are
present`. Sessions with a valid Git binding keep the exact-commit fresh-worktree restore.

A dirty recipient repo is safe because a **separate** worktree leaves its branch/files untouched.
Source `dirty: true` needs a launch warning, not uncommitted content. Restore adapters never
overwrite recipient sessions, files or checkouts, import source auth/config, or auto-launch.

Plans are data, not execution or authorization. Display warnings and **require local
confirmation** before launch/open. Native argv are exactly:
`['claude','--resume',id,'--fork-session']`,
`['<CODEX_HOME>/bin/codex','fork','--sandbox','workspace-write','--ask-for-approval','on-request','-c','approvals_reviewer="user"','--no-daemon',id]`
(the generated launcher of the plan's own normalized, non-root `CODEX_HOME`),
`['grok','--resume',id,'--fork-session']`; adapters verify installed command/version semantics.
The Codex flags are the recipient policy described above; any other Codex argv, including a
bare `codex`, is refused.
Only absolute isolated-state-directory overrides `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GROK_HOME`
are permitted, never credentials or permission-bypass flags. The restore creates the native
root exclusively and refuses a parent directory that is not owned by the recipient or is
group/world writable, with its own code `unsafe_native_root_parent`; the CLI names the
directory to fix (`chmod 700 <parent>`). Own-provider account setup must
not be silently copied from the source or assumed to follow a home-directory override.

```json
{"argv":["claude","--resume","11111111-1111-4111-8111-111111111111","--fork-session"],"cwd":"/recipient/new-worktree","env":{},"mode":"fork","warnings":["Untrusted native history. Confirm locally using your own account."],"source_session_id":"11111111-1111-4111-8111-111111111111"}
```

Devin has **no invented local resume command**. The service/CLI verifies recipient authorization
and returns the actual hosted reference; changes affect the original session, not a fork:

```json
{"argv":[],"cwd":"","env":{},"mode":"same_hosted","warnings":["SAME-HOSTED-SESSION: changes affect the original. Authorize as recipient and confirm locally."],"source_session_id":"synthetic-hosted-session"}
```

### Public Python APIs and JSON

```python
SessionSnapshot.metadata(self) -> SnapshotMetadata
validate_snapshot(snapshot: SessionSnapshot | Mapping[str, Any]) -> SessionSnapshot
snapshot_id(snapshot: SessionSnapshot) -> str
encrypt_snapshot(snapshot: SessionSnapshot, *, key: str | None = None) -> bytes
decrypt_snapshot(ciphertext: bytes, *, key: str | None = None) -> SessionSnapshot
read_native_artifact(root: Path, path: str) -> NativeArtifact
validate_git_binding(binding: GitBinding) -> None
canonical_repo_identity(repo_url: str) -> str
prepare_worktree(local_repo: Path, destination: Path, binding: GitBinding) -> Path
SnapshotError(code: str)  # .code and .message, safe constant messages only
```

Use `model_json_schema()` for JSON Schema, `model_validate_json()` and `model_dump_json()` for
wire conversion. A valid synthetic metadata-only snapshot is:

```json
{"provider":"devin","external_session_id":"synthetic-hosted-session","provider_version":"hosted-v1","captured_at":"2026-10-07T19:00:00Z","git":null,"artifacts":[],"complete":true,"gaps":[],"schema_version":1,"source_hostname":"synthetic-host","source_active":false}
```

List records contain **no artifacts**; the hash below is illustrative, not a computed claim:

```json
{"id":"22222222-2222-4222-8222-222222222222","owner_user_id":"33333333-3333-4333-8333-333333333333","snapshot_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","metadata":{"provider":"devin","external_session_id":"synthetic-hosted-session","provider_version":"hosted-v1","captured_at":"2026-10-07T19:00:00Z","git":null,"complete":true,"gaps":[],"schema_version":1,"source_hostname":"synthetic-host","source_active":false},"created_at":"2026-10-07T19:01:00Z"}
```

Native snapshots additionally supply GitBinding and artifacts, each exactly
`{"path":"<allowlisted-relative-path>","data_base64":"<native-bytes-base64>","sha256":"<computed-lower-case-hash>"}`.
Angle-bracket placeholders are explanatory, **not valid fixture hashes/state**.

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | Contracts are I/O-free; async integrations offload blocking filesystem/subprocess preparation. |
| Tenant isolation | Employee identity/owner resolved server-side; shared/service tokens are not users. |
| Observability | Audit identities/snapshot metadata only; safe constant errors, no native bytes. |
| Reversibility | New fork directories/worktrees, immutable snapshots, no overwrite/auto-launch; explicit hosted exception. |

## Tests / verification

| Gate | How |
|---|---|
| Unit | Synthetic fixtures cover wire metadata/UTC/flags, fork/hosted launch, integrity/paths/schema/secrets/policies/limits, Grok checkpoints, encryption, no-follow reads, exact detached SHA, dirty isolation, no overwrite, hooks/filters, capture/backfill, provider adapters, CLI, MCP and daemon supervision. |
| Static | Assigned-file Ruff/format/compilation, docs checker, GitNexus `detect_changes`; actual outcomes reported separately, never assumed. |
| Integration | Parent owns authoritative verification after integrated PR: identity/audit/storage enforcement and full native adapter dependencies/restore. |
| E2E | No real provider operations, production-session reads, provision/deploy in this implementation; synthetic disposable native state/local repos only. |

## Exit criteria

- Complete validated native forks with supported dependencies; unsupported/incomplete state rejected.
- Automatic employee capture and verified active employee-only pull/preparation, safely audited.
- Dedicated-key encryption; repository files only in Git, immutable provenance and integrity.
- Fresh exact-SHA workspace, own-account restore, visible dirty warnings and local launch consent.
- Recipient-authorized Devin **SAME-HOSTED-SESSION**, never mislabeled as an independent fork.
- Existing workbench context/memory/claims/evidence available alongside sessions in CLI.
- Parent integrations and authoritative verification completed; static foundation checks alone are not shipment.

## Open questions

User-settled product/security decisions are not reopened. Integration must verify provider
versions and full auxiliary/child dependencies before widening coverage. Rotation/retention
are operational work, never a plaintext escape hatch. Remains in-progress until exit criteria pass.

## References

- [Official Grok session guide](https://docs.x.ai/build/features/sessions): native resume/fork,
  persisted layout and authoritative updates.
- [Pinned Grok source](https://github.com/xai-org/grok-build/tree/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8):
  `crates/codegen/xai-grok-shell/src/session/storage/mod.rs` (`SessionUpdateEnvelope`),
  `session/persistence.rs` (`Summary`, chat-format version), `session/compaction.rs` (checkpoint path),
  `extensions/notification.rs` (checkpoint shapes),
  `crates/codegen/xai-grok-shared/src/session/info.rs` (`Info`),
  `crates/codegen/xai-grok-sampling-types/src/conversation.rs` (`ConversationItem`).
- Daemon `daemons/code-telemetry/internal/sources/sources.go` and `internal/parser/parser.go`,
  commit `6465b3606d37cf80a52a48424ba728b7877dac32`: path/event context, **not native completeness proof**.
- `src/neura/telemetry/redaction.py`: no longer used for native-state admission (2026-10-10).
- `docs/projects/000-template/spec.md`, `docs/projects/CLAUDE.md`: required template/router.
- [Parent workflow](https://app.devin.ai/sessions/af5e1356760b4ba9910fe7a7adb6d9e1).
