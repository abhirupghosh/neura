"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMemo, useState } from "react";
import { Check, ChevronRight, Copy, FileText, X } from "lucide-react";

import { ToolMark, toolMarkLabel } from "@/components/tool-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  matchFetchedTelemetryEvent,
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySessionFiles,
  useTelemetrySessionMemory,
  useTelemetrySessionTree,
  type TelemetryEvent,
  type TelemetryFileHotspot,
  type TelemetryMemoryFile,
  type TelemetrySession,
  type TelemetrySessionKind,
  type TelemetrySessionListRow,
  type TelemetrySessionResume,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { isSentinelDate, looksLikeSystemPrompt } from "./event-stream";

const KIND_LABEL: Record<string, string> = {
  human_root: "human",
  spawned_subagent: "subagent",
  workflow_run: "workflow",
  workflow_agent: "wf agent",
};

const KIND_CLASS: Record<string, string> = {
  human_root: "border-surface-success-border bg-surface-success text-surface-success-foreground",
  spawned_subagent: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  workflow_run: "border-border bg-muted text-muted-foreground",
  workflow_agent: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
};

export function kindLabel(kind: string | null | undefined): string {
  if (!kind) return "session";
  return KIND_LABEL[kind] ?? kind;
}

export function kindClassName(kind: string | null | undefined): string {
  if (!kind) return "border-border";
  return KIND_CLASS[kind] ?? "border-border";
}

export function isChildSession(
  session: Pick<TelemetrySessionListRow, "kind" | "parent_external_id">,
): boolean {
  if (session.parent_external_id) return true;
  return (
    session.kind === "spawned_subagent" ||
    session.kind === "workflow_run" ||
    session.kind === "workflow_agent"
  );
}

export function sessionHref(
  session: Pick<TelemetrySessionListRow, "id" | "kind" | "parent_external_id">,
): string {
  return isChildSession(session)
    ? `/transcripts/agents/${session.id}`
    : `/transcripts/${session.id}`;
}

/**
 * Query flag that opens a session page with its child-session list showing.
 * The list rows link here: an agent run is never a row of the list, so its
 * parent's page is where the reader goes to find it.
 */
export const CHILDREN_OPEN_PARAM = "children";

/** A session's own page, opened on its child sessions (subagents, workflows). */
export function childSessionsHref(
  session: Pick<TelemetrySessionListRow, "id" | "kind" | "parent_external_id">,
): string {
  return `${sessionHref(session)}?${CHILDREN_OPEN_PARAM}=open`;
}

export function agentHref(session: Pick<TelemetrySession, "id">): string {
  return `/transcripts/agents/${session.id}`;
}

export function toolBadgeClass(tool: TelemetryTool | string): string {
  if (tool === "claude") return "border-primary/30 bg-primary/10 text-primary";
  if (tool === "grok") {
    return "border-surface-warning-border bg-surface-warning text-surface-warning-foreground";
  }
  return "border-surface-info-border bg-surface-info text-surface-info-foreground";
}

export function ToolBadge({ tool, testId }: { tool: string; testId?: string }) {
  return (
    <Badge
      variant={
        tool === "grok" ? "surface-warning" : tool === "claude" ? "outline" : "surface-info"
      }
      size="tight"
      aria-label={toolMarkLabel(tool)}
      className="h-5 shrink-0"
      data-testid={testId}
    >
      {tool === "claude" ? (
        <span className="text-primary">
          <ToolMark tool={tool} />
        </span>
      ) : (
        <ToolMark tool={tool} />
      )}
    </Badge>
  );
}

/**
 * Every per-section fetch in this file is an independent SWR hook, so a failed
 * section is recoverable without a page reload — `mutate()` re-runs only that
 * request. Rendered as a sibling of the error text (never a child) so the
 * existing `data-testid` error nodes keep asserting on the message alone.
 */
function SectionRetry({
  onRetry,
  testId,
}: {
  onRetry: () => void;
  testId: string;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="xs"
      onClick={onRetry}
      data-testid={testId}
    >
      <span className="text-xs">Retry</span>
    </Button>
  );
}

const LOCAL_COPY_VALUE = "local";

export function ResumeCopyControl({ resume }: { resume: TelemetrySessionResume }) {
  const [selected, setSelected] = useState(LOCAL_COPY_VALUE);
  const [copied, setCopied] = useState(false);

  const command = useMemo(() => {
    if (selected === LOCAL_COPY_VALUE) return resume.command;
    return resume.sources.find((source) => source.tailnet === selected)?.command ?? null;
  }, [resume, selected]);

  async function handleCopy() {
    if (!command) return;
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }

  if (!resume.available || !resume.command) {
    return (
      <div className="text-xs text-muted-foreground" data-testid="resume-copy-unavailable">
        {resume.reason || "No resume command for this session."}
      </div>
    );
  }

  const hostLabel = resume.tailnet || resume.hostname || "this host";

  return (
    <div className="space-y-2" data-testid="resume-copy">
      <div className="flex flex-wrap items-center gap-2">
        <label className="text-xs font-medium text-foreground" htmlFor="resume-source">
          Resume
        </label>
        <select
          id="resume-source"
          aria-label="Resume source"
          className="h-8 max-w-full rounded-md border bg-background px-2 text-xs"
          value={selected}
          onChange={(event) => {
            setSelected(event.target.value);
            setCopied(false);
          }}
        >
          <option value={LOCAL_COPY_VALUE}>On {hostLabel}</option>
          {resume.sources.map((source) => (
            <option key={source.tailnet} value={source.tailnet}>
              {source.tailnet}
              {source.is_session_host ? " · session host" : ""}
            </option>
          ))}
        </select>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void handleCopy()}
          disabled={!command}
        >
          {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      {resume.reason && (
        <p className="text-2xs text-muted-foreground">{resume.reason}</p>
      )}
      <p className="break-all font-mono text-2xs text-muted-foreground" data-testid="resume-command">
        {command}
      </p>
    </div>
  );
}

export function SessionNetworkChrome({
  session,
  sessionId,
}: {
  session: TelemetrySession | null;
  sessionId: string;
}) {
  const pathname = usePathname();
  const { data: tree, error: treeError, isLoading: treeLoading, mutate: retryTree } =
    useTelemetrySessionTree(sessionId);
  const { data: files, error: filesError, isLoading: filesLoading, mutate: retryFiles } =
    useTelemetrySessionFiles(sessionId);
  const { data: memory, error: memoryError, isLoading: memoryLoading, mutate: retryMemory } =
    useTelemetrySessionMemory(sessionId);
  // Expansion is keyed by the session it belongs to, so navigating to another
  // session collapses it during the same render instead of one render later.
  const [expanded, setExpanded] = useState<{ sessionId: string; id: string | null }>({
    sessionId,
    id: null,
  });
  const expandedId = expanded.sessionId === sessionId ? expanded.id : null;
  const current = tree?.session ?? session;
  const ancestors = treeError ? [] : (tree?.ancestors ?? []);
  const children = treeError ? [] : (tree?.children ?? []);
  const expandedChild =
    children.find((node) => node.session.id === expandedId)?.session ?? null;
  const onAgentPage = pathname?.includes("/transcripts/agents/");
  const startedAt = current?.started_at ? new Date(current.started_at) : null;
  const lastEventAt = current?.last_event_at ? new Date(current.last_event_at) : null;
  const repoLabel = current ? formatRepoOrCwd(current) : null;
  const resume = session?.resume ?? current?.resume;

  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">
        {onAgentPage ? "Agent" : "Session family"}
      </div>

      {ancestors.length > 0 && (
        <nav
          className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground"
          aria-label="Session ancestors"
        >
          {ancestors.map((node, i) => (
            <span key={node.session.id} className="inline-flex items-center gap-1">
              {i > 0 && <ChevronRight className="size-3" />}
              <Link href={sessionHref(node.session)} className="hover:text-foreground">
                {node.session.nick || kindLabel(node.session.kind)}
              </Link>
            </span>
          ))}
          <ChevronRight className="size-3" />
          <span className="text-foreground">here</span>
        </nav>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {current && (
          <ToolBadge tool={current.tool} />
        )}
        {current?.kind && (
          <Badge
            variant={
              current.kind === "human_root"
                ? "surface-success"
                : current.kind === "spawned_subagent"
                  ? "surface-info"
                  : current.kind === "workflow_agent"
                    ? "surface-warning"
                    : "outline"
            }
          >
            <span
              className={
                current.kind === "human_root" ||
                current.kind === "spawned_subagent" ||
                current.kind === "workflow_agent"
                  ? "text-3xs"
                  : "text-3xs text-muted-foreground"
              }
            >
              {kindLabel(current.kind)}
            </span>
          </Badge>
        )}
        {current?.nick && (
          <span className="text-sm font-medium">{current.nick}</span>
        )}
        <span className="font-mono text-xs text-muted-foreground">
          {(current?.external_session_id ?? sessionId).slice(0, 24)}
        </span>
      </div>

      {current?.first_prompt_preview &&
        !looksLikeSystemPrompt(current.first_prompt_preview) && (
        <p className="text-sm leading-relaxed text-muted-foreground">
          {current.first_prompt_preview}
        </p>
      )}

      <div className="grid grid-cols-1 gap-2 text-xs text-muted-foreground sm:grid-cols-2">
        {repoLabel && (
          <div>
            <span className="font-medium text-foreground">Context:</span>{" "}
            <span className="break-all">{repoLabel}</span>
          </div>
        )}
        {startedAt && !isSentinelDate(startedAt) && (
          <div>
            <span className="font-medium text-foreground">Started:</span>{" "}
            <span title={startedAt.toLocaleString()}>{formatRelative(startedAt)}</span>
          </div>
        )}
        {lastEventAt && (
          <div>
            <span className="font-medium text-foreground">Last event:</span>{" "}
            <span title={lastEventAt.toLocaleString()}>{formatRelative(lastEventAt)}</span>
          </div>
        )}
        {current?.base_commit && (
          <div>
            <span className="font-medium text-foreground">Base commit:</span>{" "}
            <span className="font-mono">{current.base_commit.slice(0, 8)}</span>
          </div>
        )}
        {current?.github_issue && (
          <div>
            <span className="font-medium text-foreground">Issue:</span>{" "}
            <span className="font-mono">{current.github_issue}</span>
          </div>
        )}
        {(resume?.tailnet || resume?.hostname || current?.hostname) && (
          <div>
            <span className="font-medium text-foreground">Host:</span>{" "}
            <span className="font-mono">
              {resume?.tailnet || current?.hostname || resume?.hostname}
            </span>
          </div>
        )}
      </div>

      {resume && <ResumeCopyControl resume={resume} />}

      {treeError ? (
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm text-destructive" data-testid="session-tree-error">
            {treeError.message || "Failed to load session family."}
          </div>
          <SectionRetry
            onRetry={() => void retryTree()}
            testId="session-tree-error-retry"
          />
        </div>
      ) : treeLoading && !tree ? (
        <div className="text-xs text-muted-foreground" data-testid="session-tree-loading">
          Loading session family…
        </div>
      ) : null}

      {!treeError && children.length > 0 && (
        <div className="space-y-1.5">
          <div className="text-2xs font-medium text-muted-foreground">
            Children · one nested level
          </div>
          <div className="flex flex-wrap gap-1.5">
            {children.map((node) => {
              const child = node.session;
              const active = expandedId === child.id;
              return (
                <button
                  key={child.id}
                  type="button"
                  onClick={() => setExpanded({ sessionId, id: active ? null : child.id })}
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-2xs transition-colors",
                    active
                      ? "border-primary-strong bg-primary-strong text-primary-foreground"
                      : "border-border bg-muted/40 hover:bg-muted",
                  )}
                >
                  {kindLabel(child.kind as TelemetrySessionKind)}
                  {child.nick ? ` · ${child.nick}` : ""}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {expandedChild && (
        <ChildPreview childId={expandedChild.id} href={agentHref(expandedChild)} />
      )}

      {filesError ? (
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm text-destructive" data-testid="session-files-error">
            {filesError.message || "Failed to load file hotspots."}
          </div>
          <SectionRetry
            onRetry={() => void retryFiles()}
            testId="session-files-error-retry"
          />
        </div>
      ) : filesLoading && !files ? (
        <div className="text-xs text-muted-foreground" data-testid="session-files-loading">
          Loading files…
        </div>
      ) : (
        <FileHotspotChips files={files?.files ?? []} />
      )}

      {memoryError ? (
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm text-destructive" data-testid="session-memory-error">
            {memoryError.message || "Failed to load memory files."}
          </div>
          <SectionRetry
            onRetry={() => void retryMemory()}
            testId="session-memory-error-retry"
          />
        </div>
      ) : memoryLoading && !memory ? (
        <div className="text-xs text-muted-foreground" data-testid="session-memory-loading">
          Loading memory…
        </div>
      ) : (
        <MemoryFileRail files={memory?.files ?? []} />
      )}
    </div>
  );
}

function ChildPreview({ childId, href }: { childId: string; href: string }) {
  const { data, error, isLoading, mutate: retryEvents } = useTelemetryEvents(childId, {
    limit: 8,
    payloadMode: "summary",
  });
  const events = error ? [] : (data?.events ?? []);
  return (
    <div className="rounded-md border bg-muted/20 p-2">
      <div className="mb-1 flex items-center justify-between text-2xs text-muted-foreground">
        <span>One level of this child</span>
        <Link href={href} className="hover:text-foreground">
          Open agent page →
        </Link>
      </div>
      {error ? (
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-xs text-destructive" data-testid="session-child-events-error">
            {error.message || "Failed to load child events."}
          </div>
          <SectionRetry
            onRetry={() => void retryEvents()}
            testId="session-child-events-error-retry"
          />
        </div>
      ) : isLoading ? (
        <div className="text-xs text-muted-foreground">Loading…</div>
      ) : (
        <ul className="space-y-1">
          {events.map((event) => (
            <li key={event.id} className="truncate font-mono text-2xs">
              {event.type}
              {summaryLine(event) ? ` · ${summaryLine(event)}` : ""}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function memoryPathLabel(onPath: string | null | undefined): string {
  if (onPath === "loaded") return "loaded";
  if (onPath === "read") return "read";
  if (onPath === "available") return "available";
  return onPath || "memory";
}

function MemoryFileRail({ files }: { files: TelemetryMemoryFile[] }) {
  const [open, setOpen] = useState<string | null>(null);
  if (files.length === 0) return null;
  return (
    <div className="space-y-1" data-testid="session-memory-rail">
      <div className="text-2xs font-medium text-muted-foreground">
        Memory · {files.length}
      </div>
      <div className="flex flex-col gap-1">
        {files.map((file) => {
          const active = open === file.locator;
          return (
            <div key={file.locator} className="rounded-md border bg-card">
              <button
                type="button"
                className="flex w-full items-center gap-1.5 px-1.5 py-1 text-left font-mono text-3xs"
                onClick={() => setOpen(active ? null : file.locator)}
              >
                <FileText className="size-2.5 shrink-0" />
                <span className="min-w-0 flex-1 truncate">
                  {file.locator.split("/").slice(-2).join("/")}
                </span>
                <span className="text-muted-foreground">
                  {memoryPathLabel(file.on_path)}
                  {file.role ? ` · ${file.role}` : ""}
                </span>
              </button>
              {active && (
                <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words border-t px-2 py-1.5 font-mono text-3xs leading-relaxed">
                  {file.content || "(no body — size/hash only)"}
                </pre>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function FileHotspotChips({ files }: { files: TelemetryFileHotspot[] }) {
  if (files.length === 0) return null;
  return (
    <div className="space-y-1">
      <div className="text-2xs font-medium text-muted-foreground">Files</div>
      <div className="flex flex-wrap gap-1">
        {files.slice(0, 12).map((file) => (
          <span
            key={`${file.path_rel}:${file.access}`}
            className="inline-flex items-center gap-1 rounded-md border bg-card px-1.5 py-0.5 font-mono text-3xs"
            title={`${file.access} ×${file.n}`}
          >
            <FileText className="size-2.5" />
            {file.path_rel.split("/").slice(-2).join("/")}
            <span className="text-muted-foreground">
              {file.access} {file.n}
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}

export function EventInspector({
  event,
  onClose,
}: {
  event: TelemetryEvent | null;
  onClose: () => void;
}) {
  const enabled = event != null;
  const { data, error, isLoading, mutate: retryPayload } = useTelemetryEventPayload(
    event?.session_id,
    event?.seq,
    enabled,
  );
  const matched = event ? matchFetchedTelemetryEvent(data, event) : undefined;
  const mismatched = Boolean(data?.events[0] && !matched);
  const payload = matched?.payload ?? event?.payload;
  if (!event) return null;
  return (
    <aside
      className="flex h-full min-h-[240px] w-full flex-col rounded-lg border bg-card lg:w-96"
      data-testid="transcripts-event-inspector"
    >
      <header className="flex items-center justify-between border-b px-3 py-2">
        <div className="text-xs font-medium">
          {event.type} <span className="font-mono text-muted-foreground">#{event.seq}</span>
        </div>
        <Button variant="ghost" size="icon-xs" onClick={onClose}>
          <X className="size-3.5" />
        </Button>
      </header>
      <ScrollArea className="flex-1 p-3">
        <div className="mb-2 text-2xs text-muted-foreground">
          {formatRelative(new Date(event.occurred_at))}
        </div>
        {error ? (
          <div className="flex flex-wrap items-center gap-2">
            <div className="text-xs text-destructive" data-testid="event-payload-error">
              {error.message || "Failed to load full payload."}
            </div>
            <SectionRetry
              onRetry={() => void retryPayload()}
              testId="event-payload-error-retry"
            />
          </div>
        ) : mismatched ? (
          // The `after_seq = seq - 1` lookup can legitimately land on the next
          // row when a page boundary shifts under us, so a re-fetch is a real
          // fix here — not just a retry of a hard failure.
          <div className="flex flex-wrap items-center gap-2">
            <div className="text-xs text-destructive" data-testid="event-payload-mismatch">
              Full payload did not match this event.
            </div>
            <SectionRetry
              onRetry={() => void retryPayload()}
              testId="event-payload-mismatch-retry"
            />
          </div>
        ) : isLoading ? (
          <div className="text-xs text-muted-foreground">Loading full payload…</div>
        ) : (
          <pre className="overflow-x-auto whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed">
            {JSON.stringify(payload, null, 2)}
          </pre>
        )}
      </ScrollArea>
    </aside>
  );
}

function formatRepoOrCwd(s: TelemetrySession): string {
  if (s.repo_matched && s.repo_full_name) {
    return s.branch ? `${s.repo_full_name}#${s.branch}` : s.repo_full_name;
  }
  if (s.repo_owner && s.repo_name) {
    const base = `${s.repo_owner}/${s.repo_name}`;
    return s.branch ? `${base}#${s.branch}` : base;
  }
  if (s.cwd) {
    return s.cwd.length > 80 ? "…" + s.cwd.slice(s.cwd.length - 79) : s.cwd;
  }
  return "(no repo context)";
}

function summaryLine(event: TelemetryEvent): string | null {
  const payload = event.payload;
  const keys = ["text", "name", "message", "input_summary"];
  for (const key of keys) {
    const value = payload[key];
    if (typeof value === "string" && value.trim()) {
      return value.trim().slice(0, 80);
    }
  }
  return null;
}
