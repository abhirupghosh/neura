"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import {
  Columns2,
  FileText,
  Maximize2,
  Minimize2,
  Moon,
  Rows3,
  Sun,
  SunMoon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  fetchPRComments,
  fetchPRFiles,
  groupCommentsIntoThreads,
  type PRCommentsResponse,
  type PRCommentThread,
} from "@/lib/api/pr-diff";
import {
  PRWriteProvider,
  type PRWriteToast,
} from "@/components/pr-companion/comments/pr-write-context";
import { PrWriteToasts, usePrWriteToastBus } from "@/components/pr-companion/comments/pr-write-toasts";

import { PrDiffError } from "./pr-diff-error";
import { PrDiffFile, type DiffStyle, type ThemeType } from "./pr-diff-file";
import { PrDiffLoading } from "./pr-diff-loading";
import { PrFileTree } from "./pr-file-tree";
import { useMediaQuery } from "./use-media-query";
import { PRStackNavBar } from "../stack/pr-stack-nav-bar";
import { useOriginatingPRFiles } from "../stack/use-originating-pr-files";

interface PrDiffViewProps {
  owner: string;
  repo: string;
  prNumber: number;
}

export function PrDiffView({ owner, repo, prNumber }: PrDiffViewProps) {
  const { data, error, isLoading } = useSWR(
    ["pr-files", owner, repo, prNumber],
    () => fetchPRFiles(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );

  // Inline review comments fetched separately so the diff renders ASAP even
  // if the GraphQL state merge stalls. SWR dedupes the second request when
  // the user navigates back.
  const commentsKey = useMemo(
    () => ["pr-comments", owner, repo, prNumber] as const,
    [owner, repo, prNumber],
  );
  const { data: commentsData, mutate: mutateComments } = useSWR(
    commentsKey,
    () => fetchPRComments(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );

  // SWR's global `mutate` is used to invalidate sibling caches (files, diff,
  // reviews) on a 409 stale-SHA without needing a hook per key.
  const { mutate: globalMutate } = useSWRConfig();
  const { notify, toasts } = usePrWriteToastBus();

  const writeContextValue = useMemo(
    () => ({
      owner,
      repo,
      number: prNumber,
      commentsKey,
      mutateComments: async (
        fn: (prev: PRCommentsResponse | undefined) => PRCommentsResponse | undefined,
      ) =>
        mutateComments(fn, {
          revalidate: false,
          populateCache: true,
        }),
      refetchAfterStaleSha: async () => {
        // The 409 path: ask SWR to revalidate everything the diff page
        // depends on so the user sees the new head before retrying.
        await Promise.all([
          mutateComments(),
          globalMutate(["pr-files", owner, repo, prNumber]),
          globalMutate(["pr-diff", owner, repo, prNumber]),
          globalMutate(["pr-reviews", owner, repo, prNumber]),
        ]);
      },
      notify: (toast: PRWriteToast) => notify(toast),
    }),
    [owner, repo, prNumber, commentsKey, mutateComments, globalMutate, notify],
  );

  // User-controlled filter: resolved threads show by default because the
  // ticket requires them to be visible on the diff. Toggling it off mirrors
  // GitHub's "Show resolved conversations" preference.
  const [showResolved, setShowResolved] = useState(true);

  // Auto-switch to unified below 900px. The user toggle still wins when set
  // explicitly via the buttons.
  const isNarrow = useMediaQuery("(max-width: 899px)");
  const [diffStyleOverride, setDiffStyleOverride] = useState<DiffStyle | null>(null);
  const effectiveDiffStyle: DiffStyle =
    diffStyleOverride ?? (isNarrow ? "unified" : "split");

  // App is dark-only (`<html class="dark">` in layout.tsx). Default Pierre to
  // "dark" so its Shadow-DOM `light-dark()` color-scheme resolves to the dark
  // branch — otherwise the diff host renders white on headless Chromium where
  // OS preference is unset. User can still flip via the toolbar.
  const [themeType, setThemeType] = useState<ThemeType>("dark");
  const [expanded, setExpanded] = useState(true);
  const [activeFileId, setActiveFileId] = useState<string | undefined>();

  const containerRef = useRef<HTMLDivElement | null>(null);
  const fileRefs = useRef<Map<string, HTMLElement>>(new Map());

  const handleSelect = useCallback((fileId: string) => {
    setActiveFileId(fileId);
    const target =
      fileRefs.current.get(fileId) ??
      (typeof document !== "undefined" ? document.getElementById(fileId) : null);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (typeof window !== "undefined") {
      window.location.hash = fileId;
    }
  }, []);

  // Track the most-visible file for breadcrumb / file-tree highlight.
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
        if (visible[0]?.target?.id) {
          setActiveFileId(visible[0].target.id);
        }
      },
      { rootMargin: "-40% 0px -55% 0px", threshold: [0, 0.25, 0.5, 1] }
    );
    fileRefs.current.forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [data]);

  const registerRef = useCallback((fileId: string) => {
    return (node: HTMLElement | null) => {
      if (node) {
        fileRefs.current.set(fileId, node);
      } else {
        fileRefs.current.delete(fileId);
      }
    };
  }, []);

  const files = useMemo(() => data?.files ?? [], [data]);

  // Phase 9: filename → originating parent PR for the "from #N" badge.
  // The hook safely returns an empty Map when no stack provider is
  // mounted or the current PR is lone, so we can use it unconditionally.
  const originatingPRByFile = useOriginatingPRFiles();

  const threads = useMemo<PRCommentThread[]>(
    () => (commentsData ? groupCommentsIntoThreads(commentsData.inline) : []),
    [commentsData]
  );

  const summary = useMemo(() => {
    let resolved = 0;
    let outdated = 0;
    for (const t of threads) {
      if (t.resolved) resolved++;
      if (t.outdated) outdated++;
    }
    return { total: threads.length, resolved, outdated };
  }, [threads]);

  // Filter threads after computing summary so the counts always reflect the
  // full server state, not the local toggle.
  const visibleThreads = useMemo(
    () => (showResolved ? threads : threads.filter((t) => !t.resolved)),
    [threads, showResolved]
  );

  const threadsByPath = useMemo(() => {
    const map = new Map<string, PRCommentThread[]>();
    for (const t of visibleThreads) {
      const list = map.get(t.path);
      if (list) list.push(t);
      else map.set(t.path, [t]);
    }
    return map;
  }, [visibleThreads]);

  if (isLoading) {
    return <PrDiffLoading />;
  }
  if (error) {
    return (
      <PrDiffError message={error instanceof Error ? error.message : undefined} />
    );
  }
  if (files.length === 0) {
    return (
      <div className="rounded-lg border bg-card p-6 text-center text-sm text-muted-foreground">
        No changed files in this PR.
      </div>
    );
  }

  return (
    <PRWriteProvider value={writeContextValue}>
    <PrWriteToasts toasts={toasts} />
    <PRStackNavBar />
    <section
      ref={containerRef}
      aria-labelledby="pr-diff-heading"
      data-testid="pr-diff-view"
      className="rounded-lg border bg-card p-4 text-card-foreground"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b pb-3">
        <div className="flex min-w-0 items-start gap-2">
          <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md bg-muted">
            <FileText className="size-4 text-muted-foreground" aria-hidden />
          </div>
          <div className="min-w-0">
            <h2 id="pr-diff-heading" className="text-base font-semibold">
              Diff
            </h2>
            <p className="mt-0.5 text-sm text-muted-foreground">
              {files.length} changed {files.length === 1 ? "file" : "files"}.{" "}
              Syntax-highlighted preview via @pierre/diffs.
            </p>
            {summary.total > 0 ? (
              <p
                className="mt-1 text-xs text-muted-foreground"
                data-testid="pr-diff-comments-summary"
              >
                {summary.total} {summary.total === 1 ? "comment" : "comments"}
                {summary.resolved > 0 ? ` · ${summary.resolved} resolved` : ""}
                {summary.outdated > 0 ? ` · ${summary.outdated} outdated` : ""}
              </p>
            ) : null}
          </div>
          {data?.has_more ? (
            <Badge variant="outline" className="ml-2 text-[10px]">
              First page only
            </Badge>
          ) : null}
        </div>
        <DiffToolbar
          diffStyle={effectiveDiffStyle}
          setDiffStyle={setDiffStyleOverride}
          themeType={themeType}
          setThemeType={setThemeType}
          expanded={expanded}
          toggleExpanded={() => setExpanded((prev) => !prev)}
          showResolved={showResolved}
          setShowResolved={setShowResolved}
          hasResolved={summary.resolved > 0}
        />
      </header>

      <div className="mt-4 grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-6rem)]">
          <PrFileTree
            files={files}
            activeFileId={activeFileId}
            onSelect={handleSelect}
            originatingPRByFile={originatingPRByFile}
          />
        </aside>
        <div className="min-w-0 space-y-3">
          {files.map((file, index) => {
            const fileId = `file-${index}`;
            return (
              <PrDiffFile
                key={fileId}
                ref={registerRef(fileId)}
                fileId={fileId}
                file={file}
                diffStyle={effectiveDiffStyle}
                themeType={themeType}
                expanded={expanded}
                threads={threadsByPath.get(file.filename)}
                originatingPR={originatingPRByFile.get(file.filename)}
              />
            );
          })}
        </div>
      </div>
    </section>
    </PRWriteProvider>
  );
}

interface DiffToolbarProps {
  diffStyle: DiffStyle;
  setDiffStyle: (style: DiffStyle | null) => void;
  themeType: ThemeType;
  setThemeType: (theme: ThemeType) => void;
  expanded: boolean;
  toggleExpanded: () => void;
  showResolved: boolean;
  setShowResolved: (next: boolean) => void;
  hasResolved: boolean;
}

function DiffToolbar({
  diffStyle,
  setDiffStyle,
  themeType,
  setThemeType,
  expanded,
  toggleExpanded,
  showResolved,
  setShowResolved,
  hasResolved,
}: DiffToolbarProps) {
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="toolbar" aria-label="Diff controls">
      <div className="inline-flex overflow-hidden rounded-md border" role="group" aria-label="Diff style">
        <button
          type="button"
          data-testid="diff-style-split"
          onClick={() => setDiffStyle("split")}
          aria-pressed={diffStyle === "split"}
          className={cn(
            "inline-flex items-center gap-1 px-2 py-1 text-xs hover:bg-muted",
            diffStyle === "split" && "bg-muted font-medium"
          )}
        >
          <Columns2 className="size-3.5" aria-hidden />
          Split
        </button>
        <button
          type="button"
          data-testid="diff-style-unified"
          onClick={() => setDiffStyle("unified")}
          aria-pressed={diffStyle === "unified"}
          className={cn(
            "inline-flex items-center gap-1 border-l px-2 py-1 text-xs hover:bg-muted",
            diffStyle === "unified" && "bg-muted font-medium"
          )}
        >
          <Rows3 className="size-3.5" aria-hidden />
          Unified
        </button>
      </div>
      <div className="inline-flex overflow-hidden rounded-md border" role="group" aria-label="Theme">
        <ThemeToggleButton
          icon={Sun}
          label="Light"
          active={themeType === "light"}
          onClick={() => setThemeType("light")}
        />
        <ThemeToggleButton
          icon={SunMoon}
          label="System"
          active={themeType === "system"}
          onClick={() => setThemeType("system")}
          bordered
        />
        <ThemeToggleButton
          icon={Moon}
          label="Dark"
          active={themeType === "dark"}
          onClick={() => setThemeType("dark")}
          bordered
        />
      </div>
      {hasResolved ? (
        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1 text-xs hover:bg-muted">
          <input
            type="checkbox"
            checked={showResolved}
            onChange={(e) => setShowResolved(e.target.checked)}
            className="size-3 accent-primary"
            data-testid="pr-diff-show-resolved"
          />
          <span>Show resolved</span>
        </label>
      ) : null}
      <Button variant="outline" size="sm" onClick={toggleExpanded}>
        {expanded ? (
          <>
            <Minimize2 className="size-3.5" aria-hidden />
            Collapse all
          </>
        ) : (
          <>
            <Maximize2 className="size-3.5" aria-hidden />
            Expand all
          </>
        )}
      </Button>
    </div>
  );
}

function ThemeToggleButton({
  icon: Icon,
  label,
  active,
  onClick,
  bordered = false,
}: {
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  label: string;
  active: boolean;
  onClick: () => void;
  bordered?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      title={label}
      className={cn(
        "inline-flex items-center gap-1 px-2 py-1 text-xs hover:bg-muted",
        bordered && "border-l",
        active && "bg-muted font-medium"
      )}
    >
      <Icon className="size-3.5" aria-hidden />
      <span className="sr-only">{label}</span>
    </button>
  );
}
