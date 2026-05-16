"use client";

/**
 * Fallback editor for tokens whose `value` shape doesn't match the
 * family's expected schema, plus a shared catch-all the registry can
 * fall through to. Renders a JSON textarea — invalid JSON blocks the
 * save and surfaces the parser error inline.
 */

import { useCallback, useState } from "react";

import { Textarea } from "@/components/ui/textarea";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

export function TokenCardGeneric({ token, onMutate }: Props) {
  const initial = (token.value ?? {}) as Record<string, unknown>;
  const [text, setText] = useState<string>(() => JSON.stringify(initial, null, 2));
  const [parseError, setParseError] = useState<string | null>(null);
  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setText(JSON.stringify(token.value ?? {}, null, 2));
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const commit = useCallback(async () => {
    try {
      const parsed = JSON.parse(text);
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        setParseError("Value must be a JSON object.");
        return;
      }
      setParseError(null);
      if (JSON.stringify(parsed) === JSON.stringify(token.value ?? {})) return;
      await save(parsed as Record<string, unknown>);
    } catch (err) {
      setParseError(err instanceof Error ? err.message : "Invalid JSON");
    }
  }, [text, save, token.value]);

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-2">
        <label
          htmlFor={`json-${token.id}`}
          className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
        >
          Raw JSON value
        </label>
        <Textarea
          id={`json-${token.id}`}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          rows={6}
          spellCheck={false}
          className="font-mono text-[11px]"
        />
        {parseError ? (
          <div
            role="alert"
            className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1 text-[11px] text-rose-600"
          >
            {parseError}
          </div>
        ) : null}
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
