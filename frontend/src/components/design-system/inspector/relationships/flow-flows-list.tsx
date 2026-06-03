/**
 * Editable list of ``flow_flows`` rows for a parent flow's child flows.
 *
 * Each row carries a ``branch_label`` (NULL for the primary spine, named
 * for alt branches like ``edit``/``regenerate``/``failure:popup_blocked``)
 * and a position within that branch.
 */
"use client";

import Link from "next/link";
import { GripVertical, Trash2 } from "lucide-react";

import { Input } from "@/components/ui/input";
import {
  addFlowFlow,
  deleteFlowFlow,
  patchFlowFlow,
  reorderFlowFlows,
} from "@/lib/design-system/composition";

import { useInspectorToast } from "../toast";
import { AddFlowPicker } from "./add-flow-picker";
import { JunctionReorderArrows } from "./junction-reorder-arrows";
import { handleReorderKeydown } from "./junction-reorder-keydown";
import { useJunctionDrag } from "./use-junction-drag";

export interface FlowFlowItem {
  id: string;
  position: number;
  branch_label: string | null;
  child: { id: string; slug: string; name: string };
}

interface FlowFlowsListProps {
  parentFlowSlug: string;
  items: FlowFlowItem[];
  onMutated?: () => Promise<void> | void;
}

export function FlowFlowsList({
  parentFlowSlug,
  items,
  onMutated,
}: FlowFlowsListProps) {
  const { showToast } = useInspectorToast();

  const { ordered, setLocal, rowProps, moveBy } = useJunctionDrag({
    items,
    getId: (it) => it.id,
    onReorder: async (orderedIds) => {
      try {
        await reorderFlowFlows(parentFlowSlug, orderedIds);
        showToast("Order saved", "success");
        await onMutated?.();
      } catch (e) {
        showToast(`Reorder failed: ${(e as Error).message}`, "warning");
        setLocal([...items]);
      }
    },
  });

  const patchBranch = async (
    junctionId: string,
    branch_label: string | null,
  ) => {
    try {
      await patchFlowFlow(junctionId, { branch_label });
      await onMutated?.();
    } catch (e) {
      showToast(`Save failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleDelete = async (junctionId: string) => {
    try {
      await deleteFlowFlow(junctionId);
      showToast("Child flow removed", "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Delete failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleAdd = async (childSlug: string) => {
    try {
      await addFlowFlow(parentFlowSlug, { child_slug: childSlug });
      showToast(`Added ${childSlug}`, "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Add failed: ${(e as Error).message}`, "warning");
    }
  };

  return (
    <section className="flex flex-col gap-2" data-testid="flow-flows-list">
      <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
        Child flows
      </h3>

      {ordered.length === 0 ? (
        <p className="rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
          No child flows yet. Use &ldquo;+ Add child flow&rdquo; below.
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
                data-testid={`flow-flow-row-${row.id}`}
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
                  href={`/design-system/inspector/${row.child.slug}`}
                  className="flex-1 truncate font-medium hover:underline"
                >
                  {row.child.name}{" "}
                  <span className="text-muted-foreground">
                    ({row.child.slug})
                  </span>
                </Link>
                <JunctionReorderArrows
                  id={row.id}
                  itemName={row.child.name}
                  isFirst={isFirst}
                  isLast={isLast}
                  onMove={(delta) => {
                    moveBy(row.id, delta);
                  }}
                />
                <Input
                  data-testid={`branch-${row.id}`}
                  defaultValue={row.branch_label ?? ""}
                  placeholder="branch (primary if blank)"
                  className="h-7 w-40 text-[12px]"
                  onBlur={(e) =>
                    patchBranch(row.id, e.target.value.trim() || null)
                  }
                />
                <button
                  type="button"
                  onClick={() => handleDelete(row.id)}
                  aria-label="Remove child flow"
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

      <AddFlowPicker onPick={handleAdd} excludeSlugs={[parentFlowSlug]} />
    </section>
  );
}
