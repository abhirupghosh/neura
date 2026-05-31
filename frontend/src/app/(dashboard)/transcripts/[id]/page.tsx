"use client";

/**
 * `/transcripts/[id]` — event timeline for one telemetry session
 * (NEURA-651). The header surfaces session-level metadata; the body is a
 * chronological stream of the events the daemon shipped, rendered with a
 * permissive type-aware fallback so even unknown shapes are inspectable.
 *
 * The backend already returns events ordered by `seq` ascending. The
 * "Load more" pagination collects pages client-side; the SWR key is the
 * `after_seq` watermark so each page is cached independently.
 */

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, ChevronDown } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  useTelemetryEvents,
  useTelemetrySessions,
  type EventListResponse,
  type TelemetryEvent,
  type TelemetryEventType,
  type TelemetrySession,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/components/automations/utils";
import { cn } from "@/lib/utils";

import { GanttChart, type GanttEventInput } from "../_components/charts";

export default function TranscriptDetailPage() {
  const params = useParams<{ id: string }>();
  const sessionId = params?.id;

  // Pull the session row from the list endpoint and pluck the match —
  // there's no dedicated GET-by-id route yet, but the list page caches
  // the same shape so this is usually a free hit. The events fetch will
  // surface 404 if the session truly isn't ours.
  //
  // Note: this can miss for sessions further down the cursor; in that
  // case the header degrades gracefully and we still render events.
  const { data: list } = useTelemetrySessions({ limit: 50 });
  const session: TelemetrySession | null = useMemo(() => {
    if (!list) return null;
    return list.sessions.find((s) => s.id === sessionId) ?? null;
  }, [list, sessionId]);

  const [pages, setPages] = useState<EventListResponse[]>([]);
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  const { data, error, isLoading } = useTelemetryEvents(sessionId, {
    afterSeq,
    limit: 200,
  });

  const events: TelemetryEvent[] = useMemo(() => {
    const collected = pages.flatMap((p) => p.events);
    if (data && (pages.length === 0 || pages[pages.length - 1] !== data)) {
      return [...collected, ...data.events];
    }
    return collected;
  }, [pages, data]);

  const nextAfterSeq = data?.next_after_seq ?? null;

  function handleLoadMore() {
    if (!data || data.next_after_seq == null) return;
    setPages((prev) => [...prev, data]);
    setAfterSeq(data.next_after_seq);
  }

  // 404: session belongs to a different user (or doesn't exist).
  if (error?.status === 404) {
    return <NotFoundState />;
  }

  return (
    <div className="flex h-full flex-col gap-4">
      <Link
        href="/transcripts"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-3 w-3" />
        Back to transcripts
      </Link>

      <SessionHeader session={session} sessionId={sessionId ?? ""} />

      <SessionGantt events={events} loading={isLoading && events.length === 0} />

      <ScrollArea className="flex-1">
        {error ? (
          <div className="py-12 text-center text-sm text-destructive">
            {error.message}
          </div>
        ) : isLoading && events.length === 0 ? (
          <div className="py-12 text-center text-sm text-muted-foreground">
            Loading events…
          </div>
        ) : events.length === 0 ? (
          <div className="py-12 text-center text-sm text-muted-foreground">
            No events recorded yet.
          </div>
        ) : (
          <div className="space-y-2">
            {events.map((e) => (
              <EventRow
                key={e.id}
                event={e}
                tool={session?.tool ?? inferTool(e)}
              />
            ))}
            {nextAfterSeq !== null && (
              <div className="flex justify-center pt-3">
                <Button variant="outline" onClick={handleLoadMore}>
                  Load more
                </Button>
              </div>
            )}
          </div>
        )}
      </ScrollArea>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Header
// ---------------------------------------------------------------------------

function SessionHeader({
  session,
  sessionId,
}: {
  session: TelemetrySession | null;
  sessionId: string;
}) {
  const startedAt = session?.started_at ? new Date(session.started_at) : null;
  const lastEventAt = session?.last_event_at
    ? new Date(session.last_event_at)
    : null;

  const repoLabel = session ? formatRepoOrCwd(session) : null;

  return (
    <div className="rounded-lg border p-4">
      <div className="mb-2 flex items-center gap-2">
        {session && (
          <Badge
            variant="outline"
            className={cn(
              "text-xs capitalize",
              session.tool === "claude"
                ? "border-orange-500/30 bg-orange-500/10 text-orange-700 dark:text-orange-300"
                : "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300",
            )}
          >
            {session.tool}
          </Badge>
        )}
        <span className="font-mono text-xs text-muted-foreground">
          {(session?.external_session_id ?? sessionId).slice(0, 24)}
        </span>
      </div>
      <div className="grid grid-cols-1 gap-2 text-xs text-muted-foreground sm:grid-cols-2">
        {repoLabel && (
          <div>
            <span className="font-medium text-foreground">Context:</span>{" "}
            <span className="break-all">{repoLabel}</span>
          </div>
        )}
        {startedAt && (
          <div>
            <span className="font-medium text-foreground">Started:</span>{" "}
            <span title={startedAt.toLocaleString()}>
              {formatRelative(startedAt)}
            </span>
          </div>
        )}
        {lastEventAt && (
          <div>
            <span className="font-medium text-foreground">Last event:</span>{" "}
            <span title={lastEventAt.toLocaleString()}>
              {formatRelative(lastEventAt)}
            </span>
          </div>
        )}
        {session?.base_commit && (
          <div>
            <span className="font-medium text-foreground">Base commit:</span>{" "}
            <span className="font-mono">
              {session.base_commit.slice(0, 8)}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Session Gantt — NEURA-652 commit G
//
// The Gantt receives the accumulated `events` array (built from
// paginated fetches) and walks the `payload.parentUuid` chain to
// derive subagent nesting. We render it as a collapsible card so a
// reader who only wants the event stream can hide it.
// ---------------------------------------------------------------------------

function SessionGantt({
  events,
  loading,
}: {
  events: TelemetryEvent[];
  loading: boolean;
}) {
  const [collapsed, setCollapsed] = useState(false);

  const ganttEvents: GanttEventInput[] = useMemo(
    () =>
      events.map((e) => ({
        id: e.id,
        seq: e.seq,
        type: e.type,
        occurred_at: e.occurred_at,
        payload: e.payload,
      })),
    [events],
  );

  if (loading && events.length === 0) return null;
  if (events.length === 0) return null;

  return (
    <section
      className="rounded-xl border bg-card/40 p-3 shadow-[0_1px_2px_-1px_oklch(0_0_0/0.06)]"
      aria-label="Session timeline"
    >
      <header className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-medium [text-wrap:balance]">
          Session timeline
        </h2>
        <Button
          variant="ghost"
          size="sm"
          className="h-8 gap-1 active:scale-[0.96]"
          style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
          onClick={() => setCollapsed((v) => !v)}
        >
          <ChevronDown
            aria-hidden
            className="size-3.5"
            style={{
              transform: collapsed ? "rotate(-90deg)" : "rotate(0deg)",
              transitionProperty: "transform",
              transitionDuration: "150ms",
              transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
            }}
          />
          {collapsed ? "Show" : "Hide"}
        </Button>
      </header>
      {!collapsed ? <GanttChart events={ganttEvents} /> : null}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Event row
// ---------------------------------------------------------------------------

const EVENT_TYPE_LABEL: Record<TelemetryEventType, string> = {
  user_message: "user",
  assistant_message: "assistant",
  system_message: "system",
  tool_call: "tool_call",
  tool_result: "tool_result",
  subagent_spawn: "subagent",
  permission_mode_change: "permission",
  plan_update: "plan",
  interruption: "interrupt",
  agent_question: "question",
  hook_event: "hook",
  tool_denial: "denial",
};

function EventRow({
  event,
  tool,
}: {
  event: TelemetryEvent;
  tool: TelemetryTool | "unknown";
}) {
  const occurredAt = new Date(event.occurred_at);
  return (
    <div className="rounded-lg border p-3" data-testid="transcripts-event-row">
      <div className="mb-2 flex items-center gap-2 text-xs">
        <Badge variant="secondary" className="text-[10px]">
          {EVENT_TYPE_LABEL[event.type] ?? event.type}
        </Badge>
        <span className="font-mono text-muted-foreground">#{event.seq}</span>
        <span
          className="ml-auto text-muted-foreground"
          title={occurredAt.toLocaleString()}
        >
          {formatRelative(occurredAt)}
        </span>
      </div>
      <EventBody event={event} tool={tool} />
    </div>
  );
}

/**
 * Per-type rendering. Pragmatic v1: pull the text content out for the
 * messages humans care about, render tool inputs/outputs in collapsibles,
 * and fall back to a pretty-printed raw payload for everything else.
 */
function EventBody({
  event,
  tool,
}: {
  event: TelemetryEvent;
  tool: TelemetryTool | "unknown";
}) {
  const { type, payload } = event;

  switch (type) {
    case "user_message":
    case "assistant_message":
    case "system_message": {
      const text = extractMessageText(payload, tool);
      if (text) {
        return (
          <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-relaxed">
            {text}
          </pre>
        );
      }
      return <RawDetails payload={payload} />;
    }
    case "tool_call": {
      const { name, input } = extractToolCall(payload, tool);
      return (
        <div className="space-y-1">
          <div className="text-sm">
            <span className="text-muted-foreground">Tool:</span>{" "}
            <span className="font-mono">{name ?? "(unknown)"}</span>
          </div>
          {input !== undefined && (
            <CollapsibleJson label="Input" value={input} />
          )}
        </div>
      );
    }
    case "tool_result": {
      const text = extractToolResult(payload, tool);
      if (text) {
        return <TruncatedOutput text={text} />;
      }
      return <RawDetails payload={payload} />;
    }
    default: {
      const meta = extractMetaLabel(payload, tool);
      return (
        <div className="space-y-1">
          {meta && (
            <Badge variant="outline" className="text-[10px]">
              {meta}
            </Badge>
          )}
          <RawDetails payload={payload} />
        </div>
      );
    }
  }
}

// ---------------------------------------------------------------------------
// Payload extractors
// ---------------------------------------------------------------------------

function inferTool(event: TelemetryEvent): TelemetryTool | "unknown" {
  const p = event.payload as Record<string, unknown>;
  // Claude JSONL lines carry top-level `sessionId` + `uuid`; Codex wraps
  // its semantic body in an inner `payload`.
  if (typeof p.sessionId === "string" || typeof p.uuid === "string") {
    return "claude";
  }
  if (p.payload && typeof p.payload === "object") return "codex";
  return "unknown";
}

/**
 * Pull rendered text out of message events. Claude's `message.content` is
 * either a string or a block array (`{type:"text"|"tool_use"|"tool_result"}`);
 * Codex stashes the user/assistant text inside `payload.payload.*`.
 */
function extractMessageText(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (tool === "claude" || tool === "unknown") {
    const message = (payload as { message?: unknown }).message;
    if (message && typeof message === "object") {
      const content = (message as { content?: unknown }).content;
      if (typeof content === "string") return content;
      if (Array.isArray(content)) {
        const parts: string[] = [];
        for (const block of content) {
          if (!block || typeof block !== "object") continue;
          const b = block as Record<string, unknown>;
          if (b.type === "text" && typeof b.text === "string") {
            parts.push(b.text);
          } else if (b.type === "tool_use" && typeof b.name === "string") {
            parts.push(
              `[tool_use ${b.name}] ${truncateInline(JSON.stringify(b.input ?? {}))}`,
            );
          } else if (b.type === "tool_result") {
            const inner =
              typeof b.content === "string"
                ? b.content
                : JSON.stringify(b.content ?? "");
            parts.push(`[tool_result] ${truncateInline(inner)}`);
          }
        }
        if (parts.length > 0) return parts.join("\n\n");
      }
    }
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const i = inner as Record<string, unknown>;
      if (typeof i.text === "string") return i.text;
      if (typeof i.message === "string") return i.message;
      if (typeof i.content === "string") return i.content;
    }
  }
  return null;
}

function extractToolCall(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): { name: string | null; input: unknown } {
  // Claude tool_use blocks live inside `message.content`; older Claude
  // lines also expose them at the top level for `tool_call` events.
  if (tool === "claude" || tool === "unknown") {
    const message = (payload as { message?: unknown }).message;
    if (message && typeof message === "object") {
      const content = (message as { content?: unknown }).content;
      if (Array.isArray(content)) {
        for (const block of content) {
          if (block && typeof block === "object") {
            const b = block as Record<string, unknown>;
            if (b.type === "tool_use") {
              return {
                name: typeof b.name === "string" ? b.name : null,
                input: b.input,
              };
            }
          }
        }
      }
    }
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const i = inner as Record<string, unknown>;
      const name =
        typeof i.name === "string"
          ? i.name
          : typeof i.tool === "string"
            ? i.tool
            : null;
      const input =
        i.arguments !== undefined
          ? i.arguments
          : i.input !== undefined
            ? i.input
            : i.params;
      return { name, input };
    }
  }
  return { name: null, input: undefined };
}

function extractToolResult(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const i = inner as Record<string, unknown>;
      if (typeof i.output === "string") return i.output;
      if (typeof i.stdout === "string" || typeof i.stderr === "string") {
        return [
          typeof i.stdout === "string" ? i.stdout : "",
          typeof i.stderr === "string" ? `\n[stderr]\n${i.stderr}` : "",
        ].join("");
      }
    }
  }
  if (tool === "claude" || tool === "unknown") {
    // Claude ships tool_result as a user_message; the type was assigned at
    // ingestion. If this is somehow a real tool_result event, dig into
    // `message.content` for the tool_result block.
    const message = (payload as { message?: unknown }).message;
    if (message && typeof message === "object") {
      const content = (message as { content?: unknown }).content;
      if (typeof content === "string") return content;
      if (Array.isArray(content)) {
        for (const block of content) {
          if (block && typeof block === "object") {
            const b = block as Record<string, unknown>;
            if (b.type === "tool_result") {
              if (typeof b.content === "string") return b.content;
              if (Array.isArray(b.content)) {
                return b.content
                  .map((x) =>
                    typeof x === "object" && x && "text" in x
                      ? String((x as { text?: unknown }).text ?? "")
                      : JSON.stringify(x),
                  )
                  .join("\n");
              }
            }
          }
        }
      }
    }
  }
  return null;
}

function extractMetaLabel(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (tool === "claude" || tool === "unknown") {
    const att = (payload as { attachment?: unknown }).attachment;
    if (att && typeof att === "object") {
      const t = (att as { type?: unknown }).type;
      if (typeof t === "string") return t;
    }
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const t = (inner as { type?: unknown }).type;
      if (typeof t === "string") return t;
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// Small reusable bits
// ---------------------------------------------------------------------------

const MAX_OUTPUT_LINES = 10;

function TruncatedOutput({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const lines = text.split("\n");
  const overflows = lines.length > MAX_OUTPUT_LINES;
  const visible = expanded || !overflows ? text : lines.slice(0, MAX_OUTPUT_LINES).join("\n");
  return (
    <div className="space-y-1">
      <pre className="overflow-x-auto rounded-md bg-muted px-2 py-1 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words">
        {visible}
      </pre>
      {overflows && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="text-xs text-muted-foreground hover:text-foreground"
        >
          {expanded ? "Show less" : `Show ${lines.length - MAX_OUTPUT_LINES} more lines`}
        </button>
      )}
    </div>
  );
}

function CollapsibleJson({ label, value }: { label: string; value: unknown }) {
  return (
    <details className="group rounded-md border bg-muted/30 px-2 py-1 text-xs">
      <summary className="flex cursor-pointer items-center gap-1 text-muted-foreground">
        <ChevronDown className="h-3 w-3 transition-transform group-open:rotate-180" />
        {label}
      </summary>
      <pre className="mt-1 overflow-x-auto whitespace-pre-wrap break-words font-mono">
        {prettyJson(value)}
      </pre>
    </details>
  );
}

function RawDetails({ payload }: { payload: unknown }) {
  return (
    <details className="group rounded-md border bg-muted/30 px-2 py-1 text-xs">
      <summary className="flex cursor-pointer items-center gap-1 text-muted-foreground">
        <ChevronDown className="h-3 w-3 transition-transform group-open:rotate-180" />
        Raw payload
      </summary>
      <pre className="mt-1 overflow-x-auto whitespace-pre-wrap break-words font-mono">
        {prettyJson(payload)}
      </pre>
    </details>
  );
}

function NotFoundState() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 py-16 text-center">
      <h2 className="text-lg font-semibold">Session not found</h2>
      <p className="max-w-sm text-sm text-muted-foreground">
        This transcript either doesn&apos;t exist or belongs to a different
        user. Telemetry is scoped per-user — only the daemon&apos;s
        authenticated owner can read it.
      </p>
      <Link
        href="/transcripts"
        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
      >
        Back to transcripts
      </Link>
    </div>
  );
}

function formatRepoOrCwd(s: TelemetrySession): string {
  if (s.repo_owner && s.repo_name) {
    const base = `${s.repo_owner}/${s.repo_name}`;
    return s.branch ? `${base}#${s.branch}` : base;
  }
  if (s.cwd) {
    return s.cwd.length > 80 ? "…" + s.cwd.slice(s.cwd.length - 79) : s.cwd;
  }
  return "(no repo context)";
}

function truncateInline(s: string, max = 120): string {
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

function prettyJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
