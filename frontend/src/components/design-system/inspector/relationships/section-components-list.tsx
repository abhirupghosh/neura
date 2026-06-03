/**
 * Editable list of ``section_components`` rows for a single section.
 *
 * Each row owns:
 *   - a drag handle (HTML5 native, see ``use-junction-drag``)
 *   - the component's name + slug (link to its Inspector)
 *   - a ``slot_name`` text input
 *   - an "Edit JSON" trigger for the ``props_override`` dialog
 *   - an ``agent_notes`` textarea
 *   - a delete button (with hover confirm tooltip)
 *
 * Below the list: a "+ Add component" picker that POSTs to
 * ``/sections/{slug}/components`` (the backend auto-appends to the end).
 *
 * Writes are optimistic: the local row order updates on drop, then the
 * reorder POST fires. On error we revert to the upstream order (passed
 * in via the ``items`` prop, which the parent re-fetches after each
 * mutation).
 */
"use client";

import Link from "next/link";
import { GripVertical, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";

import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  addSectionComponent,
  deleteSectionComponent,
  patchSectionComponent,
  reorderSectionComponents,
} from "@/lib/design-system/composition";

import { useInspectorToast } from "../toast";
import { AddComponentPicker } from "./add-component-picker";
import { JunctionReorderArrows } from "./junction-reorder-arrows";
import { handleReorderKeydown } from "./junction-reorder-keydown";
import { PropsOverrideDialog } from "./props-override-dialog";
import { useJunctionDrag } from "./use-junction-drag";

/** A single row as the editor consumes it. */
export interface SectionComponentItem {
  id: string;
  position: number;
  slot_name: string | null;
  props_override: Record<string, unknown> | null;
  agent_notes: string | null;
  component: { id: string; slug: string; name: string };
}

interface SectionComponentsListProps {
  sectionSlug: string;
  items: SectionComponentItem[];
  /**
   * Called after any successful mutation. The Inspector uses it to
   * revalidate the underlying ``section_full`` SWR cache.
   */
  onMutated?: () => Promise<void> | void;
}

export function SectionComponentsList({
  sectionSlug,
  items,
  onMutated,
}: SectionComponentsListProps) {
  const { showToast } = useInspectorToast();

  // Optimistic local copy + drag handlers.
  const { ordered, setLocal, rowProps, moveBy } = useJunctionDrag({
    items,
    getId: (it) => it.id,
    onReorder: async (orderedIds) => {
      try {
        await reorderSectionComponents(sectionSlug, orderedIds);
        showToast("Order saved", "success");
        await onMutated?.();
      } catch (e) {
        showToast(`Reorder failed: ${(e as Error).message}`, "warning");
        // Roll back to the server-truthy order.
        setLocal([...items]);
      }
    },
  });

  // Track which row is open in the props-override dialog.
  const [propsDialogFor, setPropsDialogFor] = useState<string | null>(null);

  const propsDialogRow = ordered.find((it) => it.id === propsDialogFor) ?? null;

  // Inline ``slot_name`` editing — bounce-through PATCH on blur so we
  // don't spam the network per keystroke.
  const patchSlot = async (junctionId: string, slot_name: string | null) => {
    try {
      await patchSectionComponent(junctionId, { slot_name });
      await onMutated?.();
    } catch (e) {
      showToast(`Save failed: ${(e as Error).message}`, "warning");
    }
  };

  const patchNotes = async (junctionId: string, agent_notes: string | null) => {
    try {
      await patchSectionComponent(junctionId, { agent_notes });
      await onMutated?.();
    } catch (e) {
      showToast(`Save failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleDelete = async (junctionId: string) => {
    try {
      await deleteSectionComponent(junctionId);
      showToast("Component removed", "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Delete failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleAdd = async (componentSlug: string) => {
    try {
      await addSectionComponent(sectionSlug, { component_slug: componentSlug });
      showToast(`Added ${componentSlug}`, "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Add failed: ${(e as Error).message}`, "warning");
    }
  };

  return (
    <section
      className="flex flex-col gap-2"
      data-testid="section-components-list"
    >
      <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
        Components in this section
      </h3>

      {ordered.length === 0 ? (
        <p className="rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
          No components yet. Use &ldquo;+ Add component&rdquo; below.
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {ordered.map((row, idx) => {
            const handlers = rowProps(row.id);
            const isFirst = idx === 0;
            const isLast = idx === ordered.length - 1;
            return (
              <li
                key={row.id}
                data-testid={`section-component-row-${row.id}`}
                data-position={idx + 1}
                {...handlers}
                className="group flex flex-col gap-2 rounded-md border bg-background p-3 text-[13px] data-[dragging=true]:opacity-50 data-[drag-over=true]:border-foreground/40 data-[drag-over=true]:ring-1 data-[drag-over=true]:ring-foreground/20"
              >
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    aria-label={`Drag to reorder ${row.component.name}`}
                    data-testid={`drag-handle-${row.id}`}
                    onKeyDown={(e) =>
                      handleReorderKeydown(e, (delta) => moveBy(row.id, delta))
                    }
                    className="cursor-grab text-muted-foreground hover:text-foreground active:cursor-grabbing"
                  >
                    <GripVertical className="size-4" />
                  </button>
                  <Link
                    href={`/design-system/inspector/${row.component.slug}`}
                    className="flex-1 truncate font-medium hover:underline"
                  >
                    {row.component.name}{" "}
                    <span className="text-muted-foreground">
                      ({row.component.slug})
                    </span>
                  </Link>
                  <JunctionReorderArrows
                    id={row.id}
                    itemName={row.component.name}
                    isFirst={isFirst}
                    isLast={isLast}
                    onMove={(delta) => {
                      moveBy(row.id, delta);
                    }}
                  />
                  <button
                    type="button"
                    onClick={() => setPropsDialogFor(row.id)}
                    className="inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] text-muted-foreground hover:bg-muted/40 hover:text-foreground"
                    data-testid={`edit-props-${row.id}`}
                  >
                    <Pencil className="size-3" />
                    Edit JSON
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(row.id)}
                    aria-label="Remove component from section"
                    title="Remove component"
                    data-testid={`delete-${row.id}`}
                    className="rounded p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                  >
                    <Trash2 className="size-4" />
                  </button>
                </div>

                <div className="flex items-center gap-2">
                  <label
                    htmlFor={`slot-${row.id}`}
                    className="text-[11px] uppercase tracking-wider text-muted-foreground"
                  >
                    Slot
                  </label>
                  <Input
                    id={`slot-${row.id}`}
                    data-testid={`slot-${row.id}`}
                    defaultValue={row.slot_name ?? ""}
                    placeholder="slot name (optional)"
                    className="h-7 text-[12px]"
                    onBlur={(e) =>
                      patchSlot(row.id, e.target.value.trim() || null)
                    }
                  />
                </div>

                <div className="flex flex-col gap-1">
                  <label
                    htmlFor={`notes-${row.id}`}
                    className="text-[11px] uppercase tracking-wider text-muted-foreground"
                  >
                    Agent notes
                  </label>
                  <Textarea
                    id={`notes-${row.id}`}
                    data-testid={`notes-${row.id}`}
                    defaultValue={row.agent_notes ?? ""}
                    placeholder="hints for the AI composer (optional)"
                    className="min-h-[60px] text-[12px]"
                    onBlur={(e) =>
                      patchNotes(row.id, e.target.value.trim() || null)
                    }
                  />
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <AddComponentPicker onPick={handleAdd} />

      <PropsOverrideDialog
        open={propsDialogFor !== null}
        title={
          propsDialogRow
            ? `Override props for ${propsDialogRow.component.slug}`
            : "Edit props override"
        }
        value={propsDialogRow?.props_override ?? null}
        onCancel={() => setPropsDialogFor(null)}
        onSave={async (next) => {
          if (!propsDialogRow) return;
          try {
            await patchSectionComponent(propsDialogRow.id, {
              props_override: next,
            });
            showToast("Props override saved", "success");
            setPropsDialogFor(null);
            await onMutated?.();
          } catch (e) {
            // Surface to dialog by re-throwing — dialog catches & displays.
            throw e;
          }
        }}
      />
    </section>
  );
}
