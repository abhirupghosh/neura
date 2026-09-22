/**
 * A hand-written, deterministic Claude session for the conversation reader
 * (Project 031, Lane 3).
 *
 * This workstream has no logged-in browser, so the only way to look at the
 * reader against realistic data is to synthesise it. Every shape here is
 * seeded from the wire fixtures the ingest tests already lock down —
 * `tests/fixtures/telemetry/claude/*.json` and `codex/*.json` — and from the
 * backend projection itself (`_summarize_event_payload` /
 * `_summarize_payload_blocks` in `src/neura/server/api_telemetry.py`), so the
 * preview stays honest about what the API actually returns rather than
 * drifting into whatever the renderer happens to find convenient.
 *
 * Payloads are in SUMMARY form (`payload_mode=summary`, `_summary: true`),
 * which is what `/transcripts/[id]` fetches. That includes `input_summary`,
 * which the backend emits as `"<key>=<value> <key>=<value>"` over the key set
 * `_summarize_tool_input` knows — NOT as a display string. Writing it here
 * the pretty way is how the preview once looked right while every card in a
 * real session read as a bare verb. The blocks are typed as
 * `TelemetrySummaryBlock`, the contract L1-1 shipped — this file is the
 * fixture-side contract check for it, so a change on either side that the
 * other does not follow shows up as a type error or a failing assertion in
 * `fixture.test.ts`.
 *
 * No real user content. The session is an invented task ("add a retry to the
 * webhook handler") on an invented branch of this repo.
 */

import type {
  TelemetryEvent,
  TelemetrySession,
  TelemetrySessionTree,
  TelemetrySummaryBlock,
  TelemetrySummaryPayload,
} from "@/lib/api/telemetry";

export interface PreviewSession {
  session: TelemetrySession;
  events: TelemetryEvent[];
}

/**
 * The summary payload plus the provider-specific keys the projection passes
 * through but `TelemetrySummaryPayload` does not enumerate — `attachment` on
 * a Claude hook event, `subagent_type` on a spawn, the counters on
 * `token_usage`. Widening happens HERE rather than in the shared type: those
 * keys are real on the wire but only a handful of call sites read them, and a
 * preview route is the wrong place to loosen a contract the whole app uses.
 */
type PreviewPayload = TelemetrySummaryPayload & { [key: string]: unknown };

// ---------------------------------------------------------------------------
// Constants the tests and the Playwright spec assert against
// ---------------------------------------------------------------------------

export const PREVIEW_SESSION_ID = "11111111-1111-4111-8111-111111111111";
export const PREVIEW_REPO_FULL_NAME = "abhirupghosh/neura";
export const PREVIEW_BRANCH = "feat/example";
/** The one rewound subtree. Six events, one id. */
export const PREVIEW_FORK_ID = "fork-11111111";
export const PREVIEW_REWIND_EVENT_COUNT = 6;
/** The `tool_use_id` on the orphan result — deliberately matches no call. */
export const PREVIEW_ORPHAN_TOOL_USE_ID = "toolu_orphan_no_matching_call";
/** Ids of the three tool_use blocks that fan out in one turn. */
export const PREVIEW_PARALLEL_TOOL_USE_IDS = [
  "toolu_parallel_read",
  "toolu_parallel_grep",
  "toolu_parallel_bash",
] as const;

/**
 * The two `input_summary` strings the tool-card lane parses, pinned here
 * because they are a CROSS-LANE CONTRACT rather than decoration.
 *
 * They are wire strings, not display strings: the backend emits
 * `"<key>=<value> <key>=<value>"` over the key set `_summarize_tool_input`
 * knows, in that order. The card reads `offset`/`limit` off a Read and
 * `lines_added`/`lines_removed` off an Edit to render a range and a diffstat,
 * so re-ordering or re-spelling these keys silently blanks that chrome.
 *
 * Both are shapes `_summarize_tool_input` genuinely produces: the read window
 * is a straight passthrough of Claude's `Read` arguments, and the churn is
 * DERIVED there from `old_string`/`new_string` (`_edit_churn`) — a fixture
 * that pinned a wire format the backend could not emit was how the edit
 * diffstat came to be green in tests and absent in production.
 */
export const PREVIEW_READ_INPUT_SUMMARY =
  "file_path=src/neura/server/webhooks_github.py offset=1 limit=120";
export const PREVIEW_EDIT_INPUT_SUMMARY =
  "file_path=src/neura/server/webhooks_github.py lines_added=12 lines_removed=3";

/**
 * The hunk the backend precomputes for an edit (`diff_preview`), as it
 * arrives: already `-`/`+` prefixed, alongside `input_summary` rather than
 * inside it. Summary mode drops the raw `old_string`/`new_string`, so this is
 * the ONLY thing a reader's diff pane has to draw from on the shipped path —
 * a fixture without it is a preview in which the Edit card can never be
 * looked at.
 *
 * Three lines out, twelve in, matching the `lines_added=12 lines_removed=3`
 * above: a fixture whose hunk disagreed with its own diffstat would make the
 * card look correct while hiding the one bug the pane exists to prevent.
 */
export const PREVIEW_EDIT_DIFF_PREVIEW = [
  "-    await dispatch_webhook(payload)  # no retry, no ceiling",
  "-",
  "-",
  "+    await _dispatch_with_retry(payload)",
  "+",
  "+",
  "+async def _dispatch_with_retry(",
  "+    payload: dict[str, Any],",
  "+    *,",
  "+    attempts: int = 3,",
  "+    ceiling_seconds: float = 8.0,",
  "+) -> None:",
  "+    deadline = time.monotonic() + ceiling_seconds",
  "+    for attempt in range(attempts):",
  "+        await dispatch_webhook(payload)",
].join("\n");

/** Children on the preview's session tree — the count measured on the real parent. */
export const PREVIEW_CHILD_COUNT = 110;
/**
 * The one child whose `started_at` lands just after the `subagent_spawn`
 * event, so the nearest-after matcher that links a spawn to the session it
 * spawned has exactly one candidate to resolve.
 */
export const PREVIEW_SPAWNED_CHILD_ID = "33333333-3333-4333-8333-000000000001";
/** How long after the spawn event that child's session starts. */
const PREVIEW_SPAWN_TO_CHILD_MS = 2000;

const BASE_TIME_MS = Date.UTC(2026, 4, 30, 12, 0, 0);
const CWD = "/home/dev/code/neura";

// ---------------------------------------------------------------------------
// Content (kept out of the event list so the timeline below stays readable)
// ---------------------------------------------------------------------------

/** Long enough that the reader's 3-line clamp has something to clamp. */
const HUMAN_PROMPT_1 = `The GitHub webhook handler drops deliveries when the downstream call times out, and we are losing merge-cleanup runs because of it. I want a retry around that call.

Constraints, because I do not want this to turn into a rewrite:

- Keep it inside \`src/neura/server/webhooks_github.py\`; do not introduce a new queue.
- Bounded retries only — three attempts, exponential backoff, and a hard ceiling so a wedged downstream cannot hold a request open forever.
- The HMAC verification stays exactly where it is. A retry must never re-verify a body we already rejected.

Start by reading the handler and telling me what the current failure mode actually is, before you change anything.`;

const HUMAN_PROMPT_2 = `That matches what I saw in the logs. Go ahead and read the surrounding call sites too — I want to know whether anything else already retries, because two nested retry loops would turn a 30-second timeout into a five-minute one.`;

const HUMAN_PROMPT_3 = `Hold on. Before the edit: does the merge-cleanup flow assume the handler is synchronous? If it does, a backoff changes the timing contract and I would rather know now.`;

const HUMAN_PROMPT_4 = `Good. Ship the version with the ceiling, add the test for the exhausted-retries path, and leave the flow untouched.`;

/** The harness blob a relayed/injected turn carries. */
const INJECTED_TURN = `<system-reminder>
Branch protection hook: file edits on \`main\` are blocked. The current branch is \`feat/example\`, so edits are permitted. This reminder is injected by the harness and was not typed by the user.
</system-reminder>`;

const ASSISTANT_MARKDOWN = `## What the handler does today

The delivery is verified, then handed straight to \`dispatch_webhook()\` with no
retry at all. When that call raises \`httpx.ReadTimeout\` the exception escapes to
FastAPI, the request 500s, and **GitHub marks the delivery failed** — it will
redeliver, but only after its own backoff, and only three times.

Two things follow from that:

- The retry belongs *after* \`verify_signature()\`, never around it.
- A bounded retry inside the handler is strictly better than relying on GitHub's
  redelivery, because our own attempt still has the verified body in hand.

Here is the shape I am proposing — note the \`ceiling\` argument, which is what
keeps a wedged downstream from holding the request open:

\`\`\`python
async def _dispatch_with_retry(
    payload: dict[str, Any],
    *,
    attempts: int = 3,
    ceiling_seconds: float = 8.0,
) -> None:
    deadline = time.monotonic() + ceiling_seconds
    for attempt in range(attempts):
        try:
            await dispatch_webhook(payload)
            return
        except httpx.TimeoutException:
            if attempt == attempts - 1 or time.monotonic() >= deadline:
                raise
            await asyncio.sleep(min(2**attempt * 0.25, deadline - time.monotonic()))
\`\`\`

The \`min(...)\` is load-bearing: without it the last sleep can overshoot the
ceiling and we are back to an unbounded hold.`;

const THINKING_SHORT = `The user wants the failure mode first, not a patch. Read the handler before proposing anything.`;

const THINKING_LONG = `Two retry loops is the real risk they are pointing at, so I should establish
whether anything downstream already retries before I touch the handler.

Checking in order of likelihood: the httpx client may carry a transport-level
retry (httpx.HTTPTransport(retries=N)) which would multiply with mine; the arq
job wrapper retries by default, but that is the queue path and this handler is
synchronous, so it should not apply here; and merge_cleanup may have its own
loop around the dispatch.

If the transport already retries, the right move is to leave the transport alone
and put the bounded loop at the handler level anyway — transport retries do not
know about the ceiling the user asked for, and they will not distinguish a
timeout from a 5xx. But I need to say so explicitly rather than silently
stacking one on top of the other, because the compounded worst case is what
they asked about.

If merge_cleanup retries, that IS a nested loop and I should say the edit is
unsafe as specified and ask before proceeding.`;

/**
 * ~3k chars so the tool card's `max-h-80 overflow-auto` result pane actually
 * scrolls.
 *
 * DELIBERATE OVERSHOOT, called out because it is the one place this fixture
 * is not byte-honest: `_truncate_summary_text` caps every summary-mode string
 * at `MAX_SUMMARY_TEXT_CHARS = 500`, so the wire would clip this to 497 chars
 * plus "...". What this models is the reader AFTER a full-payload expansion
 * (`payload_mode=full`, `useTelemetryEventPayload`), which is exactly the
 * state the scroll pane exists for and the only state in which it is reachable.
 */
const LONG_BASH_OUTPUT = buildLongPytestOutput();

function buildLongPytestOutput(): string {
  const header = `$ GITHUB_WEBHOOK_SECRET=x uv run pytest tests/test_webhooks_github.py -q\n`;
  const lines: string[] = [];
  for (let i = 0; i < 46; i += 1) {
    lines.push(
      `tests/test_webhooks_github.py::test_webhook_case_${String(i).padStart(2, "0")} ` +
        `PASSED  [${String(Math.round(((i + 1) / 46) * 100)).padStart(3, " ")}%]  ` +
        `(verified signature, dispatched, asserted no re-verification on retry)`,
    );
  }
  const footer =
    `\n---------- coverage: platform linux, python 3.11.9 ----------\n` +
    `Name                                       Stmts   Miss  Cover   Missing\n` +
    `------------------------------------------------------------------------\n` +
    `src/neura/server/webhooks_github.py          142      6    96%   88-93\n` +
    `------------------------------------------------------------------------\n` +
    `TOTAL                                        142      6    96%\n\n` +
    `46 passed in 3.41s\n`;
  return header + lines.join("\n") + footer;
}

// ---------------------------------------------------------------------------
// Event construction
// ---------------------------------------------------------------------------

interface EventSpec {
  type: TelemetryEvent["type"];
  payload: PreviewPayload;
  speaker?: TelemetryEvent["speaker"];
  branch?: TelemetryEvent["branch"];
  fork_id?: string;
}

function summary(payload: Omit<PreviewPayload, "_summary">): PreviewPayload {
  return { _summary: true, ...payload };
}

/**
 * Turn the ordered spec list into wire events.
 *
 * `seq`, `id` and both timestamps are derived from position, so two calls to
 * {@link buildPreviewSession} are deep-equal — which is what makes this usable
 * as a Playwright baseline and as a test fixture at the same time.
 */
function materialise(specs: EventSpec[]): TelemetryEvent[] {
  return specs.map((spec, index) => {
    const seq = index + 1;
    const occurredAt = new Date(BASE_TIME_MS + seq * 1000).toISOString();
    return {
      id: `e0000000-0000-4000-8000-${String(seq).padStart(12, "0")}`,
      session_id: PREVIEW_SESSION_ID,
      seq,
      type: spec.type,
      payload: spec.payload as unknown as Record<string, unknown>,
      payload_mode: "summary",
      occurred_at: occurredAt,
      ingested_at: occurredAt,
      speaker: spec.speaker ?? null,
      ...(spec.branch ? { branch: spec.branch } : {}),
      ...(spec.fork_id ? { fork_id: spec.fork_id } : {}),
    } satisfies TelemetryEvent;
  });
}

function userTurn(text: string, speaker: TelemetryEvent["speaker"] = "human"): EventSpec {
  return {
    type: "user_message",
    speaker,
    payload: summary({ role: "user", text, blocks: [{ type: "text", text }] }),
  };
}

function assistantTurn(blocks: TelemetrySummaryBlock[]): EventSpec {
  const firstText = blocks.find((b) => b.type === "text");
  const firstToolUse = blocks.find((b) => b.type === "tool_use");
  return {
    type: "assistant_message",
    payload: summary({
      role: "assistant",
      // Mirrors the projection: the legacy flat keys stay populated alongside
      // `blocks`, and they only ever describe the FIRST text / tool call.
      ...(firstText ? { text: firstText.text } : {}),
      ...(firstToolUse
        ? { name: firstToolUse.name, input_summary: firstToolUse.input_summary }
        : {}),
      blocks,
    }),
  };
}

/**
 * A tool result event.
 *
 * `exit_code` is a TOP-LEVEL summary key, not a block field — see the
 * `for source in (payload, inner or {})` loop in `_summarize_event_payload`.
 * The block itself carries only `is_error`.
 */
function toolResult(
  block: Extract<TelemetrySummaryBlock, { type: "tool_result" }>,
  exitCode?: number,
): EventSpec {
  return {
    type: "tool_result",
    speaker: "tool_result",
    payload: summary({
      ...(block.text ? { text: block.text } : {}),
      ...(exitCode === undefined ? {} : { exit_code: exitCode }),
      blocks: [block],
    }),
  };
}

function plumbing(type: TelemetryEvent["type"], extra: Record<string, unknown>): EventSpec {
  return { type, speaker: "system", payload: summary({ type, ...extra }) };
}

// ---------------------------------------------------------------------------
// The session
// ---------------------------------------------------------------------------

function buildEventSpecs(): EventSpec[] {
  const specs: EventSpec[] = [];

  // --- Session opens ------------------------------------------------------
  specs.push(
    plumbing("session_meta", {
      cwd: CWD,
      gitBranch: PREVIEW_BRANCH,
      model: "claude-opus-4-7",
    }),
  );
  specs.push(plumbing("turn_context", { permission_mode: "acceptEdits" }));

  // --- Human turn 1: the long prompt that needs the clamp -----------------
  specs.push(userTurn(HUMAN_PROMPT_1));
  specs.push(
    assistantTurn([
      { type: "thinking", text: THINKING_SHORT },
      { type: "text", text: "Reading the handler before I propose anything." },
      {
        type: "tool_use",
        id: "toolu_read_handler",
        name: "Read",
        input_summary: PREVIEW_READ_INPUT_SUMMARY,
      },
    ]),
  );
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: "toolu_read_handler",
      text:
        "     1\tfrom __future__ import annotations\n" +
        "   ...\n" +
        "    88\t    await dispatch_webhook(payload)  # no retry, no ceiling\n",
    }),
  );
  specs.push(
    plumbing("token_usage", {
      input_tokens: 5120,
      output_tokens: 288,
      cache_read_input_tokens: 8192,
    }),
  );

  // --- Human turn 2, then the long thinking block -------------------------
  specs.push(userTurn(HUMAN_PROMPT_2));
  specs.push(assistantTurn([{ type: "thinking", text: THINKING_LONG }]));

  // --- Three parallel tool calls, results out of order --------------------
  specs.push(
    assistantTurn([
      { type: "text", text: "Checking all three candidates at once." },
      {
        type: "tool_use",
        id: PREVIEW_PARALLEL_TOOL_USE_IDS[0],
        name: "Read",
        input_summary: "file_path=src/neura/flows/merge_cleanup.py",
      },
      {
        type: "tool_use",
        id: PREVIEW_PARALLEL_TOOL_USE_IDS[1],
        name: "Grep",
        input_summary: "path=src/neura pattern=retries=",
      },
      {
        type: "tool_use",
        id: PREVIEW_PARALLEL_TOOL_USE_IDS[2],
        name: "Bash",
        input_summary: "command=GITHUB_WEBHOOK_SECRET=x uv run pytest tests/test_webhooks_github.py -q",
      },
    ]),
  );
  // Bash finishes last in wall-clock terms but lands FIRST on the wire — the
  // reader must pair on tool_use_id, not on arrival order.
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: PREVIEW_PARALLEL_TOOL_USE_IDS[2],
      text: LONG_BASH_OUTPUT,
    }),
  );
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: PREVIEW_PARALLEL_TOOL_USE_IDS[0],
      text: "merge_cleanup dispatches once and does not retry.",
    }),
  );
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: PREVIEW_PARALLEL_TOOL_USE_IDS[1],
      text: "src/neura/github/client.py:41:    transport = httpx.AsyncHTTPTransport(retries=2)",
    }),
  );

  // --- The markdown-heavy answer ------------------------------------------
  specs.push(assistantTurn([{ type: "text", text: ASSISTANT_MARKDOWN }]));

  // --- Injected harness turn ----------------------------------------------
  specs.push(userTurn(INJECTED_TURN, "injected"));

  // --- Tool call with NO id, whose result also has no id ------------------
  // Mirrors `tests/fixtures/telemetry/claude/tool_call_flat.json`: the
  // daemon's flat fallback carries `tool`/`args` and no id at all, so the
  // reader has nothing but order to pair on.
  specs.push(assistantTurn([{ type: "tool_use", name: "Bash", input_summary: "command=git status --short" }]));
  specs.push(toolResult({ type: "tool_result", text: " M src/neura/server/webhooks_github.py" }));

  // --- Orphan result: an id that matches no call in the session -----------
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: PREVIEW_ORPHAN_TOOL_USE_ID,
      text: "(result for a call that is not in this page)",
    }),
  );

  // --- A failing tool call -------------------------------------------------
  specs.push(
    assistantTurn([
      {
        type: "tool_use",
        id: "toolu_failing_lint",
        name: "Bash",
        input_summary: "command=uv run ruff check src/neura/server/webhooks_github.py",
      },
    ]),
  );
  specs.push(
    toolResult(
      {
        type: "tool_result",
        tool_use_id: "toolu_failing_lint",
        is_error: true,
        text:
          "src/neura/server/webhooks_github.py:91:1: E501 Line too long (118 > 100)\n" +
          "Found 1 error.\nCommand exited with code 1",
      },
      1,
    ),
  );

  // --- Hook events: one blocking, one not ---------------------------------
  specs.push({
    type: "hook_event",
    speaker: "system",
    payload: summary({
      type: "system",
      attachment: {
        type: "hook_blocking_error",
        stderr: "PostToolUse hook blocked the edit: ruff check failed",
        stdout: "",
      },
    }),
  });
  specs.push(assistantTurn([{ type: "text", text: "Wrapping the line and re-running ruff." }]));
  specs.push({
    type: "hook_event",
    speaker: "system",
    payload: summary({
      type: "system",
      attachment: {
        type: "hook_non_blocking_error",
        stderr: "commit reminder: 5+ files uncommitted",
        stdout: "",
      },
    }),
  });

  // --- Subagent spawn + a sidechain turn ----------------------------------
  specs.push({
    type: "subagent_spawn",
    payload: summary({
      subagent_type: "backend-testing",
      isSidechain: true,
      description: "write the exhausted-retries test",
    }),
  });
  specs.push({
    type: "user_message",
    speaker: "parent_agent",
    payload: summary({
      role: "user",
      isSidechain: true,
      text: "Write a pytest case asserting the handler raises after three timed-out attempts.",
      blocks: [
        {
          type: "text",
          text: "Write a pytest case asserting the handler raises after three timed-out attempts.",
        },
      ],
    }),
  });
  specs.push({
    type: "assistant_message",
    payload: summary({
      role: "assistant",
      isSidechain: true,
      text: "Added `test_dispatch_retries_exhausted`.",
      blocks: [
        {
          type: "text",
          text:
            "Added `test_dispatch_retries_exhausted` with a respx mock that times out three " +
            "times, then asserts the ceiling was respected.",
        },
      ],
    }),
  });
  specs.push(plumbing("turn_context", { permission_mode: "acceptEdits" }));

  // --- Human turn 3, then a rewound run of exactly 6 events ---------------
  specs.push(userTurn(HUMAN_PROMPT_3));
  const abandoned: EventSpec[] = [
    assistantTurn([
      { type: "thinking", text: "Answering from memory instead of checking. Wrong move." },
      { type: "text", text: "No, merge_cleanup is fully async, so the timing contract is safe." },
    ]),
    assistantTurn([
      {
        type: "tool_use",
        id: "toolu_abandoned_edit",
        name: "Edit",
        // No `diff_preview` and no churn: the shape an edit takes when the
        // harness reported neither, which must render as a plain card rather
        // than as a promise of a diff nobody can open.
        input_summary: "file_path=src/neura/server/webhooks_github.py",
      },
    ]),
    toolResult({
      type: "tool_result",
      tool_use_id: "toolu_abandoned_edit",
      text: "Edit applied to src/neura/server/webhooks_github.py",
    }),
    assistantTurn([
      { type: "text", text: "Retry loop added without a ceiling. Running the suite." },
    ]),
    assistantTurn([
      {
        type: "tool_use",
        id: "toolu_abandoned_bash",
        name: "Bash",
        input_summary: "command=GITHUB_WEBHOOK_SECRET=x uv run pytest tests/ -q",
      },
    ]),
    toolResult(
      {
        type: "tool_result",
        tool_use_id: "toolu_abandoned_bash",
        is_error: true,
        text: "1 failed, 45 passed — test_dispatch_respects_ceiling",
      },
      1,
    ),
  ];
  if (abandoned.length !== PREVIEW_REWIND_EVENT_COUNT) {
    throw new Error("rewind run must stay at PREVIEW_REWIND_EVENT_COUNT events");
  }
  for (const spec of abandoned) {
    specs.push({ ...spec, branch: "abandoned", fork_id: PREVIEW_FORK_ID });
  }

  // --- The active continuation the user rewound to ------------------------
  specs.push(
    assistantTurn([
      {
        type: "text",
        text:
          "Checked instead of assuming: `merge_cleanup` awaits the dispatch, so a backoff does " +
          "move the timing contract. That is why the ceiling is not optional.",
      },
    ]),
  );

  // --- Compaction boundary + the continuation summary ---------------------
  specs.push({
    type: "system_message",
    speaker: "system",
    payload: summary({
      type: "system",
      subtype: "compact_boundary",
      text: "Context compacted at 92% of the window.",
    }),
  });
  specs.push({
    type: "user_message",
    speaker: "system",
    payload: summary({
      role: "user",
      isCompactSummary: true,
      text:
        "Summary of the session so far: a bounded retry around `dispatch_webhook` in the " +
        "GitHub webhook handler, three attempts with an 8s ceiling, HMAC verification " +
        "untouched. A first attempt without the ceiling was rewound.",
      blocks: [
        {
          type: "text",
          text:
            "Summary of the session so far: bounded retry around `dispatch_webhook`, three " +
            "attempts, 8s ceiling, HMAC verification untouched. A ceiling-less attempt was " +
            "rewound.",
        },
      ],
    }),
  });
  specs.push(plumbing("token_usage", { input_tokens: 18400, output_tokens: 940 }));

  // --- Human turn 4 and the wrap-up ---------------------------------------
  specs.push(userTurn(HUMAN_PROMPT_4));
  specs.push(
    assistantTurn([
      { type: "text", text: "Applying the ceiling version and the exhausted-retries test." },
      {
        type: "tool_use",
        id: "toolu_final_edit",
        name: "Edit",
        input_summary: PREVIEW_EDIT_INPUT_SUMMARY,
        diff_preview: PREVIEW_EDIT_DIFF_PREVIEW,
      },
    ]),
  );
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: "toolu_final_edit",
      text: "Edit applied to src/neura/server/webhooks_github.py",
    }),
  );
  specs.push(
    assistantTurn([
      {
        type: "tool_use",
        id: "toolu_final_bash",
        name: "Bash",
        input_summary: "command=GITHUB_WEBHOOK_SECRET=x uv run pytest tests/test_webhooks_github.py -q",
      },
    ]),
  );
  specs.push(
    toolResult({
      type: "tool_result",
      tool_use_id: "toolu_final_bash",
      text: "46 passed in 3.41s",
    }),
  );
  specs.push(
    assistantTurn([
      {
        type: "text",
        text:
          "### Done\n\n" +
          "- `_dispatch_with_retry` added with `attempts=3` and `ceiling_seconds=8.0`\n" +
          "- `test_dispatch_retries_exhausted` covers the raise path\n" +
          "- `verify_signature()` is untouched and still runs exactly once\n\n" +
          "The transport-level `retries=2` in `github/client.py` is left alone; it is " +
          "connect-only, so it does not compound with this loop.",
      },
    ]),
  );
  specs.push(plumbing("session_meta", { ended: true, cwd: CWD }));

  return specs;
}

/**
 * Build the preview session. Pure and deterministic: no clock, no randomness,
 * no network.
 */
export function buildPreviewSession(): PreviewSession {
  const events = materialise(buildEventSpecs());
  const startedAt = events[0]?.occurred_at ?? new Date(BASE_TIME_MS).toISOString();
  const lastEventAt = events[events.length - 1]?.occurred_at ?? startedAt;

  const session: TelemetrySession = {
    id: PREVIEW_SESSION_ID,
    user_id: "22222222-2222-4222-8222-222222222222",
    device_id: "preview-device",
    hostname: "preview-host",
    resume: null,
    tool: "claude",
    external_session_id: "preview-external-session",
    started_at: startedAt,
    last_event_at: lastEventAt,
    cwd: CWD,
    repo_owner: "abhirupghosh",
    repo_name: "neura",
    branch: PREVIEW_BRANCH,
    base_commit: "0000000000000000000000000000000000000000",
    created_at: startedAt,
    repo_full_name: PREVIEW_REPO_FULL_NAME,
    repo_owner_canonical: "abhirupghosh",
    repo_matched: true,
    kind: "human_root",
    family_id: PREVIEW_SESSION_ID,
    parent_external_id: null,
    workflow_id: null,
    nick: "webhook retry",
    originator: "cli",
    github_issue: null,
    first_speaker: "human",
    first_prompt_preview: HUMAN_PROMPT_1.slice(0, 120),
  };

  return { session, events };
}

// ---------------------------------------------------------------------------
// The session tree
// ---------------------------------------------------------------------------

/** Nicks for the children, cycled so 110 rows are not 110 copies of one word. */
const CHILD_NICKS = [
  "retry ceiling test",
  "webhook fixtures",
  "hmac guard audit",
  "merge cleanup trace",
  "transport retry sweep",
  "backoff math check",
  "timeout repro",
  "coverage top-up",
] as const;

/**
 * A word, not a number, to make each of the 110 nicks unique.
 *
 * `webhook fixtures 2` reads as "two webhook-fixture runs" — the trailing
 * index looked exactly like the count the disclosure beside it reports. A
 * nick is a NAME; nothing in it should look countable.
 */
const CHILD_QUALIFIERS = [
  "alpha",
  "beta",
  "gamma",
  "delta",
  "epsilon",
  "zeta",
  "eta",
  "theta",
  "iota",
  "kappa",
  "lambda",
  "mu",
  "nu",
  "xi",
  "omicron",
] as const;

function previewChild(index: number, startedAt: string, endedAt: string): TelemetrySession {
  return {
    id: `33333333-3333-4333-8333-${String(index).padStart(12, "0")}`,
    user_id: "22222222-2222-4222-8222-222222222222",
    device_id: "preview-device",
    hostname: "preview-host",
    resume: null,
    tool: "claude",
    external_session_id: `preview-child-${String(index).padStart(3, "0")}`,
    started_at: startedAt,
    last_event_at: endedAt,
    cwd: CWD,
    repo_owner: "abhirupghosh",
    repo_name: "neura",
    branch: PREVIEW_BRANCH,
    base_commit: "0000000000000000000000000000000000000000",
    created_at: startedAt,
    repo_full_name: PREVIEW_REPO_FULL_NAME,
    repo_owner_canonical: "abhirupghosh",
    repo_matched: true,
    kind: "agent",
    family_id: PREVIEW_SESSION_ID,
    parent_external_id: "preview-external-session",
    workflow_id: null,
    nick: `${CHILD_NICKS[index % CHILD_NICKS.length]} ${
      CHILD_QUALIFIERS[Math.floor(index / CHILD_NICKS.length) % CHILD_QUALIFIERS.length]
    }`,
    originator: "agent",
    github_issue: null,
    first_speaker: "parent_agent",
    first_prompt_preview: "Write a pytest case asserting the handler raises after three attempts.",
  };
}

/**
 * The preview's session tree: {@link PREVIEW_CHILD_COUNT} children under the
 * one root.
 *
 * 110 is not an arbitrary stress number — it is what the critic measured on
 * the real parent session, and it is the case the header has to survive: a
 * child list that renders one chip per child is a wall of chrome above the
 * conversation, which is exactly the acceptance the preview exists to let
 * someone LOOK at.
 *
 * Child #1 starts {@link PREVIEW_SPAWN_TO_CHILD_MS} after the session's
 * `subagent_spawn` event so a nearest-after matcher linking spawn → session
 * resolves it. Every other child starts well past the parent's
 * `last_event_at`, so none of them can be mistaken for that one.
 */
export function buildPreviewTree(): TelemetrySessionTree {
  const { session, events } = buildPreviewSession();
  const spawn = events.find((event) => event.type === "subagent_spawn");
  if (!spawn) throw new Error("preview fixture lost its subagent_spawn event");

  const spawnedAt = new Date(
    new Date(spawn.occurred_at).getTime() + PREVIEW_SPAWN_TO_CHILD_MS,
  ).toISOString();
  // An hour past the parent's last event: far enough that "nearest session
  // started after the spawn" cannot land here even if the ordering changes.
  const laterBase = new Date(
    new Date(session.last_event_at ?? session.started_at ?? new Date(BASE_TIME_MS)).getTime() +
      60 * 60 * 1000,
  ).getTime();

  const children = Array.from({ length: PREVIEW_CHILD_COUNT }, (_, offset) => {
    const index = offset + 1;
    const startedAt =
      index === 1 ? spawnedAt : new Date(laterBase + offset * 60_000).toISOString();
    const endedAt = new Date(new Date(startedAt).getTime() + 45_000).toISOString();
    return { session: previewChild(index, startedAt, endedAt), rel: "child", via: "spawn" };
  });

  if (children[0].session.id !== PREVIEW_SPAWNED_CHILD_ID) {
    throw new Error("PREVIEW_SPAWNED_CHILD_ID no longer names the first child");
  }

  return { session, ancestors: [], children };
}

/** Every block on an event, or `[]` when the payload carries none. */
export function previewBlocks(event: TelemetryEvent): TelemetrySummaryBlock[] {
  const blocks = (event.payload as unknown as TelemetrySummaryPayload).blocks;
  return Array.isArray(blocks) ? blocks : [];
}
