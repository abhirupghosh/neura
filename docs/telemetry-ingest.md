---
doc_id: docs.telemetry-ingest
title: Telemetry ingest contract
section: docs
type: runbook
doc_kind: runbook
status: published
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-18'
last_updated: '2026-10-13'
last_reviewed_at: '2026-09-24'
review_due_at: '2026-12-23'
review_cadence: 90d
human_summary: How the laptop daemon and Neura API ingest Claude, Codex, and Grok transcripts incrementally,
  what we refuse to open on disk, and how to add a new extractor when a provider changes shape.
machine_summary: Keep-all JSONL plus a sidecar allow-list. Identity, edges, repo remotes, and file accesses
  are derived from payload and are recomputable. Existing sessions append. Source homes are walked with
  skip-dirs. Daemon-resolved git toplevels arrive on POST /api/telemetry/git-context and attribute sessions
  as repo_source=git_context (rank 3).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- telemetry
- ingest
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - docs.telemetry-analytics
  - decisions.0023-telemetry-analytics-substrate
disclosure_group: reference
source_paths:
  md: docs/telemetry-ingest.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - existing frontmatter
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-08-18'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
- date: '2026-10-05'
  author: abhirup
  change_type: updated
  summary: Claude workflow runs (`wf_*`) are `workflow_run` by external id; kind ranking
    and the rolled-up session list.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: The session list never lists a session an agent or program launched; a run
    with no captured launcher (a Claude `wf_` run included) is listed by `orphans=true`.
    Sessions store `parent_via`; text and fork links never fold; Codex agent sources are
    `spawned_subagent`; a text link never relabels an edge's structural `via`.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Telemetry ingest contract

This is the contract for agents and humans extending transcript ingest.
Pair with [telemetry-analytics.md](telemetry-analytics.md) (facts / CAGGs)
and ADR-0023. **Do not invent a second event log.** Raw
`telemetry_events.payload` is the source of truth.

## 1. Layers

```
~/.claude  ~/.codex  ~/.grok
        │  (allow-listed files only)
        ▼
daemons/code-telemetry   tail + snapshot mtime
        │  POST /api/telemetry/events        POST /api/telemetry/git-context
        ▼                                     ▼
telemetry_events         append-only JSONL line (or sidecar object)
telemetry_git_contexts   one git toplevel per (user, hostname, root_path)
telemetry_sessions       first-wins identity; remotes may upgrade cwd
telemetry_session_edges  first-wins (src, dst, rel)
telemetry_fact_events    one row per accepted event
telemetry_fact_file_access  N rows per accepted event (new only)
```

A batch that has already been accepted is a no-op (`idempotency_key`).
**Never rewrite an existing session's event history.** New lines and
changed sidecars become new events. Session columns use `COALESCE`
except `repo_owner` / `repo_name` / `repo_source`, which may upgrade
from `cwd_heuristic` → `git_remote` when a later payload carries a
GitHub remote.

## 2. Source footprint (do not overwhelm the CLIs)

The homes are live product state. The daemon must stay cheap:

| Open | Never open |
|---|---|
| `*.jsonl` transcripts (`chat_history`, `events`, `hunk_records`, Claude session + `agent-*.jsonl`) | `tool-results/` (Claude oversized bodies) |
| Snapshots: `summary.json`, `agent-*.meta.json`, `wf_*.json`, `meta.json`, `state.json` | `terminal/`, `compaction*`, `file-history/`, `rewind_points.jsonl`, `updates.jsonl` (ACP replay; huge, duplicates chat_history) |
| Codex `rollout-*.jsonl` | `prompt_context.json`, locks, `.git`, `node_modules` |

Rules:

* **No `git` subprocess in the transcript path.** Remotes come from the
  payload (`session_meta.git`, Grok `git_remotes`, MCP `repo=`). Git-context
  resolution (§4.1) is a separate, cached path and never blocks tailing.
* **No recursive read of every file under a session dir.** `Walk` skips
  the dirs above via `fs.SkipDir`.
* **Catchup walks once.** After that, fsnotify + a 2-minute sweep that
  stats only ingestible files and skips anything whose
  `SyncedOffset >= size` (JSONL) or whose `mtime` is unchanged (snapshots).
* **JSONL is append-only.** Only new bytes after `SyncedOffset` are parsed
  (4 MiB windows).
* **Snapshots rewrite in place.** If `mtime` changes, re-ship the whole
  object. Same bytes → same `idempotency_key` → server dedupe. Changed
  remotes / workflow status land as a new `session_meta` /
  `workflow_started` on the *existing* session.
* Do not parse shell command strings for file paths in v1 (noise + CPU).

## 3. Session identity

Atomic id (URL / `external_session_id`) is **not** always `sessionId`:

| Host | Atomic id | Family | Parent (`via=`) |
|---|---|---|---|
| Claude parent | file uuid | same | — |
| Claude child | `agentId` / `agent-*` stem | parent `sessionId` | `claude.isSidechain` or `claude.meta.parentAgentId` |
| Claude workflow | `wf_<id>` directory name | itself (no link is shipped) | — |
| Codex | `payload.id` | `session_id` | `parent_thread_id` → `forked_from_id` → sqlite spawn edge |
| Grok parent | session dir uuid | same | — |
| Grok child | `child_session_id` / dir | `parent_session_id` | `parent_session_id` |
| Grok workflow | `state.run_id` | parent session | `started_workflow` |

The session row stores the parent's `via` as `parent_via` (migration 031).
Codex also reads the `threads.source.thread_spawn` parent of a
`session_meta.source` subagent object, and, weakest of all, a
`<source_thread_id>` in a non-assistant prompt line (`via =
source_thread_id`). That text link and a `forked_from_id` fork are kept for
search families and copy detection but never make a session a child in the
transcript lists; a structural link met later replaces either of them, and
an edge's structural `via` is never relabelled by a later text link for the
same pair (analytics runbook §9.11). A Codex `session_meta.source` of
`{"subagent": ...}` or `{"internal": ...}` (guardian, memory consolidation,
review, compact), or a `thread_source` of `subagent` / `guardian_review`,
makes the session `spawned_subagent`. Claude's `entrypoint` (`sdk-cli` for
`claude -p`) is not read: it describes how one line was sent, and
`claude -p --resume` continues a person's session.

Kinds: `human_root | spawned_subagent | workflow_run | workflow_agent`,
ranked in that order (`stronger_kind`): a batch can raise a session's kind,
never lower it, and the session upsert only ever moves `human_root` up.

A Claude session whose external id starts with `wf_` is `workflow_run` by
its id alone (`session_kind_from_external_id`). The daemon ships a workflow's
directory (`journal.jsonl`, `state.json`, `wf_<id>.json`) under that id, and
journal lines (`{"type": "started" | "result" | "launched" | "failed", "key",
"agentId"}`) name no run, so content rules alone would leave it `human_root`
(`is_workflow_journal_line` also recognises the agent lines). The
`agent-<id>.jsonl` transcripts in the same directory are separate sessions
named by agent id and keep the ordinary rules. Migration 029 corrected the rows
stored before this rule (analytics runbook §9.8). The session list
(`GET /sessions`, rolled up by default) never lists a workflow run, nor any
other session an agent or program launched: one whose parent was captured is
reached from that parent's `/sessions/{id}/tree`, and one whose launcher was
never captured (a Claude `wf_` run included, since nothing links it to the
session that started it) is listed only by `orphans=true`, the transcripts
rail's "No captured parent" view (analytics runbook §9.11).

## 4. Repo identity

Every write is rank-gated (`REPO_SOURCE_RANKS` in
`neura/telemetry/repo_derivation.py`): a strictly higher rank replaces the
stored `(repo_owner, repo_name, repo_source)` tuple, equal ranks are
first-write-wins.

| Rank | `repo_source` | Evidence |
|---|---|---|
| 3 | `git_remote` | payload `git.repository_url` / `git_remotes` (GitHub host only) |
| 3 | `git_context` | daemon-resolved git toplevel (§4.1): the session cwd sits under a stored root |
| 2 | `mcp`, `cwd_heuristic` | MCP `repo=` slug; cwd directory shape |
| 1 | `file_paths` | modal repo of touched paths: under a stored git-context root (§4.1) first, else under a recognisable clone prefix |

Order inside one ingest batch: payload remote → `git_context` (cwd) →
cwd heuristic; then touched paths under a git-context root (when the slot
is empty or holds an unverified `file_paths` guess) → touched paths under
a clone prefix (only if still unattributed), both written as `file_paths`. A touched-path match is kept at rank
1 on purpose: at rank 3 it would lock out the session's own cwd root if
that root were uploaded later (equal ranks never replace each other).

Cwd prefixes we understand (no IO):

* `~/code/<repo>` and `~/data/code/<repo>`
* `~/.t3/worktrees/<repo>/<worktree-id>`
* in-repo `.claude/worktrees/<branch>`, `.worktrees/<branch>`, `worktrees/<branch>`

Last-path-segment fallback is last resort (never for T3 hashes).

A later remote **upgrades** a heuristic name on the existing session row.
Events already stored keep their payloads; new file-access rows use the
better repo.

### 4.1 Git contexts — `POST /api/telemetry/git-context`

The daemon resolves `git rev-parse --show-toplevel` / `--git-common-dir`
and the `origin` remote for a session's cwd and for the files it touched,
and uploads one entry per toplevel. Contract v1 (both sides implement
exactly this):

* **Auth / transport:** identical to `/events` — per-user bearer (the
  server resolves the user from the token), the same write rate limit,
  `Content-Encoding: gzip` accepted, the same wire-size middleware.
* **Body:** `{"device_id": "<uuid or empty>", "hostname": "...", "entries": [...]}`,
  at most **1 MiB** of (inflated) JSON → otherwise `413`.
* **Entries:** 1..500; more → `413 {"error": "too_many_entries"}`. Each
  entry: `root_path` (absolute toplevel), `observed_path` (informational),
  `kind` (`cwd` | `touched_path`), `remote_url`, `branch`, `commit`,
  `is_worktree`, `main_repo_path`, `captured_at`, `resolver_version` (the
  daemon ships `2`). A malformed entry (relative or `/` root, unknown
  `kind`, bad types, a NUL character in any text field, `resolver_version`
  outside `0..2^31-1`) is counted `rejected`; its siblings are still
  stored. A host stores at most 5000 roots; new roots past that are
  counted `rejected` too (updates to stored roots always go through).
* **Remote handling:** the daemon strips userinfo; the server strips it
  again and re-parses with the host-checked `parse_github_repo_url`. A
  non-GitHub or unparseable remote is stored with `repo_owner/repo_name`
  NULL and still counts as accepted.
* **Response:** `200 {"accepted", "unchanged", "rejected"}`. Upsert key
  `(user_id, hostname, root_path)`; a re-send with the same
  `(commit, branch, remote_url)` — or one older than the stored
  `captured_at` — counts `unchanged`. `captured_at` is a watermark: a
  newer same-triple re-send still advances it (so a delayed, older
  observation of a different remote cannot pass the gate afterwards), and
  an undated entry never replaces a dated row. Remotes are stripped of
  userinfo, query and fragment on the raw string (a password holding `#`,
  `?` or `/`, or an scp `user:token@host:path`, is still removed).
* **Old backend:** `404` → the daemon disables git-context upload for the
  process lifetime. `401/403` → as `/events`. `5xx` → normal backoff.

**Matching** (`neura/telemetry/git_context.py`, shared by ingest and the
sweep): same user, same hostname via the session's device (a session
with no device is never matched), cwd equal to a root or under
`root + "/"`, longest root wins. Only when the cwd matches no root are the
session's touched absolute paths matched the same way, taking the modal
repo (weighted by touch count). A cwd under a root with no GitHub
identity is still a match — it stops the touched-path fallback and yields
no `git_context` attribution.

**Which stored answers a git context may replace** (ingest and sweep
alike):

* cwd evidence (`git_context`): anything ranked < 3, *and* an earlier
  `git_context` whose longest matching root now names a different repo —
  a submodule or worktree root uploaded after the clone that contains it,
  or a root whose remote moved. `git_remote` is never replaced.
* touched-path evidence (`file_paths`): an empty slot, or a `file_paths`
  guess that no stored root vouches for. A `file_paths` value that
  already names one of the host's roots is git-verified and is not
  re-litigated by later touches (only a cwd root replaces it).

When ingest itself moves a session onto a git-context answer, it also
re-stamps `telemetry_fact_events.repo_name` of the session's earlier
batches (best-effort, under a savepoint), so a promotion that races the
background sweep cannot leave stale facts behind.

**Re-attribution on upsert:** a root is marked `reattribution_pending`
when it is inserted or its repo identity changes. After every upload a
background task (after the response) sweeps *all* pending named roots of
that user+host: sessions whose cwd or touched paths
(`telemetry_fact_knowledge_touch.extras->>'path_abs'`) fall under them and
whose stored answer the rules above allow replacing — the same rank-gated
tuple write, `primary` fan-out sync and `telemetry_fact_events.repo_name`
re-stamp as `scripts/backfill_telemetry_repo_attribution.py`. The flag is
cleared only when a sweep finishes a root uncapped and without failures,
so a capped sweep (logged as `telemetry.git_context.reattribution_capped`),
lock-timed-out rows, or a sweep lost to a restart are resumed by the
host's next upload — an identical re-send is enough. Bounds: 2000
sessions per sweep (newest activity first across both evidence kinds),
10 s statement timeouts on both candidate scans and on each chunk of
touched-path reads (at most 1000 distinct paths per session), 2 s lock
timeouts and one savepoint per session on the writes, one sweep in
flight per (user, host) with later uploads coalesced into it, and at
most two sweeps at once per API process. The outcome is logged as
`telemetry.git_context.reattributed`. Continuous aggregates are not
refreshed by the sweep.

Storage: `telemetry_git_contexts` (telemetry migration 017, unique on
`(user_id, hostname, md5(root_path))` so any admitted root length fits a
B-tree entry; 017 also widens `ck_telemetry_sessions_repo_source` and
`ck_session_repos_source` to admit `git_context`, validating them after
the DDL transaction commits).

## 5. File access

`extract_file_accesses` (pure) → `telemetry_fact_file_access`.

| Host | Read | Edit / write |
|---|---|---|
| Claude | `Read.file_path` | `Edit` / `Write` / `MultiEdit` |
| Codex | `view_image` | `patch_apply_end.changes`, `apply_patch` headers |
| Grok | `read_file.target_file` | `hunk_records.jsonl` |

Paths are stored **repo-relative**. Absolute home-dotfiles are dropped.
Only **newly accepted** events produce rows.

## 6. How to add a provider shape

1. Add a redacted fixture to `tests/test_file_access.py` / `tests/test_chat_network.py`.
2. Teach `daemons/code-telemetry/internal/parser` the line type (or leave `raw_event`).
3. If it is a new on-disk file: allow-list it in `sources.go` (`IsSnapshot` or `*.jsonl`). Add a skip-dir if the tree is huge.
4. Extend `chat_network.py` / `file_access.py` with a `via=` tag. Do not special-case the UI.
5. Seed `tool_taxonomy` in a new telemetry migration (`ON CONFLICT DO NOTHING`).
6. Backfill is optional and **must** be idempotent (`ON CONFLICT DO NOTHING` / `DO UPDATE` on `source_event_id`). Never DELETE events to “fix” identity.

If a field is undeclared-but-real (Claude `workflow_progress`), parse it
defensively and keep the raw payload.

### Golden derivation fixtures

Step 1 above has a second half: every new provider shape also needs a
**golden pair** under `tests/fixtures/telemetry/`.

* `tests/fixtures/telemetry/<provider>/<name>.json` — the input, shaped
  like the daemon's upload: `{event_type, provider, payload}`, where
  `payload` is verbatim `EventUpload.payload`.
* `tests/fixtures/telemetry/expected/<provider>__<name>.json` — the full
  derived `FactEvent`, all 32 persisted columns, **including the NULL
  ones**. The NULLs are the point: a vendor that starts nulling a column
  nobody asserts on is otherwise invisible.

`tests/test_telemetry_golden_fixtures.py` discovers both sides by glob —
dropping a file in is enough, there is no list to maintain — drives the
real `neura.telemetry.derivation.derive`, and asserts full-dict equality
so pytest prints a readable diff.

Fixtures must be **synthetic**: no real prompt text, repo or file paths
(use `/work/example-repo/src/app.py`), branch names (`feature/example`),
hostnames, emails or key-shaped strings; UUIDs are deterministic
literals.

After an *intentional* derivation change, regenerate:

```bash
NEURA_UPDATE_GOLDEN=1 GITHUB_WEBHOOK_SECRET=x \
  uv run pytest tests/test_telemetry_golden_fixtures.py --no-cov
```

Without that env var the test only asserts and never writes. A golden
diff you did **not** intend is the signal that a vendor changed its
JSONL — read it alongside the `telemetry.ingest.unknown_shape` log line
and the `/health` shape-drift fields before touching the extractor.

## 7. Tests to run

```bash
# From the Neura worktree
GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest \
  tests/test_chat_network.py tests/test_file_access.py \
  tests/test_repo_derivation.py tests/test_telemetry_derivation.py \
  tests/test_telemetry_git_context.py tests/test_api_telemetry_git_context.py -q

# DB-gated (needs a migrated telemetry DB): git-context upsert, ingest
# attribution, re-attribution sweep, migration 017 round-trip
TELEMETRY_TEST_DATABASE_URL=postgresql://... GITHUB_WEBHOOK_SECRET=x \
  uv run pytest tests/test_telemetry_git_context_repo.py --no-cov -q

# Daemon
cd daemons/code-telemetry && go test ./internal/sources ./internal/parser ./internal/daemon
```
