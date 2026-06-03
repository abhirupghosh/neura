/**
 * Editable list of ``flow_pages`` rows for a single flow.
 *
 * Each row shows the target page's name + slug, its position, ``is_entry``
 * / ``is_exit`` toggles, and a delete button. Reorder is HTML5 native.
 */
"use client";

import Link from "next/link";
import { GripVertical, Trash2 } from "lucide-react";

import {
  addFlowPage,
  deleteFlowPage,
  patchFlowPage,
  reorderFlowPages,
} from "@/lib/design-system/composition";

import { useInspectorToast } from "../toast";
import { AddPagePicker } from "./add-page-picker";
import { JunctionReorderArrows } from "./junction-reorder-arrows";
import { handleReorderKeydown } from "./junction-reorder-keydown";
import { useJunctionDrag } from "./use-junction-drag";

export interface FlowPageItem {
  id: string;
  position: number;
  is_entry: boolean;
  is_exit: boolean;
  page: { id: string; slug: string; name: string };
}

interface FlowPagesListProps {
  flowSlug: string;
  items: FlowPageItem[];
  onMutated?: () => Promise<void> | void;
}

export function FlowPagesList({
  flowSlug,
  items,
  onMutated,
}: FlowPagesListProps) {
  const { showToast } = useInspectorToast();

  const { ordered, setLocal, rowProps, moveBy } = useJunctionDrag({
    items,
    getId: (it) => it.id,
    onReorder: async (orderedIds) => {
      try {
        await reorderFlowPages(flowSlug, orderedIds);
        showToast("Order saved", "success");
        await onMutated?.();
      } catch (e) {
        showToast(`Reorder failed: ${(e as Error).message}`, "warning");
        setLocal([...items]);
      }
    },
  });

  const toggleEntry = async (junctionId: string, is_entry: boolean) => {
    try {
      await patchFlowPage(junctionId, { is_entry });
      await onMutated?.();
    } catch (e) {
      showToast(`Save failed: ${(e as Error).message}`, "warning");
    }
  };

  const toggleExit = async (junctionId: string, is_exit: boolean) => {
    try {
      await patchFlowPage(junctionId, { is_exit });
      await onMutated?.();
    } catch (e) {
      showToast(`Save failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleDelete = async (junctionId: string) => {
    try {
      await deleteFlowPage(junctionId);
      showToast("Page removed", "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Delete failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleAdd = async (pageSlug: string) => {
    try {
      await addFlowPage(flowSlug, { page_slug: pageSlug });
      showToast(`Added ${pageSlug}`, "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Add failed: ${(e as Error).message}`, "warning");
    }
  };

  return (
    <section className="flex flex-col gap-2" data-testid="flow-pages-list">
      <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
        Pages in this flow
      </h3>

      {ordered.length === 0 ? (
        <p className="rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
          No pages yet. Use &ldquo;+ Add page&rdquo; below.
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
                data-testid={`flow-page-row-${row.id}`}
                data-position={idx + 1}
                {...handlers}
                className="group flex items-center gap-2 rounded-md border bg-background p-3 text-[13px] data-[dragging=true]:opacity-50 data-[drag-over=true]:border-foreground/40 data-[drag-over=true]:ring-1 data-[drag-over=true]:ring-foreground/20"
              >
                <button
                  type="button"
                  aria-label="Drag to reorder"
                  data-testid="drag-handle"
                  onKeyDown={(e) =>
                    handleReorderKeydown(e, (delta) => moveBy(row.id, delta))
                  }
                  className="cursor-grab text-muted-foreground hover:text-foreground active:cursor-grabbing"
                >
                  <GripVertical className="size-4" />
                </button>
                <span className="font-mono text-[11px] text-muted-foreground">
                  {String(idx + 1).padStart(2, "0")}
                </span>
                <Link
                  href={`/design-system/inspector/${row.page.slug}`}
                  className="flex-1 truncate font-medium hover:underline"
                >
                  {row.page.name}{" "}
                  <span className="text-muted-foreground">
                    ({row.page.slug})
                  </span>
                </Link>
                <JunctionReorderArrows
                  id={row.id}
                  itemName={row.page.name}
                  isFirst={isFirst}
                  isLast={isLast}
                  onMove={(delta) => {
                    moveBy(row.id, delta);
                  }}
                />
                <label className="flex items-center gap-1 text-[11px] text-muted-foreground">
                  <input
                    type="checkbox"
                    data-testid={`entry-${row.id}`}
                    checked={row.is_entry}
                    onChange={(e) => toggleEntry(row.id, e.target.checked)}
                  />
                  entry
                </label>
                <label className="flex items-center gap-1 text-[11px] text-muted-foreground">
                  <input
                    type="checkbox"
                    data-testid={`exit-${row.id}`}
                    checked={row.is_exit}
                    onChange={(e) => toggleExit(row.id, e.target.checked)}
                  />
                  exit
                </label>
                <button
                  type="button"
                  onClick={() => handleDelete(row.id)}
                  aria-label="Remove page from flow"
                  data-testid={`delete-${row.id}`}
                  className="rounded p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                >
                  <Trash2 className="size-4" />
                </button>
              </li>
            );
          })}
        </ul>
      )}

      <AddPagePicker onPick={handleAdd} />
    </section>
  );
}
