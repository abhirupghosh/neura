/**
 * Telemetry API client + SWR hooks for the `/transcripts` UI (NEURA-651).
 *
 * Mirrors the shapes returned by `src/neura/server/api_telemetry.py`:
 *
 *   GET /api/telemetry/sessions?tool=&cursor=&limit=
 *     → { sessions: TelemetrySession[]; next_cursor: string | null }
 *
 *   GET /api/telemetry/sessions/{id}/events?after_seq=&limit=
 *     → { events: TelemetryEvent[]; next_after_seq: number | null }
 *     → 404 only when the session does not exist.
 *
 * Transcripts are team-readable (D2, 2026-10-03): any signed-in user can
 * list (`scope=team`), open and search any teammate's sessions. Payloads,
 * subjects and snippets arrive redacted from the backend for every viewer.
 *
 * All fetches route through the Next.js server-side proxy at
 * `/api/proxy/*`, which signs the per-user identity into FastAPI via
 * HMAC. Callers never see the API auth token directly.
 */

import useSWR from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type TelemetryTool = "claude" | "codex" | "grok" | "cursor" | "devin";

/** Whose sessions a read covers: the caller's, or the whole team's. */
export type TranscriptScope = "mine" | "team";

/**
 * Who spoke an L1 session-text unit — the natural-language projection search
 * runs over. `parent_agent` is a subagent's brief from the agent that spawned
 * it; `compaction` is a Claude context-compaction summary.
 */
export type TelemetryTextSpeaker =
  | "human"
  | "parent_agent"
  | "assistant"
  | "compaction"
  | "reasoning";

export type TelemetrySessionKind =
  | "human_root"
  | "spawned_subagent"
  | "workflow_run"
  | "workflow_agent";

export type TelemetryToolClass =
  | "shell"
  | "file_read"
  | "file_edit"
  | "file_write"
  | "search"
  | "subagent"
  | "plan"
  | "mcp"
  | "browser"
  | "network"
  | "other";

/** The named event classes accepted by `telemetry_events.type`. */
export type TelemetryEventType =
  | "user_message"
  | "assistant_message"
  | "system_message"
  | "tool_call"
  | "tool_result"
  | "subagent_spawn"
  | "permission_mode_change"
  | "plan_update"
  | "interruption"
  | "agent_question"
  | "hook_event"
  | "tool_denial"
  | "session_meta"
  | "turn_context"
  | "mcp_call"
  | "attachment"
  | "response_item"
  | "event_msg"
  | "exec_command_begin"
  | "exec_command_end"
  | "patch_apply"
  | "reasoning"
  | "token_usage"
  | (string & {});

export interface TelemetryResumeSource {
  tailnet: string;
  is_session_host: boolean;
  command: string;
}

export interface TelemetrySessionResume {
  available: boolean;
  reason: string | null;
  tool: string | null;
  resume_id: string | null;
  hostname: string | null;
  tailnet: string | null;
  command: string | null;
  sources: TelemetryResumeSource[];
}

/** One non-primary repository of a session (`telemetry_session_repos`). */
export interface TelemetrySessionRepoRef {
  repo_owner: string | null;
  repo_name: string;
  role: "extra" | "secondary" | (string & {});
  source: string | null;
  /** jev's probability for a `source: "jev"` row; null for deterministic rows. */
  confidence: number | null;
}

export interface TelemetrySession {
  id: string;
  user_id: string;
  device_id: string | null;
  hostname?: string | null;
  resume?: TelemetrySessionResume | null;
  tool: TelemetryTool;
  external_session_id: string;
  started_at: string | null;
  last_event_at: string | null;
  cwd: string | null;
  repo_owner: string | null;
  repo_name: string | null;
  branch: string | null;
  base_commit: string | null;
  created_at: string;
  /**
   * Canonical repository identity resolved by the backend's repo-matching
   * layer (commit 25c910b). `repo_full_name` is `owner/repo`; these are
   * null when the session couldn't be matched to a known canonical repo.
   *
   * NOTE: the older `repo_owner` field above is the cwd-derived DB column
   * and stays null for canonical purposes — prefer `repo_owner_canonical`
   * / `repo_full_name` when surfacing repo identity.
   */
  repo_full_name: string | null;
  repo_owner_canonical: string | null;
  repo_matched: boolean;
  /**
   * How `repo_name` was attributed: `git_remote`, `git_context`,
   * `cwd_heuristic`, `mcp`, `file_paths`, or `jev` — read from the transcript
   * by the evaluation model (telemetry migration 028), the weakest source.
   */
  repo_source?: string | null;
  /**
   * Other repositories the session worked in ("also touched"): path-prefix
   * `extra` rows and jev `secondary` rows. Only `GET /sessions/{id}` fills it.
   */
  also_touched?: TelemetrySessionRepoRef[];
  kind?: TelemetrySessionKind | string | null;
  family_id?: string | null;
  parent_external_id?: string | null;
  workflow_id?: string | null;
  nick?: string | null;
  originator?: string | null;
  github_issue?: string | null;
  first_speaker?: string | null;
  first_prompt_preview?: string | null;
  /** Display name of `user_id`; null when the backend could not resolve it. */
  owner_name?: string | null;
  /**
   * Title / outcome of the family digest when this session is a digested
   * family root (telemetry migration 025). Shown in place of the prompt.
   */
  digest_title?: string | null;
  digest_outcome?: TelemetryDigestOutcome | (string & {}) | null;
  /**
   * Per-session rollup LEFT JOINed from `telemetry_fact_sessions`, plus the
   * subagent `child_count`. All optional: a session with no fact row — or a
   * half-migrated database — leaves them undefined and `outcome` stays null.
   */
  duration_sec?: number | null;
  turn_count?: number | null;
  tool_call_count?: number | null;
  error_count?: number;
  stuck?: boolean;
  child_count?: number;
  outcome?: TelemetrySessionOutcome | null;
  /** See {@link TelemetryOrphanReason}. */
  orphan_reason?: TelemetryOrphanReason | null;
}

/**
 * Why an agent-launched session has no parent page to live on. Set only on a
 * session something launched whose launcher was never captured:
 *
 * - `parent_not_captured`: it names the session that launched it, and that
 *   session was never uploaded.
 * - `automated`: a program or an agent started it (`codex exec`, Codex
 *   launched by Claude Code, a Codex guardian or review thread,
 *   a workflow run), and it names no session that launched it.
 *
 * Every other agent run lives on its parent's page; these are listed apart,
 * behind the rail's "No captured parent" toggle.
 */
export type TelemetryOrphanReason = "parent_not_captured" | "automated";

/**
 * Derived session outcome (backend `_derive_session_outcome`). Deliberately
 * has no `completed` member: nothing in the event stream records whether the
 * user got what they wanted, so "the session stopped" is the strongest claim
 * the data supports. `null` means there is no fact row at all — the UI renders
 * no pill rather than a guess.
 */
export type TelemetrySessionOutcome = "active" | "interrupted" | "stuck" | "ended";

/**
 * How a session family ended, as its digest judges it (telemetry migration
 * 025). Unlike {@link TelemetrySessionOutcome} this is a reading of the
 * conversation by a model, not a fact from the event stream.
 */
export type TelemetryDigestOutcome =
  | "shipped"
  | "partial"
  | "abandoned"
  | "exploratory"
  | "unknown";

/**
 * `GET /api/telemetry/sessions/{id}/digest` — the LLM-written page for the
 * session's family, redacted. Any member resolves to the family root
 * (`is_root` says whether `session_id` is it). 404 means no digest yet.
 */
export interface TelemetrySessionDigest {
  session_id: string;
  family_root_session_id: string;
  is_root: boolean;
  title: string;
  goal: string;
  outcome: TelemetryDigestOutcome | (string & {});
  summary_md: string;
  decisions: { what: string; why: string; alternatives_rejected: string[] }[];
  dead_ends: { tried: string; why_failed: string }[];
  gotchas: { symptom: string; cause: string; fix: string }[];
  follow_ups: string[];
  artifacts: {
    repos: string[];
    branches: string[];
    prs: { repo: string; number: number; url: string; confidence: string }[];
    commits: { sha: string; repo: string | null; branch: string | null }[];
    files_touched: string[];
  };
  model: string;
  prompt_version: string;
  generated_at: string;
  source_watermark: string | null;
  source_sessions: number;
  family_started_at: string | null;
  family_last_activity_at: string | null;
}

export interface TelemetrySessionTreeNode {
  session: TelemetrySession;
  rel?: string | null;
  via?: string | null;
}

export interface TelemetrySessionTree {
  session: TelemetrySession;
  ancestors: TelemetrySessionTreeNode[];
  children: TelemetrySessionTreeNode[];
}

export interface TelemetryFileHotspot {
  path_rel: string;
  access: string;
  n: number;
  last_at: string | null;
  lines_added: number;
  lines_removed: number;
}

export interface TelemetryMemoryFile {
  locator: string;
  role?: string | null;
  scope?: string | null;
  project_key?: string | null;
  action?: string | null;
  via?: string | null;
  on_path?: string | null;
  bytes?: number | null;
  lines?: number | null;
  sha256?: string | null;
  content?: string | null;
  occurred_at?: string | null;
  path_abs?: string | null;
  provider?: string | null;
}

export interface TelemetrySessionListRow {
  id: string;
  /** Owner — a team-scoped list mixes users' sessions. */
  user_id?: string | null;
  owner_name?: string | null;
  /** Same digest label as {@link TelemetrySession} — see the note there. */
  digest_title?: string | null;
  digest_outcome?: TelemetryDigestOutcome | (string & {}) | null;
  tool: TelemetryTool;
  external_session_id: string;
  started_at: string | null;
  last_event_at: string | null;
  cwd: string | null;
  repo_owner: string | null;
  repo_name: string | null;
  branch: string | null;
  repo_full_name?: string | null;
  repo_owner_canonical?: string | null;
  repo_matched?: boolean;
  kind?: TelemetrySessionKind | string | null;
  nick?: string | null;
  parent_external_id?: string | null;
  first_prompt_preview?: string | null;
  github_issue?: string | null;
  /** Same rollup as {@link TelemetrySession} — see the note there. */
  duration_sec?: number | null;
  turn_count?: number | null;
  tool_call_count?: number | null;
  error_count?: number;
  stuck?: boolean;
  child_count?: number;
  outcome?: TelemetrySessionOutcome | null;
  /** See {@link TelemetryOrphanReason}. */
  orphan_reason?: TelemetryOrphanReason | null;
}

export type TelemetrySpeaker =
  | "human"
  | "parent_agent"
  | "teammate"
  | "injected"
  | "system"
  | "tool_result"
  /** A harness notice about background work (`<task-notification>`), not a person. */
  | "task_notification"
  | "unknown";

/**
 * One block of a turn, as projected by the backend's summary mode
 * (`_summarize_payload_blocks` in `src/neura/server/api_telemetry.py`).
 *
 * Vendor-neutral: a Claude `message.content` entry, a Codex response
 * item, and a Grok `tool_calls` entry all land in the same four shapes,
 * so the conversation reader pairs `tool_use.id` to
 * `tool_result.tool_use_id` without caring which CLI produced the line.
 * `truncated` is the backend's own cap marker (24 blocks per event).
 */
export type TelemetrySummaryBlock =
  /**
   * `truncated` says the server CLIPPED this text. Summary mode is the only
   * mode the conversation view requests, so without the flag there is no way
   * to tell an answer that fit the 500-char cap from one whose tail was
   * dropped — and no way to offer the full payload that still has it.
   */
  | { type: "text"; text: string; truncated?: true }
  | { type: "thinking"; text?: string; redacted?: true; truncated?: true }
  | {
      type: "tool_use";
      id?: string;
      name: string;
      input_summary?: string;
      /**
       * A replace-style hunk for an edit: every old line `-`-prefixed, every
       * new line `+`-prefixed, capped server-side at 40 lines. Rides NEXT TO
       * `input_summary` rather than inside it — that string has a strict
       * `key=value` grammar the reader parses by splitting on known keys, so
       * a multi-line value there would break every card in the session.
       */
      diff_preview?: string;
    }
  | {
      type: "tool_result";
      tool_use_id?: string;
      is_error?: true;
      text?: string;
      truncated?: true;
    }
  | { type: "truncated"; dropped: number };

/**
 * A *view* over `TelemetryEvent.payload` when `payload_mode === "summary"`,
 * not a replacement for it: the payload stays `Record<string, unknown>` on
 * the wire and several call sites index it freely. The extractor in the
 * conversation reader applies this shape after checking `_summary`.
 *
 * Every field is optional because the backend only emits what the raw
 * line actually carried.
 */
export interface TelemetrySummaryPayload {
  _summary: true;
  /** Flattened turn text — legacy, kept for the scanning views. */
  text?: string;
  role?: string;
  /** First tool name only; `blocks` carries every call. */
  name?: string;
  input_summary?: string;
  type?: string;
  status?: string;
  /** Present when it adds to `type` — e.g. `compact_boundary`. */
  subtype?: string;
  blocks?: TelemetrySummaryBlock[];
  exit_code?: number;
  duration_ms?: number;
  /** The post-compaction summary turn. */
  isCompactSummary?: true;
  uuid?: string;
  parentUuid?: string;
  isSidechain?: true;
}

export interface TelemetryEvent {
  id: string;
  session_id: string;
  seq: number;
  type: TelemetryEventType;
  /** The original JSONL line emitted by the daemon, verbatim. */
  payload: Record<string, unknown>;
  payload_mode?: "summary" | "full";
  occurred_at: string;
  ingested_at: string;
  /** Authorship on user_message facts. Empty userType is unknown, not human. */
  speaker?: TelemetrySpeaker | null;
  /**
   * Branch classification from the backend's DAG walk. `abandoned` means the
   * event sits on a subtree the user rewound away from, so it is not part of
   * the final conversation. Absent on older backends and on tools that emit no
   * parent chain — treat a missing value as `active`.
   */
  branch?: "active" | "abandoned";
  /** Identifies which rewound subtree an `abandoned` event belongs to. */
  fork_id?: string | null;
}

/** One rewound subtree in the whole-session inventory (not page-scoped). */
export interface TelemetryFork {
  fork_id: string;
  start_seq: number;
  end_seq: number;
  event_count: number;
  /** Seq of the active event the conversation resumed from. */
  rejoin_seq: number;
}

export interface SessionListResponse {
  sessions: TelemetrySessionListRow[];
  next_cursor: string | null;
}

/** A highlighted span of a snippet, in UTF-16 code units (`String.slice`). */
export interface TelemetrySearchHighlight {
  offset: number;
  length: number;
}

/** One matching message inside a family hit — enough to deep-link it. */
export interface TelemetryFamilyMatch {
  session_id: string;
  /** Source event to jump to (`?seq=`), in `session_id`'s transcript. */
  seq: number;
  /**
   * One event can yield several units (reasoning and assistant text, a long
   * text split), so `(session_id, seq, unit_index)` identifies a match.
   */
  unit_index?: number;
  event_id?: string | null;
  speaker: TelemetryTextSpeaker | string;
  occurred_at: string | null;
  snippet: string;
  highlights?: TelemetrySearchHighlight[];
  is_root?: boolean;
  tool?: TelemetryTool | string | null;
  kind?: TelemetrySessionKind | string | null;
  parent_external_id?: string | null;
  /** The matched session's agent name, so a child match can say which child. */
  nick?: string | null;
}

/**
 * A family's digest as a search hit shows it. `snippet` / `highlights` are set
 * when the digest itself matched the query (`matched`).
 */
export interface TelemetryFamilyDigest {
  title: string;
  outcome: TelemetryDigestOutcome | (string & {});
  matched?: boolean;
  snippet?: string | null;
  highlights?: TelemetrySearchHighlight[];
}

/**
 * One session FAMILY (a root session and its subagent / workflow runs)
 * matching a cross-session search. `session` is the family root — its digest
 * title (else its subject) is the family title — and `matches` are the
 * best-matching messages, best first. The flat `seq` / `snippet` fields repeat
 * `matches[0]`, which may sit in a subagent's transcript rather than the
 * root's. A family that matched only in its digest has no `matches`; its flat
 * fields carry the digest snippet with `event_type: "digest"` and `seq: -1`.
 */
export interface TelemetryMessageSearchHit {
  session: TelemetrySessionListRow;
  family_root_session_id?: string;
  event_id: string | null;
  seq: number;
  event_type: string;
  speaker?: TelemetryTextSpeaker | string | null;
  occurred_at: string | null;
  snippet: string;
  highlights?: TelemetrySearchHighlight[];
  /**
   * Matching messages across the family, and how many of its sessions
   * matched. `session_count` counts MATCHED sessions only — the root among
   * them only when it matched too — so it is not "1 root + N subagents".
   */
  match_count: number;
  session_count?: number;
  rank?: number;
  matches?: TelemetryFamilyMatch[];
  digest?: TelemetryFamilyDigest | null;
  hostname?: string | null;
}

export interface SessionMessageSearchResponse {
  hits: TelemetryMessageSearchHit[];
  next_cursor: string | null;
  /**
   * `complete`: every session in scope was searched through its latest
   * activity, as of `indexed_through`. `partial`: some sessions in scope have
   * text the search could not see (`stale_sessions`, `pending_sessions`),
   * some session digests await re-redaction (`stale_digests`), or `capped` —
   * results may be incomplete. `timed_out`: the query matched too
   * much text to rank in time, or the server was busy — ask for a more
   * specific one, or retry. `skipped`: too short, only stop words, or only
   * exclusions (`-wip`). `unavailable`: the session-text index is not
   * deployed on this backend. Mirrors `FamilySearchScan` in
   * `neura.telemetry.transcript_types`.
   */
  body_scan?: "complete" | "partial" | "timed_out" | "skipped" | "unavailable";
  /** Families matching across every page (0 when this page is empty). */
  total?: number;
  /** Sessions in scope awaiting re-indexing under newer rules, left out. */
  stale_sessions?: number;
  /**
   * Sessions in scope with text not indexed yet: activity since their last
   * hourly projection, never indexed, or a failed / in-progress indexing.
   */
  pending_sessions?: number;
  /** When the hourly indexing last completed (ISO), or null if never. */
  indexed_through?: string | null;
  /** The query matched more messages than one search ranks. */
  capped?: boolean;
  /**
   * Session digests in scope stored under older redaction rules: not searched
   * until the hourly job re-redacts them.
   */
  stale_digests?: number;
}

/** A teammate a transcript reader can filter by. */
export interface TelemetryTeamMember {
  user_id: string;
  name: string;
}

export interface TelemetryTeamResponse {
  members: TelemetryTeamMember[];
}

/**
 * One in-session search hit (Project 031, Lane A item A2).
 *
 * `snippet_offset` is the match position *within `snippet`*, computed by the
 * backend against the untruncated payload. Consumers highlight from that
 * offset instead of re-searching the string: the snippet is a window cut out
 * of a much larger body, so a re-search can land on a different occurrence or
 * on none at all. `-1` means "no offset available" — render without a mark.
 */
export interface SessionEventSearchHit {
  event_id: string;
  seq: number;
  type: string;
  occurred_at: string | null;
  snippet: string;
  /**
   * Where the match sits in `snippet`, and how long it runs, both in UTF-16
   * CODE UNITS — the unit `String.prototype.slice` indexes by, so these can be
   * used directly without re-deriving either. `snippet_offset` is `-1` when
   * the server's clip straddled the match. `match_length` measures the
   * whitespace-collapsed needle (what the snippet was actually searched for),
   * not the raw query; optional so a response predating the field still
   * type-checks.
   */
  snippet_offset: number;
  match_length?: number;
  /** Who spoke the matched text; null for a not-yet-indexed event. */
  speaker?: TelemetryTextSpeaker | string | null;
}

export interface SessionEventSearchResponse {
  hits: SessionEventSearchHit[];
  next_after_seq: number | null;
  /**
   * `timed_out` means the scan was aborted by the statement timeout, so the
   * result set is partial and "no more matches" would be a lie. `partial`
   * means the scan stopped at its batch or time bound with events left
   * unread: `next_after_seq` continues it, and an empty page is "nothing so
   * far", not "nothing in the session". `complete` never carries a cursor
   * for unread events. Mirrors `SessionSearchScan` in
   * `neura.telemetry.transcript_types`.
   */
  scan: "complete" | "partial" | "timed_out" | "skipped";
}

export interface EventListResponse {
  events: TelemetryEvent[];
  next_after_seq: number | null;
  /** Whole-session fork inventory, repeated on every page. */
  forks?: TelemetryFork[];
  /**
   * Whether branch classification ran. `unavailable` means the tool emits no
   * parent chain (Codex/Grok) and the reader must look exactly as it did
   * before branching existed; `degraded` means the walk was attempted and
   * failed, so every event stays inline and we say so.
   */
  branching?: "computed" | "unavailable" | "degraded";
  /**
   * Opaque identity of the classification that stamped this page. It changes
   * when the session's lineage is re-walked — a rewind landing mid-read — which
   * is the reader's only cue that stamps carried by pages it already collected
   * describe a session shape that no longer exists. Optional, like `forks` and
   * `branching`, so a backend predating it still type-checks.
   */
  branch_version?: string;
  /**
   * Epoch seconds at which that classification was computed. `branch_version`
   * says only *whether* two classifications differ; this says which is newer,
   * which is what the re-stamp needs — the whole-session map can be ahead of
   * a frozen events page or behind it, and applying it unconditionally puts a
   * superseded shape back over stamps that were right. Absent (`undefined` →
   * treated as 0) on a backend predating it, which degrades to the old
   * map-always-wins behaviour.
   */
  branch_classified_at?: number;
}

/**
 * One row in the repo-grouping landing view (NEURA-657).
 *
 * Backend (NEURA-656) groups the caller's telemetry sessions by a derived
 * `repo_key` (typically `owner/name`, or the cwd basename when the daemon
 * couldn't identify a repo). The sentinel `"__none__"` collects sessions
 * with no repo attribution at all.
 */
export interface TelemetryRepo {
  repo_key: string;
  /** Every session in the repo, agent runs included. */
  session_count: number;
  /**
   * Rows the rolled-up list (the default) renders for this repo: the
   * sessions people started whose family has any session in the repo, the
   * same family match the list applies.
   *
   * This is the number to label a facet row or a repo header with.
   * `session_count` counts agent runs the list folds under their parent, so
   * it advertises a total the list can never reach: a repo with 342
   * sessions, 200 of them spawned subagents, rendered ~142 rows under a
   * "342 sessions" heading. Optional because a backend that predates the
   * field simply omits it; callers fall back to `session_count`.
   */
  root_session_count?: number;
  /**
   * Rows the "No captured parent" view (`orphans`) renders for this repo:
   * agent runs whose launcher was never captured. Optional for an older
   * backend.
   */
  orphan_root_count?: number;
  last_event_at: string | null;
  tools: TelemetryTool[];
  /**
   * Canonical repository identity from the backend's repo-matching layer
   * (commit 25c910b). When `matched` is true, `repo_full_name`
   * (`owner/repo`) and `repo_owner` carry the canonical identity and the
   * card can link to GitHub. `ambiguous` means the derived key mapped to
   * more than one candidate, so we should NOT present it as canonical.
   */
  repo_full_name: string | null;
  repo_owner: string | null;
  matched: boolean;
  ambiguous: boolean;
  /**
   * True when this key is some session's own `repo_name`; false when it
   * only ever appeared as an `extra` path-prefix repo (a session in
   * `neura` that touched files under `~/code/agent-skills`
   * records `agent-skills` as an extra).
   *
   * Load-bearing for the analytics Repo filter: the CAGGs stamp
   * `telemetry_fact_events.repo_name` from the *primary* repo only, and
   * extras are written precisely when they differ from it — so an
   * extra-only key can never match an `/agg/*` `repo_name` filter.
   * Offering one would render every chart empty with no explanation.
   * Optional so an older backend deserialises; treat `undefined` as
   * primary, matching the server-side default.
   */
  is_primary?: boolean;
}

export interface TelemetryReposResponse {
  repos: TelemetryRepo[];
}

/** Sentinel `repo_key` for sessions where the server couldn't identify a repo. */
export const UNATTRIBUTED_REPO_KEY = "__none__";

// ---------------------------------------------------------------------------
// Fetcher
// ---------------------------------------------------------------------------

/**
 * Lightweight typed wrapper around `fetch`. The Next.js dashboard runs in
 * the browser, so we resolve the proxy path relative to the current origin
 * (matches the pattern in `frontend/src/lib/api.ts`).
 *
 * On 404 the caller wants to render a "not found" state, so we surface the
 * status by attaching it to the thrown Error — SWR's `error` will then
 * carry `{ status: 404 }` for the page to branch on.
 */
function proxyErrorMessage(body: string): string {
  const trimmed = body.trim();
  if (!trimmed) return "Request failed";
  try {
    const parsed = JSON.parse(trimmed) as { error?: unknown; detail?: unknown };
    if (typeof parsed.error === "string" && parsed.error.trim()) {
      return parsed.error;
    }
    if (typeof parsed.detail === "string" && parsed.detail.trim()) {
      return parsed.detail;
    }
  } catch {
    /* raw body */
  }
  return trimmed;
}

class TelemetryApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(proxyErrorMessage(message));
    this.status = status;
    this.name = "TelemetryApiError";
  }
}

/**
 * NEURA-654: route fetches through `fetcherWithRetry` so transient 429s
 * from bursty SWR remounts (3-7 hooks per preset × 20-30 req/5s on
 * preset switches) are swallowed by the helper's exponential backoff
 * instead of bubbling up to the UI.
 */
async function fetcher<T>(path: string): Promise<T> {
  return fetcherWithRetry<T, TelemetryApiError>(
    path,
    (status, body) => new TelemetryApiError(status, body),
  );
}

// ---------------------------------------------------------------------------
// SWR hooks
// ---------------------------------------------------------------------------

export interface UseTelemetrySessionsOptions {
  /**
   * `team` lists every teammate's sessions; omitted (or `mine`) keeps the
   * backend's self-scoped default and the cache key unchanged.
   */
  scope?: TranscriptScope;
  /** Only this owner's sessions (meaningful with `scope: "team"`). */
  userId?: string;
  tool?: TelemetryTool;
  cursor?: string;
  limit?: number;
  view?: "summary" | "full";
  /**
   * Filter sessions to a single derived repo (NEURA-657). Pass the sentinel
   * {@link UNATTRIBUTED_REPO_KEY} to fetch sessions with no repo attribution.
   */
  repoKey?: string;
  /**
   * List family roots only: an agent run (subagent, workflow run, workflow
   * agent) is never a row, it lives on its parent's page
   * (`/sessions/{id}/tree`). The backend defaults to this too; the hook still
   * sends it explicitly (`true` / `false`) so a backend that predates the
   * default flip cannot hand the UI a flat list.
   */
  rollUpChildren?: boolean;
  /**
   * With `rollUpChildren`: list the agent runs whose launcher was never
   * captured (`orphan_reason` set) instead of the sessions people started.
   */
  orphans?: boolean;
  /** ISO instant — only sessions whose last event landed at/after it. */
  since?: string;
  /** Only sessions with hook blocks, tool denials or a detected stuck loop. */
  hasErrors?: boolean;
  /** Only sessions carrying a GitHub issue reference. */
  hasIssueRef?: boolean;
}

/**
 * Fetch one page of telemetry sessions for the authenticated user.
 *
 * Pages are composed client-side: the page that owns this hook collects
 * pages in a state array and re-invokes with the most recent
 * `next_cursor`. This keeps the hook itself dumb and cacheable.
 */
export function useTelemetrySessions(opts: UseTelemetrySessionsOptions = {}) {
  const {
    scope,
    userId,
    tool,
    cursor,
    limit = 50,
    repoKey,
    view = "full",
    rollUpChildren = true,
    orphans,
    since,
    hasErrors,
    hasIssueRef,
  } = opts;
  const qs = new URLSearchParams();
  if (scope === "team") qs.set("scope", "team");
  if (userId) qs.set("user_id", userId);
  if (tool) qs.set("tool", tool);
  if (cursor) qs.set("cursor", cursor);
  if (repoKey) qs.set("repo_key", repoKey);
  qs.set("view", view);
  qs.set("limit", String(limit));
  // Facets are serialised only when truthy, so the SWR cache key for an
  // unfiltered list stays byte-stable across callers that pass nothing.
  // Always explicit: the backend's default is rolled up now, but a deploy
  // that lands the frontend first would otherwise read the old flat default.
  qs.set("roll_up_children", rollUpChildren ? "true" : "false");
  if (rollUpChildren && orphans) qs.set("orphans", "true");
  if (since) qs.set("since", since);
  if (hasErrors) qs.set("has_errors", "true");
  if (hasIssueRef) qs.set("has_issue_ref", "true");
  const path = `/api/proxy/telemetry/sessions?${qs.toString()}`;
  return useSWR<SessionListResponse, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    refreshInterval: 15000,
    dedupingInterval: 8000,
  });
}

/** Facets of {@link useTelemetrySessions} a count can carry (no paging). */
export type UseTelemetrySessionCountOptions = Omit<
  UseTelemetrySessionsOptions,
  "cursor" | "limit" | "view"
>;

/** The SWR key of {@link useTelemetrySessionCount}; facets only when set. */
export function sessionCountKey(opts: UseTelemetrySessionCountOptions = {}): string {
  const { scope, userId, tool, repoKey, rollUpChildren = true, orphans, since, hasErrors, hasIssueRef } =
    opts;
  const qs = new URLSearchParams();
  if (scope === "team") qs.set("scope", "team");
  if (userId) qs.set("user_id", userId);
  if (tool) qs.set("tool", tool);
  if (repoKey) qs.set("repo_key", repoKey);
  qs.set("roll_up_children", rollUpChildren ? "true" : "false");
  if (rollUpChildren && orphans) qs.set("orphans", "true");
  if (since) qs.set("since", since);
  if (hasErrors) qs.set("has_errors", "true");
  if (hasIssueRef) qs.set("has_issue_ref", "true");
  return `/api/proxy/telemetry/sessions/count?${qs.toString()}`;
}

/**
 * How many rows {@link useTelemetrySessions} would page through for the same
 * facets. The transcripts rail prints it beside "No captured parent" so the
 * number is the length of the list that toggle opens.
 */
export function useTelemetrySessionCount(opts: UseTelemetrySessionCountOptions = {}) {
  return useSWR<{ count: number }, TelemetryApiError>(sessionCountKey(opts), fetcher, {
    revalidateOnFocus: false,
    refreshInterval: 30000,
    dedupingInterval: 8000,
  });
}

/**
 * Fetch the repo-grouping landing view (NEURA-657). Returns one entry per
 * derived `repo_key` for the caller, sorted by `last_event_at DESC`.
 *
 * If the backend hasn't deployed the endpoint yet, SWR's `error` will
 * carry `{ status: 404 }` and callers should render a "rolling out"
 * state rather than crashing.
 */
export function useTelemetryRepos(opts: { scope?: TranscriptScope; userId?: string } = {}) {
  const qs = new URLSearchParams();
  if (opts.scope === "team") qs.set("scope", "team");
  if (opts.userId) qs.set("user_id", opts.userId);
  const query = qs.toString();
  const path = `/api/proxy/telemetry/repos${query ? `?${query}` : ""}`;
  return useSWR<TelemetryReposResponse, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    refreshInterval: 30000,
    dedupingInterval: 8000,
  });
}

/** Teammates whose sessions a reader can filter by (every active user). */
export function useTelemetryTeam() {
  return useSWR<TelemetryTeamResponse, TelemetryApiError>(
    "/api/proxy/telemetry/team",
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 60000 },
  );
}

export interface UseTelemetryMessageSearchOptions {
  cursor?: string;
  limit?: number;
  /**
   * `mine` narrows to the caller's own sessions. Omitted means the backend's
   * default — the whole team — and keeps the key free of the parameter.
   */
  scope?: TranscriptScope;
  /** Only this teammate's sessions. */
  userId?: string;
  /** Derived repo key, or {@link UNATTRIBUTED_REPO_KEY}. */
  repoKey?: string;
  branch?: string;
  tool?: TelemetryTool;
  /** Keep messages spoken by any of these speakers. */
  speakers?: TelemetryTextSpeaker[];
  /** ISO instant — only text at/after it (`from`). */
  since?: string;
  /** Only families with a linked pull request. */
  hasPr?: boolean;
}

/**
 * The SWR key for one page of cross-session search results. Exported for the
 * same reason as {@link sessionEventSearchKey}: "Retry" resets the
 * accumulator to page 1 and therefore has to revalidate a key the hook is not
 * currently bound to.
 *
 * Facets are serialised only when set, after `q` / `cursor` / `limit`, so an
 * unfiltered team search keeps the exact key older callers built.
 */
export function messageSearchKey(
  q: string | null | undefined,
  opts: UseTelemetryMessageSearchOptions = {},
): string | null {
  const { cursor, limit = 30, scope, userId, repoKey, branch, tool, speakers, since, hasPr } =
    opts;
  const query = q?.trim() ?? "";
  if (query.length < 2) return null;
  const qs = new URLSearchParams();
  qs.set("q", query);
  if (cursor) qs.set("cursor", cursor);
  qs.set("limit", String(limit));
  if (scope === "mine") qs.set("scope", "mine");
  if (userId) qs.set("user_id", userId);
  if (repoKey) qs.set("repo_key", repoKey);
  if (branch) qs.set("branch", branch);
  if (tool) qs.set("tool", tool);
  for (const speaker of speakers ?? []) qs.append("speaker", speaker);
  if (since) qs.set("from", since);
  if (hasPr) qs.set("has_pr", "true");
  return `/api/proxy/telemetry/sessions/search?${qs.toString()}`;
}

/**
 * Full-text search across the team's coding sessions, one hit per session
 * family. Web-search syntax (`"phrase"`, `or`, `-term`), stemmed, all time.
 * Short-circuits (no fetch) until `q` has two non-space characters.
 */
export function useTelemetryMessageSearch(
  q: string | null | undefined,
  opts: UseTelemetryMessageSearchOptions = {},
) {
  return useSWR<SessionMessageSearchResponse, TelemetryApiError>(
    messageSearchKey(q, opts),
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 8000 },
  );
}

export interface UseTelemetrySessionEventSearchOptions {
  afterSeq?: number;
  limit?: number;
  /**
   * Keep hits spoken by any of these speakers. Omitted means every speaker,
   * and the key stays free of the parameter. Repeated on the wire as
   * `speaker`, the same way cross-session search sends it.
   */
  speakers?: TelemetryTextSpeaker[];
}

/**
 * The SWR key for one page of in-session search results.
 *
 * Exported because "Retry" has to revalidate a key it is not currently
 * rendering: retry resets the accumulator back to page 1, so the `mutate`
 * bound to the hook still points at the page-N key being abandoned.
 * Revalidating that one leaves page 1 served from cache — and with
 * `dedupingInterval: 8000` a recently fetched page 1 is not refetched at all,
 * so the timeout notice clears without anything having been re-scanned.
 */
export function sessionEventSearchKey(
  sessionId: string | null | undefined,
  q: string | null | undefined,
  opts: UseTelemetrySessionEventSearchOptions = {},
): string | null {
  const { afterSeq, limit = 50, speakers } = opts;
  const query = q?.trim() ?? "";
  if (!sessionId || query.length < 2) return null;
  const qs = new URLSearchParams();
  qs.set("q", query);
  if (typeof afterSeq === "number") qs.set("after_seq", String(afterSeq));
  qs.set("limit", String(limit));
  // Only when the caller narrowed. An absent or empty list keeps the key
  // identical to the unscoped search this function used to build.
  for (const speaker of speakers ?? []) qs.append("speaker", speaker);
  return `/api/proxy/telemetry/sessions/${sessionId}/search?${qs.toString()}`;
}

/**
 * Server-side search inside ONE session's natural-language text (Project
 * 031, Lane A item A2) — prompts, briefs, assistant text and summaries, by
 * full text or literal substring, never tool output or JSON keys. It covers
 * the text the reader's 500-char summary payloads cut off.
 *
 * This is the session-scoped sibling of {@link useTelemetryMessageSearch}.
 * Keyset-paginated on `seq`.
 *
 * Short-circuits to a null SWR key (no fetch) until `q` has two non-space
 * characters, so a focused empty field never starts a scan.
 */
export function useTelemetrySessionEventSearch(
  sessionId: string | null | undefined,
  q: string | null | undefined,
  opts: UseTelemetrySessionEventSearchOptions = {},
) {
  return useSWR<SessionEventSearchResponse, TelemetryApiError>(
    sessionEventSearchKey(sessionId, q, opts),
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 8000 },
  );
}

/**
 * One turn from `GET .../turns`. The rail contract is human only.
 * `parent_agent` briefs are not ticks; callers drop any other speaker.
 */
export interface TelemetrySessionTurn {
  seq: number;
  occurred_at: string;
  speaker: "human" | (string & {});
  text: string;
  assistant_text: string | null;
}

export interface TelemetrySessionTurnsResponse {
  turns: TelemetrySessionTurn[];
  next_after_seq: number | null;
}

export interface UseTelemetrySessionTurnsOptions {
  afterSeq?: number;
  limit?: number;
  /** Re-fetch the current page while the session is still producing turns. */
  live?: boolean;
}

/**
 * SWR key for one page of human turns.
 *
 * `after_seq` and `limit` are omitted when unset, so the first page is just
 * the turns path and a later page only adds the cursor it was asked with.
 */
export function sessionTurnsKey(
  sessionId: string | null | undefined,
  opts: UseTelemetrySessionTurnsOptions = {},
): string | null {
  if (!sessionId) return null;
  const qs = new URLSearchParams();
  if (typeof opts.afterSeq === "number") qs.set("after_seq", String(opts.afterSeq));
  if (typeof opts.limit === "number") qs.set("limit", String(opts.limit));
  const query = qs.toString();
  return `/api/proxy/telemetry/sessions/${sessionId}/turns${query ? `?${query}` : ""}`;
}

/** One page of human turns for the conversation rail. Keyset on `seq`. */
export function useTelemetrySessionTurns(
  sessionId: string | null | undefined,
  opts: UseTelemetrySessionTurnsOptions = {},
) {
  return useSWR<TelemetrySessionTurnsResponse, TelemetryApiError>(
    sessionTurnsKey(sessionId, opts),
    fetcher,
    {
      revalidateOnFocus: false,
      dedupingInterval: 8000,
      refreshInterval: opts.live ? BRANCH_MAP_REFRESH_MS : 0,
    },
  );
}

export interface UseTelemetryEventsOptions {
  afterSeq?: number;
  eventType?: TelemetryEventType;
  toolClass?: TelemetryToolClass;
  speaker?: TelemetrySpeaker;
  limit?: number;
  payloadMode?: "summary" | "full";
}

/**
 * Fetch one page of events for a session. When `sessionId` is falsy the
 * hook short-circuits — SWR treats the null key as "do not fetch yet".
 */
export function useTelemetryEvents(
  sessionId: string | null | undefined,
  opts: UseTelemetryEventsOptions = {},
) {
  const { afterSeq, eventType, toolClass, speaker, limit = 200, payloadMode } = opts;
  const qs = new URLSearchParams();
  if (typeof afterSeq === "number") qs.set("after_seq", String(afterSeq));
  if (eventType) qs.set("event_type", eventType);
  if (toolClass) qs.set("tool_class", toolClass);
  if (speaker) qs.set("speaker", speaker);
  if (payloadMode) qs.set("payload_mode", payloadMode);
  qs.set("limit", String(limit));
  const path = sessionId
    ? `/api/proxy/telemetry/sessions/${sessionId}/events?${qs.toString()}`
    : null;
  return useSWR<EventListResponse, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

/** One abandoned seq in the whole-session branch map. */
export interface TelemetryAbandonedSeq {
  seq: number;
  fork_id?: string | null;
}

/**
 * Whole-session branch classification, independent of paging.
 *
 * The per-page `branch`/`fork_id` stamps describe the classification that was
 * current when that page was fetched. This map is the answer for the WHOLE
 * session at one `branch_version`, so the reader can re-stamp events it
 * collected earlier instead of leaving a rewind half-applied until a reload.
 */
export interface TelemetrySessionBranchMap {
  /**
   * Load-bearing, not decoration. `unavailable`/`degraded` mean *this walk
   * produced no knowledge* — which on the wire is indistinguishable from a
   * `computed` answer with an empty `abandoned` list, and is emphatically not
   * the same statement. A re-stamp that ignores this reads "we could not
   * tell" as "nothing is abandoned" and erases what the events route got
   * right.
   */
  branching?: "computed" | "unavailable" | "degraded";
  branch_version?: string;
  /** Pairs with `EventListResponse.branch_classified_at`; see there. */
  branch_classified_at?: number;
  forks?: TelemetryFork[];
  /** SPARSE, seq ASC. A seq that is absent is active — UNLESS `truncated`. */
  abandoned?: TelemetryAbandonedSeq[];
  /**
   * The abandoned list was clipped, so absence no longer implies active and
   * only the positive marks in it may be trusted.
   */
  truncated?: boolean;
}

/**
 * How often a *live* session's branch map is re-fetched. Matched to the
 * backend's `_BRANCH_CACHE_TTL_SECONDS`, so a poll is either served from that
 * cache or is the request that refreshes it — never wasted work. SWR's
 * `refreshWhenHidden` defaults to false, so a backgrounded tab stops polling.
 */
export const BRANCH_MAP_REFRESH_MS = 30_000;

export interface UseTelemetrySessionBranchesOptions {
  /**
   * Poll for a newer classification. The map is the only thing on the page
   * that can notice a rewind landing mid-read: the events hook does not
   * revalidate on focus and has no refresh interval, and a session small
   * enough to arrive in one page never renders a "Load more" button, so
   * without this there is no code path that would ever ask again.
   */
  live?: boolean;
}

/**
 * Fetch the whole-session branch map.
 *
 * Deliberately keyed on the session ALONE — no classification version. The
 * version is an output of this route, not an input to it, and keying on the
 * one the events page happened to report made the map disappear (null key →
 * `data: undefined`) for the whole duration of every "Load more", withdrawing
 * the re-stamp exactly while the page that might reveal a rewind was loading.
 * Freshness comes from `live` polling plus the caller's explicit `mutate()`
 * when an event page names a version it has not applied yet.
 */
export function useTelemetrySessionBranches(
  sessionId: string | null | undefined,
  opts: UseTelemetrySessionBranchesOptions = {},
) {
  const path = sessionId ? `/api/proxy/telemetry/sessions/${sessionId}/branches` : null;
  return useSWR<TelemetrySessionBranchMap, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
    refreshInterval: opts.live ? BRANCH_MAP_REFRESH_MS : 0,
  });
}

export function useTelemetrySession(sessionId: string | null | undefined) {
  const path = sessionId ? `/api/proxy/telemetry/sessions/${sessionId}` : null;
  return useSWR<TelemetrySession, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

/**
 * Whether a failed digest fetch is worth another try: only when the request
 * never got an HTTP answer (a network blip). Every HTTP error is final for
 * this optional panel — 404 is "no digest yet" (the common case), 403 and
 * 503 ("not available") will not change, and 5xx follows the no-retry
 * policy in `fetcher-with-retry.ts` (which already retries 429s).
 */
export function shouldRetryDigestError(err: unknown): boolean {
  return !(err instanceof TelemetryApiError);
}

/**
 * The session family's digest. Callers render nothing on error; see
 * {@link shouldRetryDigestError} for what is retried (at most twice).
 */
export function useTelemetrySessionDigest(sessionId: string | null | undefined) {
  const path = sessionId ? `/api/proxy/telemetry/sessions/${sessionId}/digest` : null;
  return useSWR<TelemetrySessionDigest, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 60_000,
    shouldRetryOnError: shouldRetryDigestError,
    errorRetryCount: 2,
  });
}

export function useTelemetrySessionTree(sessionId: string | null | undefined) {
  const path = sessionId ? `/api/proxy/telemetry/sessions/${sessionId}/tree` : null;
  return useSWR<TelemetrySessionTree, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

export function useTelemetrySessionFiles(sessionId: string | null | undefined) {
  const path = sessionId
    ? `/api/proxy/telemetry/sessions/${sessionId}/files?limit=24`
    : null;
  return useSWR<{ files: TelemetryFileHotspot[] }, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

export interface TelemetrySpaceNode {
  name: string;
  path: string;
  kind: "dir" | "file";
  weight: number;
  bursts: number;
  sessions: number;
  reads: number;
  edits: number;
  injects: number;
  writes: number;
  children: TelemetrySpaceNode[];
}

export interface TelemetrySpace {
  burst_gap_seconds: number;
  files: number;
  memory_files: number;
  code: TelemetrySpaceNode;
  memory: TelemetrySpaceNode;
}

export function useTelemetrySessionSpace(sessionId: string | null | undefined) {
  const path = sessionId ? `/api/proxy/telemetry/sessions/${sessionId}/space` : null;
  return useSWR<TelemetrySpace, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

export function useTelemetryRepoSpace(repoKey: string | null | undefined) {
  const path =
    repoKey && repoKey !== "__none__"
      ? `/api/proxy/telemetry/repos/${encodeURIComponent(repoKey)}/space`
      : null;
  return useSWR<TelemetrySpace, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

export function useTelemetrySessionMemory(sessionId: string | null | undefined) {
  const path = sessionId
    ? `/api/proxy/telemetry/sessions/${sessionId}/memory?limit=80`
    : null;
  return useSWR<{ files: TelemetryMemoryFile[] }, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

export function useTelemetryEventPayload(
  sessionId: string | null | undefined,
  seq: number | null | undefined,
  enabled: boolean,
) {
  const afterSeq = typeof seq === "number" ? seq - 1 : null;
  const path =
    enabled && sessionId && afterSeq !== null
      ? `/api/proxy/telemetry/sessions/${sessionId}/events?after_seq=${afterSeq}&limit=1&payload_mode=full`
      : null;
  return useSWR<EventListResponse, TelemetryApiError>(path, fetcher, {
    revalidateOnFocus: false,
    dedupingInterval: 8000,
  });
}

/** The after_seq=seq-1 lookup can return the next row; only use an exact match. */
export function matchFetchedTelemetryEvent(
  data: EventListResponse | undefined,
  event: Pick<TelemetryEvent, "id" | "seq" | "session_id">,
): TelemetryEvent | undefined {
  const row = data?.events[0];
  if (!row) return undefined;
  if (row.id !== event.id || row.seq !== event.seq || row.session_id !== event.session_id) {
    return undefined;
  }
  return row;
}

export { TelemetryApiError };
