"use client";

import { forwardRef, memo, useCallback, useMemo, useState } from "react";
import { PatchDiff } from "@pierre/diffs/react";
import type { DiffLineAnnotation, GetHoveredLineResult } from "@pierre/diffs";
import { ChevronDown, ChevronRight, ExternalLink, FileWarning } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type {
  PRCommentThread,
  PRFile,
  PRFileStatus,
} from "@/lib/api/pr-diff";

import { PrAddCommentButton } from "../comments/pr-add-comment-button";
import { PrCommentThread } from "../comments/pr-comment-thread";
import { PROriginatingPill } from "../stack/pr-originating-pill";

export type DiffStyle = "split" | "unified";
export type ThemeType = "system" | "light" | "dark";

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
}

const STATUS_CLASS: Record<PRFileStatus, string> = {
  added: "border-surface-success-border text-surface-success-foreground",
  removed: "border-surface-error-border text-surface-error-foreground",
  renamed: "border-surface-info-border text-surface-info-foreground",
  copied: "border-surface-info-border text-surface-info-foreground",
  modified: "",
  changed: "",
  unchanged: "",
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

function PrDiffFileImpl(
  { fileId, file, diffStyle, themeType, expanded, threads, originatingPR }: PrDiffFileProps,
  ref: React.ForwardedRef<HTMLElement>
) {
  // Per-file collapse defaults to "open" but follows the global `expanded`
  // toggle if the user clicks "Collapse all" / "Expand all".
  const [open, setOpen] = useState(true);
  const effectiveOpen = expanded && open;
  const unifiedPatch = useMemo(() => buildUnifiedPatch(file), [file]);

  // Map our thread shape onto `@pierre/diffs` annotation slots. The library
  // mounts our `renderAnnotation` outside the Shadow DOM, so Tailwind reaches
  // the child component. GitHub's `side` enum maps directly to pierre's
  // `additions` / `deletions` axes.
  const annotations = useMemo<DiffLineAnnotation<PRCommentThread>[]>(() => {
    if (!threads || threads.length === 0) return [];
    const out: DiffLineAnnotation<PRCommentThread>[] = [];
    for (const t of threads) {
      const anchor = t.line ?? t.originalLine;
      if (anchor == null) {
        // Should not happen with valid GitHub data; emit once per render and
        // skip the annotation so we don't crash @pierre/diffs.
        if (typeof console !== "undefined") {
          console.warn(
            `[pr-companion] thread ${t.rootId} on ${t.path} has no anchor line; skipping annotation`
          );
        }
        continue;
      }
      out.push({
        side: t.side === "LEFT" ? "deletions" : "additions",
        lineNumber: anchor,
        metadata: t,
      });
    }
    return out;
  }, [threads]);

  const renderAnnotation = useMemo(
    () =>
      function renderAnnotation(
        annotation: DiffLineAnnotation<PRCommentThread>
      ) {
        if (!annotation.metadata) return null;
        return <PrCommentThread thread={annotation.metadata} />;
      },
    []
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
      className="scroll-mt-24 overflow-hidden rounded-md border bg-background"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/40 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={() => setOpen((prev) => !prev)}
            aria-expanded={effectiveOpen}
            aria-controls={`${fileId}-body`}
            className="-ml-1.5 size-7 p-0"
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
          <Badge
            variant="outline"
            className={cn("text-[10px]", STATUS_CLASS[file.status])}
          >
            {STATUS_LABEL[file.status] || file.status}
          </Badge>
          <span className="text-[11px] tabular-nums text-muted-foreground">
            <span className="text-surface-success-foreground">+{file.additions}</span>{" "}
            <span className="text-surface-error-foreground">-{file.deletions}</span>
          </span>
          {file.blob_url ? (
            <Button asChild variant="ghost" size="xs">
              <a href={file.blob_url} target="_blank" rel="noreferrer">
                GitHub
                <ExternalLink className="size-3" aria-hidden />
              </a>
            </Button>
          ) : null}
        </div>
      </header>
      <div id={`${fileId}-body`} hidden={!effectiveOpen}>
        {unifiedPatch ? (
          <PatchDiff<PRCommentThread>
            patch={unifiedPatch}
            disableWorkerPool
            options={{
              diffStyle,
              themeType,
              theme: { light: "pierre-light", dark: "pierre-dark" },
              expandUnchanged: false,
              hunkSeparators: "line-info",
            }}
            lineAnnotations={annotations}
            renderAnnotation={renderAnnotation}
            renderGutterUtility={renderGutterUtility}
          />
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
      </div>
    </section>
  );
}

export const PrDiffFile = memo(forwardRef(PrDiffFileImpl));
PrDiffFile.displayName = "PrDiffFile";
