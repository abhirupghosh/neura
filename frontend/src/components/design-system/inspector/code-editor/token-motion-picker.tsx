/**
 * Token-aware motion picker for the Props panel (Phase 13).
 *
 * Reads motion tokens via ``useTokensByFamily("motion")`` and renders
 * preview rows where a small square translates on hover using the
 * token's resolved ``duration`` + ``easing``. Custom escape hatch lets
 * the user paste a raw transition shorthand (``"200ms ease-out"``).
 */
"use client";

import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useTokensByFamily } from "@/lib/design-system/hooks";
import type { Token } from "@/lib/design-system/types";

import { TokenPickerShell } from "./picker-shell";

interface TokenMotionPickerProps {
  value: unknown;
  onChange: (value: unknown) => void;
  placeholder?: string;
}

interface ResolvedMotion {
  duration: string;
  easing: string;
}

function resolveMotion(token: Token): ResolvedMotion {
  const raw = token.value as unknown;
  let inner: Record<string, unknown> = {};
  if (raw && typeof raw === "object") {
    inner =
      (raw as { value?: unknown }).value &&
      typeof (raw as { value?: unknown }).value === "object"
        ? ((raw as { value?: unknown }).value as Record<string, unknown>)
        : (raw as Record<string, unknown>);
  } else if (typeof raw === "string") {
    return { duration: raw, easing: "linear" };
  }

  const durationRaw = inner.duration ?? inner.timing;
  let duration: string;
  if (typeof durationRaw === "number") duration = `${durationRaw}ms`;
  else if (typeof durationRaw === "string") duration = durationRaw;
  else duration = "200ms";

  const easingRaw = inner.easing ?? inner.timingFunction ?? inner.curve;
  const easing = typeof easingRaw === "string" ? easingRaw : "ease-out";

  return { duration, easing };
}

function tokenGroup(name: string): string {
  const idx = name.search(/[-./]/);
  return idx === -1 ? name : name.slice(0, idx);
}

export function TokenMotionPicker({
  value,
  onChange,
  placeholder = "Pick a motion token",
}: TokenMotionPickerProps) {
  const { data: tokens, isLoading } = useTokensByFamily("motion");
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
      className="flex h-11 w-full items-center gap-2 rounded-md border border-input bg-background px-2 text-base sm:h-8 sm:text-xs"
      data-testid="token-motion-picker-trigger"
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
        aria-label="Search motion tokens"
        placeholder="Search motion tokens…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        className="mb-2 h-11 w-full rounded-md border border-input bg-background px-2 text-base sm:h-7 sm:text-xs"
        data-testid="token-motion-picker-search"
      />

      <div className="max-h-[60vh] space-y-2 overflow-y-auto sm:max-h-72">
            {isLoading ? (
              <div className="text-[11px] text-muted-foreground">
                Loading tokens…
              </div>
            ) : grouped.length === 0 ? (
              <div className="text-[11px] text-muted-foreground">
                No motion tokens match.
              </div>
            ) : (
              grouped.map(([group, items]) => (
                <div key={group} data-testid={`token-motion-group-${group}`}>
                  <div className="mb-1 text-[10px] uppercase tracking-wider text-muted-foreground">
                    {group}
                  </div>
                  <div className="flex flex-col gap-1">
                    {items.map((tok) => {
                      const { duration, easing } = resolveMotion(tok);
                      return (
                        <button
                          key={tok.id}
                          type="button"
                          onClick={() => {
                            onChange(tok.name);
                            setOpen(false);
                          }}
                          className="group flex min-h-11 items-center gap-2 rounded border border-input bg-background px-2 py-1 hover:bg-accent sm:min-h-0"
                          data-testid={`token-motion-row-${tok.name}`}
                          title={`${tok.name} — ${duration} ${easing}`}
                        >
                          <span
                            aria-hidden
                            className="inline-block size-3 rounded-sm bg-primary transition-transform group-hover:translate-x-4"
                            style={{
                              transitionDuration: duration,
                              transitionTimingFunction: easing,
                            }}
                          />
                          <span className="flex-1 truncate text-left font-mono text-[10px]">
                            {tok.name}
                          </span>
                          <span className="font-mono text-[10px] text-muted-foreground">
                            {duration}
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
          aria-label="Custom motion value"
          placeholder="e.g. 200ms ease-out"
          value={customValue}
          onChange={(e) => setCustomValue(e.target.value)}
          className="h-11 flex-1 rounded-md border border-input bg-background px-2 text-base font-mono sm:h-7 sm:text-xs"
          data-testid="token-motion-picker-custom"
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
    <div data-testid="token-motion-picker">
      <TokenPickerShell
        open={open}
        onOpenChange={setOpen}
        trigger={trigger}
        body={body}
        title="Pick a motion token"
        popoverTestId="token-motion-picker-popover"
      />
    </div>
  );
}
