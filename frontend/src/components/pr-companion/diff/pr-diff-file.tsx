"use client";

import { memo, useCallback, useMemo, useState, type ReactNode, type Ref } from "react";
import { PatchDiff } from "@pierre/diffs/react";
import type { DiffLineAnnotation, GetHoveredLineResult } from "@pierre/diffs";

import {
  DIFF_LIGHT_THEME,
  DIFF_LINE_NUMBER_OVERRIDE_CSS,
  ensureReadableDiffTheme,
} from "./diff-readable-theme";
import { visibleChangeCounts } from "./patch-counts";

ensureReadableDiffTheme();
import { ChevronDown, ChevronRight, ExternalLink, FileWarning } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  extractPatchLeftLineNumbers,
  extractPatchRightLineNumbers,
  isThreadAnchoredInPatch,
} from "@/lib/pr-patch-helpers";
import type {
  PRCommentThread,
  PRFile,
  PRFileStatus,
} from "@/lib/api/pr-diff";

import { PrAddCommentButton } from "../comments/pr-add-comment-button";
import { PrCommentThread } from "../comments/pr-comment-thread";
import { PROriginatingPill } from "../stack/pr-originating-pill";

function ChangeCount({ file }: { file: PRFile }) {
  const counts = visibleChangeCounts(file);
  return (
    <span className="text-xs tabular-nums text-foreground">
      <span className="text-surface-error-foreground">-{counts.deletions}</span>{" "}
      <span className="text-surface-success-foreground">+{counts.additions}</span>
    </span>
  );
}

export type DiffStyle = "split" | "unified";
export type ThemeType = "system" | "light" | "dark";

/** A review finding to render inline under its anchor line (review mode). */
export interface InlineDiffFinding {
  id: string;
  side: "LEFT" | "RIGHT";
  line: number;
  /** Its line numbers belong to another commit than this diff: list it, never place it. */
  stale?: boolean;
}

type AnnotationMeta =
  | { kind: "thread"; thread: PRCommentThread }
  | { kind: "finding"; id: string };

/**
 * CSS injected into Pierre's Shadow DOM via `options.unsafeCSS`.
 *
 * Pierre paints `[data-line-annotation]` and `[data-gutter-buffer=annotation]`
 * cells with `background-color: var(--diffs-line-bg, var(--diffs-bg))` and
 * sets `--diffs-line-bg` from `--diffs-annotation-bg` (= `--diffs-bg-context`,
 * a mix derived from `--diffs-bg` via `light-dark()`). The `light-dark()`
 * branch is chosen by `color-scheme`, which is set by `themeType`.
 *
 * The host Neura app is dark-only (`.dark` always on `<html>`), but
 * `themeType` defaults to `"system"` so the OS preference (often light on
 * CI / headless / many devs) wins, and a light-gray panel bleeds through
 * the seams of every comment thread we slot in. Forcing the annotation
 * cell to `transparent` defers to the slotted comment surface (`bg-card`
 * on `PrCommentThread`) which inherits the app's dark `--card` correctly
 * via the light DOM.
 *
 * Wrapped in `@layer unsafe` by Pierre's `wrapUnsafeCSS`, so it overrides
 * the library's own `@layer theme` rules.
 *
 * Phase 3 (NEURA-505) appends a `@media (max-width: 767px)` block that
 * tightens line-number gutter widths, keeps code at 13px, and
 * forces wrapping on long lines so 5-inch viewports don't horizontally
 * scroll the whole page. Tailwind utilities can't reach inside Pierre's
 * Shadow DOM — `unsafeCSS` is the only injection channel — so all
 * mobile-responsive diff-cell rules MUST live here.
 */
const PIERRE_ANNOTATION_CELL_RESET_CSS = `
[data-line-annotation],
[data-gutter-buffer="annotation"] {
  background-color: transparent !important;
  --diffs-annotation-bg: transparent !important;
  --diffs-line-bg: transparent !important;
}

@media (max-width: 767px) {
  /*
   * Phone-class viewports. Shrink the monospace cell font so a typical
   * 80-char line clears the viewport without horizontal scroll, drop
   * line-number gutter padding to its tightest tolerance, and force
   * long unbroken lines (URLs, base64 blobs) to wrap. Pierre's gutter
   * width is driven by --diffs-line-number-padding-x — clamping that
   * is enough to reclaim ~30px on a 375px viewport.
   */
  [data-diffs-root],
  [data-diffs-root] * {
    --diffs-font-size: 13px !important;
    --diffs-line-number-padding-x: 4px !important;
    --diffs-line-padding-x: 6px !important;
  }
  [data-diffs-root] {
    font-size: 13px !important;
  }
  [data-line-content],
  [data-line-content] code,
  [data-line-content] pre,
  [data-line-content] span {
    white-space: pre-wrap !important;
    word-break: break-word !important;
    overflow-wrap: anywhere !important;
  }
  [data-line-number] {
    min-width: 1.75rem !important;
    padding-left: 4px !important;
    padding-right: 4px !important;
    font-size: 12px !important;
  }
}
[data-diffs-header] {
  display: none !important;
}
${DIFF_LINE_NUMBER_OVERRIDE_CSS}`;

interface PrDiffFileProps {
  fileId: string;
  file: PRFile;
  diffStyle: DiffStyle;
  themeType: ThemeType;
  expanded: boolean;
  /**
   * Threads for *this file only*. Parent does the per-path filtering so the
   * memoization stays cheap; we never iterate the full set here.
   */
  threads?: PRCommentThread[];
  /**
   * PR number that first introduced this filename upstack (Phase 9). When
   * set, renders a "from #N" pill on the file header so reviewers can
   * tell the change predates the current PR.
  */
  originatingPR?: number;
  /** Review mode: findings on this file, rendered by `renderFinding`. */
  findings?: InlineDiffFinding[];
  renderFinding?: (findingId: string) => ReactNode;
  /**
   * Review mode: false when the findings come from an older commit than the diff
   * shows; they are then listed under the file instead of placed on line numbers.
   */
  anchorFindings?: boolean;
  /** Review mode: the per-file Reviewed checkbox. Shown when the handler is set. */
  reviewed?: boolean;
  onReviewedChange?: (filename: string, next: boolean) => void;
  ref?: Ref<HTMLElement>;
}

const STATUS_VARIANT: Record<
  PRFileStatus,
  "surface-success" | "surface-error" | "surface-info" | "outline"
> = {
  added: "surface-success",
  removed: "surface-error",
  renamed: "surface-info",
  copied: "surface-info",
  modified: "outline",
  changed: "outline",
  unchanged: "outline",
};

const STATUS_LABEL: Record<PRFileStatus, string> = {
  added: "Added",
  removed: "Removed",
  renamed: "Renamed",
  copied: "Copied",
  modified: "Modified",
  changed: "Changed",
  unchanged: "Unchanged",
};

/**
 * GitHub's PR `/files` API returns only the hunk portion in `.patch`
 * (no `diff --git` header). `@pierre/diffs` parses unified-diff syntax and
 * requires a header so it can resolve the filename and status. We synthesize
 * a minimal header that the parser accepts.
 */
function buildUnifiedPatch(file: PRFile): string | null {
  if (!file.patch) return null;
  const previous = file.previous_filename || file.filename;
  const lines: string[] = [`diff --git a/${previous} b/${file.filename}`];
  if (file.status === "added") {
    lines.push("new file mode 100644");
    lines.push("--- /dev/null");
    lines.push(`+++ b/${file.filename}`);
  } else if (file.status === "removed") {
    lines.push("deleted file mode 100644");
    lines.push(`--- a/${previous}`);
    lines.push("+++ /dev/null");
  } else if (file.status === "renamed") {
    lines.push(`rename from ${previous}`);
    lines.push(`rename to ${file.filename}`);
    lines.push(`--- a/${previous}`);
    lines.push(`+++ b/${file.filename}`);
  } else {
    lines.push(`--- a/${previous}`);
    lines.push(`+++ b/${file.filename}`);
  }
  lines.push(file.patch);
  return lines.join("\n");
}

function PrDiffFileImpl({
  fileId,
  file,
  diffStyle,
  themeType,
  expanded,
  threads,
  originatingPR,
  findings,
  renderFinding,
  anchorFindings = true,
  reviewed = false,
  onReviewedChange,
  ref,
}: PrDiffFileProps) {
  // Per-file collapse defaults to "open" but follows the global `expanded`
  // toggle if the user clicks "Collapse all" / "Expand all". A file marked
  // Reviewed starts collapsed and keeps its own open state, so a mark that
  // loads from storage after mount still collapses it.
  const [openState, setOpenState] = useState({ open: true, openReviewed: false });
  const open = reviewed ? openState.openReviewed : openState.open;
  const setOpen = (update: (prev: boolean) => boolean) =>
    setOpenState((prev) =>
      reviewed
        ? { ...prev, openReviewed: update(prev.openReviewed) }
        : { ...prev, open: update(prev.open) }
    );
  const effectiveOpen = expanded && open;
  const unifiedPatch = useMemo(() => buildUnifiedPatch(file), [file]);

  // Partition threads into "anchored in the current patch" (Pierre will
  // render these as inline annotations) and "outdated / orphaned" (Pierre
  // silently drops them because the line no longer exists in the hunks).
  // The latter bucket falls back to a collapsed "Outdated comments"
  // section rendered below the diff — see `outdatedThreads` below.
  const rightLines = useMemo(
    () => extractPatchRightLineNumbers(file.patch),
    [file.patch],
  );

  const { anchoredThreads, outdatedThreads } = useMemo(() => {
    const anchored: PRCommentThread[] = [];
    const outdated: PRCommentThread[] = [];
    for (const t of threads ?? []) {
      if (isThreadAnchoredInPatch(t, rightLines)) {
        anchored.push(t);
      } else {
        outdated.push(t);
      }
    }
    return { anchoredThreads: anchored, outdatedThreads: outdated };
  }, [threads, rightLines]);

  // Map anchored threads onto `@pierre/diffs` annotation slots. The slotted
  // child is technically light-DOM, so Tailwind utilities reach it — but
  // Pierre still paints the annotation *cell* inside the Shadow DOM with
  // `--diffs-annotation-bg` (resolved via `light-dark()` against the OS
  // preference, not our `.dark` class). On a dark-only host that bleeds a
  // ~RGB(165,165,165) panel through the seams of the comment surface.
  // The `unsafeCSS` injection below neutralises that cell background; see
  // PatchDiff `options` further down. GitHub's `side` enum maps directly to
  // pierre's `additions` / `deletions` axes.
  // Review findings anchor on their end line, on the side they name. Those
  // whose line is not in the current hunks are listed under the diff.
  const leftLines = useMemo(() => extractPatchLeftLineNumbers(file.patch), [file.patch]);
  const { anchoredFindings, staleFindings, outsideFindings } = useMemo(() => {
    const anchored: InlineDiffFinding[] = [];
    const stale: InlineDiffFinding[] = [];
    const outside: InlineDiffFinding[] = [];
    for (const f of findings ?? []) {
      const lines = f.side === "LEFT" ? leftLines : rightLines;
      if (!anchorFindings || f.stale) stale.push(f);
      else (lines.has(f.line) ? anchored : outside).push(f);
    }
    return { anchoredFindings: anchored, staleFindings: stale, outsideFindings: outside };
  }, [findings, leftLines, rightLines, anchorFindings]);
  const unanchoredFindings = useMemo(
    () => [...staleFindings, ...outsideFindings],
    [staleFindings, outsideFindings]
  );

  const annotations = useMemo<DiffLineAnnotation<AnnotationMeta>[]>(() => {
    const out: DiffLineAnnotation<AnnotationMeta>[] = [];
    for (const f of anchoredFindings) {
      out.push({
        side: f.side === "LEFT" ? "deletions" : "additions",
        lineNumber: f.line,
        metadata: { kind: "finding", id: f.id },
      });
    }
    for (const t of anchoredThreads) {
      const anchor = t.line ?? t.originalLine;
      if (anchor == null) continue; // should not happen — isThreadAnchoredInPatch filters
      out.push({
        side: t.side === "LEFT" ? "deletions" : "additions",
        lineNumber: anchor,
        metadata: { kind: "thread", thread: t },
      });
    }
    return out;
  }, [anchoredThreads, anchoredFindings]);

  const renderAnnotation = useMemo(
    () =>
      function renderAnnotation(
        annotation: DiffLineAnnotation<AnnotationMeta>
      ) {
        const meta = annotation.metadata;
        if (!meta) return null;
        if (meta.kind === "finding") return renderFinding ? renderFinding(meta.id) : null;
        return <PrCommentThread thread={meta.thread} />;
      },
    [renderFinding]
  );

  // `renderGutterUtility` is called by @pierre/diffs every time the hover
  // target changes and is responsible for returning a ReactNode anchored
  // to the hovered gutter cell. We hand it a stable component that reads
  // the hovered line lazily from the callback so this closure doesn't
  // re-execute on every pointer move (keeps render cost flat).
  const renderGutterUtility = useCallback(
    (getHoveredLine: () => GetHoveredLineResult<"diff"> | undefined) => (
      <PrAddCommentButton path={file.filename} getHoveredLine={getHoveredLine} />
    ),
    [file.filename],
  );

  return (
    <section
      ref={ref}
      id={fileId}
      data-testid={`pr-diff-file-${fileId}`}
      className="scroll-mt-24 min-w-0 max-w-full overflow-hidden rounded-md border bg-background"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/40 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            onClick={() => setOpen((prev) => !prev)}
            aria-expanded={effectiveOpen}
            aria-controls={`${fileId}-body`}
            className="-ml-1.5"
          >
            {effectiveOpen ? (
              <ChevronDown className="size-4" aria-hidden />
            ) : (
              <ChevronRight className="size-4" aria-hidden />
            )}
            <span className="sr-only">
              {effectiveOpen ? "Collapse file" : "Expand file"}
            </span>
          </Button>
          <p className="truncate font-mono text-xs" title={file.filename}>
            {file.previous_filename ? (
              <span className="text-muted-foreground">
                {file.previous_filename} →{" "}
              </span>
            ) : null}
            <span className="font-medium">{file.filename}</span>
          </p>
          {originatingPR ? (
            <PROriginatingPill prNumber={originatingPR} size="sm" className="shrink-0" />
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Badge variant={STATUS_VARIANT[file.status]}>
            <span className="text-3xs">{STATUS_LABEL[file.status] || file.status}</span>
          </Badge>
          <ChangeCount file={file} />
          {file.blob_url ? (
            <Button asChild nativeButton={false} variant="ghost" size="xs">
              <a href={file.blob_url} target="_blank" rel="noreferrer">
                GitHub
                <ExternalLink className="size-3" aria-hidden />
              </a>
            </Button>
          ) : null}
          {onReviewedChange ? (
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-0.5 text-2xs hover:bg-muted">
              <input
                type="checkbox"
                checked={reviewed}
                onChange={(e) => {
                  const next = e.target.checked;
                  onReviewedChange(file.filename, next);
                  // Unmarking reopens the file; marking collapses it.
                  setOpenState((prev) => ({ open: next ? prev.open : true, openReviewed: false }));
                }}
                className="size-3 accent-primary"
                data-testid={`pr-diff-reviewed-${fileId}`}
              />
              Reviewed
            </label>
          ) : null}
        </div>
      </header>
      <div id={`${fileId}-body`} hidden={!effectiveOpen}>
        {unifiedPatch ? (
          <div className="min-w-0 max-w-full overflow-x-auto overscroll-x-contain">
            <PatchDiff<AnnotationMeta>
              patch={unifiedPatch}
              disableWorkerPool
              options={{
                diffStyle,
                themeType,
                theme: { light: DIFF_LIGHT_THEME, dark: "pierre-dark" },
                expandUnchanged: false,
                hunkSeparators: "line-info",
                unsafeCSS: PIERRE_ANNOTATION_CELL_RESET_CSS,
              }}
              lineAnnotations={annotations}
              renderAnnotation={renderAnnotation}
              renderGutterUtility={renderGutterUtility}
            />
          </div>
        ) : (
          <div className="flex items-start gap-2 px-3 py-4 text-sm text-muted-foreground">
            <FileWarning className="mt-0.5 size-4 shrink-0" aria-hidden />
            <p>
              No diff preview available (binary file or exceeds GitHub size limit).
              {file.blob_url ? (
                <>
                  {" "}
                  <a
                    href={file.blob_url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-primary underline"
                  >
                    View on GitHub
                  </a>
                </>
              ) : null}
            </p>
          </div>
        )}
        {unanchoredFindings.length > 0 && renderFinding ? (
          <div className="space-y-2 border-t px-3 py-2" data-testid="pr-diff-unanchored-findings">
            {staleFindings.length > 0 ? (
              <p className="text-xs text-muted-foreground">
                {`${staleFindings.length === 1 ? "1 finding" : `${staleFindings.length} findings`} from ${anchorFindings ? "an older commit" : "the reviewed commit"}, not placed on this diff.`}
              </p>
            ) : null}
            {outsideFindings.length > 0 ? (
              <p className="text-xs text-muted-foreground">
                {outsideFindings.length === 1
                  ? "1 finding is on a line outside the changed hunks."
                  : `${outsideFindings.length} findings are on lines outside the changed hunks.`}
              </p>
            ) : null}
            {unanchoredFindings.map((f) => (
              <div key={f.id}>{renderFinding(f.id)}</div>
            ))}
          </div>
        ) : null}
        {outdatedThreads.length > 0 ? (
          <OutdatedThreadsSection threads={outdatedThreads} />
        ) : null}
      </div>
    </section>
  );
}

/**
 * Collapsed fallback for review threads whose anchor line no longer
 * exists in the current patch — Pierre silently drops these from the
 * inline annotation pass, so without this fallback they vanish from
 * the UI entirely. Rendered below the diff body in the same file
 * shell. Mirrors GitHub's "Outdated comments" affordance.
 */
function OutdatedThreadsSection({ threads }: { threads: PRCommentThread[] }) {
  const [open, setOpen] = useState(false);
  const lines = threads
    .map((t) => t.originalLine ?? t.line)
    .filter((n): n is number => n != null)
    .sort((a, b) => a - b);
  const lineSummary = lines.length > 0 ? ` (originally on line${lines.length === 1 ? "" : "s"} ${lines.join(", ")})` : "";
  return (
    <details
      className="border-t bg-muted/20"
      open={open}
      onToggle={(event) => setOpen((event.target as HTMLDetailsElement).open)}
      data-testid="pr-diff-outdated-threads"
    >
      <summary className="group flex cursor-pointer items-center gap-2 px-3 py-2 text-xs text-muted-foreground hover:text-foreground">
        {open ? (
          <ChevronDown className="size-3.5" aria-hidden />
        ) : (
          <ChevronRight className="size-3.5" aria-hidden />
        )}
        <span>
          {threads.length} outdated {threads.length === 1 ? "comment" : "comments"}
          {lineSummary}
        </span>
      </summary>
      <div className="border-t px-3 py-2">
        {threads.map((t) => (
          <PrCommentThread key={t.rootId} thread={t} />
        ))}
      </div>
    </details>
  );
}

export const PrDiffFile = memo(PrDiffFileImpl);
PrDiffFile.displayName = "PrDiffFile";
