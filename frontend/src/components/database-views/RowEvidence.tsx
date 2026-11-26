"use client";

/**
 * Designed evidence surface for the row-detail drawer (A7).
 *
 * Replaces the raw `JSON.stringify(<pre>)` dump with per-`resource_family`
 * renderers: a browser run shows its recording + screenshot gallery + a readable
 * report; a code/agent session shows a PR affordance + cost/duration summary +
 * a scannable event timeline; telemetry shows structured event rows. A "Raw
 * payload" `<details>` remains as a power-user escape hatch but is never the
 * default presentation.
 */

import * as React from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Clock,
  DollarSign,
  ExternalLink,
  GitPullRequest,
  Image as ImageIcon,
  ListTree,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { DatabaseRowEvidence } from "@/lib/api/database-views";
import { cn } from "@/lib/utils";
import { formatCurrency, formatDuration } from "./format";
import {
  browserReport,
  browserRunRow,
  browserScreenshots,
  codeSessionRow,
  costValue,
  durationValue,
  errorText,
  formatTimestamp,
  hasPayload,
  payloadText,
  prLinkLabel,
  singleEventTimeline,
  timelineEntries,
  type BrowserRunReport,
  type TimelineEntry,
} from "./evidence";

interface RowEvidenceProps {
  evidence: DatabaseRowEvidence | undefined;
  loading: boolean;
}

/** Routes to the per-family renderer; keeps loading / empty states quiet. */
export function RowEvidence({ evidence, loading }: RowEvidenceProps) {
  if (loading) {
    return <EvidenceSkeleton />;
  }
  if (!evidence) {
    return <EvidenceEmpty />;
  }
  return (
    <div className="space-y-4">
      <FamilyEvidence evidence={evidence} />
      <RawPayload evidence={evidence} />
    </div>
  );
}

function FamilyEvidence({ evidence }: { evidence: DatabaseRowEvidence }) {
  switch (evidence.resource_family) {
    case "browser_run":
      return <BrowserRunEvidence evidence={evidence} />;
    case "code_session":
    case "agent_session":
      return <SessionEvidence evidence={evidence} />;
    case "code_session_event":
    case "agent_action":
      return <SingleEventEvidence evidence={evidence} />;
    case "telemetry_session":
      return <TelemetrySessionEvidence evidence={evidence} />;
    case "telemetry_event":
    case "telemetry_fact":
      return <SingleEventEvidence evidence={evidence} />;
    default:
      return <EvidenceEmpty />;
  }
}

/* ------------------------------------------------------------------ browser */

function BrowserRunEvidence({ evidence }: { evidence: DatabaseRowEvidence }) {
  const row = browserRunRow(evidence);
  const screenshots = browserScreenshots(row);
  const report = browserReport(row);
  const error = errorText(row.error_message);
  const duration = durationValue(row.duration_ms);

  return (
    <div className="space-y-4">
      <SummaryRow>
        {row.status ? <StatusPill status={String(row.status)} /> : null}
        {duration != null ? <SummaryStat icon={<Clock />} value={formatDuration(duration)} /> : null}
        {report?.result ? (
          <span className="text-xs text-muted-foreground">{report.result}</span>
        ) : null}
      </SummaryRow>

      {row.video_path ? (
        <EvidenceBlock title="Recording">
          <p className="text-xs text-muted-foreground">
            Recording path on disk (media API retired): {String(row.video_path)}
          </p>
        </EvidenceBlock>
      ) : null}

      {screenshots.length > 0 ? (
        <EvidenceBlock title="Screenshots" icon={<ImageIcon className="size-3.5" />} count={screenshots.length}>
          <p className="text-xs text-muted-foreground">
            {screenshots.length} screenshot path(s) recorded; inline media delivery retired.
          </p>
          <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
            {screenshots.slice(0, 8).map((path, index) => (
              <li key={`shot-path-${index}`} className="truncate font-mono">
                {path}
              </li>
            ))}
          </ul>
        </EvidenceBlock>
      ) : null}

      {report ? <BrowserReportSummary report={report} /> : null}

      {error ? <ErrorBlock message={error} /> : null}
    </div>
  );
}

function BrowserReportSummary({ report }: { report: BrowserRunReport }) {
  const steps = report.steps ?? [];
  const assertions = report.assertions ?? [];
  if (steps.length === 0 && assertions.length === 0 && !report.target_url) return null;
  return (
    <EvidenceBlock title="Report">
      {report.target_url ? (
        <p className="truncate text-xs text-muted-foreground" title={report.target_url}>
          {report.target_url}
        </p>
      ) : null}
      {steps.length > 0 ? (
        <ol className="mt-2 space-y-1">
          {steps.map((step, idx) => (
            <li
              key={`${step.index ?? idx}-${step.instruction ?? ""}`}
              className="flex items-start gap-2 text-xs"
            >
              <span className="mt-0.5 w-5 shrink-0 text-right tabular-nums text-muted-foreground">
                {(step.index ?? idx) + (typeof step.index === "number" ? 0 : 1)}
              </span>
              <span className="min-w-0 flex-1 break-words">{step.instruction}</span>
              {step.status ? <StepStatus status={step.status} /> : null}
            </li>
          ))}
        </ol>
      ) : null}
      {assertions.length > 0 ? (
        <ul className="mt-2 space-y-1">
          {assertions.map((assertion, idx) => (
            <li
              key={`${assertion.assertion ?? idx}`}
              className="flex items-start gap-2 text-xs"
            >
              <span
                className={cn(
                  "mt-px shrink-0",
                  assertion.passed ? "text-surface-success-foreground" : "text-destructive",
                )}
                aria-hidden
              >
                {assertion.passed ? "✓" : "✗"}
              </span>
              <span className="min-w-0 flex-1 break-words">{assertion.assertion}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </EvidenceBlock>
  );
}

function StepStatus({ status }: { status: string }) {
  const ok = /pass|success|ok|done/i.test(status);
  const bad = /fail|error/i.test(status);
  return (
    <span
      className={cn(
        "shrink-0 text-2xs",
        ok && "text-surface-success-foreground",
        bad && "text-destructive",
        !ok && !bad && "text-muted-foreground",
      )}
    >
      {status}
    </span>
  );
}

/* ------------------------------------------------------------------ session */

function SessionEvidence({ evidence }: { evidence: DatabaseRowEvidence }) {
  const row = codeSessionRow(evidence);
  const cost = costValue(row.cost_usd ?? row.total_cost_usd);
  const duration = durationValue(row.duration_ms);
  const error = errorText(row.error);
  const entries = timelineEntries(evidence.events ?? evidence.actions);

  return (
    <div className="space-y-4">
      <SummaryRow>
        {row.status ? <StatusPill status={String(row.status)} /> : null}
        {row.runtime ? (
          <span className="text-xs text-muted-foreground">{String(row.runtime)}</span>
        ) : null}
        {cost != null ? <SummaryStat icon={<DollarSign />} value={formatCurrency(cost)} /> : null}
        {duration != null ? <SummaryStat icon={<Clock />} value={formatDuration(duration)} /> : null}
      </SummaryRow>

      {row.pr_url ? <PrLink url={String(row.pr_url)} /> : null}

      {error ? <ErrorBlock message={error} /> : null}

      {entries.length > 0 ? <Timeline entries={entries} /> : null}
    </div>
  );
}

function SingleEventEvidence({ evidence }: { evidence: DatabaseRowEvidence }) {
  const entries = singleEventTimeline(evidence.row ?? {});
  if (entries.length === 0) return <EvidenceEmpty />;
  return <Timeline entries={entries} defaultOpen />;
}

function TelemetrySessionEvidence({ evidence }: { evidence: DatabaseRowEvidence }) {
  const entries = timelineEntries(evidence.events);
  const childRuns = evidence.child_runs ?? 0;
  return (
    <div className="space-y-4">
      <SummaryRow>
        {typeof evidence.row?.status === "string" ? (
          <StatusPill status={String(evidence.row.status)} />
        ) : null}
        {evidence.lineage === "orphan" ? (
          <Badge variant="outline">
            <span className="text-2xs">No captured parent</span>
          </Badge>
        ) : null}
        <span className="text-xs tabular-nums text-muted-foreground">
          {entries.length} {entries.length === 1 ? "event" : "events"}
        </span>
      </SummaryRow>
      <TranscriptLink sessionId={evidence.resource_id} childRuns={childRuns} />
      {entries.length > 0 ? <Timeline entries={entries} /> : <EvidenceEmpty label="No events" />}
    </div>
  );
}

/**
 * The session's own page. Agent runs it launched are not rows of the table;
 * they are listed on this page, so the link says how many wait there.
 */
function TranscriptLink({ sessionId, childRuns }: { sessionId: string; childRuns: number }) {
  return (
    <Link
      href={`/transcripts/${encodeURIComponent(sessionId)}`}
      className="flex min-h-10 items-center gap-2 rounded-md border bg-muted/20 px-3 text-sm outline-none transition-colors hover:bg-muted/50 focus-visible:ring-ring/50 focus-visible:ring-3px"
    >
      <ListTree className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 truncate font-medium">Open transcript</span>
      {childRuns > 0 ? (
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
          {childRuns} {childRuns === 1 ? "child run" : "child runs"}
        </span>
      ) : null}
    </Link>
  );
}

/* -------------------------------------------------------------- shared bits */

function PrLink({ url }: { url: string }) {
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      className="group/pr flex min-h-10 items-center gap-2 rounded-md border bg-muted/20 px-3 text-sm outline-none transition-colors hover:bg-muted/50 focus-visible:ring-ring/50 focus-visible:ring-3px"
    >
      <GitPullRequest className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 truncate font-medium">{prLinkLabel(url)}</span>
      <ExternalLink className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
    </a>
  );
}

function Timeline({ entries, defaultOpen }: { entries: TimelineEntry[]; defaultOpen?: boolean }) {
  return (
    <EvidenceBlock title="Timeline" icon={<ListTree className="size-3.5" />} count={entries.length}>
      <ol className="space-y-1">
        {entries.map((entry) => (
          <TimelineRow key={entry.id} entry={entry} defaultOpen={defaultOpen} />
        ))}
      </ol>
    </EvidenceBlock>
  );
}

function TimelineRow({ entry, defaultOpen }: { entry: TimelineEntry; defaultOpen?: boolean }) {
  const payloadPresent = hasPayload(entry.payload);
  const header = (
    <div className="flex min-w-0 items-center gap-2">
      {entry.seq != null ? (
        <span className="w-6 shrink-0 text-right text-2xs tabular-nums text-muted-foreground">
          {entry.seq}
        </span>
      ) : null}
      <span className="min-w-0 flex-1 truncate font-medium">{entry.label}</span>
      {entry.timestamp ? (
        <time className="shrink-0 text-2xs tabular-nums text-muted-foreground">
          {formatTimestamp(entry.timestamp)}
        </time>
      ) : null}
    </div>
  );

  if (!payloadPresent) {
    return <li className="rounded-md border bg-muted/20 px-2.5 py-2 text-xs">{header}</li>;
  }

  return (
    <li className="overflow-hidden rounded-md border bg-muted/20 text-xs">
      <details open={defaultOpen}>
        <summary className="flex min-h-9 cursor-pointer list-none items-center px-2.5 py-2 outline-none focus-visible:ring-ring/50 focus-visible:ring-3px">
          {header}
        </summary>
        <pre className="max-h-56 overflow-auto border-t bg-background px-2.5 py-2 text-2xs leading-relaxed">
          {payloadText(entry.payload)}
        </pre>
      </details>
    </li>
  );
}

function ErrorBlock({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-xs"
    >
      <div className="flex items-center gap-1.5 font-medium text-destructive">
        <AlertTriangle className="size-3.5" aria-hidden />
        Error
      </div>
      <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap break-words text-2xs leading-relaxed text-destructive/90">
        {message}
      </pre>
    </div>
  );
}

function SummaryRow({ children }: { children: React.ReactNode }) {
  const items = React.Children.toArray(children).filter(Boolean);
  if (items.length === 0) return null;
  return <div className="flex flex-wrap items-center gap-2">{items}</div>;
}

function SummaryStat({ icon, value }: { icon: React.ReactNode; value: string }) {
  return (
    <span className="inline-flex items-center gap-1 text-xs tabular-nums text-muted-foreground [&_svg]:size-3.5">
      {icon}
      {value}
    </span>
  );
}

function StatusPill({ status }: { status: string }) {
  const normalized = status.toLowerCase();
  if (/(pass|success|complete|done|merged)/.test(normalized)) {
    return (
      <Badge variant="surface-success">
        <span className="text-2xs capitalize">{status}</span>
      </Badge>
    );
  }
  if (/(fail|error|cancel)/.test(normalized)) {
    return (
      <Badge variant="surface-error">
        <span className="text-2xs capitalize">{status}</span>
      </Badge>
    );
  }
  if (/(run|active|pending|queued|progress)/.test(normalized)) {
    return (
      <Badge variant="surface-warning">
        <span className="text-2xs capitalize">{status}</span>
      </Badge>
    );
  }
  return (
    <Badge variant="outline">
      <span className="text-2xs capitalize text-muted-foreground">{status}</span>
    </Badge>
  );
}

function EvidenceBlock({
  title,
  icon,
  count,
  children,
}: {
  title: string;
  icon?: React.ReactNode;
  count?: number;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-2">
      <div className="flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
        {icon}
        <span>{title}</span>
        {typeof count === "number" ? (
          <span className="tabular-nums text-muted-foreground/70">{count}</span>
        ) : null}
      </div>
      {children}
    </section>
  );
}

function RawPayload({ evidence }: { evidence: DatabaseRowEvidence }) {
  return (
    <details className="rounded-md border bg-muted/10 text-xs">
      <summary
        className="flex min-h-9 cursor-pointer list-none items-center px-3 py-2 font-medium text-muted-foreground outline-none focus-visible:ring-ring/50 focus-visible:ring-3px"
        data-testid="database-row-evidence-raw"
      >
        Raw payload
      </summary>
      <pre className="max-h-72 overflow-auto border-t px-3 py-2 text-2xs leading-relaxed">
        {JSON.stringify(evidence, null, 2)}
      </pre>
    </details>
  );
}

function EvidenceSkeleton() {
  return <div className="h-16 animate-pulse rounded bg-muted" aria-hidden />;
}

function EvidenceEmpty({ label = "No evidence" }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1.5 rounded-md border border-dashed py-8 text-center">
      <ListTree className="size-5 text-muted-foreground/60" aria-hidden />
      <p className="text-xs text-muted-foreground">{label}</p>
    </div>
  );
}
