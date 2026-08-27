"use client";

/**
 * `/transcripts/[id]`, event timeline for one telemetry session
 * (NEURA-651). The header surfaces session-level metadata; the body is a
 * chronological stream of the events the daemon shipped, rendered with a
 * permissive type-aware fallback so even unknown shapes are inspectable.
 * The filter strip searches the loaded summaries in-page (⌘/Ctrl+F).
 *
 * The backend already returns events ordered by `seq` ascending. The
 * "Load more" pagination collects pages client-side; the SWR key is the
 * `after_seq` watermark so each page is cached independently.
 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import Link from "next/link";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  Boxes,
  Bot,
  ChevronDown,
  FileText,
  Globe,
  Monitor,
  Network,
  Pencil,
  Search,
  Terminal,
  Users,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SearchField } from "@/components/ui/search-field";
import {
  useTelemetryEvents,
  useTelemetrySession,
  type EventListResponse,
  type TelemetryEvent,
  type TelemetrySession,
  type TelemetryTool,
  type TelemetryToolClass,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { GanttChart, type GanttEventInput } from "../_components/charts/gantt";
import {
  compressEventStream,
  eventDisplayType,
  humanizeType,
  isPlumbingEvent,
  isSentinelDate,
  plumbingGroupLabel,
  type StreamItem,
} from "../_components/event-stream";
import { EventInspector, SessionNetworkChrome } from "../_components/session-chrome";

export default function TranscriptDetailPage() {
  const params = useParams<{ id: string }>();
  const sessionId = params?.id;
  // App Router reuses this client page across family/agent links. Key the
  // body so pagination, filters, and EventInspector cannot leak across ids.
  return <TranscriptDetailBody key={sessionId ?? ""} sessionId={sessionId} />;
}

function TranscriptDetailBody({ sessionId }: { sessionId: string | undefined }) {
  const pathname = usePathname() ?? "";
  const searchParams = useSearchParams();
  const graphHref = pathname.includes("/agents/")
    ? `/transcripts/agents/${sessionId}/graph`
    : `/transcripts/${sessionId}/graph`;
  // Pull the session row from the list endpoint and pluck the match.
  // Use the exact lookup route so deep sessions are not missed when
  // they are outside the first list page.
  const { data: sessionData, error: sessionError } = useTelemetrySession(sessionId);
  const session: TelemetrySession | null = sessionData ?? null;

  const [pages, setPages] = useState<EventListResponse[]>([]);
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  const [selectedEvent, setSelectedEvent] = useState<TelemetryEvent | null>(null);
  const [showPlumbing, setShowPlumbing] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [toolClassFilter, setToolClassFilter] = useState<TelemetryToolClass | "all">(
    "all",
  );
  const [eventQuery, setEventQuery] = useState(
    () => searchParams?.get("q") ?? "",
  );
  const searchRef = useRef<HTMLInputElement>(null);
  const { data, error, isLoading } = useTelemetryEvents(sessionId, {
    afterSeq,
    limit: 200,
    payloadMode: "summary",
    toolClass: toolClassFilter === "all" ? undefined : toolClassFilter,
  });

  const events: TelemetryEvent[] = useMemo(() => {
    const collected = pages.flatMap((p) => p.events);
    if (data && (pages.length === 0 || pages[pages.length - 1] !== data)) {
      return [...collected, ...data.events];
    }
    return collected;
  }, [pages, data]);

  const tool = session?.tool ?? "unknown";
  const normalizedQuery = eventQuery.trim();
  const searching = normalizedQuery.length > 0;
  const toolClassCounts = useMemo(
    () => buildToolClassCounts(events, tool),
    [events, tool],
  );
  const matchedEvents = useMemo(() => {
    if (!searching) return events;
    return events.filter((event) => eventMatchesQuery(event, normalizedQuery, tool));
  }, [events, searching, normalizedQuery, tool]);
  const streamItemsAll = useMemo(
    () => compressEventStream(events, { showPlumbing }),
    [events, showPlumbing],
  );
  const streamItems = useMemo(
    () =>
      searching
        ? compressEventStream(matchedEvents, { showPlumbing: true })
        : streamItemsAll,
    [searching, matchedEvents, streamItemsAll],
  );
  const hiddenPlumbingCount = useMemo(
    () =>
      showPlumbing
        ? 0
        : streamItemsAll.reduce((sum, item) => {
            if (item.kind !== "group") return sum;
            if (!item.events.every(isPlumbingEvent)) return sum;
            return sum + item.events.length;
          }, 0),
    [showPlumbing, streamItemsAll],
  );
  const nextAfterSeq = data?.next_after_seq ?? null;

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "f") {
        return;
      }
      const target = event.target;
      if (
        target instanceof Element &&
        target.closest("[data-testid='transcripts-event-inspector']")
      ) {
        return;
      }
      event.preventDefault();
      searchRef.current?.focus();
      searchRef.current?.select();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  function handleLoadMore() {
    if (!data || data.next_after_seq == null) return;
    setPages((prev) => [...prev, data]);
    setAfterSeq(data.next_after_seq);
  }

  function handleToolClassFilterChange(next: TelemetryToolClass | "all") {
    if (next === toolClassFilter) return;
    setPages([]);
    setAfterSeq(undefined);
    setToolClassFilter(next);
    setExpandedGroups({});
  }

  // 404: session belongs to a different user (or doesn't exist).
  if (sessionError?.status === 404 || error?.status === 404) {
    return <NotFoundState />;
  }

  return (
    <div className="flex h-full flex-col gap-4">
      <div className="flex items-center justify-between gap-3">
        <Link
          href="/transcripts"
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="size-3" />
          Back to transcripts
        </Link>
        <Button asChild variant="outline" size="sm" className="h-8 gap-1.5">
          <Link href={graphHref} data-testid="open-session-graph">
            <Boxes className="size-3.5" />
            Graph
          </Link>
        </Button>
      </div>

      <SessionNetworkChrome session={session} sessionId={sessionId ?? ""} />

      <SessionGantt events={events} loading={isLoading && events.length === 0} />

      <ToolClassFilterBar
        value={toolClassFilter}
        counts={toolClassCounts}
        totalCount={events.length}
        onChange={handleToolClassFilterChange}
        hiddenPlumbingCount={hiddenPlumbingCount}
        showPlumbing={showPlumbing}
        onTogglePlumbing={() => {
          setShowPlumbing((value) => !value);
          setExpandedGroups({});
        }}
        query={eventQuery}
        onQueryChange={setEventQuery}
        searchRef={searchRef}
        matchCount={matchedEvents.length}
        searching={searching}
        hasMore={nextAfterSeq !== null}
      />

      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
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
          ) : searching && matchedEvents.length === 0 ? (
            <div className="space-y-3">
              <div
                className="py-12 text-center text-sm text-muted-foreground"
                data-testid="transcripts-event-search-empty"
              >
                No events match “{normalizedQuery}”.
                {nextAfterSeq !== null ? " Load more to search further." : ""}
              </div>
              {nextAfterSeq !== null && (
                <div className="flex justify-center">
                  <Button variant="outline" onClick={handleLoadMore}>
                    Load more
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-1">
              {streamItems.map((item) =>
                item.kind === "group" ? (
                  searching || showPlumbing || !item.events.every(isPlumbingEvent) ? (
                  <PlumbingGroup
                    key={item.id}
                    item={item}
                    hidden={!searching && !showPlumbing && item.events.every(isPlumbingEvent)}
                    expanded={expandedGroups[item.id] ?? searching}
                    selectedEventId={selectedEvent?.id ?? null}
                    tool={tool}
                    query={normalizedQuery}
                    onToggle={() =>
                      setExpandedGroups((current) => ({
                        ...current,
                        [item.id]: !(current[item.id] ?? searching),
                      }))
                    }
                    onSelect={setSelectedEvent}
                  />
                  ) : null
                ) : (
                  <EventRow
                    key={item.event.id}
                    event={item.event}
                    tool={tool === "unknown" ? inferTool(item.event) : tool}
                    selected={selectedEvent?.id === item.event.id}
                    query={normalizedQuery}
                    onSelect={() => setSelectedEvent(item.event)}
                  />
                ),
              )}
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
        {selectedEvent && selectedEvent.session_id === sessionId && (
          <EventInspector
            event={selectedEvent}
            onClose={() => setSelectedEvent(null)}
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Session Gantt, NEURA-652 commit G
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
  const [collapsed, setCollapsed] = useState(true);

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

const SPEAKER_LABEL: Record<string, string> = {
  human: "human",
  parent_agent: "A2A",
  teammate: "teammate",
  injected: "injected",
  system: "system",
  tool_result: "tool",
  unknown: "unknown",
};

function speakerBadgeLabel(event: TelemetryEvent): string | null {
  if (event.type !== "user_message" && eventDisplayType(event) !== "user_message") {
    return null;
  }
  const speaker = event.speaker;
  if (!speaker) return null;
  return SPEAKER_LABEL[speaker] ?? speaker;
}

const EVENT_TYPE_LABEL: Record<string, string> = {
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
  session_meta: "session",
  turn_context: "context",
  mcp_call: "mcp",
  attachment: "attachment",
  response_item: "response",
  event_msg: "event",
  exec_command_begin: "exec begin",
  exec_command_end: "exec end",
  patch_apply: "patch",
  reasoning: "reasoning",
  token_usage: "tokens",
};

function EventRow({
  event,
  tool,
  selected,
  query,
  onSelect,
}: {
  event: TelemetryEvent;
  tool: TelemetryTool | "unknown";
  selected?: boolean;
  query?: string;
  onSelect?: () => void;
}) {
  const occurredAt = new Date(event.occurred_at);
  const displayType = eventDisplayType(event);
  const summary = compactEventSummary(event, tool);
  return (
    <div
      className={cn(
        "flex cursor-pointer items-center gap-2 rounded-md border px-2 py-1.5",
        selected && "border-foreground/40 ring-1 ring-foreground/20",
      )}
      data-testid="transcripts-event-row"
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect?.();
        }
      }}
    >
      <Badge variant="secondary" className="shrink-0 text-[10px]">
        {EVENT_TYPE_LABEL[displayType] ?? EVENT_TYPE_LABEL[event.type] ?? humanizeType(displayType)}
      </Badge>
      {speakerBadgeLabel(event) ? (
        <Badge
          variant="outline"
          className="shrink-0 text-[10px]"
          data-testid="transcripts-speaker-badge"
        >
          {speakerBadgeLabel(event)}
        </Badge>
      ) : null}
      <span className="min-w-0 flex-1 truncate text-sm">
        {summary ? (
          highlightMatch(summary, query)
        ) : (
          <span className="text-muted-foreground">Inspect payload</span>
        )}
      </span>
      <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
        #{event.seq}
      </span>
      {!isSentinelDate(occurredAt) && (
        <span
          className="hidden shrink-0 text-[10px] text-muted-foreground sm:inline"
          title={occurredAt.toLocaleString()}
        >
          {formatRelative(occurredAt)}
        </span>
      )}
    </div>
  );
}

function PlumbingGroup({
  item,
  hidden,
  expanded,
  selectedEventId,
  tool,
  query,
  onToggle,
  onSelect,
}: {
  item: Extract<StreamItem, { kind: "group" }>;
  hidden: boolean;
  expanded: boolean;
  selectedEventId: string | null;
  tool: TelemetryTool | "unknown";
  query?: string;
  onToggle: () => void;
  onSelect: (event: TelemetryEvent) => void;
}) {
  return (
    <div className="rounded-md border border-dashed bg-muted/20" data-testid="transcripts-plumbing-group">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs text-muted-foreground hover:text-foreground"
        onClick={onToggle}
        data-testid="transcripts-plumbing-group-toggle"
      >
        <ChevronDown
          aria-hidden
          className="size-3.5 shrink-0"
          style={{ transform: expanded ? "rotate(0deg)" : "rotate(-90deg)" }}
        />
        <span className="min-w-0 truncate">
          {plumbingGroupLabel(item.counts, { hidden })}
        </span>
        <span className="ml-auto font-mono text-[10px]">
          #{item.events[0].seq}–{item.events[item.events.length - 1].seq}
        </span>
      </button>
      {expanded && (
        <div className="space-y-1 border-t px-1 py-1">
          {item.events.map((event) => (
            <EventRow
              key={event.id}
              event={event}
              tool={tool === "unknown" ? inferTool(event) : tool}
              selected={selectedEventId === event.id}
              query={query}
              onSelect={() => onSelect(event)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Payload extractors
// ---------------------------------------------------------------------------

type ToolClassKey =
  TelemetryToolClass;

type ToolClassCounts = Record<ToolClassKey, number>;

interface ToolClassInfo {
  key: ToolClassKey;
  label: string;
  Icon: LucideIcon;
  className: string;
}

const TOOL_CLASSES: Record<ToolClassKey, ToolClassInfo> = {
  shell: {
    key: "shell",
    label: "Shell",
    Icon: Terminal,
    className:
      "border-surface-success-border bg-surface-success text-surface-success-foreground",
  },
  file_read: {
    key: "file_read",
    label: "File read",
    Icon: FileText,
    className:
      "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  file_edit: {
    key: "file_edit",
    label: "File edit",
    Icon: Pencil,
    className:
      "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  },
  file_write: {
    key: "file_write",
    label: "File write",
    Icon: Pencil,
    className:
      "border-surface-error-border bg-surface-error text-surface-error-foreground",
  },
  search: {
    key: "search",
    label: "Search",
    Icon: Search,
    className:
      "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  subagent: {
    key: "subagent",
    label: "Subagent",
    Icon: Users,
    className:
      "border-border bg-muted text-muted-foreground",
  },
  plan: {
    key: "plan",
    label: "Plan",
    Icon: Bot,
    className:
      "border-border bg-muted text-muted-foreground",
  },
  mcp: {
    key: "mcp",
    label: "MCP",
    Icon: Network,
    className:
      "border-border bg-muted text-muted-foreground",
  },
  browser: {
    key: "browser",
    label: "Browser",
    Icon: Monitor,
    className:
      "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  network: {
    key: "network",
    label: "Network",
    Icon: Globe,
    className:
      "border-border/50 bg-accent/40 text-brand-accent",
  },
  other: {
    key: "other",
    label: "Other",
    Icon: Wrench,
    className:
      "border-border bg-muted text-muted-foreground",
  },
};

const FILTER_TOOL_CLASS_KEYS: readonly Exclude<ToolClassKey, "other">[] = [
  "shell",
  "file_read",
  "file_edit",
  "file_write",
  "search",
  "subagent",
  "plan",
  "mcp",
  "browser",
  "network",
];

const EMPTY_TOOL_CLASS_COUNTS: ToolClassCounts = {
  shell: 0,
  file_read: 0,
  file_edit: 0,
  file_write: 0,
  search: 0,
  subagent: 0,
  plan: 0,
  mcp: 0,
  browser: 0,
  network: 0,
  other: 0,
};

function ToolClassFilterBar({
  value,
  counts,
  totalCount,
  onChange,
  hiddenPlumbingCount,
  showPlumbing,
  onTogglePlumbing,
  query,
  onQueryChange,
  searchRef,
  matchCount,
  searching,
  hasMore,
}: {
  value: TelemetryToolClass | "all";
  counts: ToolClassCounts;
  totalCount: number;
  onChange: (value: TelemetryToolClass | "all") => void;
  hiddenPlumbingCount: number;
  showPlumbing: boolean;
  onTogglePlumbing: () => void;
  query: string;
  onQueryChange: (value: string) => void;
  searchRef: RefObject<HTMLInputElement | null>;
  matchCount: number;
  searching: boolean;
  hasMore: boolean;
}) {
  const matchLabel =
    matchCount === 0
      ? "No matches"
      : `${matchCount} match${matchCount === 1 ? "" : "es"}`;
  return (
    <div className="space-y-2 border-b pb-3">
      <div
        className="flex flex-wrap items-center gap-2"
        aria-label="Filter events by tool class"
      >
        <Button
          type="button"
          variant={value === "all" ? "secondary" : "outline"}
          size="sm"
          className="h-8 gap-1.5 px-3 text-xs"
          onClick={() => onChange("all")}
        >
          <span>All</span>
          <span className="min-w-4 rounded bg-muted px-1 font-mono text-[10px] text-muted-foreground">
            {totalCount}
          </span>
        </Button>
        {FILTER_TOOL_CLASS_KEYS.map((key) => {
          const toolClass = TOOL_CLASSES[key];
          const Icon = toolClass.Icon;
          const count = counts[key];
          return (
            <Button
              key={key}
              type="button"
              variant={value === key ? "secondary" : "outline"}
              size="sm"
              className={cn(
                "h-8 gap-1.5 px-2.5 text-xs",
                value === key && toolClass.className,
              )}
              onClick={() => onChange(key)}
            >
              <Icon className="size-3" aria-hidden />
              <span>{toolClass.label}</span>
              <span className="min-w-4 rounded bg-muted px-1 font-mono text-[10px] text-muted-foreground">
                {count}
              </span>
            </Button>
          );
        })}
        <Button
          type="button"
          variant={showPlumbing ? "secondary" : "outline"}
          size="sm"
          className="ml-auto h-8 px-3 text-xs"
          onClick={onTogglePlumbing}
          data-testid="transcripts-show-plumbing"
        >
          {showPlumbing ? "Hide plumbing" : `Show plumbing${hiddenPlumbingCount ? ` (${hiddenPlumbingCount})` : ""}`}
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-2" role="search">
        <SearchField
          ref={searchRef}
          aria-label="Search events"
          placeholder="Search events…"
          value={query}
          onValueChange={onQueryChange}
          data-testid="transcripts-event-search"
          className="w-full max-w-sm"
          type="search"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              onQueryChange("");
            }
          }}
        />
        {searching ? (
          <span
            className="text-xs text-muted-foreground"
            data-testid="transcripts-event-search-count"
            aria-live="polite"
          >
            {matchLabel}
            {hasMore ? " in loaded events" : ""}
          </span>
        ) : null}
      </div>
    </div>
  );
}

function classifyToolName(name: string | null): ToolClassInfo {
  if (!name) return TOOL_CLASSES.other;
  const raw = name.trim();
  const lower = raw.toLowerCase();

  if (
    raw === "Bash" ||
    lower === "bash" ||
    lower === "exec_command" ||
    lower === "exec" ||
    lower === "run_terminal_command" ||
    lower === "write_stdin" ||
    lower === "send_input"
  ) {
    return TOOL_CLASSES.shell;
  }
  if (lower === "read" || lower === "read_file" || lower === "view_image") {
    return TOOL_CLASSES.file_read;
  }
  if (
    lower === "edit" ||
    lower === "multiedit" ||
    lower === "apply_patch" ||
    lower === "str_replace" ||
    lower === "search_replace" ||
    lower === "insert"
  ) {
    return TOOL_CLASSES.file_edit;
  }
  if (lower === "write" || lower === "create_file") return TOOL_CLASSES.file_write;
  if (
    lower === "grep" ||
    lower === "glob" ||
    lower === "tool_search" ||
    lower === "search_query" ||
    lower === "image_query"
  ) {
    return TOOL_CLASSES.search;
  }
  if (
    lower === "task" ||
    lower === "taskcreate" ||
    lower.includes("agent") ||
    lower === "wait_agent" ||
    lower === "close_agent"
  ) {
    return TOOL_CLASSES.subagent;
  }
  if (
    lower === "todowrite" ||
    lower === "enterplanmode" ||
    lower === "exitplanmode" ||
    lower === "update_plan"
  ) {
    return TOOL_CLASSES.plan;
  }
  if (lower.startsWith("mcp__") || lower.includes("mcp_") || lower === "mcp_call") {
    return TOOL_CLASSES.mcp;
  }
  if (lower.startsWith("browser_") || lower.includes("playwright")) {
    return TOOL_CLASSES.browser;
  }
  if (
    lower === "webfetch" ||
    lower === "websearch" ||
    lower === "web" ||
    lower === "weather" ||
    lower === "finance" ||
    lower === "sports"
  ) {
    return TOOL_CLASSES.network;
  }
  return TOOL_CLASSES.other;
}

function classifyEventToolClass(
  event: TelemetryEvent,
  tool: TelemetryTool | "unknown",
): ToolClassInfo {
  if (event.type === "tool_call") {
    return classifyToolName(extractToolCall(event.payload, tool).name);
  }
  if (
    event.type === "mcp_call" ||
    event.type === "exec_command_begin" ||
    event.type === "exec_command_end" ||
    event.type === "patch_apply"
  ) {
    return classifyToolName(extractMetaLabel(event.payload, tool) ?? event.type);
  }
  return TOOL_CLASSES.other;
}

function buildToolClassCounts(
  events: TelemetryEvent[],
  tool: TelemetryTool | "unknown",
): ToolClassCounts {
  const counts = { ...EMPTY_TOOL_CLASS_COUNTS };
  for (const event of events) {
    counts[classifyEventToolClass(event, tool).key] += 1;
  }
  return counts;
}

function normalizeToolInput(input: unknown): unknown {
  if (typeof input !== "string") return input;
  const trimmed = input.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return input;
  try {
    return JSON.parse(trimmed);
  } catch {
    return input;
  }
}

function summarizeToolInput(input: unknown, key: ToolClassKey): string | null {
  const record = asRecord(input);
  if (!record) {
    return typeof input === "string" ? truncateInline(input, 180) : null;
  }

  if (key === "shell") {
    return readString(record, "command", "cmd", "chars");
  }
  if (key === "file_read" || key === "file_edit" || key === "file_write") {
    const path = readString(record, "file_path", "path", "filename", "target_file", "file");
    const oldString = readString(record, "old_string");
    const newString = readString(record, "new_string", "content");
    if (path && oldString && newString) {
      return `${path} · ${truncateInline(oldString, 64)} -> ${truncateInline(newString, 64)}`;
    }
    if (path) return path;
  }
  if (key === "search") {
    const query = readString(record, "query", "pattern", "q");
    const path = readString(record, "path", "include", "glob");
    if (query && path) return `${query} · ${path}`;
    return query ?? path;
  }
  if (key === "subagent") {
    return readString(record, "description", "prompt", "message", "target");
  }
  if (key === "plan") {
    const plan = record.plan;
    if (Array.isArray(plan)) return `${plan.length} plan items`;
    return readString(record, "step", "status");
  }
  if (key === "mcp") {
    return readString(record, "server", "tool", "resource", "uri", "query");
  }
  if (key === "browser" || key === "network") {
    return readString(record, "url", "location", "q", "query", "ref_id");
  }
  return readString(record, "name", "type", "id");
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function readString(
  record: Record<string, unknown>,
  ...keys: string[]
): string | null {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) {
      return truncateInline(value.trim(), 180);
    }
    if (typeof value === "number" || typeof value === "boolean") {
      return String(value);
    }
  }
  return null;
}

function eventMatchesQuery(
  event: TelemetryEvent,
  query: string,
  tool: TelemetryTool | "unknown",
): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const payload = event.payload ?? {};
  let payloadBlob = "";
  try {
    payloadBlob = JSON.stringify(payload);
  } catch {
    payloadBlob = "";
  }
  const haystack = [
    event.type,
    eventDisplayType(event),
    EVENT_TYPE_LABEL[event.type] ?? "",
    humanizeType(eventDisplayType(event)),
    String(event.seq),
    `#${event.seq}`,
    event.speaker ?? "",
    speakerBadgeLabel(event) ?? "",
    compactEventSummary(event, tool) ?? "",
    payloadBlob,
  ]
    .join("\n")
    .toLowerCase();
  return haystack.includes(needle);
}

function highlightMatch(text: string, query: string | undefined): ReactNode {
  const needle = query?.trim() ?? "";
  if (!needle) return text;
  const index = text.toLowerCase().indexOf(needle.toLowerCase());
  if (index < 0) return text;
  return (
    <>
      {text.slice(0, index)}
      <mark className="rounded-sm bg-primary/20 text-foreground">
        {text.slice(index, index + needle.length)}
      </mark>
      {text.slice(index + needle.length)}
    </>
  );
}

function compactEventSummary(
  event: TelemetryEvent,
  tool: TelemetryTool | "unknown",
): string | null {
  const { type, payload } = event;
  const display = eventDisplayType(event);
  if (
    type === "user_message" ||
    type === "assistant_message" ||
    type === "system_message" ||
    display === "user_message" ||
    display === "assistant_message"
  ) {
    return extractMessageText(payload, tool);
  }
  if (type === "tool_call" || display === "tool_call") {
    const { name, input } = extractToolCall(payload, tool);
    const displayInput = normalizeToolInput(input);
    const toolClass = classifyToolName(name);
    const summary = summarizeToolInput(displayInput, toolClass.key);
    return [name, summary].filter(Boolean).join(" · ") || null;
  }
  if (type === "tool_result" || display === "tool_result") {
    const text = extractToolResult(payload, tool);
    return text ? truncateInline(text.replace(/\s+/g, " "), 160) : null;
  }
  if (
    type === "mcp_call" ||
    type === "exec_command_begin" ||
    type === "exec_command_end" ||
    type === "patch_apply" ||
    type === "subagent_spawn"
  ) {
    return extractMetaLabel(payload, tool);
  }
  return (
    extractMessageText(payload, tool) ??
    extractMetaLabel(payload, tool) ??
    (typeof payload.input_summary === "string" ? payload.input_summary : null)
  );
}

function inferTool(event: TelemetryEvent): TelemetryTool | "unknown" {
  const p = event.payload as Record<string, unknown>;
  // Claude JSONL lines carry top-level `sessionId` + `uuid`; Codex wraps
  // its semantic body in an inner `payload`.
  if (typeof p.sessionId === "string" || typeof p.uuid === "string") {
    return "claude";
  }
  if (p.git_remotes || p.hunkId || p.tool_calls) return "grok";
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
  if (isSummaryPayload(payload)) {
    return readString(payload, "text", "message", "content");
  }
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
  if (tool === "grok" || tool === "unknown") {
    const content = payload.content;
    if (typeof content === "string") return content;
    if (Array.isArray(content)) {
      const texts = content
        .filter((block): block is { type?: string; text?: string } =>
          Boolean(block && typeof block === "object"),
        )
        .map((block) => block.text)
        .filter((text): text is string => typeof text === "string");
      if (texts.length) return texts.join("\n\n");
    }
  }
  return null;
}

function extractToolCall(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): { name: string | null; input: unknown } {
  if (isSummaryPayload(payload)) {
    return {
      name: readString(payload, "name", "tool", "tool_name"),
      input: payload.input_summary,
    };
  }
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
  if (tool === "grok" || tool === "unknown") {
    const calls = payload.tool_calls;
    if (Array.isArray(calls) && calls[0] && typeof calls[0] === "object") {
      const call = calls[0] as Record<string, unknown>;
      return {
        name: typeof call.name === "string" ? call.name : null,
        input: normalizeToolInput(call.arguments ?? call.input),
      };
    }
    if (typeof payload.tool_name === "string") {
      return {
        name: payload.tool_name,
        input: normalizeToolInput(payload.arguments ?? payload.input),
      };
    }
  }
  return { name: null, input: undefined };
}

function extractToolResult(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (isSummaryPayload(payload)) {
    return readString(payload, "text", "output", "content");
  }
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
  if (tool === "grok" || tool === "unknown") {
    const grokOut = readString(payload, "output", "content", "result", "text");
    if (grokOut) return grokOut;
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
  if (isSummaryPayload(payload)) {
    return readString(payload, "type", "name", "status");
  }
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
  if (tool === "grok" || tool === "unknown") {
    return readString(payload, "name", "tool_name", "subtype", "type");
  }
  return null;
}

function isSummaryPayload(payload: Record<string, unknown>): boolean {
  return payload._summary === true;
}

function NotFoundState() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 py-16 text-center">
      <h2 className="text-lg font-semibold">Session not found</h2>
      <p className="max-w-sm text-sm text-muted-foreground">
        This transcript either doesn&apos;t exist or belongs to a different
        user. Telemetry is scoped per-user, only the daemon&apos;s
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

function truncateInline(s: string, max = 120): string {
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}
