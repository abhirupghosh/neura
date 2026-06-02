/**
 * Inspector-flavoured resource-tab host.
 *
 * Wraps the `ResourceTabs` strip with a component-aware picker so the
 * "+" affordance opens a searchable list of every component without
 * leaving the keyboard. Mounted by `InspectorDetail` (and reusable
 * from the index when we add multi-resource browsing there).
 *
 * The picker is intentionally lightweight - no command palette
 * dependency, just an input + filtered ul. It auto-focuses on open
 * and routes selection through `useRouter().push` so the detail page
 * for that slug mounts, registers its tab, and activates it. The
 * existing tabs are de-duplicated by the store so re-opening an
 * already-open slug is a no-op except for activation.
 */
"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { CodeResourceTab } from "@/components/design-system/workbench/code-resource-tab";
import {
  ResourceTabs,
} from "@/components/design-system/workbench/resource-tabs";
import { StorybookResourceTab } from "@/components/design-system/workbench/storybook-resource-tab";
import { useComponents } from "@/lib/design-system/hooks";
import {
  useWorkbenchTabs,
  type OpenTab,
} from "@/lib/design-system/workbench-tabs";
import { cn } from "@/lib/utils";

const WORKSPACE = "inspector" as const;

export function InspectorResourceHost() {
  const [pickerOpen, setPickerOpen] = useState(false);

  return (
    <>
      <ResourceTabs
        workspaceId={WORKSPACE}
        onRequestOpen={() => setPickerOpen(true)}
      />
      {pickerOpen ? (
        <ComponentPickerDialog onClose={() => setPickerOpen(false)} />
      ) : null}
    </>
  );
}

/**
 * Render the body for the currently-active inspector resource tab.
 *
 * Returns `null` for kinds whose content lives at a dedicated page
 * route (e.g. `kind: "component"`, which the route owns and registers
   * itself). For host-owned kinds - `kind: "code"` (NEURA-544) and
   * `kind: "storybook"` (NEURA-547) - it returns the dedicated embedded
 * surface so the workbench feels like a real browser-tab experience.
 *
 * Callers wrap their normal layout in:
 *
 *   const override = useInspectorActiveResourceBody();
 *   return override ?? <DefaultSlugBoundLayout />;
 */
export function useInspectorActiveResourceBody(): ReactNode {
  const { tabs, activeKey } = useWorkbenchTabs(WORKSPACE);
  const active: OpenTab | null = useMemo(
    () => tabs.find((t) => t.key === activeKey) ?? null,
    [tabs, activeKey],
  );
  if (!active) return null;
  switch (active.kind) {
    case "code":
      return (
        <div
          className="flex min-h-0 flex-1 flex-col"
          data-testid={`resource-tab-body-${active.key}`}
        >
          <CodeResourceTab
            componentSlug={active.componentSlug}
            language={active.language}
          />
        </div>
      );
    case "storybook":
      return <StorybookResourceTab componentSlug={active.componentSlug} />;
    case "component":
    case "custom":
    case "flow":
    case "page":
    case "screen":
    case "section":
    case "sequence":
    case "token":
    default:
      return null;
  }
}

interface ComponentPickerDialogProps {
  onClose: () => void;
}

function ComponentPickerDialog({ onClose }: ComponentPickerDialogProps) {
  const router = useRouter();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const { data: components } = useComponents();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
    inputRef.current?.focus();
    return () => {
      if (dialog?.open) dialog.close();
    };
  }, []);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    const rows = components ?? [];
    if (!q) return rows.slice(0, 20);
    return rows
      .filter(
        (c) =>
          c.slug.toLowerCase().includes(q) ||
          c.name.toLowerCase().includes(q) ||
          (c.category ?? "").toLowerCase().includes(q),
      )
      .slice(0, 20);
  }, [components, query]);

  const [activeIndex, setActiveIndex] = useState(0);

  // Reset highlight when the query changes. Doing this in the change
  // handler (rather than a useEffect) keeps the React Compiler happy
  // and matches the pattern used by ProjectPicker elsewhere in the app.
  const handleQueryChange = (value: string) => {
    setQuery(value);
    setActiveIndex(0);
  };

  const selectAt = (idx: number) => {
    const target = matches[idx];
    if (!target) return;
    router.push(`/design-system/inspector/${target.slug}`);
    onClose();
  };

  return (
    <dialog
      ref={dialogRef}
      aria-label="Open another component"
      data-testid="inspector-component-picker"
      className="fixed inset-0 z-50 max-h-none max-w-none bg-transparent p-0 pt-[12vh] backdrop:bg-background/60 backdrop:backdrop-blur-sm"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <div
        className="mx-auto w-full max-w-md rounded-lg border bg-popover text-popover-foreground shadow-lg"
      >
        <div className="border-b px-3 py-2">
          <input
            ref={inputRef}
            aria-label="Search components"
            value={query}
            onChange={(e) => handleQueryChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIndex((i) => Math.min(i + 1, matches.length - 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIndex((i) => Math.max(i - 1, 0));
              } else if (e.key === "Enter") {
                e.preventDefault();
                selectAt(activeIndex);
              }
            }}
            placeholder="Search components…"
            className="w-full bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          />
        </div>
        <div aria-label="Components" className="max-h-72 overflow-y-auto py-1">
          {matches.length === 0 ? (
            <p className="px-3 py-2 text-xs text-muted-foreground">
              No components match.
            </p>
          ) : null}
          {matches.map((c, idx) => {
            const active = idx === activeIndex;
            return (
              <button
                key={c.slug}
                type="button"
                data-testid={`picker-option-${c.slug}`}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => selectAt(idx)}
                className={cn(
                  "flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-1.5 text-left text-sm",
                  active ? "bg-accent text-accent-foreground" : "text-foreground",
                )}
              >
                <span className="truncate font-medium">{c.name}</span>
                <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                  {c.slug}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </dialog>
  );
}
