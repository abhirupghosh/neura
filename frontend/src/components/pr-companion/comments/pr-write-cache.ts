import type {
  PRCommentsResponse,
  PRConversationComment,
  PRInlineComment,
} from "@/lib/api/pr-diff";
import { PRCommentWriteError } from "@/lib/api/pr-diff";

import type { PRWriteContextValue } from "./pr-write-context";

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

/**
 * Shared write-error -> toast + post-error side-effects (refetch on
 * stale-SHA, etc). Used by inline, reply, and conversation comment surfaces.
 */
export async function handleWriteError(
  err: unknown,
  ctx: PRWriteContextValue,
): Promise<void> {
  if (err instanceof PRCommentWriteError) {
    if (err.reason === "stale_sha") {
      ctx.notify({
        message: "A new commit was pushed — refreshing…",
        tone: "warning",
      });
      // Do NOT auto-retry the POST: the line numbers we anchored to may
      // no longer be in the diff. Let the user re-issue the action once
      // the refetch lands.
      try {
        await ctx.refetchAfterStaleSha();
      } catch {
        /* refetch is best-effort */
      }
      return;
    }
    if (err.reason === "not_found") {
      ctx.notify({ message: "PR not found", tone: "error" });
      return;
    }
    if (err.reason === "validation") {
      ctx.notify({
        message: err.detail || "Comment validation failed",
        tone: "error",
      });
      return;
    }
    if (err.reason === "network") {
      ctx.notify({
        message: "Couldn't reach Neura — try again",
        tone: "error",
      });
      return;
    }
    ctx.notify({
      message: "GitHub is unreachable — try again",
      tone: "error",
    });
    return;
  }
  ctx.notify({
    message: err instanceof Error ? err.message : "Failed to post comment",
    tone: "error",
  });
}
