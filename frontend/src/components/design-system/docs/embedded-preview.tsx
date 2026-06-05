"use client";

/**
 * Live-data row that hangs off every section. For tables with a list
 * endpoint we render up to 5 row cards; otherwise we surface the
 * `/health` row-count as a soft callout. The "View all (N) →" CTA
 * deep-links to the appropriate lens.
 */

import * as React from "react";
import Link from "next/link";
import useSWR from "swr";
import { ArrowRight, CircleDashed, Sparkles } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { designSystemFetcher } from "@/lib/design-system/fetcher";
import { useHealth } from "@/lib/design-system/hooks";

import {
  ENTITY_DISPLAY,
  ENTITY_HEALTH_KEY,
  type EntityKey,
  getListEndpoint,
  getViewAllHref,
} from "./entity-map";

interface EmbeddedPreviewProps {
  entityKey: EntityKey;
}

/**
 * Minimum row shape we render for the preview cards. All seeded entities
 * expose at least a slug/name/status, so we keep this intentionally
 * narrow to dodge the backend's polymorphic full models.
 */
interface PreviewRow {
  slug?: string | null;
  name?: string | null;
  status?: string | null;
  description?: string | null;
}

const STATUS_TINTS: Record<string, string> = {
  draft: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  proposed: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  approved:
    "border-surface-success-border bg-surface-success text-surface-success-foreground",
  rejected: "border-surface-error-border bg-surface-error text-surface-error-foreground",
  deprecated:
    "border-border bg-muted/50 text-muted-foreground",
};

export function EmbeddedPreview({ entityKey }: EmbeddedPreviewProps) {
  const endpoint = getListEndpoint(entityKey);
  const { data: health } = useHealth();
  const healthKey = ENTITY_HEALTH_KEY[entityKey];
  const rowCount = health?.row_counts?.[healthKey];

  const { data, isLoading, error } = useSWR<PreviewRow[]>(
    endpoint,
    designSystemFetcher,
    { revalidateOnFocus: false, keepPreviousData: true },
  );

  const display = ENTITY_DISPLAY[entityKey];

  // Sub-blocks like sequence_steps / state_transitions / actions have no
  // list endpoint, and most empty tables don't either. Render a soft
  // callout so the schema doc still feels grounded in real data.
  if (!endpoint) {
    if (typeof rowCount === "number" && rowCount > 0) {
      return (
        <LivePanel label={`${rowCount} live ${display.toLowerCase()} indexed`}>
          <p className="text-sm text-muted-foreground">
            This table is part of a larger materialized view. Browse rows in the{" "}
            <Link
              href={getViewAllHref(entityKey)}
              className="font-medium text-primary underline-offset-2 hover:underline"
            >
              {entityKey === "design_tokens" ? "Tokens" : "Table"} lens
            </Link>
            .
          </p>
        </LivePanel>
      );
    }
    return <EmptyCallout entityKey={entityKey} />;
  }

  if (error) {
    return (
      <Card
        data-testid={`embedded-preview-${entityKey}`}
        className="my-4 border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive"
      >
        Couldn&apos;t reach the live design-system DB to preview rows.
      </Card>
    );
  }

  if (isLoading || !data) {
    return (
      <LivePanel label={`Loading live ${display.toLowerCase()}…`}>
        <div className="flex gap-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <div
              key={i}
              className="h-20 w-44 animate-pulse rounded-lg border bg-muted/40"
            />
          ))}
        </div>
      </LivePanel>
    );
  }

  if (data.length === 0) {
    return <EmptyCallout entityKey={entityKey} />;
  }

  const total = typeof rowCount === "number" ? rowCount : data.length;
  const visible = data.slice(0, 5);

  return (
    <LivePanel
      label={`${total} live ${display.toLowerCase()} indexed`}
      action={
        total > visible.length ? (
          <Link
            href={getViewAllHref(entityKey)}
            data-testid={`view-all-${entityKey}`}
            className="inline-flex items-center gap-1 text-xs font-medium text-primary underline-offset-2 hover:underline"
          >
            View all ({total})
            <ArrowRight className="size-3" />
          </Link>
        ) : null
      }
    >
      <div
        data-testid={`preview-row-${entityKey}`}
        className="flex snap-x snap-mandatory gap-3 overflow-x-auto pb-1"
      >
        {visible.map((row, idx) => (
          <PreviewCard key={row.slug ?? idx} row={row} entityKey={entityKey} />
        ))}
      </div>
    </LivePanel>
  );
}

function PreviewCard({
  row,
  entityKey,
}: {
  row: PreviewRow;
  entityKey: EntityKey;
}) {
  const slug = row.slug ?? "Not set";
  const name = row.name ?? slug;
  const status = row.status ?? null;

  // Cards link back to the Inspector lens when one exists for that
  // entity. Tokens / prototypes don't have inspector pages, so we hop
  // to their dedicated lens instead.
  const href =
    entityKey === "design_tokens"
      ? "/design-system/tokens"
      : entityKey === "prototypes"
        ? "/design-system/catalog?entity=prototypes"
        : `/design-system/inspector?slug=${encodeURIComponent(slug)}&kind=${entityKey}`;

  return (
    <Link
      href={href}
      className={cn(
        "group flex w-52 shrink-0 snap-start flex-col gap-1.5 rounded-lg border bg-card px-3 py-2.5",
        "transition-colors hover:border-primary/40 hover:bg-accent/40",
      )}
      data-testid="preview-card"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-sm font-medium text-foreground">
          {name}
        </span>
        {status ? (
          <span
            className={cn(
              "rounded-full border px-1.5 py-0.5 text-[10px] font-medium leading-none",
              STATUS_TINTS[status] ??
                "border-border bg-muted text-muted-foreground",
            )}
          >
            {status}
          </span>
        ) : null}
      </div>
      <code className="truncate font-mono text-[11px] text-muted-foreground">
        {slug}
      </code>
    </Link>
  );
}

function LivePanel({
  label,
  action,
  children,
}: {
  label: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="my-5 rounded-xl border bg-muted/20 p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <Badge
          variant="outline"
          className="gap-1.5 border-surface-success-border bg-surface-success text-surface-success-foreground"
        >
          <Sparkles className="size-3" />
          {label}
        </Badge>
        {action}
      </div>
      {children}
    </div>
  );
}

function EmptyCallout({ entityKey }: { entityKey: EntityKey }) {
  return (
    <div
      data-testid={`empty-callout-${entityKey}`}
      className="my-5 flex items-center gap-3 rounded-xl border border-dashed bg-muted/20 px-4 py-3 text-sm text-muted-foreground"
    >
      <CircleDashed className="size-4 shrink-0" aria-hidden />
      <span>
        <strong className="font-medium text-foreground">0 rows today</strong>:
        awaiting seed. Schema is wired through; nothing to preview yet.
      </span>
    </div>
  );
}
