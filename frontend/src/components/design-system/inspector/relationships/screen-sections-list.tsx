/**
 * Editable list of ``screen_sections`` rows for a single screen.
 *
 * Compared to ``section-components-list``, the per-row inputs swap the
 * free-text ``slot_name`` for a ``ShellArea`` dropdown — sections plug
 * into named shell regions (header, sidebar, main, footer, modal), and
 * the parent screen needs a region per row.
 */
"use client";

import Link from "next/link";
import { GripVertical, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";

import { Input } from "@/components/ui/input";
import {
  addScreenSection,
  deleteScreenSection,
  patchScreenSection,
  reorderScreenSections,
} from "@/lib/design-system/composition";
import type { ShellArea } from "@/lib/design-system/types";

import { useInspectorToast } from "../toast";
import { AddSectionPicker } from "./add-section-picker";
import { JunctionReorderArrows } from "./junction-reorder-arrows";
import { handleReorderKeydown } from "./junction-reorder-keydown";
import { PropsOverrideDialog } from "./props-override-dialog";
import { useJunctionDrag } from "./use-junction-drag";

/** Shell areas — kept in sync with ``src/neura/design_system/models.py``. */
const SHELL_AREAS: ReadonlyArray<ShellArea> = [
  "main",
  "sidebar_left",
  "sidebar_right",
  "header",
  "modal",
  "footer_bar",
];

export interface ScreenSectionItem {
  id: string;
  position: number;
  slot_name: string | null;
  shell_area: ShellArea | null;
  props_override: Record<string, unknown> | null;
  section: { id: string; slug: string; name: string };
}

interface ScreenSectionsListProps {
  screenSlug: string;
  items: ScreenSectionItem[];
  onMutated?: () => Promise<void> | void;
}

export function ScreenSectionsList({
  screenSlug,
  items,
  onMutated,
}: ScreenSectionsListProps) {
  const { showToast } = useInspectorToast();

  const { ordered, setLocal, rowProps, moveBy } = useJunctionDrag({
    items,
    getId: (it) => it.id,
    onReorder: async (orderedIds) => {
      try {
        await reorderScreenSections(screenSlug, orderedIds);
        showToast("Order saved", "success");
        await onMutated?.();
      } catch (e) {
        showToast(`Reorder failed: ${(e as Error).message}`, "warning");
        setLocal([...items]);
      }
    },
  });

  const [propsDialogFor, setPropsDialogFor] = useState<string | null>(null);
  const propsDialogRow = ordered.find((it) => it.id === propsDialogFor) ?? null;

  // ``shell_area`` lives on the *base* section, not the junction. The
  // junction's slot-style override is ``slot_name``. We model the
  // dropdown as overriding ``slot_name`` with the shell-area enum value;
  // the renderer (Phase 14) is responsible for picking the override over
  // the section default.
  const patchSlot = async (junctionId: string, slot_name: string | null) => {
    try {
      await patchScreenSection(junctionId, { slot_name });
      await onMutated?.();
    } catch (e) {
      showToast(`Save failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleDelete = async (junctionId: string) => {
    try {
      await deleteScreenSection(junctionId);
      showToast("Section removed", "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Delete failed: ${(e as Error).message}`, "warning");
    }
  };

  const handleAdd = async (sectionSlug: string) => {
    try {
      await addScreenSection(screenSlug, { section_slug: sectionSlug });
      showToast(`Added ${sectionSlug}`, "success");
      await onMutated?.();
    } catch (e) {
      showToast(`Add failed: ${(e as Error).message}`, "warning");
    }
  };

  return (
    <section
      className="flex flex-col gap-2"
      data-testid="screen-sections-list"
    >
      <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
        Sections in this screen
      </h3>

      {ordered.length === 0 ? (
        <p className="rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
          No sections yet. Use &ldquo;+ Add section&rdquo; below.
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
                data-testid={`screen-section-row-${row.id}`}
                data-position={idx + 1}
                {...handlers}
                className="group flex flex-col gap-2 rounded-md border bg-background p-3 text-[13px] data-[dragging=true]:opacity-50 data-[drag-over=true]:border-foreground/40 data-[drag-over=true]:ring-1 data-[drag-over=true]:ring-foreground/20"
              >
                <div className="flex items-center gap-2">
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
                  <Link
                    href={`/design-system/inspector/${row.section.slug}`}
                    className="flex-1 truncate font-medium hover:underline"
                  >
                    {row.section.name}{" "}
                    <span className="text-muted-foreground">
                      ({row.section.slug})
                    </span>
                  </Link>
                  <JunctionReorderArrows
                    id={row.id}
                    itemName={row.section.name}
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
                    aria-label="Remove section from screen"
                    data-testid={`delete-${row.id}`}
                    className="rounded p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                  >
                    <Trash2 className="size-4" />
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor={`slot-${row.id}`}
                      className="text-[11px] uppercase tracking-wider text-muted-foreground"
                    >
                      Slot / shell area
                    </label>
                    <select
                      id={`slot-${row.id}`}
                      data-testid={`slot-${row.id}`}
                      defaultValue={row.slot_name ?? ""}
                      onChange={(e) =>
                        patchSlot(row.id, e.target.value || null)
                      }
                      className="h-7 rounded-md border border-input bg-background px-2 text-[12px]"
                    >
                      <option value="">(none)</option>
                      {SHELL_AREAS.map((area) => (
                        <option key={area} value={area}>
                          {area}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor={`position-${row.id}`}
                      className="text-[11px] uppercase tracking-wider text-muted-foreground"
                    >
                      Position
                    </label>
                    <Input
                      id={`position-${row.id}`}
                      data-testid={`position-${row.id}`}
                      value={String(idx + 1)}
                      readOnly
                      className="h-7 text-[12px]"
                    />
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <AddSectionPicker onPick={handleAdd} />

      <PropsOverrideDialog
        open={propsDialogFor !== null}
        title={
          propsDialogRow
            ? `Override props for ${propsDialogRow.section.slug}`
            : "Edit props override"
        }
        value={propsDialogRow?.props_override ?? null}
        onCancel={() => setPropsDialogFor(null)}
        onSave={async (next) => {
          if (!propsDialogRow) return;
          await patchScreenSection(propsDialogRow.id, { props_override: next });
          showToast("Props override saved", "success");
          setPropsDialogFor(null);
          await onMutated?.();
        }}
      />
    </section>
  );
}
