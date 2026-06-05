"use client";

/**
 * Single component tile. Renders the canonical prototype image (or a
 * placeholder), the name + slug, a status pill, a category tag, and a
 * sliver of token swatches when colors can be extracted from props. The
 * whole tile is a Link so keyboard nav + middle-click work naturally.
 */

import Link from "next/link";
import { Eye } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

import { PrototypeImage } from "./prototype-image";

interface Props {
  component: DSComponent;
}

const STATUS_STYLE: Record<BlockStatus, string> = {
  draft: "bg-surface-warning text-surface-warning-foreground ring-1 ring-surface-warning-border",
  proposed: "bg-surface-info text-surface-info-foreground ring-1 ring-surface-info-border",
  approved:
    "bg-surface-success text-surface-success-foreground ring-1 ring-surface-success-border",
  rejected: "bg-surface-error text-surface-error-foreground ring-1 ring-surface-error-border",
  deprecated: "bg-muted text-muted-foreground ring-1 ring-border",
};

export function ComponentCard({ component }: Props) {
  const href = `/design-system/inspector/${component.slug}`;
  const swatches = extractColorSwatches(component);
  const hasLive = !!component.canonical_prototype_id;

  return (
    <Link
      href={href}
      data-testid="component-card"
      data-slug={component.slug}
      data-category={component.category ?? "uncategorized"}
      className={cn(
        "group relative flex flex-col overflow-hidden rounded-xl border bg-card text-card-foreground shadow-sm transition-all",
        "hover:-translate-y-0.5 hover:border-foreground/20 hover:shadow-lg",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
      )}
    >
      {/* Preview */}
      <div className="relative aspect-[16/10] w-full overflow-hidden border-b bg-muted/30">
        <PrototypeImage component={component} />

        {/* View overlay on hover */}
        <div
          className={cn(
            "absolute right-2 top-2 flex items-center gap-1 rounded-full bg-background/90 px-2 py-1 text-xs font-medium shadow-sm ring-1 ring-border backdrop-blur",
            "opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100",
          )}
        >
          <Eye className="size-3" />
          <span>View</span>
        </div>

        {/* Live badge bottom-left */}
        {hasLive ? (
          <div className="absolute bottom-2 left-2 flex items-center gap-1 rounded-full bg-background/85 px-2 py-0.5 text-[10px] font-medium text-muted-foreground ring-1 ring-border backdrop-blur">
            <span
              aria-hidden
              className="size-1.5 animate-pulse rounded-full bg-surface-success-foreground"
            />
            live
          </div>
        ) : null}
      </div>

      {/* Body */}
      <div className="flex flex-1 flex-col gap-2 px-4 py-3">
        <div className="flex items-baseline justify-between gap-2">
          <h3 className="truncate text-sm font-semibold leading-tight text-foreground">
            {component.name}
          </h3>
          <span
            className={cn(
              "inline-flex shrink-0 items-center rounded-full px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
              STATUS_STYLE[component.status],
            )}
            data-testid="component-status"
          >
            {component.status}
          </span>
        </div>

        <code className="truncate font-mono text-[11px] text-muted-foreground">
          {component.slug}
        </code>

        <div className="mt-auto flex items-center gap-1.5 pt-1.5">
          {component.category ? (
            <Badge
              variant="outline"
              className="rounded-md border-dashed px-1.5 py-0 text-[10px] font-normal text-muted-foreground"
            >
              {component.category.replace("_", " ")}
            </Badge>
          ) : null}

          {swatches.length > 0 ? (
            <div className="ml-auto flex items-center gap-0.5">
              {swatches.slice(0, 4).map((s, i) => (
                <span
                  key={`${s}-${i}`}
                  className="size-3 rounded-full ring-1 ring-border"
                  style={{ background: s }}
                  aria-hidden
                />
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </Link>
  );
}

/**
 * Best-effort color extraction from props_schema / default_props. The
 * schema has no formal "tokens" link on components yet, so we just sniff
 * for #RRGGBB / rgb() / hsl() strings inside the JSON blobs. If we find
 * nothing, we render no swatches — the grid stays calm.
 */
function extractColorSwatches(c: DSComponent): string[] {
  const blobs: unknown[] = [c.props_schema, c.default_props];
  const found = new Set<string>();
  const walk = (v: unknown): void => {
    if (v == null) return;
    if (typeof v === "string") {
      const hex = v.match(/#(?:[0-9a-fA-F]{3}){1,2}\b/);
      if (hex) found.add(hex[0]);
      const rgb = v.match(/rgba?\([^)]+\)/);
      if (rgb) found.add(rgb[0]);
      const hsl = v.match(/hsla?\([^)]+\)/);
      if (hsl) found.add(hsl[0]);
      return;
    }
    if (Array.isArray(v)) {
      v.forEach(walk);
      return;
    }
    if (typeof v === "object") {
      Object.values(v as Record<string, unknown>).forEach(walk);
    }
  };
  blobs.forEach(walk);
  return Array.from(found);
}
