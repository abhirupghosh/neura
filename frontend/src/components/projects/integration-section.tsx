"use client";

import * as React from "react";
import type { LucideIcon } from "lucide-react";
import { Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { cn } from "@/lib/utils";

/**
 * The shared anatomy for every per-type integration section (GitHub repos,
 * Linear projects, Slack channels, Notion). Each integration "type" renders as
 * one card:
 *
 *   ┌ icon · Title ················· N bound ┐
 *   │  [ binding row ]              [remove] │
 *   │  [ binding row ]              [remove] │
 *   │  …                                     │
 *   │  ── add affordance (children) ──       │
 *   └────────────────────────────────────────┘
 *
 * This component owns the chrome (header, count, divided row list, error line)
 * so the type-specific sections only supply rows + the add control. Multi-
 * binding (ADR 0026): there is no per-type cap and no "last binding" guard, so
 * a section may legitimately render zero rows.
 */

export interface IntegrationSectionProps {
  icon: LucideIcon;
  title: string;
  /** One-line muted description under the title. */
  description?: React.ReactNode;
  /** Count rendered as a muted pill in the header (number of bound rows). */
  count: number;
  /** The "Add …" affordance (button + inline picker). Rendered in the footer. */
  addControl?: React.ReactNode;
  /** Error string for this section's last mutation, if any. */
  error?: string | null;
  /** Empty-state copy when there are no bindings. */
  emptyLabel?: React.ReactNode;
  children?: React.ReactNode;
}

export function IntegrationSection({
  icon: Icon,
  title,
  description,
  count,
  addControl,
  error,
  emptyLabel = "No bindings yet.",
  children,
}: IntegrationSectionProps) {
  const hasRows = React.Children.count(children) > 0;
  return (
    <Card className="gap-0 py-0">
      <CardHeader className="flex-row items-start justify-between gap-3 px-4 py-4">
        <div className="flex items-start gap-2.5">
          <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
            <Icon className="size-4" />
          </span>
          <div className="space-y-0.5">
            <h3 className="text-sm font-medium leading-none">{title}</h3>
            {description && (
              <p className="text-xs text-muted-foreground">{description}</p>
            )}
          </div>
        </div>
        <span className="feel-tabular rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
          {count} bound
        </span>
      </CardHeader>

      <CardContent className="px-4 pb-4">
        <div className="overflow-hidden rounded-md border">
          {hasRows ? (
            <ul className="divide-y divide-border">{children}</ul>
          ) : (
            <p className="px-3 py-4 text-center text-sm text-muted-foreground">
              {emptyLabel}
            </p>
          )}
        </div>

        {error && (
          <p className="mt-3 text-sm text-surface-error-foreground">{error}</p>
        )}

        {addControl && <div className="mt-3">{addControl}</div>}
      </CardContent>
    </Card>
  );
}

export interface IntegrationRowProps {
  /** Primary identifier line (e.g. repo full name). */
  title: React.ReactNode;
  /** Optional secondary muted line (e.g. default branch, team). */
  subtitle?: React.ReactNode;
  /** Optional leading element (e.g. a source pill / link). */
  leading?: React.ReactNode;
  /** Optional trailing element rendered before the remove button. */
  trailing?: React.ReactNode;
  onRemove?: () => void;
  removing?: boolean;
  removeLabel?: string;
}

/** One binding row inside an {@link IntegrationSection}. */
export function IntegrationRow({
  title,
  subtitle,
  leading,
  trailing,
  onRemove,
  removing = false,
  removeLabel = "Remove binding",
}: IntegrationRowProps) {
  return (
    <li className="flex items-center gap-3 px-3 py-2.5 text-sm">
      {leading}
      <div className="min-w-0 flex-1">
        <div className="truncate font-medium text-foreground">{title}</div>
        {subtitle && (
          <div className="truncate text-xs text-muted-foreground">
            {subtitle}
          </div>
        )}
      </div>
      {trailing}
      {onRemove && (
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={removeLabel}
          title={removeLabel}
          onClick={onRemove}
          disabled={removing}
          className={cn(
            "text-muted-foreground hover:text-surface-error-foreground",
            removing && "opacity-50",
          )}
        >
          <Trash2 className="size-4" />
        </Button>
      )}
    </li>
  );
}
