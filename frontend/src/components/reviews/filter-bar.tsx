"use client";

/**
 * Token filter bar: committed filters render as removable chips, free text
 * stays in the input, and a typeahead offers `field:value` templates and
 * known values. Grammar and suggestions live in `lib/reviews/filters.ts`.
 */
import { useId, useMemo, useState, type RefObject } from "react";
import { Search, X } from "lucide-react";

import { cn } from "@/lib/utils";
import {
  addToken,
  filterSuggestions,
  parseFilterQuery,
  parseToken,
  splitQuery,
  tokenLabel,
  type FilterSuggestion,
  type FilterToken,
  type InboxState,
} from "@/lib/reviews/filters";

const FIELD_PREFIX = /^(author|repo|state|severity|confidence)(>=|<=|:|>|<)/i;

/** Free text of a draft: every word that is not a (partial) filter token. */
export function draftText(draft: string): string {
  return splitQuery(draft)
    .filter((w) => !FIELD_PREFIX.test(w))
    .join(" ");
}

export function FilterBar({
  tokens,
  onTokensChange,
  draft,
  onDraftChange,
  known,
  inputRef,
  placeholder = "Filter pull requests",
}: {
  tokens: FilterToken[];
  /** New tokens, plus the state a typed `state:` token set (applied in the same write). */
  onTokensChange: (tokens: FilterToken[], state?: InboxState) => void;
  draft: string;
  onDraftChange: (draft: string) => void;
  known: { authors: string[]; repos: string[] };
  inputRef?: RefObject<HTMLInputElement | null>;
  placeholder?: string;
}) {
  const listId = useId();
  const [focused, setFocused] = useState(false);
  const [highlight, setHighlight] = useState(0);

  const words = draft.endsWith(" ") ? [] : splitQuery(draft);
  const current = words.length > 0 ? words[words.length - 1] : "";
  const suggestions = useMemo(
    () => (focused ? filterSuggestions(current, known) : []),
    [focused, current, known]
  );
  const open = focused && suggestions.length > 0;
  const active = Math.min(highlight, Math.max(0, suggestions.length - 1));

  const commit = (newTokens: FilterToken[], rest: string) => {
    let next = tokens;
    let state: InboxState | undefined;
    for (const t of newTokens) {
      if (t.field === "state") state = t.value as InboxState;
      else next = addToken(next, t);
    }
    if (next !== tokens || state !== undefined) onTokensChange(next, state);
    onDraftChange(rest);
    setHighlight(0);
  };

  const replaceCurrent = (text: string) => {
    const head = draft.slice(0, draft.length - current.length);
    return `${head}${text}`;
  };

  const apply = (s: FilterSuggestion) => {
    if (s.complete) {
      const token = parseToken(s.insert);
      const rest = replaceCurrent("").trimEnd();
      if (token) commit([token], rest ? `${rest} ` : "");
      return;
    }
    onDraftChange(replaceCurrent(s.insert));
    setHighlight(0);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" && open) {
      e.preventDefault();
      setHighlight((h) => (h + 1) % suggestions.length);
    } else if (e.key === "ArrowUp" && open) {
      e.preventDefault();
      setHighlight((h) => (h - 1 + suggestions.length) % suggestions.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      // An unfinished word takes the highlighted template or value; a
      // finished one commits every token in the draft.
      if (open && current && !parseToken(current) && suggestions[active]) {
        apply(suggestions[active]);
        return;
      }
      const parsed = parseFilterQuery(draft);
      commit(parsed.tokens, parsed.text);
    } else if (e.key === " " && current) {
      const token = parseToken(current);
      if (token) {
        e.preventDefault();
        const rest = replaceCurrent("").trimEnd();
        commit([token], rest ? `${rest} ` : "");
      }
    } else if (e.key === "Backspace" && draft === "" && tokens.length > 0) {
      onTokensChange(tokens.slice(0, -1));
    } else if (e.key === "Escape") {
      (e.target as HTMLInputElement).blur();
    }
  };

  return (
    <div className="relative min-w-0 flex-1">
      <div
        className={cn(
          "flex h-9 min-w-0 flex-nowrap items-center gap-1.5 rounded-md border border-foreground/70 bg-bg-field-area px-2",
          "focus-within:ring-1 focus-within:ring-ring"
        )}
        onMouseDown={(e) => {
          if (e.target === e.currentTarget) {
            e.preventDefault();
            inputRef?.current?.focus();
          }
        }}
      >
        <Search className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        {tokens.map((t, i) => {
          const label = tokenLabel(t);
          return (
            <span
              key={`${t.field}${t.op}${t.value}`}
              className="inline-flex items-center gap-1 rounded border bg-muted px-1.5 py-0.5 text-xs"
              data-testid="review-filter-chip"
            >
              <span className="text-muted-foreground">
                {label.field} {label.op}
              </span>
              <span className="font-mono">{label.value}</span>
              <button
                type="button"
                className="rounded text-muted-foreground hover:text-foreground focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
                aria-label={`Remove filter ${label.field} ${label.op} ${label.value}`}
                onClick={() => onTokensChange(tokens.filter((_, j) => j !== i))}
              >
                <X className="size-3" aria-hidden />
              </button>
            </span>
          );
        })}
        <input
          ref={inputRef}
          value={draft}
          onChange={(e) => {
            onDraftChange(e.target.value);
            setHighlight(0);
          }}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onKeyDown={onKeyDown}
          placeholder={tokens.length ? "Add more filters" : placeholder}
          aria-label="Filter pull requests"
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open ? `${listId}-${active}` : undefined}
          data-testid="review-filter-input"
          className="h-7 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
        />
      </div>
      {open ? (
        <ul
          id={listId}
          role="listbox"
          className="absolute top-full right-0 left-0 z-20 mt-1 max-h-72 overflow-y-auto rounded-md border bg-popover p-1 text-popover-foreground shadow-md"
          data-testid="review-filter-suggestions"
        >
          {suggestions.map((s, i) => (
            <li
              key={s.insert}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => {
                e.preventDefault();
                apply(s);
              }}
              onMouseEnter={() => setHighlight(i)}
              className={cn(
                "flex cursor-pointer items-center justify-between gap-4 rounded px-2 py-1.5 text-sm",
                i === active && "bg-bg-hover"
              )}
            >
              <span className="font-mono text-xs">{s.label}</span>
              {s.hint ? (
                <span className="truncate font-mono text-xs text-muted-foreground">{s.hint}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
