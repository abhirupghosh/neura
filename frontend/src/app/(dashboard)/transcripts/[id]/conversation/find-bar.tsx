"use client";

import { useEffect, useRef, useState, type Ref } from "react";
import { ChevronDown, ChevronUp, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { SearchField } from "@/components/ui/search-field";
import type { TelemetryTextSpeaker } from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import { useSessionFindHits } from "./use-session-find";

export type FindScope = "all" | "you" | "assistant";

/**
 * You is the reader's own prompts only. `parent_agent` briefs stay in All
 * and in the transcript; they are not part of this scope.
 */
const SCOPE_SPEAKERS: Record<FindScope, TelemetryTextSpeaker[] | undefined> = {
  all: undefined,
  you: ["human"],
  assistant: ["assistant"],
};

const SCOPE_LABEL: Record<FindScope, string> = {
  all: "Any",
  you: "You",
  assistant: "Assistant",
};

/**
 * Floating find bar. The transcript stays up; this steps through server hits
 * with the same jump the old hit list used, and the landed row keeps the
 * existing highlight. Close clears the query and returns the scope to All.
 */
export function FindBar({
  sessionId,
  query,
  debouncedQuery,
  onQueryChange,
  onJump,
  inputRef,
  className,
}: {
  sessionId: string | undefined;
  query: string;
  debouncedQuery: string;
  onQueryChange: (value: string) => void;
  onJump: (seq: number) => void;
  inputRef?: Ref<HTMLInputElement>;
  className?: string;
}) {
  const [scope, setScope] = useState<FindScope>("all");
  const [index, setIndex] = useState(0);
  const queryKey = `${debouncedQuery}|${scope}`;
  const [seenQuery, setSeenQuery] = useState(queryKey);
  if (seenQuery !== queryKey) {
    setSeenQuery(queryKey);
    setIndex(0);
  }

  const { hits, isLoading, error, timedOut } = useSessionFindHits(
    sessionId,
    debouncedQuery,
    SCOPE_SPEAKERS[scope],
  );

  const inSync = query.trim() === debouncedQuery;
  const ready = inSync && debouncedQuery.trim().length >= 2;
  const safeIndex = hits.length === 0 ? 0 : Math.min(index, hits.length - 1);
  const active = ready && hits.length > 0 ? hits[safeIndex] : null;

  const jumped = useRef<string | null>(null);
  useEffect(() => {
    if (!active) return;
    const key = `${debouncedQuery}|${scope}|${safeIndex}|${active.event_id}|${active.seq}`;
    if (jumped.current === key) return;
    jumped.current = key;
    onJump(active.seq);
  }, [active, debouncedQuery, onJump, safeIndex, scope]);

  function step(delta: number) {
    if (hits.length === 0) return;
    setIndex((current) => {
      const base = Math.min(current, hits.length - 1);
      return Math.max(0, Math.min(hits.length - 1, base + delta));
    });
  }

  function close() {
    setScope("all");
    onQueryChange("");
  }

  const count =
    !ready ? null : isLoading ? "…" : hits.length === 0 ? "0/0" : `${safeIndex + 1}/${hits.length}`;

  return (
    <div
      data-testid="transcripts-find-bar"
      className={cn(
        "pointer-events-auto flex w-full max-w-[72ch] flex-wrap items-center gap-1.5 rounded-md border border-foreground/70 bg-card px-2 py-1 shadow-md max-md:min-h-11 max-md:py-0",
        className,
      )}
    >
      <SearchField
        ref={inputRef}
        aria-label="Find in this session"
        placeholder="Find in this session"
        value={query}
        onValueChange={onQueryChange}
        data-testid="transcripts-conversation-search"
        className="min-w-0 w-full flex-1 max-md:h-11"
        type="search"
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            close();
            return;
          }
          if (event.key !== "Enter") return;
          event.preventDefault();
          step(event.shiftKey ? -1 : 1);
        }}
      />
      {query.trim() && count !== null ? (
        <span
          data-testid="transcripts-find-count"
          aria-live="polite"
          title={timedOut ? "Scanning stopped early" : undefined}
          className="font-mono text-xs text-muted-foreground"
        >
          {count}
        </span>
      ) : null}
      {query.trim() ? (
        <>
          <div role="group" aria-label="Find scope" className="flex items-center gap-0.5">
            {(Object.keys(SCOPE_LABEL) as FindScope[]).map((value) => (
              <Button
                key={value}
                type="button"
                size="xs"
                variant={scope === value ? "secondary" : "ghost"}
                aria-pressed={scope === value}
                data-testid={`transcripts-find-scope-${value}`}
                className="h-8 min-h-8"
                onClick={() => setScope(value)}
              >
                <span className="text-2xs">{SCOPE_LABEL[value]}</span>
              </Button>
            ))}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            aria-label="Previous match"
            disabled={!ready || hits.length === 0 || safeIndex <= 0}
            onClick={() => step(-1)}
          >
            <ChevronUp aria-hidden className="size-3.5" />
            <span className="text-2xs">Previous</span>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            aria-label="Next match"
            disabled={!ready || hits.length === 0 || safeIndex >= hits.length - 1}
            onClick={() => step(1)}
          >
            <ChevronDown aria-hidden className="size-3.5" />
            <span className="text-2xs">Next</span>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            aria-label="Close find"
            data-testid="transcripts-find-close"
            onClick={close}
          >
            <X aria-hidden className="size-3.5" />
            <span className="text-2xs">Clear</span>
          </Button>
        </>
      ) : null}
      {ready && error ? (
        <span data-testid="transcripts-find-error" className="text-xs text-destructive">
          {error.message}
        </span>
      ) : null}
    </div>
  );
}
