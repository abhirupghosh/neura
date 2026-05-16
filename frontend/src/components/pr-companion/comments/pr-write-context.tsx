"use client";

/**
 * Phase 7b write-side context for the PR Companion.
 *
 * Hoisted at the top of <PrDiffView> so every inline thread, gutter
 * "+ add comment" button, and the conversation composer share:
 *
 *   - identity coordinates (owner / repo / number) for POSTs
 *   - SWR cache keys so optimistic inserts mutate the same buckets the
 *     readers (Phase 5/6) subscribed to
 *   - a tiny toast bus (see `pr-toast.tsx`) for write-side feedback
 *
 * Keeping this state in context — instead of passing 4-5 props down four
 * components — avoids the temptation for child components to drift away
 * from the canonical SWR keys defined in pr-diff-view.tsx /
 * pr-conversation-panel.tsx.
 *
 * The provider does NOT own the toast surface; it just exposes a `notify`
 * function that the diff/conversation pages provide. Each surface can
 * choose where it wants the toast to render. The default no-op fallback
 * logs to console so stray uses outside a provider don't crash.
 */

import { createContext, useContext, useMemo } from "react";
import type { ReactNode } from "react";

import type {
  PRCommentsResponse,
  PRConversationComment,
  PRInlineComment,
} from "@/lib/api/pr-diff";

export type PRWriteToastTone = "info" | "success" | "warning" | "error";

export interface PRWriteToast {
  message: string;
  tone: PRWriteToastTone;
}

export interface PRWriteContextValue {
  owner: string;
  repo: string;
  number: number;
  /**
   * SWR key for the merged comments response. Mirrors the key passed to
   * `useSWR` in `pr-diff-view.tsx` and `pr-conversation-panel.tsx` so
   * optimistic inserts hit the right cache entry on both readers.
   */
  commentsKey: readonly [string, string, string, number];
  /**
   * Apply a mutator function to the cached comments response. Implemented
   * by the provider on top of SWR's `mutate`. The mutator receives the
   * latest cached value (or undefined) and returns the next value.
   */
  mutateComments(
    fn: (prev: PRCommentsResponse | undefined) => PRCommentsResponse | undefined,
  ): Promise<PRCommentsResponse | undefined>;
  /**
   * Trigger a fresh fetch of comments (and any sibling caches the host
   * wants to invalidate, e.g. /diff and /files on a 409 stale-SHA). The
   * host owns the exact set so this hook stays decoupled from the URL
   * topology.
   */
  refetchAfterStaleSha(): Promise<void>;
  /** Surface a transient message to whatever the host's toast bus is. */
  notify(toast: PRWriteToast): void;
  /**
   * GitHub login of the current viewer, if known. Used purely for the
   * optimistic synthetic comment's author block. Falls back to "you" when
   * unset so the optimistic card never renders a missing avatar/login.
   */
  viewer?: { login: string; avatar_url?: string } | null;
}

const PRWriteContext = createContext<PRWriteContextValue | null>(null);

interface PRWriteProviderProps {
  children: ReactNode;
  value: PRWriteContextValue;
}

export function PRWriteProvider({ children, value }: PRWriteProviderProps) {
  // Memoize so children that read individual fields via context don't
  // re-render every parent render. The host already memoizes the inputs
  // (SWR `mutate` is stable; coordinates are URL params).
  const memoized = useMemo<PRWriteContextValue>(() => value, [value]);
  return <PRWriteContext.Provider value={memoized}>{children}</PRWriteContext.Provider>;
}

export function usePRWriteContext(): PRWriteContextValue {
  const ctx = useContext(PRWriteContext);
  if (!ctx) {
    throw new Error(
      "usePRWriteContext must be used inside <PRWriteProvider>. " +
        "The provider is hoisted in pr-diff-view.tsx for the diff and " +
        "pr-conversation-panel.tsx for the conversation panel.",
    );
  }
  return ctx;
}

/**
 * Type-safe helper for inserting a fresh inline comment into the SWR
 * cache after a successful POST. Used by both the gutter add-comment
 * button and the reply box.
 */
export function insertInlineComment(
  prev: PRCommentsResponse | undefined,
  comment: PRInlineComment,
): PRCommentsResponse {
  if (!prev) {
    return {
      inline: [comment],
      conversation: [],
      pagination: { has_more_inline: false, has_more_conversation: false },
    };
  }
  return { ...prev, inline: [...prev.inline, comment] };
}

export function insertConversationComment(
  prev: PRCommentsResponse | undefined,
  comment: PRConversationComment,
): PRCommentsResponse {
  if (!prev) {
    return {
      inline: [],
      conversation: [comment],
      pagination: { has_more_inline: false, has_more_conversation: false },
    };
  }
  return { ...prev, conversation: [...prev.conversation, comment] };
}

/**
 * Replace a synthetic comment (by id) with the server's authoritative
 * row, or remove it entirely if `replacement` is null (rollback path).
 */
export function replaceInlineComment(
  prev: PRCommentsResponse | undefined,
  syntheticId: number,
  replacement: PRInlineComment | null,
): PRCommentsResponse | undefined {
  if (!prev) return prev;
  if (replacement === null) {
    return { ...prev, inline: prev.inline.filter((c) => c.id !== syntheticId) };
  }
  return {
    ...prev,
    inline: prev.inline.map((c) => (c.id === syntheticId ? replacement : c)),
  };
}

export function replaceConversationComment(
  prev: PRCommentsResponse | undefined,
  syntheticId: number,
  replacement: PRConversationComment | null,
): PRCommentsResponse | undefined {
  if (!prev) return prev;
  if (replacement === null) {
    return {
      ...prev,
      conversation: prev.conversation.filter((c) => c.id !== syntheticId),
    };
  }
  return {
    ...prev,
    conversation: prev.conversation.map((c) =>
      c.id === syntheticId ? replacement : c,
    ),
  };
}
