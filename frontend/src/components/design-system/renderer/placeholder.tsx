/**
 * Fallback renderer for component slugs that don't (yet) have a local
 * shadcn primitive. The skeleton renderer's goal is 1:1 schema fidelity:
 * every section_component row from the DB needs to *render something*
 * with its props_override visible, even if we haven't built the
 * primitive yet.
 *
 * Visual: a dashed-border tag with the slug, slot_name, and the merged
 * props rendered as JSON underneath. Distinct enough that a designer
 * skimming a preview can see "we wired the slot, we just don't have a
 * Sidebar primitive yet."
 */
"use client";

import { cn } from "@/lib/utils";

interface PlaceholderProps {
  slug: string;
  slotName?: string | null;
  mergedProps: Record<string, unknown>;
  className?: string;
}

export function ComponentPlaceholder({
  slug,
  slotName,
  mergedProps,
  className,
}: PlaceholderProps) {
  const propEntries = Object.entries(mergedProps);
  return (
    <div
      data-renderer-placeholder={slug}
      className={cn(
        "rounded-md border border-dashed border-surface-warning-border bg-surface-warning p-3 text-xs",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2 text-surface-warning-foreground">
        <code className="font-mono text-[11px] uppercase tracking-wider">
          {slug}
        </code>
        {slotName ? (
          <span className="text-[10px] text-muted-foreground">
            slot: <code className="font-mono">{slotName}</code>
          </span>
        ) : null}
      </div>
      {propEntries.length > 0 ? (
        <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-2 gap-y-0.5 font-mono text-[10px]">
          {propEntries.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="truncate">{stringifyValue(v)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}

function stringifyValue(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  try {
    return JSON.stringify(v);
  } catch {
    return String(v);
  }
}
