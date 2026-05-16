"use client";

/**
 * Shared markdown composer for all three writer surfaces (Phase 7b):
 *
 *   - gutter "+ add comment" popover (inline thread root)
 *   - "Reply" form inside <PrCommentThread>
 *   - top-level composer in <PrConversationPanel>
 *
 * Why a shared component: the keyboard contract (Cmd/Ctrl+Enter submits,
 * Esc cancels), the disabled-on-empty state, and the markdown hint should
 * not drift between surfaces. Each consumer just hands us `onSubmit`,
 * `onCancel` (optional), and the labels.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

export interface PRCommentComposerProps {
  /**
   * Async submit handler. The composer awaits it so the button shows a
   * disabled "Posting…" state until it resolves; any thrown error is
   * caught and surfaced to the host via `onError` (so the host can route
   * to its toast bus). On success the composer clears its body.
   */
  onSubmit: (body: string) => Promise<void>;
  /**
   * Called on Esc and on "Cancel" button click. When omitted, neither
   * Esc nor a Cancel button render — used by the conversation composer
   * which is always present and has nothing to dismiss to.
   */
  onCancel?: () => void;
  onError?: (err: unknown) => void;
  submitLabel?: string;
  /** Placeholder text. Defaults to GitHub-style "Leave a comment". */
  placeholder?: string;
  /** When true, focuses the textarea on mount. */
  autoFocus?: boolean;
  /** Force a compact (single-line-ish) variant for popover placement. */
  compact?: boolean;
  className?: string;
  /** Optional test id for harness selection. */
  "data-testid"?: string;
}

export function PRCommentComposer({
  onSubmit,
  onCancel,
  onError,
  submitLabel = "Comment",
  placeholder = "Leave a comment…",
  autoFocus = false,
  compact = false,
  className,
  "data-testid": dataTestId = "pr-comment-composer",
}: PRCommentComposerProps) {
  const [body, setBody] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (autoFocus) textareaRef.current?.focus();
  }, [autoFocus]);

  const trimmedEmpty = body.trim().length === 0;
  const disabled = submitting || trimmedEmpty;

  const handleSubmit = useCallback(async () => {
    if (trimmedEmpty || submitting) return;
    setSubmitting(true);
    try {
      await onSubmit(body);
      setBody("");
    } catch (err) {
      // Surface to host; do NOT clear the body so the user can retry.
      if (onError) onError(err);
    } finally {
      setSubmitting(false);
    }
  }, [body, onSubmit, onError, submitting, trimmedEmpty]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>) => {
      // Cmd+Enter on macOS, Ctrl+Enter elsewhere; both work in either OS
      // because GitHub does the same and users have muscle memory.
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        void handleSubmit();
        return;
      }
      if (e.key === "Escape" && onCancel) {
        e.preventDefault();
        onCancel();
      }
    },
    [handleSubmit, onCancel],
  );

  return (
    <div
      className={cn("flex flex-col gap-1.5", className)}
      data-testid={dataTestId}
    >
      <Textarea
        ref={textareaRef}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        disabled={submitting}
        aria-label={placeholder}
        aria-busy={submitting || undefined}
        data-testid={`${dataTestId}-textarea`}
        className={cn(
          "resize-y text-sm",
          compact ? "min-h-[60px]" : "min-h-[80px]",
        )}
      />
      <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <span aria-hidden>
          Markdown supported{" "}
          <span className="opacity-70">· {keyHint()} to submit</span>
        </span>
        <div className="flex items-center gap-1.5">
          {onCancel ? (
            <Button
              type="button"
              variant="ghost"
              size="xs"
              onClick={onCancel}
              disabled={submitting}
              data-testid={`${dataTestId}-cancel`}
            >
              Cancel
            </Button>
          ) : null}
          <Button
            type="button"
            size="xs"
            onClick={() => void handleSubmit()}
            disabled={disabled}
            aria-disabled={disabled || undefined}
            data-testid={`${dataTestId}-submit`}
          >
            {submitting ? "Posting…" : submitLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}

function keyHint(): string {
  // We can't reliably detect the OS at SSR time, but in practice we render
  // on the client so navigator.platform is available. Default to "Cmd↩"
  // when the platform check fails — macOS users notice mis-hints, Linux
  // users don't.
  if (typeof navigator === "undefined") return "Cmd↩";
  const platform = (navigator.platform || "").toLowerCase();
  const isMac = platform.includes("mac");
  return isMac ? "Cmd↩" : "Ctrl↩";
}
