"use client";

/**
 * One docs section = one schema table.
 *
 * Composition:
 *   <h2 id="components">2. Components <copy-anchor /></h2>
 *   <Markdown body />
 *   <EmbeddedPreview entityKey="components" />
 *   <FieldsTable />
 *
 * The `id` on the heading is what the IntersectionObserver in the page
 * shell tracks for active-section highlighting. We forward a `ref` so
 * the page can scroll-target each block precisely without doing
 * querySelector calls.
 */

import * as React from "react";
import { Check, Link2 } from "lucide-react";

import { cn } from "@/lib/utils";
import type { SchemaTable } from "@/lib/design-system/schema-docs";

import { ENTITY_DISPLAY, type EntityKey } from "./entity-map";
import { EmbeddedPreview } from "./embedded-preview";
import { FieldsTable } from "./fields-table";
import { Markdown } from "./markdown";

interface SectionBlockProps {
  table: SchemaTable;
  anchorId: string;
}

export const SectionBlock = React.forwardRef<HTMLElement, SectionBlockProps>(
  function SectionBlock({ table, anchorId }, ref) {
    const [copied, setCopied] = React.useState(false);

    const entityKey =
      table.table_name in ENTITY_DISPLAY
        ? (table.table_name as EntityKey)
        : null;

    const display = entityKey
      ? ENTITY_DISPLAY[entityKey]
      : table.table_name.replace(/_/g, " ");

    const handleCopyLink = async () => {
      // Build an absolute URL so the copy is meaningful when pasted into
      // a chat. `window.location.origin` is fine because this component
      // is `"use client"` and we're already gated on `useEffect` for the
      // setTimeout below.
      const url = `${window.location.origin}${window.location.pathname}#${anchorId}`;
      try {
        await navigator.clipboard.writeText(url);
        setCopied(true);
      } catch {
        // Non-secure context — no-op.
      }
    };

    React.useEffect(() => {
      if (!copied) return;
      const t = window.setTimeout(() => setCopied(false), 1200);
      return () => window.clearTimeout(t);
    }, [copied]);

    return (
      <section
        ref={ref}
        id={anchorId}
        data-testid={`section-${table.table_name}`}
        // Padding-top + negative margin gives anchored scrolling enough
        // breathing room so the heading clears the layout topbar (~57px).
        className="scroll-mt-20 border-b border-border/50 py-10 first:pt-0 last:border-b-0"
      >
        <div className="group flex items-baseline gap-3">
          <span className="font-mono text-sm font-medium text-muted-foreground">
            {table.section_number}.
          </span>
          <h2 className="text-2xl font-semibold tracking-tight text-foreground">
            {display}
          </h2>
          <button
            type="button"
            onClick={handleCopyLink}
            data-testid={`copy-link-${table.table_name}`}
            title="Copy anchor link"
            aria-label={`Copy link to ${display} section`}
            className={cn(
              "ml-1 inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground",
              "opacity-0 transition-opacity hover:bg-muted hover:text-foreground group-hover:opacity-100",
              "focus:opacity-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
          >
            {copied ? (
              <Check className="h-4 w-4 text-emerald-600" aria-hidden />
            ) : (
              <Link2 className="h-4 w-4" aria-hidden />
            )}
          </button>
          <code className="ml-auto rounded bg-muted px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
            {table.table_name}
          </code>
        </div>

        <Markdown source={table.body_md} className="mt-3" />

        {entityKey ? <EmbeddedPreview entityKey={entityKey} /> : null}

        <FieldsTable tableName={table.table_name} fields={table.fields} />
      </section>
    );
  },
);
