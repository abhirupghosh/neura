/**
 * Token-aware border-radius picker for the Props panel (Phase 13).
 *
 * Reads radius tokens via ``useTokensByFamily("radius")`` and renders
 * preview boxes with the resolved value applied as ``border-radius``.
 * Custom escape hatch accepts any CSS-valid radius string and stores
 * it verbatim.
 */
"use client";

import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useTokensByFamily } from "@/lib/design-system/hooks";
import type { Token } from "@/lib/design-system/types";

import { TokenPickerShell } from "./picker-shell";

interface TokenRadiusPickerProps {
  value: unknown;
  onChange: (value: unknown) => void;
  placeholder?: string;
}

function resolveRadiusValue(token: Token): string {
  const raw = token.value as unknown;
  if (typeof raw === "string") return raw;
  if (typeof raw === "number") return `${raw}px`;
  if (raw && typeof raw === "object") {
    const candidate =
      (raw as { value?: unknown }).value ??
      (raw as { radius?: unknown }).radius ??
      null;
    if (typeof candidate === "string") return candidate;
    if (typeof candidate === "number") return `${candidate}px`;
  }
  return "0";
}

function tokenGroup(name: string): string {
  const idx = name.search(/[-./]/);
  return idx === -1 ? name : name.slice(0, idx);
}

export function TokenRadiusPicker({
  value,
  onChange,
  placeholder = "Pick a radius token",
}: TokenRadiusPickerProps) {
  const { data: tokens, isLoading } = useTokensByFamily("radius");
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [customValue, setCustomValue] = useState("");

  const grouped = useMemo(() => {
    const all = tokens ?? [];
    const filtered = query
      ? all.filter((t) => t.name.toLowerCase().includes(query.toLowerCase()))
      : all;
    const map = new Map<string, Token[]>();
    for (const tok of filtered) {
      const group = tokenGroup(tok.name);
      if (!map.has(group)) map.set(group, []);
      map.get(group)!.push(tok);
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [tokens, query]);

  const displayLabel =
    typeof value === "string" && value.length > 0
      ? value
      : typeof value === "number"
        ? String(value)
        : placeholder;

  const trigger = (
    <button
      type="button"
      onClick={() => setOpen((prev) => !prev)}
      className="flex h-11 w-full items-center gap-2 rounded-md border border-input bg-background px-2 text-base sm:h-8 sm:text-xs"
      data-testid="token-radius-picker-trigger"
    >
      <span className="flex-1 truncate text-left font-mono">
        {displayLabel}
      </span>
      <ChevronDown className="size-3.5 opacity-60" />
    </button>
  );

  const body = (
    <>
      <input
        type="search"
        aria-label="Search radius tokens"
        placeholder="Search radius tokens…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        className="mb-2 h-11 w-full rounded-md border border-input bg-background px-2 text-base sm:h-7 sm:text-xs"
        data-testid="token-radius-picker-search"
      />

      <div className="max-h-[60vh] space-y-2 overflow-y-auto sm:max-h-60">
            {isLoading ? (
              <div className="text-[11px] text-muted-foreground">
                Loading tokens…
              </div>
            ) : grouped.length === 0 ? (
              <div className="text-[11px] text-muted-foreground">
                No radius tokens match.
              </div>
            ) : (
              grouped.map(([group, items]) => (
                <div key={group} data-testid={`token-radius-group-${group}`}>
                  <div className="mb-1 text-[10px] uppercase tracking-wider text-muted-foreground">
                    {group}
                  </div>
                  <div className="grid grid-cols-2 gap-1">
                    {items.map((tok) => {
                      const resolved = resolveRadiusValue(tok);
                      return (
                        <button
                          key={tok.id}
                          type="button"
                          onClick={() => {
                            onChange(tok.name);
                            setOpen(false);
                          }}
                          className="flex min-h-11 items-center gap-1.5 rounded border border-input bg-background px-1.5 py-1 hover:bg-accent sm:min-h-0"
                          data-testid={`token-radius-row-${tok.name}`}
                          title={`${tok.name} — ${resolved}`}
                        >
                          <span
                            aria-hidden
                            className="inline-block size-5 border border-input bg-primary/30"
                            style={{ borderRadius: resolved }}
                          />
                          <span className="flex-1 truncate text-left font-mono text-[10px]">
                            {tok.name}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))
            )}
          </div>

      <div className="mt-2 flex items-center gap-1.5 border-t pt-2">
        <input
          type="text"
          aria-label="Custom radius value"
          placeholder="e.g. 4px, 50%"
          value={customValue}
          onChange={(e) => setCustomValue(e.target.value)}
          className="h-11 flex-1 rounded-md border border-input bg-background px-2 text-base font-mono sm:h-7 sm:text-xs"
          data-testid="token-radius-picker-custom"
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            if (customValue.trim()) {
              onChange(customValue.trim());
              setOpen(false);
              setCustomValue("");
            }
          }}
        >
          Use
        </Button>
      </div>
    </>
  );

  return (
    <div data-testid="token-radius-picker">
      <TokenPickerShell
        open={open}
        onOpenChange={setOpen}
        trigger={trigger}
        body={body}
        title="Pick a radius token"
        popoverWidthClass="w-64"
        popoverTestId="token-radius-picker-popover"
      />
    </div>
  );
}
