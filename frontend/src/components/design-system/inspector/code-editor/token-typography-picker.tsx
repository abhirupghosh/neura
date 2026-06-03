/**
 * Token-aware typography picker for the Props panel (Phase 13).
 *
 * Reads typography tokens via ``useTokensByFamily("typography")`` and
 * renders a popover of live "Aa Quick brown fox" preview rows, each
 * styled with the token's ``fontFamily``/``fontSize``/``fontWeight``/
 * ``lineHeight``. Falls back to a free-text escape hatch for callers
 * who need a custom CSS shorthand or a value the system doesn't yet
 * have a token for.
 *
 * Stores the **token name** (e.g. ``heading-1``) on ``onChange`` so the
 * compiled JSX stays portable and tokenised; the custom escape hatch
 * stores the raw string the user typed.
 */
"use client";

import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useTokensByFamily } from "@/lib/design-system/hooks";
import type { Token } from "@/lib/design-system/types";

import { TokenPickerShell } from "./picker-shell";

interface TokenTypographyPickerProps {
  value: unknown;
  onChange: (value: unknown) => void;
  placeholder?: string;
}

interface ResolvedTypography {
  fontFamily?: string;
  fontSize?: string;
  fontWeight?: string | number;
  lineHeight?: string | number;
  letterSpacing?: string;
}

function resolveTypography(token: Token): ResolvedTypography {
  const raw = token.value as unknown;
  if (!raw || typeof raw !== "object") return {};
  const inner =
    (raw as { value?: unknown }).value &&
    typeof (raw as { value?: unknown }).value === "object"
      ? ((raw as { value?: unknown }).value as Record<string, unknown>)
      : (raw as Record<string, unknown>);
  const out: ResolvedTypography = {};
  if (typeof inner.fontFamily === "string") out.fontFamily = inner.fontFamily;
  if (typeof inner.fontSize === "string") out.fontSize = inner.fontSize;
  if (
    typeof inner.fontWeight === "string" ||
    typeof inner.fontWeight === "number"
  ) {
    out.fontWeight = inner.fontWeight;
  }
  if (
    typeof inner.lineHeight === "string" ||
    typeof inner.lineHeight === "number"
  ) {
    out.lineHeight = inner.lineHeight;
  }
  if (typeof inner.letterSpacing === "string") {
    out.letterSpacing = inner.letterSpacing;
  }
  return out;
}

function tokenGroup(name: string): string {
  const idx = name.search(/[-./]/);
  return idx === -1 ? name : name.slice(0, idx);
}

export function TokenTypographyPicker({
  value,
  onChange,
  placeholder = "Pick a typography token",
}: TokenTypographyPickerProps) {
  const { data: tokens, isLoading } = useTokensByFamily("typography");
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
    typeof value === "string" && value.length > 0 ? value : placeholder;

  const trigger = (
    <button
      type="button"
      onClick={() => setOpen((prev) => !prev)}
      // Phase 17: ``h-11`` on phone for the tap floor + ``text-base``
      // to dodge iOS zoom-on-focus; reverts to ``h-8`` on ``md+``.
      className="flex h-11 w-full items-center gap-2 rounded-md border border-input bg-background px-2 text-base sm:h-8 sm:text-xs"
      data-testid="token-typography-picker-trigger"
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
        aria-label="Search typography tokens"
        placeholder="Search typography tokens…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        className="mb-2 h-11 w-full rounded-md border border-input bg-background px-2 text-base sm:h-7 sm:text-xs"
        data-testid="token-typography-picker-search"
      />

      <div className="max-h-[60vh] space-y-2 overflow-y-auto sm:max-h-72">
        {isLoading ? (
          <div className="text-[11px] text-muted-foreground">
            Loading tokens…
          </div>
        ) : grouped.length === 0 ? (
          <div className="text-[11px] text-muted-foreground">
            No typography tokens match.
          </div>
        ) : (
          grouped.map(([group, items]) => (
            <div
              key={group}
              data-testid={`token-typography-group-${group}`}
            >
              <div className="mb-1 text-[10px] uppercase tracking-wider text-muted-foreground">
                {group}
              </div>
              <div className="flex flex-col gap-1">
                {items.map((tok) => {
                  const style = resolveTypography(tok);
                  return (
                    <button
                      key={tok.id}
                      type="button"
                      onClick={() => {
                        onChange(tok.name);
                        setOpen(false);
                      }}
                      // Phase 17: ``min-h-11`` so each row is tappable.
                      className="flex min-h-11 flex-col items-start gap-0.5 rounded border border-input bg-background px-2 py-1.5 text-left hover:bg-accent sm:min-h-0"
                      data-testid={`token-typography-row-${tok.name}`}
                      title={tok.name}
                    >
                      <span
                        className="block truncate"
                        style={{
                          fontFamily: style.fontFamily,
                          fontSize: style.fontSize,
                          fontWeight: style.fontWeight,
                          lineHeight: style.lineHeight,
                          letterSpacing: style.letterSpacing,
                        }}
                      >
                        Aa Quick brown fox
                      </span>
                      <span className="text-[10px] font-mono text-muted-foreground">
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
          aria-label="Custom typography value"
          placeholder="custom CSS shorthand or token name"
          value={customValue}
          onChange={(e) => setCustomValue(e.target.value)}
          className="h-11 flex-1 rounded-md border border-input bg-background px-2 text-base font-mono sm:h-7 sm:text-xs"
          data-testid="token-typography-picker-custom"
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
    <div data-testid="token-typography-picker">
      <TokenPickerShell
        open={open}
        onOpenChange={setOpen}
        trigger={trigger}
        body={body}
        title="Pick a typography token"
        popoverTestId="token-typography-picker-popover"
      />
    </div>
  );
}
