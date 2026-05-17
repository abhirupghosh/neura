/**
 * Shared mobile row-card used by both the Graph and Table mobile lens
 * fallbacks. Renders a kind badge, the row's name, its slug, an optional
 * one-line summary, and a chevron affordance. The whole card is a tap
 * target — minimum 44px tall to satisfy iOS HIG / Material accessibility
 * guidance. Optional label/value pairs render stacked under the heading
 * for the Table flavour where the desktop table exposes column-per-cell
 * detail (status, category, version, …).
 *
 * Phase 16, NEURA-529.
 */
"use client";

import * as React from "react";
import { ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";

export interface MobileRowCardField {
  /** Short label for the field, e.g. "Status". */
  label: string;
  /** Pre-rendered value — string or a JSX node (badge / chip / em-dash). */
  value: React.ReactNode;
}

interface MobileRowCardProps {
  /** Block kind label, e.g. "Component", "Section". */
  kindLabel: string;
  /** Human name (bold heading). */
  name: string;
  /** Stable slug (muted, monospace). */
  slug: string;
  /** Optional one-line summary rendered under the heading. */
  summary?: string | null;
  /** Optional label/value pairs rendered below the heading. */
  fields?: MobileRowCardField[];
  /** Tailwind class for the kind badge background/foreground. */
  kindBadgeClass?: string;
  /** Click handler — fires on tap and Enter/Space keypress. */
  onClick: () => void;
  /** Stable test id for E2E + component tests. */
  testId: string;
  /** Optional aria-label override. */
  ariaLabel?: string;
}

export function MobileRowCard({
  kindLabel,
  name,
  slug,
  summary,
  fields,
  kindBadgeClass = "bg-muted text-muted-foreground",
  onClick,
  testId,
  ariaLabel,
}: MobileRowCardProps) {
  const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onClick();
    }
  };

  return (
    <button
      type="button"
      onClick={onClick}
      onKeyDown={handleKeyDown}
      data-testid={testId}
      aria-label={ariaLabel ?? `${kindLabel} ${name}`}
      className={cn(
        "group flex w-full min-h-[44px] items-start gap-3 rounded-md border border-border bg-card px-3 py-3 text-left transition-colors",
        "hover:bg-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      )}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn(
              "inline-flex items-center rounded-sm px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
              kindBadgeClass,
            )}
            data-testid={`${testId}-kind`}
          >
            {kindLabel}
          </span>
          <span
            className="truncate font-semibold text-foreground"
            data-testid={`${testId}-name`}
          >
            {name}
          </span>
        </div>
        <code
          className="block truncate rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-muted-foreground"
          data-testid={`${testId}-slug`}
        >
          {slug}
        </code>
        {summary ? (
          <p
            className="line-clamp-1 text-xs text-muted-foreground"
            data-testid={`${testId}-summary`}
          >
            {summary}
          </p>
        ) : null}
        {fields && fields.length > 0 ? (
          <dl className="mt-1 grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-xs">
            {fields.map((f) => (
              <React.Fragment key={f.label}>
                <dt className="text-muted-foreground">{f.label}</dt>
                <dd
                  className="min-w-0 truncate text-foreground"
                  data-testid={`${testId}-field-${f.label
                    .toLowerCase()
                    .replace(/\s+/g, "-")}`}
                >
                  {f.value}
                </dd>
              </React.Fragment>
            ))}
          </dl>
        ) : null}
      </div>
      <ChevronRight
        className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5"
        aria-hidden
      />
    </button>
  );
}
