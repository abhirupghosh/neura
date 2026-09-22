/**
 * Regression guard for the transcript preview fixture (Project 031, L3-1).
 *
 * The brief for this item asks the assertions to run against
 * `buildConversation` (L1-2). That reducer does not exist in this branch yet —
 * `[id]/conversation/model.ts` carries the block TYPES and says so in its own
 * header ("PROVISIONAL — this file belongs to L1-2") — so importing it here
 * would make the suite red for a reason that has nothing to do with the
 * fixture.
 *
 * What this file locks instead is the fixture's own wire contract: the exact
 * shapes the builder is being written to fold. When L1-2 lands, the builder
 * assertions the brief names (turn count; exactly three tool blocks in the
 * parallel turn, all with a non-null `result`; one `compaction` marker; one
 * `hook_blocked` marker; one `rewind` block spanning six events; one `other`
 * marker for the orphan result) drop straight on top of these — every input
 * they need is asserted present below, and the constants they will key off
 * are exported from `fixture.ts`.
 *
 * The block shapes are type-checked against `TelemetrySummaryBlock` at the
 * import boundary in `fixture.ts`, so a change to the backend projection that
 * the fixture does not follow is a compile error, not a silent drift.
 */

import { describe, expect, it } from "vitest";

import type { TelemetrySummaryBlock } from "@/lib/api/telemetry";

import {
  PREVIEW_CHILD_COUNT,
  PREVIEW_EDIT_INPUT_SUMMARY,
  PREVIEW_FORK_ID,
  PREVIEW_ORPHAN_TOOL_USE_ID,
  PREVIEW_PARALLEL_TOOL_USE_IDS,
  PREVIEW_READ_INPUT_SUMMARY,
  PREVIEW_REWIND_EVENT_COUNT,
  PREVIEW_SESSION_ID,
  PREVIEW_SPAWNED_CHILD_ID,
  buildPreviewSession,
  buildPreviewTree,
  previewBlocks,
} from "./fixture";

type ToolUseBlock = Extract<TelemetrySummaryBlock, { type: "tool_use" }>;
type ToolResultBlock = Extract<TelemetrySummaryBlock, { type: "tool_result" }>;

const { session, events } = buildPreviewSession();

const allBlocks = (): TelemetrySummaryBlock[] => events.flatMap(previewBlocks);

const toolUseBlocks = (): ToolUseBlock[] =>
  allBlocks().filter((b): b is ToolUseBlock => b.type === "tool_use");

const toolResultBlocks = (): ToolResultBlock[] =>
  allBlocks().filter((b): b is ToolResultBlock => b.type === "tool_result");

describe("buildPreviewSession", () => {
  it("is deterministic — two builds are deep-equal", () => {
    expect(buildPreviewSession()).toEqual(buildPreviewSession());
  });

  it("produces a session of the briefed size with dense, ordered seqs", () => {
    expect(events.length).toBeGreaterThanOrEqual(40);
    expect(events.length).toBeLessThanOrEqual(80);
    expect(events.map((e) => e.seq)).toEqual(events.map((_, i) => i + 1));
    expect(new Set(events.map((e) => e.id)).size).toBe(events.length);
    expect(events.every((e) => e.session_id === PREVIEW_SESSION_ID)).toBe(true);
    expect(session.id).toBe(PREVIEW_SESSION_ID);
    expect(session.branch).toBe("feat/example");
    expect(session.repo_full_name).toBe("abhirupghosh/neura");
  });

  it("carries summary-mode payloads with the L1-1 blocks projection", () => {
    expect(events.every((e) => e.payload_mode === "summary")).toBe(true);
    expect(events.every((e) => e.payload._summary === true)).toBe(true);
    // Plumbing carries no blocks; the narrative does.
    expect(allBlocks().length).toBeGreaterThan(20);
  });
});

describe("conversation content", () => {
  it("has four human turns, one long enough to need the clamp", () => {
    const human = events.filter((e) => e.speaker === "human");
    expect(human).toHaveLength(4);
    const longest = Math.max(...human.map((e) => String(e.payload.text ?? "").length));
    expect(longest).toBeGreaterThan(400);
    expect(human.some((e) => String(e.payload.text ?? "").includes("\n\n"))).toBe(true);
  });

  it("has exactly one injected harness turn", () => {
    const injected = events.filter((e) => e.speaker === "injected");
    expect(injected).toHaveLength(1);
    expect(String(injected[0].payload.text)).toContain("system-reminder");
  });

  it("has assistant markdown with a heading, a bullet, inline code and a python fence", () => {
    const markdown = allBlocks()
      .filter((b): b is Extract<TelemetrySummaryBlock, { type: "text" }> => b.type === "text")
      .map((b) => b.text);
    expect(markdown.some((t) => t.includes("## "))).toBe(true);
    expect(markdown.some((t) => t.includes("\n- "))).toBe(true);
    expect(markdown.some((t) => t.includes("`dispatch_webhook`"))).toBe(true);
    expect(markdown.some((t) => t.includes("```python"))).toBe(true);
  });

  it("has two thinking blocks on the active branch, one of them long", () => {
    const active = events
      .filter((e) => e.branch !== "abandoned")
      .flatMap(previewBlocks)
      .filter((b): b is Extract<TelemetrySummaryBlock, { type: "thinking" }> =>
        b.type === "thinking",
      );
    expect(active).toHaveLength(2);
    expect(Math.max(...active.map((b) => (b.text ?? "").length))).toBeGreaterThan(600);
  });
});

describe("tool pairing", () => {
  it("fans out exactly three parallel tool calls whose results arrive out of order", () => {
    const parallelTurn = events.find(
      (e) => previewBlocks(e).filter((b) => b.type === "tool_use").length === 3,
    );
    expect(parallelTurn).toBeDefined();

    const calls = previewBlocks(parallelTurn!).filter(
      (b): b is ToolUseBlock => b.type === "tool_use",
    );
    expect(calls.map((b) => b.id)).toEqual([...PREVIEW_PARALLEL_TOOL_USE_IDS]);
    expect(calls.map((b) => b.name)).toEqual(["Read", "Grep", "Bash"]);

    // Every one of the three has a result, and the results do NOT arrive in
    // call order — which is the whole reason the reader pairs on tool_use_id.
    const ids = calls.map((b) => b.id);
    const arrival = toolResultBlocks()
      .map((b) => b.tool_use_id)
      .filter((id): id is string => ids.includes(id));
    expect(new Set(arrival)).toEqual(new Set(ids));
    expect(arrival).not.toEqual(ids);
  });

  it("has one errored result on the active branch, with exit_code 1 on the payload", () => {
    const errored = events.filter(
      (e) =>
        e.branch !== "abandoned" &&
        previewBlocks(e).some((b) => b.type === "tool_result" && b.is_error === true),
    );
    expect(errored).toHaveLength(1);
    // exit_code is a top-level summary key, not a block field — matches
    // `_summarize_event_payload` in src/neura/server/api_telemetry.py.
    expect(errored[0].payload.exit_code).toBe(1);
  });

  it("has one id-less tool_use whose result is also id-less (order fallback)", () => {
    expect(toolUseBlocks().filter((b) => b.id === undefined)).toHaveLength(1);
    expect(toolResultBlocks().filter((b) => b.tool_use_id === undefined)).toHaveLength(1);
  });

  it("has exactly one orphan tool_result matching no call", () => {
    const callIds = new Set(toolUseBlocks().map((b) => b.id));
    const orphans = toolResultBlocks().filter(
      (b) => b.tool_use_id !== undefined && !callIds.has(b.tool_use_id),
    );
    expect(orphans).toHaveLength(1);
    expect(orphans[0].tool_use_id).toBe(PREVIEW_ORPHAN_TOOL_USE_ID);
  });

  it("has a ~3k-char Bash result so the scrolling result pane is exercised", () => {
    const longest = Math.max(...toolResultBlocks().map((b) => (b.text ?? "").length));
    expect(longest).toBeGreaterThan(2500);
  });
});

describe("markers", () => {
  it("spawns one subagent and continues on a sidechain", () => {
    const spawns = events.filter((e) => e.type === "subagent_spawn");
    expect(spawns).toHaveLength(1);
    expect(spawns[0].payload.subagent_type).toBe("backend-testing");
    expect(events.filter((e) => e.payload.isSidechain === true).length).toBeGreaterThanOrEqual(3);
  });

  it("has one blocking and one non-blocking hook event", () => {
    const hooks = events.filter((e) => e.type === "hook_event");
    expect(hooks).toHaveLength(2);
    const kinds = hooks.map(
      (e) => (e.payload.attachment as { type: string } | undefined)?.type ?? null,
    );
    expect(kinds).toEqual(["hook_blocking_error", "hook_non_blocking_error"]);
  });

  it("has one compaction boundary immediately followed by the continuation summary", () => {
    const boundaries = events.filter((e) => e.payload.subtype === "compact_boundary");
    expect(boundaries).toHaveLength(1);
    const boundaryIndex = events.indexOf(boundaries[0]);
    expect(events.findIndex((e) => e.payload.isCompactSummary === true)).toBe(boundaryIndex + 1);
  });

  it("has exactly one rewound run of six events under one fork id", () => {
    const abandoned = events.filter((e) => e.branch === "abandoned");
    expect(abandoned).toHaveLength(PREVIEW_REWIND_EVENT_COUNT);
    expect(new Set(abandoned.map((e) => e.fork_id))).toEqual(new Set([PREVIEW_FORK_ID]));
    // Contiguous, so the reader collapses it into ONE rewind block.
    const seqs = abandoned.map((e) => e.seq);
    expect(seqs[seqs.length - 1] - seqs[0]).toBe(PREVIEW_REWIND_EVENT_COUNT - 1);
    // And it is followed by an active continuation, not by end-of-session.
    expect(events[seqs[seqs.length - 1]]?.branch).not.toBe("abandoned");
  });

  it("has at least five plumbing events", () => {
    const plumbing = events.filter((e) =>
      ["token_usage", "turn_context", "session_meta"].includes(e.type),
    );
    expect(plumbing.length).toBeGreaterThanOrEqual(5);
  });
});

describe("tool input_summary cross-lane contract", () => {
  /*
   * These two strings are read by the tool-card lane, which parses the wire
   * `"<key>=<value>"` form to render a line range and a diffstat. Asserted as
   * whole strings AND as ordered key fragments: the first catches a rewrite,
   * the second says which key moved when it breaks.
   */
  it("gives the first Read call an offset and a limit, after file_path", () => {
    const read = toolUseBlocks().find((b) => b.name === "Read");
    expect(read?.input_summary).toBe(PREVIEW_READ_INPUT_SUMMARY);
    expect(read?.input_summary).toContain("offset=1 limit=120");
    expect(read!.input_summary!.indexOf("file_path=")).toBeLessThan(
      read!.input_summary!.indexOf("offset="),
    );
  });

  it("gives the surviving Edit call a diffstat, after file_path", () => {
    const edit = toolUseBlocks().find((b) => b.id === "toolu_final_edit");
    expect(edit?.input_summary).toBe(PREVIEW_EDIT_INPUT_SUMMARY);
    expect(edit?.input_summary).toContain("lines_added=12 lines_removed=3");
    expect(edit!.input_summary!.indexOf("file_path=")).toBeLessThan(
      edit!.input_summary!.indexOf("lines_added="),
    );
  });
});

describe("buildPreviewTree", () => {
  const tree = buildPreviewTree();

  it("is deterministic and hangs the fixture's own session at the root", () => {
    expect(buildPreviewTree()).toEqual(tree);
    expect(tree.session.id).toBe(PREVIEW_SESSION_ID);
    expect(tree.ancestors).toEqual([]);
  });

  it("carries the measured child count, all distinct agents of this parent", () => {
    expect(tree.children).toHaveLength(PREVIEW_CHILD_COUNT);
    expect(new Set(tree.children.map((c) => c.session.id)).size).toBe(PREVIEW_CHILD_COUNT);
    expect(tree.children.every((c) => c.session.kind === "agent")).toBe(true);
    expect(
      tree.children.every((c) => c.session.parent_external_id === "preview-external-session"),
    ).toBe(true);
    expect(tree.children.every((c) => (c.session.nick ?? "").length > 0)).toBe(true);
  });

  it("starts exactly one child just after the spawn, and the rest long after", () => {
    const spawn = events.find((e) => e.type === "subagent_spawn");
    expect(spawn).toBeDefined();
    const spawnedAt = new Date(spawn!.occurred_at).getTime();

    const first = tree.children[0].session;
    expect(first.id).toBe(PREVIEW_SPAWNED_CHILD_ID);
    expect(new Date(first.started_at!).getTime()).toBeGreaterThan(spawnedAt);

    // Nothing else may compete for "nearest session started after the spawn":
    // every other child begins past the parent's last event.
    const lastEventAt = new Date(session.last_event_at!).getTime();
    const others = tree.children.slice(1);
    expect(
      others.every((c) => new Date(c.session.started_at!).getTime() > lastEventAt),
    ).toBe(true);
    expect(new Date(first.started_at!).getTime()).toBeLessThan(lastEventAt);
  });
});
