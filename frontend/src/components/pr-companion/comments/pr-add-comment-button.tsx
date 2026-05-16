"use client";

/**
 * Gutter "+ add comment" affordance (Phase 7b).
 *
 * Wired into `@pierre/diffs` via `<PatchDiff renderGutterUtility>` — the
 * library passes us a `getHoveredLine` callback that returns
 * `{ lineNumber, side: 'deletions' | 'additions' }` for whichever diff
 * line the pointer is currently over, or undefined when nothing is
 * hovered.
 *
 * On click we open a popover anchored to the gutter "+" button. Submit
 * creates an inline comment via `postPRComment` and optimistically
 * inserts a synthetic root thread into the SWR cache so the new comment
 * appears under the hovered line without waiting for a refetch.
 *
 * On 409 (stale PR head), we ask the host to refetch diff/files/comments
 * and surface a toast — the user can re-attempt the add after the
 * refresh because line numbers may have shifted.
 */

import { useCallback, useState } from "react";
import type { GetHoveredLineResult } from "@pierre/diffs";
import { MessageSquarePlus } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Drawer,
  DrawerContent,
  DrawerDescription,
  DrawerHeader,
  DrawerTitle,
} from "@/components/ui/drawer";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { useMediaQuery } from "@/components/pr-companion/diff/use-media-query";
import { cn } from "@/lib/utils";
import { postPRComment, PRCommentWriteError } from "@/lib/api/pr-diff";
import type { PRInlineComment } from "@/lib/api/pr-diff";

import { PRCommentComposer } from "./pr-comment-composer";
import {
  insertInlineComment,
  replaceInlineComment,
  usePRWriteContext,
} from "./pr-write-context";

interface PRAddCommentButtonProps {
  /**
   * Path of the file this gutter belongs to. The hovered-line callback
   * does not tell us the path — `<PatchDiff>` is scoped to one file —
   * so we receive it from the parent `<PrDiffFile>`.
   */
  path: string;
  /**
   * Latest hovered line snapshot from `@pierre/diffs`. We read it lazily
   * on click (not on hover) because the prop changes every frame; reading
   * inside the click handler avoids re-rendering the button on every
   * pointer move.
   */
  getHoveredLine: () => GetHoveredLineResult<"diff"> | undefined;
}

/**
 * Stable ascending counter for synthetic optimistic IDs. We use the
 * negative range so `c.id === syntheticId` never collides with real
 * GitHub ids (which are positive 32-bit ints). Reset only on full page
 * load — within a session, every synthetic gets a unique id.
 */
let syntheticInlineCounter = -1;
function nextSyntheticInlineId(): number {
  const next = syntheticInlineCounter;
  syntheticInlineCounter -= 1;
  return next;
}

export function PrAddCommentButton({ path, getHoveredLine }: PRAddCommentButtonProps) {
  const ctx = usePRWriteContext();
  const [open, setOpen] = useState(false);
  // Phase 3 (NEURA-505): on phone-class viewports the 420px popover is wider
  // than the screen and gets clipped. Swap to a vaul bottom Drawer that
  // slides up over the keyboard. Tablet still uses the popover so the
  // gutter anchor is preserved.
  const isMobileViewport = useMediaQuery("(max-width: 767px)");
  // Snapshot of the hovered line captured at the moment the user clicked
  // the "+" — pointer keeps moving after the popover opens, so we freeze
  // it here to avoid posting a comment on whichever line the cursor
  // happens to be over when the user clicks Submit.
  const [target, setTarget] = useState<{
    line: number;
    side: "LEFT" | "RIGHT";
  } | null>(null);

  const handleTriggerClick = useCallback(() => {
    const hovered = getHoveredLine();
    if (!hovered) {
      // Without a hovered line we don't know where to attach the comment.
      // Suppress the popover so the user can re-hover and try again.
      return;
    }
    setTarget({
      line: hovered.lineNumber,
      side: hovered.side === "deletions" ? "LEFT" : "RIGHT",
    });
    setOpen(true);
  }, [getHoveredLine]);

  const handleClose = useCallback(() => {
    setOpen(false);
    setTarget(null);
  }, []);

  const handleSubmit = useCallback(
    async (body: string) => {
      if (!target) return;
      const synthetic = buildSyntheticInline({
        path,
        line: target.line,
        side: target.side,
        body,
        viewer: ctx.viewer ?? null,
      });

      // Optimistic insert.
      await ctx.mutateComments((prev) => insertInlineComment(prev, synthetic));

      try {
        const real = await postPRComment(ctx.owner, ctx.repo, ctx.number, {
          kind: "inline",
          body,
          path,
          line: target.line,
          side: target.side,
        });
        await ctx.mutateComments((prev) =>
          replaceInlineComment(prev, synthetic.id, real),
        );
        ctx.notify({ message: "Comment posted", tone: "success" });
        handleClose();
      } catch (err) {
        // Rollback the optimistic insert no matter why we failed.
        await ctx.mutateComments((prev) =>
          replaceInlineComment(prev, synthetic.id, null),
        );
        handleWriteError(err, ctx);
        // Re-throw so the composer keeps the body for retry instead of
        // clearing it. The composer's onError callback also fires.
        throw err;
      }
    },
    [ctx, handleClose, path, target],
  );

  const triggerButton = (
    <Button
      type="button"
      variant="default"
      size="xs"
      onClick={handleTriggerClick}
      aria-label="Add comment on this line"
      data-testid="pr-add-comment-trigger"
      // Phase 3 (NEURA-505): mark which surface (popover vs drawer) the
      // button is wired to so the mobile e2e suite can verify the
      // branch selection without needing to drive Pierre's hover state.
      data-surface={isMobileViewport ? "drawer" : "popover"}
      className={cn(
        "h-5 w-5 rounded-sm p-0 shadow-sm",
        // Pierre gutter is a tight column; keep the button tiny so it
        // doesn't push the gutter wider.
      )}
    >
      <MessageSquarePlus className="size-3" aria-hidden />
      <span className="sr-only">Add comment</span>
    </Button>
  );

  const composerBody = target ? (
    <div>
      <p className="mb-2 text-xs text-muted-foreground">
        Comment on{" "}
        <code className="rounded bg-muted px-1 py-0.5 text-[11px]">
          {path}
        </code>{" "}
        line {target.line}
        {target.side === "LEFT" ? " (deletion)" : ""}
      </p>
      <PRCommentComposer
        autoFocus
        compact
        placeholder="Leave a review comment…"
        submitLabel="Add comment"
        onSubmit={handleSubmit}
        onCancel={handleClose}
        data-testid="pr-add-comment-composer"
      />
    </div>
  ) : null;

  if (isMobileViewport) {
    return (
      <Drawer
        open={open}
        onOpenChange={(next) => {
          if (!next) handleClose();
          else setOpen(next);
        }}
      >
        {triggerButton}
        <DrawerContent
          className="px-4 pb-6"
          data-testid="pr-add-comment-drawer"
        >
          <DrawerHeader className="px-0 pt-2 text-left">
            <DrawerTitle className="text-sm">Add a review comment</DrawerTitle>
            <DrawerDescription className="text-xs">
              Inline comment anchored to this line.
            </DrawerDescription>
          </DrawerHeader>
          {composerBody}
        </DrawerContent>
      </Drawer>
    );
  }

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (!next) handleClose();
        else setOpen(next);
      }}
    >
      <PopoverTrigger asChild>{triggerButton}</PopoverTrigger>
      <PopoverContent
        align="start"
        side="bottom"
        className="w-[420px] p-3"
        onEscapeKeyDown={handleClose}
        onInteractOutside={(e) => {
          // Don't close while a submit is mid-flight; the composer
          // disables its surface, but the popover's outside-click would
          // still tear it down and rollback the optimistic insert can't
          // find anything to clean up.
          // We rely on the trigger remounting if the user clicks away;
          // suppressing the close on text selection inside the popover
          // is enough.
          if ((e.target as HTMLElement | null)?.closest("[data-slot='popover-content']")) {
            e.preventDefault();
          }
        }}
        data-testid="pr-add-comment-popover"
      >
        {composerBody}
      </PopoverContent>
    </Popover>
  );
}

function buildSyntheticInline(args: {
  path: string;
  line: number;
  side: "LEFT" | "RIGHT";
  body: string;
  viewer: { login: string; avatar_url?: string } | null;
}): PRInlineComment {
  const id = nextSyntheticInlineId();
  const nowIso = new Date().toISOString();
  const login = args.viewer?.login ?? "you";
  return {
    id,
    node_id: `synthetic:${id}`,
    review_id: null,
    thread_id: null,
    in_reply_to_id: null,
    path: args.path,
    line: args.line,
    original_line: args.line,
    side: args.side,
    start_line: null,
    start_side: null,
    diff_hunk: "",
    commit_id: "",
    original_commit_id: "",
    subject_type: "line",
    body: args.body,
    author: {
      login,
      type: "User",
      id: 0,
      ...(args.viewer?.avatar_url ? { avatar_url: args.viewer.avatar_url } : {}),
    },
    created_at: nowIso,
    updated_at: nowIso,
    reactions: {
      "+1": 0,
      "-1": 0,
      laugh: 0,
      hooray: 0,
      confused: 0,
      heart: 0,
      rocket: 0,
      eyes: 0,
      total_count: 0,
    },
    html_url: "",
    resolved: null,
    resolved_by: null,
    outdated: null,
    collapsed: null,
    minimized: null,
    minimized_reason: null,
    pending: true,
  };
}

/**
 * Shared write-error → toast + post-error side-effects (refetch on
 * stale-SHA, etc). Exported so the reply and conversation surfaces use
 * the same mapping.
 */
export async function handleWriteError(
  err: unknown,
  ctx: ReturnType<typeof usePRWriteContext>,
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
      ctx.notify({ message: err.detail || "Comment validation failed", tone: "error" });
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
