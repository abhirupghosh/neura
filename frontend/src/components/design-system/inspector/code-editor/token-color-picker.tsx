/**
 * Token-aware color picker for the Props panel (Phase 7).
 *
 * Reads the live design-system tokens via ``useTokensByFamily("color")``
 * — the same hook that backs the Tokens lens — and renders a popover of
 * filterable swatches. Each swatch shows the token name + resolved CSS
 * value (best-effort; tokens are JSON so the value may be either a
 * primitive or a ``{value: "#hex"}``-style record).
 *
 * Includes a free-text escape hatch so a designer can paste any
 * ``#hex``/``rgb()`` string when the design system doesn't yet have a
 * token for the shade they want.
 */
"use client";

import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useTokensByFamily } from "@/lib/design-system/hooks";
import type { Token } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

interface TokenColorPickerProps {
  value: string | undefined | null;
  onChange: (value: string) => void;
  /** Visible label inside the trigger button. */
  label?: string;
}

function tokenColorValue(token: Token): string {
  const raw = token.value as unknown;
  if (typeof raw === "string") return raw;
  if (raw && typeof raw === "object") {
    const candidate =
      (raw as { value?: unknown }).value ??
      (raw as { hex?: unknown }).hex ??
      (raw as { color?: unknown }).color ??
      null;
    if (typeof candidate === "string") return candidate;
  }
  return "";
}

function tokenGroup(name: string): string {
  // Split on first ``-`` / ``.`` / ``/`` so we get a sensible top-level
  // family heading like ``primary`` from ``primary-500``.
  const idx = name.search(/[-./]/);
  return idx === -1 ? name : name.slice(0, idx);
}

export function TokenColorPicker({
  value,
  onChange,
  label = "Pick a color",
}: TokenColorPickerProps) {
  const { data: tokens, isLoading } = useTokensByFamily("color");
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [customValue, setCustomValue] = useState("");

  const grouped = useMemo(() => {
    const all = tokens ?? [];
    const filtered = query
      ? all.filter((t) =>
          t.name.toLowerCase().includes(query.toLowerCase()),
        )
      : all;
    const map = new Map<string, Token[]>();
    for (const tok of filtered) {
      const group = tokenGroup(tok.name);
      if (!map.has(group)) map.set(group, []);
      map.get(group)!.push(tok);
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [tokens, query]);

  return (
    <div className="relative" data-testid="token-color-picker">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className="flex h-8 w-full items-center gap-2 rounded-md border border-input bg-background px-2 text-xs"
        data-testid="token-color-picker-trigger"
      >
        <span
          aria-hidden
          className="inline-block size-4 rounded border border-input"
          style={{ background: value || "transparent" }}
        />
        <span className="flex-1 truncate text-left font-mono">
          {value || label}
        </span>
        <ChevronDown className="size-3.5 opacity-60" />
      </button>

      {open ? (
        <div
          className="absolute left-0 top-9 z-20 w-64 rounded-md border bg-popover p-2 shadow-md"
          data-testid="token-color-picker-popover"
        >
          <input
            type="search"
            aria-label="Search color tokens"
            placeholder="Search color tokens…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="mb-2 h-7 w-full rounded-md border border-input bg-background px-2 text-xs"
            data-testid="token-color-picker-search"
          />

          <div className="max-h-60 space-y-2 overflow-y-auto">
            {isLoading ? (
              <div className="text-[11px] text-muted-foreground">
                Loading tokens…
              </div>
            ) : grouped.length === 0 ? (
              <div className="text-[11px] text-muted-foreground">
                No color tokens match.
              </div>
            ) : (
              grouped.map(([group, items]) => (
                <div
                  key={group}
                  data-testid={`token-color-group-${group}`}
                >
                  <div className="mb-1 text-[10px] uppercase tracking-wider text-muted-foreground">
                    {group}
                  </div>
                  <div className="grid grid-cols-2 gap-1">
                    {items.map((tok) => {
                      const colorValue = tokenColorValue(tok);
                      return (
                        <button
                          key={tok.id}
                          type="button"
                          onClick={() => {
                            onChange(colorValue || tok.name);
                            setOpen(false);
                          }}
                          className={cn(
                            "flex items-center gap-1.5 rounded border border-input bg-background px-1.5 py-1 text-[10px] hover:bg-accent",
                          )}
                          data-testid={`token-color-swatch-${tok.name}`}
                          title={`${tok.name} — ${colorValue}`}
                        >
                          <span
                            aria-hidden
                            className="inline-block size-3 rounded border border-input"
                            style={{ background: colorValue || "transparent" }}
                          />
                          <span className="truncate font-mono">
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
              aria-label="Custom color value"
              placeholder="#hex or rgb()"
              value={customValue}
              onChange={(e) => setCustomValue(e.target.value)}
              className="h-7 flex-1 rounded-md border border-input bg-background px-2 text-xs font-mono"
              data-testid="token-color-picker-custom"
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
        </div>
      ) : null}
    </div>
  );
}
