"use client";

import { Hash } from "lucide-react";

import { Badge } from "@/components/ui/badge";

import type { FamilyMeta } from "./family-constants";
import { InfoTooltip } from "./info-tooltip";

interface TokenFamilyHeaderProps {
  meta: FamilyMeta;
  /** Live token count for the family. */
  count: number;
  /** Most recent `updated_at` across the family's tokens. */
  lastUpdatedAt: string | null;
  /** True while the backend request is in flight. */
  loading: boolean;
}

/**
 * Family header card rendered at the top of every per-family pane.
 *
 * Shows the family name and a schema-doc-derived description, a compact
 * JSON-shape preview (so designers see the expected `value` schema even
 * when zero rows exist), a per-field legend with info-icon tooltips, and
 * a small stats row (count + last-updated timestamp). The header is the
 * "spec sheet" the rest of the pane visualises.
 */
export function TokenFamilyHeader({
  meta,
  count,
  lastUpdatedAt,
  loading,
}: TokenFamilyHeaderProps) {
  const Icon = meta.icon;
  const lastUpdated = lastUpdatedAt
    ? new Date(lastUpdatedAt).toLocaleString()
    : "—";

  return (
    <header className="rounded-xl border bg-card/60 p-6 shadow-sm">
      <div className="flex flex-wrap items-start gap-6">
        <div className="flex min-w-0 flex-1 items-start gap-4">
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border bg-background">
            <Icon className="h-5 w-5 text-foreground" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-2">
              <h1 className="text-2xl font-semibold tracking-tight">
                {meta.label}
              </h1>
              <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                family={meta.family}
              </code>
              <Badge variant="outline" className="text-[10px] uppercase tracking-wider">
                10 families
              </Badge>
            </div>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted-foreground">
              {meta.longBlurb}
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
              <span className="inline-flex items-center gap-1.5">
                <Hash className="h-3 w-3" aria-hidden />
                <span className="font-mono tabular-nums">
                  {loading ? "…" : count}
                </span>{" "}
                tokens
              </span>
              <span>·</span>
              <span>
                last updated <span className="text-foreground/70">{lastUpdated}</span>
              </span>
              <span>·</span>
              <span>
                example: <code className="font-mono text-foreground/70">{meta.family}.{meta.exampleName}</code>
              </span>
            </div>
          </div>
        </div>

        <div className="w-full max-w-md shrink-0 lg:max-w-sm">
          <div className="flex items-center justify-between border-b pb-1.5">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              JSON value shape
            </div>
            <InfoTooltip
              label="What the JSON value shape means"
              side="left"
            >
              {`design_tokens.value is JSONB. Its shape is enforced by convention per family. This block is what you'll receive on every row of family="${meta.family}".`}
            </InfoTooltip>
          </div>
          <pre
            data-testid={`json-shape-${meta.family}`}
            className="mt-2 max-h-48 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-[11px] leading-relaxed text-foreground/90"
          >
            <code>{meta.jsonShape}</code>
          </pre>
        </div>
      </div>

      <div className="mt-5 grid gap-x-6 gap-y-2 border-t pt-4 sm:grid-cols-2 lg:grid-cols-3">
        {meta.fields.map((field) => (
          <div
            key={field.key}
            className="flex items-start gap-2 text-xs leading-relaxed"
          >
            <code className="mt-0.5 shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-foreground">
              {field.key}
            </code>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1">
                <span className="text-foreground/80">{field.type}</span>
                <InfoTooltip label={`Description of ${field.key}`}>
                  {field.description}
                </InfoTooltip>
              </div>
              <div className="text-muted-foreground">{field.description}</div>
            </div>
          </div>
        ))}
      </div>
    </header>
  );
}
