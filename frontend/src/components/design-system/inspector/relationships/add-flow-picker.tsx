/**
 * Searchable picker for adding a child flow to a parent flow. Excludes
 * the parent itself (no self-nesting).
 */
"use client";

import { ChevronDown, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import { useFlows } from "@/lib/design-system/hooks";
import type { Flow } from "@/lib/design-system/types";

interface AddFlowPickerProps {
  onPick: (flowSlug: string) => Promise<void> | void;
  excludeSlugs?: ReadonlyArray<string>;
}

export function AddFlowPicker({ onPick, excludeSlugs }: AddFlowPickerProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const { data, isLoading, error } = useFlows();

  const filtered = useMemo<Flow[]>(() => {
    const list = data ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (f) =>
        f.slug.toLowerCase().includes(q) ||
        f.name.toLowerCase().includes(q) ||
        (f.user_persona ?? "").toLowerCase().includes(q),
    );
  }, [data, search]);

  const grouped = useMemo<Record<string, Flow[]>>(() => {
    const out: Record<string, Flow[]> = {};
    for (const f of filtered) {
      const key = f.feature_area ?? "any";
      (out[key] ??= []).push(f);
    }
    return out;
  }, [filtered]);

  const groupKeys = Object.keys(grouped).sort();
  const excluded = new Set(excludeSlugs ?? []);

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        data-testid="add-flow-trigger"
        className="inline-flex items-center gap-1 self-start rounded-md border bg-background px-3 py-1.5 text-[12px] hover:bg-muted/40"
      >
        <Plus className="h-3.5 w-3.5" />
        Add child flow
      </button>
    );
  }

  return (
    <div
      className="flex flex-col gap-2 rounded-md border bg-background p-3"
      data-testid="add-flow-picker"
    >
      <div className="flex items-center gap-2">
        <Search className="h-3.5 w-3.5 text-muted-foreground" />
        <Input
          autoFocus
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search flows…"
          className="h-7 flex-1 text-[12px]"
          data-testid="add-flow-search"
        />
        <button
          type="button"
          aria-label="Close picker"
          onClick={() => {
            setOpen(false);
            setSearch("");
          }}
          className="rounded p-1 text-muted-foreground hover:bg-muted/40 hover:text-foreground"
        >
          <ChevronDown className="h-3.5 w-3.5" />
        </button>
      </div>

      {error ? (
        <p className="text-xs text-destructive">
          Couldn&apos;t load flows: {(error as Error).message}
        </p>
      ) : isLoading ? (
        <p className="text-xs text-muted-foreground">Loading flows…</p>
      ) : groupKeys.length === 0 ? (
        <p className="text-xs text-muted-foreground italic">No matches.</p>
      ) : (
        <ul
          className="flex max-h-72 flex-col gap-2 overflow-y-auto"
          data-testid="add-flow-results"
        >
          {groupKeys.map((area) => (
            <li key={area} className="flex flex-col gap-1">
              <h4 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                {area}
              </h4>
              <ul className="flex flex-col">
                {grouped[area].map((f) => {
                  const isExcluded = excluded.has(f.slug);
                  return (
                    <li key={f.id}>
                      <button
                        type="button"
                        disabled={isExcluded}
                        onClick={async () => {
                          await onPick(f.slug);
                          setOpen(false);
                          setSearch("");
                        }}
                        data-testid={`add-flow-pick-${f.slug}`}
                        className="flex w-full items-center justify-between gap-2 rounded px-2 py-1 text-left text-[12px] hover:bg-muted/40 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <span className="truncate font-medium">{f.name}</span>
                        <span className="truncate font-mono text-[11px] text-muted-foreground">
                          {f.slug}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
