"use client";

import { useCallback, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

interface IconFields {
  name: string;
  sourceUrl: string;
}

function pickIcon(v: Record<string, unknown>): IconFields {
  return {
    name: typeof v.name === "string" ? v.name : "",
    sourceUrl:
      typeof v.source_url === "string"
        ? v.source_url
        : typeof v.fallback_url === "string"
          ? v.fallback_url
          : "",
  };
}

export function TokenCardIcon({ token, onMutate }: Props) {
  const initial = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  const [fields, setFields] = useState<IconFields>(() => pickIcon(initial));
  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setFields(pickIcon((token.value ?? {}) as Record<string, unknown>));
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const commit = useCallback(async () => {
    const before = pickIcon(initial);
    if (before.name === fields.name && before.sourceUrl === fields.sourceUrl) {
      return;
    }
    const next: Record<string, unknown> = { ...initial };
    next.name = fields.name;
    if (fields.sourceUrl) {
      next.source_url = fields.sourceUrl;
    } else {
      delete next.source_url;
    }
    await save(next);
  }, [fields, initial, save]);

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div className="flex h-16 items-center justify-center rounded-md border bg-muted/20">
          {fields.sourceUrl ? (
            // eslint-disable-next-line @next/next/no-img-element -- arbitrary external CDN.
            <img
              src={fields.sourceUrl}
              alt={fields.name || "icon"}
              className="h-8 w-8 object-contain"
              onError={(e) => {
                (e.target as HTMLImageElement).style.display = "none";
              }}
            />
          ) : (
            <span className="text-xs text-muted-foreground">no source</span>
          )}
        </div>
        <div className="flex flex-col gap-1">
          <label
            htmlFor={`name-${token.id}`}
            className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
          >
            Icon name
          </label>
          <Input
            id={`name-${token.id}`}
            type="text"
            value={fields.name}
            onChange={(e) => setFields((f) => ({ ...f, name: e.target.value }))}
            onBlur={commit}
            spellCheck={false}
            className="h-11 font-mono text-base sm:h-7 sm:text-xs"
          />
        </div>
        <div className="flex flex-col gap-1">
          <label
            htmlFor={`src-${token.id}`}
            className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
          >
            Source URL
          </label>
          <Input
            id={`src-${token.id}`}
            type="text"
            value={fields.sourceUrl}
            onChange={(e) => setFields((f) => ({ ...f, sourceUrl: e.target.value }))}
            onBlur={commit}
            spellCheck={false}
            className="h-11 font-mono text-base sm:h-7 sm:text-xs"
          />
        </div>
        {saving ? (
          <span className="text-[10px] text-muted-foreground">Saving…</span>
        ) : null}
        {writeError ? (
          <div
            role="alert"
            className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1 text-[11px] text-rose-600"
          >
            {writeError}
          </div>
        ) : null}
      </div>
    </TokenCardShell>
  );
}
