/**
 * Searchable picker for adding a section to a screen.
 *
 * Same shape as ``AddComponentPicker``, but pulls sections instead of
 * components and groups by ``shell_area``.
 */
"use client";

import { ChevronDown, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import { useSections } from "@/lib/design-system/hooks";
import type { Section } from "@/lib/design-system/types";

interface AddSectionPickerProps {
  onPick: (sectionSlug: string) => Promise<void> | void;
  excludeSlugs?: ReadonlyArray<string>;
}

export function AddSectionPicker({
  onPick,
  excludeSlugs,
}: AddSectionPickerProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const { data, isLoading, error } = useSections();

  const filtered = useMemo<Section[]>(() => {
    const list = data ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (s) =>
        s.slug.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        (s.shell_area ?? "").toLowerCase().includes(q),
    );
  }, [data, search]);

  const grouped = useMemo<Record<string, Section[]>>(() => {
    const out: Record<string, Section[]> = {};
    for (const s of filtered) {
      const key = s.shell_area ?? "unassigned";
      (out[key] ??= []).push(s);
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
        data-testid="add-section-trigger"
        className="inline-flex items-center gap-1 self-start rounded-md border bg-background px-3 py-1.5 text-[12px] hover:bg-muted/40"
      >
        <Plus className="h-3.5 w-3.5" />
        Add section
      </button>
    );
  }

  return (
    <div
      className="flex flex-col gap-2 rounded-md border bg-background p-3"
      data-testid="add-section-picker"
    >
      <div className="flex items-center gap-2">
        <Search className="h-3.5 w-3.5 text-muted-foreground" />
        <Input
          autoFocus
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search sections…"
          className="h-7 flex-1 text-[12px]"
          data-testid="add-section-search"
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
          Couldn&apos;t load sections: {(error as Error).message}
        </p>
      ) : isLoading ? (
        <p className="text-xs text-muted-foreground">Loading sections…</p>
      ) : groupKeys.length === 0 ? (
        <p className="text-xs text-muted-foreground italic">No matches.</p>
      ) : (
        <ul
          className="flex max-h-72 flex-col gap-2 overflow-y-auto"
          data-testid="add-section-results"
        >
          {groupKeys.map((area) => (
            <li key={area} className="flex flex-col gap-1">
              <h4 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                {area}
              </h4>
              <ul className="flex flex-col">
                {grouped[area].map((s) => {
                  const isExcluded = excluded.has(s.slug);
                  return (
                    <li key={s.id}>
                      <button
                        type="button"
                        disabled={isExcluded}
                        onClick={async () => {
                          await onPick(s.slug);
                          setOpen(false);
                          setSearch("");
                        }}
                        data-testid={`add-section-pick-${s.slug}`}
                        className="flex w-full items-center justify-between gap-2 rounded px-2 py-1 text-left text-[12px] hover:bg-muted/40 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <span className="truncate font-medium">{s.name}</span>
                        <span className="truncate font-mono text-[11px] text-muted-foreground">
                          {s.slug}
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
