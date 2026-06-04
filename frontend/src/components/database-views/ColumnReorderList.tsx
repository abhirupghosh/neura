"use client";

import * as React from "react";
import { ChevronDown, ChevronUp, GripVertical, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { DatabaseFieldDefinition } from "@/lib/api/database-views";

export interface ColumnReorderListProps {
  /** Ordered, visible fields (already resolved against `field_order`). */
  fields: DatabaseFieldDefinition[];
  onReorder: (slugs: string[]) => void;
  onRemove?: (slug: string) => void;
}

/**
 * Drag-to-reorder list of the currently visible columns, writing
 * `display.field_order`. Uses native HTML5 drag-and-drop (no new dependency)
 * with an accessible keyboard fallback: each row carries ↑/↓ buttons and a
 * `role="listitem"`, so the order can be changed without a pointer. The drop
 * indicator and the lifted-row affordance follow the Linear/Notion property
 * reorder feel.
 */
export function ColumnReorderList({ fields, onReorder, onRemove }: ColumnReorderListProps) {
  const [dragSlug, setDragSlug] = React.useState<string | null>(null);
  const [overSlug, setOverSlug] = React.useState<string | null>(null);
  const slugs = React.useMemo(() => fields.map((field) => field.slug), [fields]);

  function move(slug: string, delta: number) {
    const from = slugs.indexOf(slug);
    const to = from + delta;
    if (from < 0 || to < 0 || to >= slugs.length) return;
    const next = [...slugs];
    next.splice(from, 1);
    next.splice(to, 0, slug);
    onReorder(next);
  }

  function reorderTo(targetSlug: string) {
    if (!dragSlug || dragSlug === targetSlug) return;
    const from = slugs.indexOf(dragSlug);
    const to = slugs.indexOf(targetSlug);
    if (from < 0 || to < 0) return;
    const next = [...slugs];
    next.splice(from, 1);
    next.splice(to, 0, dragSlug);
    onReorder(next);
  }

  if (fields.length === 0) {
    return (
      <p className="px-1 py-2 text-xs text-muted-foreground">
        No visible columns yet — enable a property below.
      </p>
    );
  }

  return (
    <ul className="flex flex-col gap-0.5" aria-label="Reorder columns">
      {fields.map((field, index) => {
        const isDragging = dragSlug === field.slug;
        const isOver = overSlug === field.slug && dragSlug !== field.slug;
        return (
          <li
            key={field.slug}
            data-testid="database-column-reorder-item"
            data-slug={field.slug}
            draggable
            onDragStart={(event) => {
              setDragSlug(field.slug);
              event.dataTransfer.effectAllowed = "move";
            }}
            onDragOver={(event) => {
              event.preventDefault();
              event.dataTransfer.dropEffect = "move";
              setOverSlug(field.slug);
            }}
            onDrop={(event) => {
              event.preventDefault();
              reorderTo(field.slug);
              setDragSlug(null);
              setOverSlug(null);
            }}
            onDragEnd={() => {
              setDragSlug(null);
              setOverSlug(null);
            }}
            className={cn(
              "group/col flex items-center gap-1.5 rounded-md border border-transparent px-1.5 py-1 text-sm",
              "[transition-property:background-color,border-color,opacity] [transition-duration:120ms]",
              "hover:bg-muted/60",
              isDragging && "opacity-50",
              isOver && "border-primary/40 bg-primary/5",
            )}
          >
            <span
              aria-hidden
              className="flex size-5 cursor-grab items-center justify-center text-muted-foreground active:cursor-grabbing"
            >
              <GripVertical className="size-4" />
            </span>
            <span className="min-w-0 flex-1 truncate">{field.label}</span>
            <span className="flex shrink-0 items-center opacity-100 md:opacity-0 md:group-hover/col:opacity-100 md:group-focus-within/col:opacity-100">
              <Button
                variant="ghost"
                size="icon-xs"
                aria-label={`Move ${field.label} up`}
                disabled={index === 0}
                onClick={() => move(field.slug, -1)}
              >
                <ChevronUp className="size-3.5" />
              </Button>
              <Button
                variant="ghost"
                size="icon-xs"
                aria-label={`Move ${field.label} down`}
                disabled={index === fields.length - 1}
                onClick={() => move(field.slug, 1)}
              >
                <ChevronDown className="size-3.5" />
              </Button>
              {onRemove && (
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label={`Hide ${field.label}`}
                  onClick={() => onRemove(field.slug)}
                >
                  <X className="size-3.5" />
                </Button>
              )}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
