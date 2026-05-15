"use client";

/**
 * Sticky bar above the diff section with prev/next-in-stack jumps
 * (Phase 9 of NEURA-500).
 *
 * Renders nothing for lone PRs. The two halves render independently:
 * the prev half disappears when the active PR is the root (no parents);
 * the next half disappears when it's the tip (no children). We never
 * render a disabled-style placeholder — non-stacked PRs are the common
 * case and a half-empty bar would be visual debt.
 *
 * Keyboard:
 *   - `[` jumps to the previous PR
 *   - `]` jumps to the next PR
 *
 * Both shortcuts are no-ops when the corresponding neighbor doesn't
 * exist and when the user is currently typing inside an input,
 * textarea, or contenteditable element (so they don't fire inside the
 * comment composer). No third-party hotkey library is used — the
 * codebase doesn't ship one and a 30-line listener is enough.
 */

import { useEffect } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { usePRStack } from "./pr-stack-context";

export function PRStackNavBar() {
  const { stack, currentIndex, hasStack, goPrev, goNext } = usePRStack();

  // Wire the hotkeys before the early returns so the listener cleans up
  // cleanly when the user navigates to a lone PR (hooks must run on
  // every render).
  useEffect(() => {
    if (!hasStack) return;
    function handler(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      // Don't steal keystrokes from form controls / contenteditable.
      const target = event.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          target.isContentEditable
        ) {
          return;
        }
      }
      if (event.key === "[") {
        event.preventDefault();
        goPrev();
      } else if (event.key === "]") {
        event.preventDefault();
        goNext();
      }
    }
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [hasStack, goPrev, goNext]);

  if (!hasStack || !stack || currentIndex < 0) return null;

  const prev = currentIndex > 0 ? stack.entries[currentIndex - 1] : null;
  const next =
    currentIndex < stack.entries.length - 1
      ? stack.entries[currentIndex + 1]
      : null;

  // If neither neighbor exists (shouldn't happen for a valid >1 stack
  // because at minimum one neighbor must exist) bail rather than render
  // an empty bar.
  if (!prev && !next) return null;

  return (
    <div
      role="navigation"
      aria-label="Stacked PR navigation"
      data-testid="pr-stack-nav-bar"
      className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2 rounded-md border bg-card/95 px-3 py-2 text-card-foreground shadow-sm backdrop-blur"
    >
      <div className="min-w-0 flex-1">
        {prev ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={goPrev}
            data-testid="pr-stack-nav-prev"
            className="-ml-2 max-w-full justify-start"
          >
            <ChevronLeft className="size-4 shrink-0" aria-hidden />
            <span className="min-w-0 truncate text-left">
              <span className="text-[11px] text-muted-foreground">
                ← Previous in stack
              </span>
              <span className="ml-1.5 truncate text-sm font-medium">
                #{prev.number} {prev.title}
              </span>
            </span>
          </Button>
        ) : (
          <span aria-hidden />
        )}
      </div>
      <div className="text-[10px] text-muted-foreground">
        <kbd className="rounded border bg-muted px-1 font-mono">[</kbd>
        <span className="mx-1">/</span>
        <kbd className="rounded border bg-muted px-1 font-mono">]</kbd>
      </div>
      <div className={cn("min-w-0 flex-1 text-right")}>
        {next ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={goNext}
            data-testid="pr-stack-nav-next"
            className="-mr-2 max-w-full justify-end"
          >
            <span className="min-w-0 truncate text-right">
              <span className="text-[11px] text-muted-foreground">
                Next in stack →
              </span>
              <span className="ml-1.5 truncate text-sm font-medium">
                #{next.number} {next.title}
              </span>
            </span>
            <ChevronRight className="size-4 shrink-0" aria-hidden />
          </Button>
        ) : (
          <span aria-hidden />
        )}
      </div>
    </div>
  );
}
