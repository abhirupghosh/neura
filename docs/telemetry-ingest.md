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
last_updated: '2026-08-18'
human_summary: How the laptop daemon and Neura API ingest Claude, Codex, and Grok
  transcripts incrementally, what we refuse to open on disk, and how to add a new
  extractor when a provider changes shape.
machine_summary: Keep-all JSONL plus a sidecar allow-list. Identity, edges, repo
  remotes, and file accesses are derived from payload and are recomputable.
  Existing sessions append. Source homes are walked with skip-dirs.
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
        │  POST /api/telemetry/events
        ▼
telemetry_events         append-only JSONL line (or sidecar object)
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

* **No `git` subprocess.** Remotes come from the payload (`session_meta.git`,
  Grok `git_remotes`, MCP `repo=`).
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
| Claude workflow | `runId` (`wf_*`) | parent session | `started_workflow` |
| Codex | `payload.id` | `session_id` | `parent_thread_id` → `forked_from_id` → sqlite spawn edge |
| Grok parent | session dir uuid | same | — |
| Grok child | `child_session_id` / dir | `parent_session_id` | `parent_session_id` |
| Grok workflow | `state.run_id` | parent session | `started_workflow` |

Kinds: `human_root | spawned_subagent | workflow_run | workflow_agent`.

## 4. Repo identity

Priority: `git.repository_url` / `git_remotes` / MCP `repo=` (`repo_source=git_remote|mcp`)
then cwd heuristic (`repo_source=cwd_heuristic`).

Cwd prefixes we understand (no IO):

* `~/code/<repo>` and `~/data/code/<repo>`
* `~/.t3/worktrees/<repo>/<worktree-id>`
* in-repo `.claude/worktrees/<branch>`, `.worktrees/<branch>`, `worktrees/<branch>`

Last-path-segment fallback is last resort (never for T3 hashes).

A later remote **upgrades** a heuristic name on the existing session row.
Events already stored keep their payloads; new file-access rows use the
better repo.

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
  tests/test_repo_derivation.py tests/test_telemetry_derivation.py -q

# Daemon
cd daemons/code-telemetry && go test ./internal/sources ./internal/parser ./internal/daemon
```
