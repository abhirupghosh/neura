"use client";

/**
 * The PR narrative on the Overview (LIVE-CONTRACT A7.1): risk, behavior
 * changes with before and after, and the change diagram, labelled as
 * generated. Every narrative string is untrusted model output and renders as
 * a React text node only: no markdown, no HTML, no auto-linking.
 *
 * Degraded states never block the page: "Summary in progress" while the
 * narrate job runs, "Summary unavailable" when it failed or never ran.
 */
import { useId, useMemo, type ComponentProps, type CSSProperties, type ReactNode } from "react";
import { FileCode2, Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type {
  NarrativeBehaviorChange,
  NarrativeDiagram,
  NarrativeRiskLevel,
  ReviewNarrative,
  ReviewPanelResponse,
} from "@/lib/api/reviews";
import { isPartial, layoutDiagram, narrativeView, sha12, type NarrativeView } from "@/lib/reviews/narrative";
import { TONE_CLASS, type Tone } from "@/components/pr-companion/review/review-format";

const RISK_TONE: Record<NarrativeRiskLevel, Tone> = { high: "error", medium: "warning", low: "muted" };
const RISK_LABEL: Record<NarrativeRiskLevel, string> = { high: "High", medium: "Medium", low: "Low" };

function isRiskLevel(level: string): level is NarrativeRiskLevel {
  return level === "high" || level === "medium" || level === "low";
}

export function RiskBadge({ level, className }: { level: NarrativeRiskLevel | string; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-5 shrink-0 items-center rounded border px-1.5 text-2xs leading-none font-medium",
        TONE_CLASS[isRiskLevel(level) ? RISK_TONE[level] : "muted"],
        className
      )}
      data-testid="review-risk-badge"
    >
      {isRiskLevel(level) ? `${RISK_LABEL[level]} risk` : String(level)}
    </span>
  );
}

/** "Generated summary · model · head <sha12>", plus the older-head and partial notes. */
export function GeneratedByline({ view }: { view: Extract<NarrativeView, { kind: "ready" }> }) {
  const { narrative, olderHead, refreshing } = view;
  const input = narrative.input;
  return (
    <div className="space-y-1.5">
      <p
        className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-muted-foreground"
        data-testid="review-narrative-byline"
      >
        <Sparkles className="size-3.5" aria-hidden />
        <span>Generated summary</span>
        <span aria-hidden>·</span>
        <span>{narrative.generator?.model}</span>
        <span aria-hidden>·</span>
        <span>
          head <code className="font-mono">{sha12(narrative.head_sha)}</code>
        </span>
      </p>
      {olderHead ? (
        <p
          className="rounded-md border border-surface-warning-border bg-surface-warning px-3 py-1.5 text-xs text-surface-warning-foreground"
          data-testid="review-narrative-older-head"
        >
          For an older head <code className="font-mono">{olderHead}</code>; the latest commits are not described.
        </p>
      ) : null}
      {isPartial(narrative) ? (
        <p className="text-xs text-muted-foreground" data-testid="review-narrative-partial">
          {input?.truncated
            ? `Partial summary: the diff was capped (${input.files_in_input} of ${input.files_total} files, ${input.changed_lines_in_input} of ${input.changed_lines_total} changed lines).`
            : "Partial summary: some generated items did not pass validation and were left out."}
        </p>
      ) : null}
      {refreshing ? (
        <p className="text-xs text-muted-foreground" data-testid="review-narrative-refreshing">
          A newer summary is in progress.
        </p>
      ) : null}
    </div>
  );
}

/** The Overview's narrative section when there is nothing to show. */
export function NarrativeNotice({ kind }: { kind: "pending" | "unavailable" }) {
  return (
    <section aria-labelledby="review-narrative-heading" data-testid="review-narrative">
      <h2 id="review-narrative-heading" className="text-sm">
        What this PR changes
      </h2>
      <p
        className="mt-2 rounded-lg border px-4 py-3 text-sm text-muted-foreground"
        data-testid={kind === "pending" ? "review-narrative-pending" : "review-narrative-unavailable"}
      >
        {kind === "pending" ? "Summary in progress" : "Summary unavailable"}
      </p>
    </section>
  );
}

export function NarrativePanels({
  panel,
  onScopeChange,
}: {
  panel: ReviewPanelResponse;
  /** Opens the Code tab scoped to one behavior change's files. */
  onScopeChange?: (changeId: string) => void;
}) {
  const view = narrativeView(panel);
  if (view.kind !== "ready") return <NarrativeNotice kind={view.kind} />;
  const { narrative } = view;
  return (
    <section aria-labelledby="review-narrative-heading" className="space-y-4" data-testid="review-narrative">
      <div className="space-y-1.5">
        <h2 id="review-narrative-heading" className="text-sm">
          What this PR changes
        </h2>
        <GeneratedByline view={view} />
      </div>
      <RiskPanel risk={narrative.risk} />
      <BehaviorChangesPanel changes={narrative.behavior_changes} onScopeChange={onScopeChange} />
      {narrative.diagram && narrative.diagram.nodes?.length ? <DiagramPanel diagram={narrative.diagram} /> : null}
    </section>
  );
}

function RiskPanel({ risk }: { risk: ReviewNarrative["risk"] }) {
  return (
    <div className="rounded-lg border p-4" data-testid="review-narrative-risk">
      <h3 className="flex items-center gap-2 text-sm font-medium">
        Risk
        <RiskBadge level={risk.level} />
      </h3>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
        {risk.rationale.map((line, i) => (
          <li key={i}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

export function FileList({
  files,
  testFiles,
  ordered = false,
}: {
  files: readonly string[];
  testFiles?: readonly string[] | null;
  ordered?: boolean;
}) {
  const tests = new Set(testFiles ?? []);
  const all = ordered ? [...files] : [...files, ...(testFiles ?? []).filter((f) => !files.includes(f))];
  const List = ordered ? "ol" : "ul";
  return (
    <List className="flex flex-wrap gap-1.5" aria-label="Files">
      {all.map((path) => {
        const test = tests.has(path);
        return (
          <li
            key={path}
            className={cn(
              "inline-flex max-w-full items-center gap-1 truncate rounded bg-muted px-1.5 py-0.5 font-mono text-2xs",
              test ? "text-muted-foreground opacity-70" : "text-foreground"
            )}
            data-test-file={test ? "true" : undefined}
            title={path}
          >
            <FileCode2 className="size-3 shrink-0" aria-hidden />
            <span className="truncate">{path}</span>
            {test ? <span className="sr-only"> (test)</span> : null}
          </li>
        );
      })}
    </List>
  );
}

function BehaviorChangesPanel({
  changes,
  onScopeChange,
}: {
  changes: NarrativeBehaviorChange[];
  onScopeChange?: (changeId: string) => void;
}) {
  return (
    <div data-testid="review-narrative-changes">
      <h3 className="text-sm font-medium">Behavior changes</h3>
      {/* TODO: list "Other changes" (changed files in no behavior change) once the panel carries the changed-file list. */}
      <ul className="mt-2 space-y-3">
        {changes.map((c) => (
          <li key={c.id} className="rounded-lg border p-4" data-testid={`review-change-${c.id}`}>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <p className="min-w-0 flex-1 text-sm font-medium" data-testid="review-change-headline">
                {c.headline}
              </p>
              <RiskBadge level={c.risk} />
            </div>
            <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
              <dt className="text-muted-foreground">Before</dt>
              <dd>{c.previous}</dd>
              <dt className="text-muted-foreground">After</dt>
              <dd>{c.updated}</dd>
            </dl>
            <div className="mt-3 flex flex-wrap items-end justify-between gap-2">
              <FileList files={c.files} testFiles={c.test_files} />
              {onScopeChange ? (
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => onScopeChange(c.id)}
                  data-testid={`review-change-scope-${c.id}`}
                >
                  View these files in Code
                </Button>
              ) : null}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

const KIND_LABEL: Record<string, string> = {
  component: "component",
  service: "service",
  api: "API",
  job: "job",
  store: "store",
  queue: "queue",
  config: "config",
  ui: "UI",
  external: "external",
  group: "group",
};

// Width and height share --size; left and top share --offset. Nest so each axis has its own variable.
function DiagramBox({
  x,
  y,
  w,
  h,
  className,
  children,
  ...rest
}: {
  x: number;
  y: number;
  w: number;
  h: number;
  className?: string;
  children: ReactNode;
} & Omit<ComponentProps<"div">, "style" | "className" | "children">) {
  return (
    <div className="absolute top-0 left-var" style={{ "--offset": `${x}px` } as CSSProperties}>
      <div className="absolute left-0 top-var" style={{ "--offset": `${y}px` } as CSSProperties}>
        <div className="w-var" style={{ "--size": `${w}px` } as CSSProperties}>
          <div className={cn("relative h-var", className)} style={{ "--size": `${h}px` } as CSSProperties} {...rest}>
            {children}
          </div>
        </div>
      </div>
    </div>
  );
}

export function DiagramPanel({ diagram }: { diagram: NarrativeDiagram }) {
  const layout = useMemo(() => layoutDiagram(diagram), [diagram]);
  const markerId = `review-diagram-arrow-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  return (
    <figure className="m-0 min-w-0" data-testid="review-narrative-diagram">
      <figcaption className="text-sm font-medium">Diagram</figcaption>
      <div
        className="relative mt-2 w-full min-w-0 overflow-hidden rounded-lg border bg-background @container"
        data-testid="review-diagram-frame"
        style={{
          "--diagram-w": `${layout.width}px`,
          "--diagram-h": `${layout.height}px`,
        } as CSSProperties}
      >
        <div
          className="h-var"
          style={{ "--size": "calc(var(--diagram-h) * min(1, 100cqw / var(--diagram-w)))" } as CSSProperties}
        />
        <div
          className="absolute top-0 left-0 origin-top-left w-var shift-var"
          data-testid="review-diagram-canvas"
          style={{
            "--size": `${layout.width}px`,
            "--shift": "scale(min(1, 100cqw / var(--diagram-w)))",
          } as CSSProperties}
        >
          <div className="h-var" style={{ "--size": `${layout.height}px` } as CSSProperties}>
          {layout.groups.map((g) => (
            <DiagramBox
              key={g.node.id}
              x={g.x}
              y={g.y}
              w={g.w}
              h={g.h}
              className={
                g.node.focus
                  ? "rounded-lg border border-dashed border-primary/60 bg-muted/30"
                  : "rounded-lg border border-dashed border-border bg-muted/30"
              }
              data-testid={`review-diagram-group-${g.node.id}`}
            >
              <span className="absolute top-1.5 left-2.5 max-w-[calc(100%-1.25rem)] truncate text-2xs font-medium text-muted-foreground">
                {g.node.label}
              </span>
            </DiagramBox>
          ))}
          <svg
            className="pointer-events-none absolute inset-0 text-muted-foreground"
            width={layout.width}
            height={layout.height}
            aria-hidden
          >
            <defs>
              <marker id={markerId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor" />
              </marker>
            </defs>
            {layout.edges.map((e, i) => (
              <path
                key={i}
                d={e.path}
                fill="none"
                stroke="currentColor"
                strokeWidth={1.25}
                markerEnd={`url(#${markerId})`}
                data-testid={`review-diagram-edge-${e.edge.from}-${e.edge.to}`}
              />
            ))}
          </svg>
          {layout.nodes.map((n) => (
            <DiagramBox
              key={n.node.id}
              x={n.x}
              y={n.y}
              w={n.w}
              h={n.h}
              className={
                n.node.focus
                  ? "flex flex-col overflow-hidden rounded-md border border-primary bg-primary/5 px-2.5 py-1.5 shadow-xs ring-1 ring-primary/40"
                  : "flex flex-col overflow-hidden rounded-md border border-border bg-background px-2.5 py-1.5 shadow-xs"
              }
              data-testid={`review-diagram-node-${n.node.id}`}
              data-focus={n.node.focus ? "true" : undefined}
            >
              <span className="line-clamp-2 text-xs leading-tight font-medium" title={n.node.label}>
                {n.node.label}
              </span>
              <span className="text-3xs text-muted-foreground">{Object.hasOwn(KIND_LABEL, n.node.kind) ? KIND_LABEL[n.node.kind] : n.node.kind}</span>
              {n.node.chips?.length ? (
                <ul className="mt-1 space-y-0.5">
                  {n.node.chips.map((chip, i) => (
                    <li
                      key={i}
                      className="h-[18px] truncate rounded bg-muted px-1.5 text-3xs leading-18px text-muted-foreground"
                      title={chip}
                    >
                      {chip}
                    </li>
                  ))}
                </ul>
              ) : null}
            </DiagramBox>
          ))}
          {layout.edges.map((e, i) =>
            e.edge.label ? (
              <span key={i} className="absolute top-0 left-var" style={{ "--offset": `${e.labelX}px` } as CSSProperties}>
                <span
                  className="absolute left-0 top-var max-w-[112px] -translate-x-1/2 -translate-y-1/2 truncate rounded bg-background px-1 text-3xs text-muted-foreground"
                  style={{ "--offset": `${e.labelY}px` } as CSSProperties}
                  title={e.edge.label}
                  data-testid="review-diagram-edge-label"
                >
                  {e.edge.label}
                </span>
              </span>
            ) : null
          )}
          </div>
        </div>
      </div>
      <ul className="sr-only">
        {layout.edges.map((e, i) => (
          <li key={i}>
            {`${labelOf(diagram, e.edge.from)} to ${labelOf(diagram, e.edge.to)}${e.edge.label ? `: ${e.edge.label}` : ""}`}
          </li>
        ))}
      </ul>
    </figure>
  );
}

function labelOf(diagram: NarrativeDiagram, id: string): string {
  return diagram.nodes.find((n) => n.id === id)?.label ?? id;
}
