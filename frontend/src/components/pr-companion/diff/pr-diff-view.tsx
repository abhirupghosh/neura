"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import useSWR, { useSWRConfig } from "swr";
import {
  ChevronLeft,
  ChevronRight,
  Columns2,
  FileText,
  ListTree,
  Maximize2,
  Minimize2,
  Moon,
  Rows3,
  Sun,
  SunMoon,
} from "lucide-react";
import { severityRank } from "@/lib/reviews/verdict";
import { loadReviewedFiles, saveReviewedFiles } from "@/lib/reviews/reviewed-files";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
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
import {
  PrDiffFile,
  type DiffStyle,
  type InlineDiffFinding,
  type ThemeType,
} from "./pr-diff-file";
import { PrDiffLoading } from "./pr-diff-loading";
import { PrFileTree, type FileFindingBadge } from "./pr-file-tree";
import { useMediaQuery } from "./use-media-query";
import { PRStackNavBar } from "../stack/pr-stack-nav-bar";
import { useOriginatingPRFiles } from "../stack/use-originating-pr-files";

/** A review finding placed on the diff (review mode). */
export interface DiffReviewFinding extends InlineDiffFinding {
  path: string;
  severity: string;
  /** The commit its line numbers belong to; placed only on a diff of that commit. */
  anchorSha?: string | null;
}

/**
 * Review mode (the Reviews Code tab): findings inline under their lines,
 * finding badges and a filter in the file tree, a file N of M stepper, and a
 * per-file Reviewed mark kept in this browser. Absent on the PR Companion.
 */
export interface DiffReviewOptions {
  findings: DiffReviewFinding[];
  renderFinding: (findingId: string) => ReactNode;
  /** GitHub review threads already shown as findings (root comment ids). */
  hiddenThreadRootIds?: ReadonlySet<number>;
  /**
   * localStorage key for the Reviewed marks (see `reviewedFilesKey`), or a
   * function of the head the loaded diff shows, so marks follow the diff on screen.
   */
  reviewedKey: string | ((diffHeadSha: string | null) => string);
  /**
   * The PR head the caller knows of. A loaded diff of another head is fetched
   * again (the file list is cached per PR, not per head).
   */
  expectedHeadSha?: string | null;
  /** Scroll to this file (and finding) once the diff has loaded. */
  focus?: { path: string; findingId?: string } | null;
  /** False when the findings were made on an older head than the diff shows. */
  anchorFindings?: boolean;
  /** Show only these files (a narrative behavior change's scope); null shows all. */
  scopePaths?: readonly string[] | null;
  /** Called with how many `scopePaths` the loaded file list holds. */
  onScopeCount?: (present: number) => void;
}

interface PrDiffViewProps {
  owner: string;
  repo: string;
  prNumber: number;
  review?: DiffReviewOptions;
}

interface DiffUiState {
  showResolved: boolean;
  diffStyleOverride: DiffStyle | null;
  fileTreeSheetOpen: boolean;
  themeType: ThemeType;
  expanded: boolean;
  activeFileId: string | undefined;
}

type DiffUiAction =
  | { type: "show-resolved"; value: boolean }
  | { type: "diff-style"; value: DiffStyle | null }
  | { type: "file-tree-sheet"; open: boolean }
  | { type: "theme"; value: ThemeType }
  | { type: "toggle-expanded" }
  | { type: "active-file"; fileId: string | undefined };

const INITIAL_DIFF_UI_STATE: DiffUiState = {
  showResolved: true,
  diffStyleOverride: null,
  fileTreeSheetOpen: false,
  themeType: "dark",
  expanded: true,
  activeFileId: undefined,
};

function diffUiReducer(state: DiffUiState, action: DiffUiAction): DiffUiState {
  switch (action.type) {
    case "show-resolved":
      return { ...state, showResolved: action.value };
    case "diff-style":
      return { ...state, diffStyleOverride: action.value };
    case "file-tree-sheet":
      return { ...state, fileTreeSheetOpen: action.open };
    case "theme":
      return { ...state, themeType: action.value };
    case "toggle-expanded":
      return { ...state, expanded: !state.expanded };
    case "active-file":
      return { ...state, activeFileId: action.fileId };
  }
}

/** Back-off between re-reads of a file list that lags the PR head. */
export const REFETCH_DELAYS_MS = [0, 3_000, 10_000];

function fileRefMap(
  ref: React.MutableRefObject<Map<string, HTMLElement> | null>,
): Map<string, HTMLElement> {
  if (!ref.current) ref.current = new Map();
  return ref.current;
}

export function PrDiffView({ owner, repo, prNumber, review }: PrDiffViewProps) {
  const { data, error, isLoading, isValidating: filesValidating } = useSWR(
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

  const [uiState, dispatchUi] = useReducer(
    diffUiReducer,
    INITIAL_DIFF_UI_STATE,
  );
  const {
    showResolved,
    diffStyleOverride,
    fileTreeSheetOpen,
    themeType,
    expanded,
    activeFileId,
  } = uiState;

  // Auto-switch to unified below 900px. The user toggle still wins when set
  // explicitly via the buttons — EXCEPT on phone-class viewports (<768px,
  // Tailwind `md`), where split-mode is unreadable on a 5-inch screen and
  // we hard-lock unified regardless of the override (Phase 3, NEURA-505).
  const isNarrow = useMediaQuery("(max-width: 899px)");
  const isPhone = useMediaQuery("(max-width: 767px)");
  // `<lg` (1023px and below) is where the file tree column collapses into a
  // bottom Sheet so the diff body can claim full viewport width on tablets
  // and phones. Mirrors the `lg:grid-cols-[260px_1fr]` gate on the layout.
  const isCompactLayout = useMediaQuery("(max-width: 1023px)");
  const effectiveDiffStyle: DiffStyle = isPhone
    ? "unified"
    : (diffStyleOverride ?? (isNarrow ? "unified" : "split"));

  // App is dark-only (`<html class="dark">` in layout.tsx). Default Pierre to
  // "dark" so its Shadow-DOM `light-dark()` color-scheme resolves to the dark
  // branch — otherwise the diff host renders white on headless Chromium where
  // OS preference is unset. User can still flip via the toolbar.
  const containerRef = useRef<HTMLDivElement | null>(null);
  const fileRefs = useRef<Map<string, HTMLElement> | null>(null);

  const handleSelect = useCallback((fileId: string) => {
    dispatchUi({ type: "active-file", fileId });
    // Always close the mobile file-tree Sheet after a selection. Cheap on
    // desktop (the Sheet isn't mounted) and prevents the overlay from
    // covering the diff the user just navigated to on phone/tablet.
    dispatchUi({ type: "file-tree-sheet", open: false });
    const target =
      fileRefMap(fileRefs).get(fileId) ??
      (typeof document !== "undefined" ? document.getElementById(fileId) : null);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (typeof window !== "undefined") {
      window.location.hash = fileId;
    }
  }, []);

  // Track the most-visible file for breadcrumb / file-tree highlight. File
  // nodes join and leave the observer as they mount and unmount (the review
  // filter remounts them), not only when the data changes.
  const observerRef = useRef<IntersectionObserver | null>(null);
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
        if (visible[0]?.target?.id) {
          dispatchUi({ type: "active-file", fileId: visible[0].target.id });
        }
      },
      { rootMargin: "-40% 0px -55% 0px", threshold: [0, 0.25, 0.5, 1] }
    );
    observerRef.current = observer;
    fileRefMap(fileRefs).forEach((node) => observer.observe(node));
    return () => {
      observer.disconnect();
      observerRef.current = null;
    };
  }, []);

  // One stable callback per file: a new callback each render would make React
  // detach and reattach every node, and each observe() fires an observer
  // notification that re-renders this view again.
  const refCallbacks = useRef<Map<string, (node: HTMLElement | null) => void>>(new Map());
  const registerRef = useCallback((fileId: string) => {
    let callback = refCallbacks.current.get(fileId);
    if (!callback) {
      callback = (node: HTMLElement | null) => {
        const refs = fileRefMap(fileRefs);
        const previous = refs.get(fileId);
        if (previous && previous !== node) observerRef.current?.unobserve(previous);
        if (node) {
          refs.set(fileId, node);
          if (node !== previous) observerRef.current?.observe(node);
        } else {
          refs.delete(fileId);
        }
      };
      refCallbacks.current.set(fileId, callback);
    }
    return callback;
  }, []);

  const files = useMemo(() => data?.files ?? [], [data]);

  // Phase 9: filename → originating parent PR for the "from #N" badge.
  // The hook safely returns an empty Map when no stack provider is
  // mounted or the current PR is lone, so we can use it unconditionally.
  const originatingPRByFile = useOriginatingPRFiles();

  const threads = useMemo<PRCommentThread[]>(
    () =>
      Array.isArray(commentsData?.inline)
        ? groupCommentsIntoThreads(commentsData.inline)
        : [],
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
  // full server state, not the local toggle. Review mode also drops the
  // GitHub threads that are a finding's own posted comment (shown as the
  // finding card instead).
  const hiddenThreadRootIds = review?.hiddenThreadRootIds;
  const visibleThreads = useMemo(
    () =>
      threads.filter(
        (t) =>
          (showResolved || !t.resolved) && !(hiddenThreadRootIds?.has(t.rootId) ?? false)
      ),
    [threads, showResolved, hiddenThreadRootIds]
  );

  // The commit the loaded file list shows; null when the backend does not say.
  const diffHeadSha = data?.head_sha ?? null;
  // The file list is cached per PR: when the caller knows of a newer head, read
  // it again, backing off while GitHub still serves the older one (findings
  // stay listed, not placed, meanwhile). After the last try the view says so.
  const expectedHeadSha = review?.expectedHeadSha ?? null;
  const [refetch, setRefetch] = useState<{ head: string | null; attempts: number }>({
    head: null,
    attempts: 0,
  });
  const headBehind = !!expectedHeadSha && !!diffHeadSha && diffHeadSha !== expectedHeadSha;
  const attempts = refetch.head === expectedHeadSha ? refetch.attempts : 0;
  useEffect(() => {
    if (!headBehind || attempts >= REFETCH_DELAYS_MS.length) return;
    const timer = window.setTimeout(() => {
      setRefetch({ head: expectedHeadSha, attempts: attempts + 1 });
      void globalMutate(["pr-files", owner, repo, prNumber]);
      void mutateComments();
    }, REFETCH_DELAYS_MS[attempts]);
    return () => window.clearTimeout(timer);
  }, [headBehind, attempts, expectedHeadSha, globalMutate, mutateComments, owner, repo, prNumber]);
  // Said only once the last re-read has come back, not while it is in flight.
  const diffBehind = headBehind && attempts >= REFETCH_DELAYS_MS.length && !filesValidating;
  // A list of removed files only carries no head SHA, so a lag cannot be
  // detected: re-read it once whenever the expected head moves on.
  const unversionedHead = useRef<string | null>(null);
  const unversioned = !!data && !diffHeadSha && !!expectedHeadSha;
  useEffect(() => {
    if (!unversioned || unversionedHead.current === expectedHeadSha) return;
    const first = unversionedHead.current === null;
    unversionedHead.current = expectedHeadSha;
    // The first sighting is the head this list was loaded for.
    if (first) return;
    void globalMutate(["pr-files", owner, repo, prNumber]);
    void mutateComments();
  }, [unversioned, expectedHeadSha, globalMutate, mutateComments, owner, repo, prNumber]);

  const reviewState = useReviewDiffState(review, files, diffHeadSha, !!data);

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
    // Findings kept from an earlier head still need a place when a push
    // reverted every change out of the PR.
    return (
      <div className="space-y-3">
        <div className="rounded-lg border bg-card p-6 text-center text-sm text-muted-foreground">
          No changed files in this PR.
        </div>
        <MissingFindings reviewState={reviewState} hasMore={false} />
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
      className="min-w-0 max-w-full overflow-hidden rounded-lg border bg-card p-4 text-card-foreground"
    >
      <DiffHeader
        files={files}
        hasMore={data?.has_more ?? false}
        summary={summary}
        diffStyle={effectiveDiffStyle}
        setDiffStyle={(value) => dispatchUi({ type: "diff-style", value })}
        diffStyleLocked={isPhone}
        themeType={themeType}
        setThemeType={(value) => dispatchUi({ type: "theme", value })}
        expanded={expanded}
        toggleExpanded={() => dispatchUi({ type: "toggle-expanded" })}
        showResolved={showResolved}
        setShowResolved={(value) => dispatchUi({ type: "show-resolved", value })}
      />

      {/*
        Mobile file-tree trigger. Pinned to the top of the diff scroll
        column on `<lg`, hidden on desktop. Tapping opens a side Sheet
        from the right with the same `<PrFileTree>` content; selecting a
        file closes the Sheet (see `handleSelect` above) and scrolls the
        target file into view.
      */}
      {isCompactLayout ? (
        <MobileFileTreeSheet
          files={files}
          open={fileTreeSheetOpen}
          onOpenChange={(open) => dispatchUi({ type: "file-tree-sheet", open })}
          activeFileId={activeFileId}
          onSelect={handleSelect}
          originatingPRByFile={originatingPRByFile}
          review={reviewState}
        />
      ) : null}

      {diffBehind ? (
        <p
          className="mt-3 rounded-md border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs text-surface-warning-foreground"
          data-testid="pr-diff-behind-head"
        >
          This diff is behind the PR head {expectedHeadSha!.slice(0, 7)} (GitHub still lists{" "}
          {diffHeadSha!.slice(0, 7)}). Reload later to see the newest files.
        </p>
      ) : null}

      <MissingFindings reviewState={reviewState} hasMore={data?.has_more ?? false} />

      {reviewState ? (
        <FileStepper
          files={files}
          visible={reviewState.visible}
          activeFileId={activeFileId}
          onSelect={handleSelect}
        />
      ) : null}

      <DiffBody
        files={files}
        activeFileId={activeFileId}
        onSelect={handleSelect}
        originatingPRByFile={originatingPRByFile}
        diffStyle={effectiveDiffStyle}
        themeType={themeType}
        expanded={expanded}
        threadsByPath={threadsByPath}
        registerRef={registerRef}
        review={reviewState}
      />
    </section>
    </PRWriteProvider>
  );
}

// ---------------------------------------------------------------------------
// DiffHeader — the <header> section of the diff card.
// ---------------------------------------------------------------------------

interface DiffHeaderProps {
  files: import("@/lib/api/pr-diff").PRFile[];
  hasMore: boolean;
  summary: { total: number; resolved: number; outdated: number };
  diffStyle: DiffStyle;
  setDiffStyle: (style: DiffStyle | null) => void;
  diffStyleLocked: boolean;
  themeType: ThemeType;
  setThemeType: (theme: ThemeType) => void;
  expanded: boolean;
  toggleExpanded: () => void;
  showResolved: boolean;
  setShowResolved: (next: boolean) => void;
}

/** Findings on files the loaded diff does not show (renamed, reverted, or past the page cap). */
function MissingFindings({
  reviewState,
  hasMore,
}: {
  reviewState: ReviewDiffState | null;
  hasMore: boolean;
}) {
  if (!reviewState || reviewState.missingFindings.length === 0) return null;
  const count = reviewState.missingFindings.length;
  return (
    <div className="mt-3 space-y-2 rounded-md border px-3 py-2" data-testid="pr-diff-missing-findings">
      <p className="text-xs text-muted-foreground">
        {count === 1
          ? "1 finding is on a file this diff does not show"
          : `${count} findings are on files this diff does not show`}{" "}
        (renamed, reverted or from an older commit).
        {hasMore ? " The diff lists only the first page of files, so some may be past it." : ""}
      </p>
      {reviewState.missingFindings.map((f) => (
        <div key={f.id}>{reviewState.renderFinding(f.id)}</div>
      ))}
    </div>
  );
}

function DiffHeader({
  files,
  hasMore,
  summary,
  diffStyle,
  setDiffStyle,
  diffStyleLocked,
  themeType,
  setThemeType,
  expanded,
  toggleExpanded,
  showResolved,
  setShowResolved,
}: DiffHeaderProps) {
  return (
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
        {hasMore ? (
          <Badge variant="outline" className="ml-2">
            <span className="text-3xs">First page only</span>
          </Badge>
        ) : null}
      </div>
      <DiffToolbar
        diffStyle={diffStyle}
        setDiffStyle={setDiffStyle}
        // Phase 3: lock the diff-style toggle on phone widths so users
        // can't flip back to a split view that won't render legibly.
        diffStyleLocked={diffStyleLocked}
        themeType={themeType}
        setThemeType={setThemeType}
        expanded={expanded}
        toggleExpanded={toggleExpanded}
        showResolved={showResolved}
        setShowResolved={setShowResolved}
        hasResolved={summary.resolved > 0}
      />
    </header>
  );
}

// ---------------------------------------------------------------------------
// MobileFileTreeSheet — the compact-layout (<lg) Sheet trigger + content.
// ---------------------------------------------------------------------------

interface MobileFileTreeSheetProps {
  files: import("@/lib/api/pr-diff").PRFile[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeFileId: string | undefined;
  onSelect: (fileId: string) => void;
  originatingPRByFile: Map<string, number>;
  review?: ReviewDiffState | null;
}

function MobileFileTreeSheet({
  files,
  open,
  onOpenChange,
  activeFileId,
  onSelect,
  originatingPRByFile,
  review,
}: MobileFileTreeSheetProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <div className="mt-3 flex items-center justify-between gap-2 lg:hidden">
        <SheetTrigger asChild>
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="pr-diff-file-tree-trigger"
            aria-label={`Browse ${files.length} changed file${files.length === 1 ? "" : "s"}`}
          >
            <ListTree className="size-3.5" aria-hidden />
            Files
            <Badge
              variant="secondary"
              size="snug"
              className="feel-tabular ml-1 h-4"
            >
              <span className="text-3xs">{files.length}</span>
            </Badge>
          </Button>
        </SheetTrigger>
        {activeFileId ? (
          <span
            className="min-w-0 truncate font-mono text-2xs text-muted-foreground"
            data-testid="pr-diff-active-file-label"
          >
            {files[parseInt(activeFileId.replace("file-", ""), 10)]?.filename}
          </span>
        ) : null}
      </div>
      <SheetContent
        side="right"
        className="w-[85vw] max-w-[360px] gap-0 p-0"
        data-testid="pr-diff-file-tree-sheet"
      >
        <SheetHeader className="border-b">
          <SheetTitle>Changed files</SheetTitle>
          <SheetDescription>
            Tap a file to jump to it in the diff.
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-hidden p-2">
          <PrFileTree
            files={files}
            activeFileId={activeFileId}
            onSelect={onSelect}
            originatingPRByFile={originatingPRByFile}
            {...reviewTreeProps(review)}
          />
        </div>
      </SheetContent>
    </Sheet>
  );
}

// ---------------------------------------------------------------------------
// DiffBody — the two-column grid: desktop sidebar + scrollable file list.
// ---------------------------------------------------------------------------

interface DiffBodyProps {
  files: import("@/lib/api/pr-diff").PRFile[];
  activeFileId: string | undefined;
  onSelect: (fileId: string) => void;
  originatingPRByFile: Map<string, number>;
  diffStyle: DiffStyle;
  themeType: ThemeType;
  expanded: boolean;
  threadsByPath: Map<string, PRCommentThread[]>;
  registerRef: (fileId: string) => (node: HTMLElement | null) => void;
  review?: ReviewDiffState | null;
}

function DiffBody({
  files,
  activeFileId,
  onSelect,
  originatingPRByFile,
  diffStyle,
  themeType,
  expanded,
  threadsByPath,
  registerRef,
  review,
}: DiffBodyProps) {
  return (
    <div className="mt-4 grid min-w-0 max-w-full gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
      {/* Desktop sidebar — hidden under `lg` so the diff body owns full width */}
      <aside className="hidden lg:sticky lg:top-4 lg:block lg:max-h-[calc(100vh-6rem)]">
        <PrFileTree
          files={files}
          activeFileId={activeFileId}
          onSelect={onSelect}
          originatingPRByFile={originatingPRByFile}
          {...reviewTreeProps(review)}
        />
      </aside>
      <div className="min-w-0 max-w-full space-y-3">
        {files.map((file, index) => {
          const fileId = `file-${index}`;
          if (review && !review.visible(file)) return null;
          return (
            <PrDiffFile
              key={fileId}
              ref={registerRef(fileId)}
              fileId={fileId}
              file={file}
              diffStyle={diffStyle}
              themeType={themeType}
              expanded={expanded}
              threads={threadsByPath.get(file.filename)}
              originatingPR={originatingPRByFile.get(file.filename)}
              findings={review?.findingsByPath.get(file.filename)}
              renderFinding={review?.renderFinding}
              anchorFindings={review?.anchorFindings}
              reviewed={review?.reviewed.has(file.filename)}
              onReviewedChange={review?.setReviewed}
            />
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// DiffToolbar — the toolbar with style/theme/expand controls.
// ---------------------------------------------------------------------------

interface DiffToolbarProps {
  diffStyle: DiffStyle;
  setDiffStyle: (style: DiffStyle | null) => void;
  /** When true, both Split/Unified buttons are disabled (phone hard-lock). */
  diffStyleLocked?: boolean;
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
  diffStyleLocked = false,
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
      <address className="inline-flex overflow-hidden rounded-md border not-italic" aria-label="Diff style">
        <button
          type="button"
          data-testid="diff-style-split"
          onClick={() => setDiffStyle("split")}
          aria-pressed={diffStyle === "split"}
          disabled={diffStyleLocked}
          aria-disabled={diffStyleLocked || undefined}
          title={diffStyleLocked ? "Split view is unavailable on phone-class viewports" : "Split"}
          className={cn(
            "inline-flex items-center gap-1 px-2 py-1 text-xs hover:bg-muted",
            diffStyle === "split" && "bg-muted font-medium",
            diffStyleLocked && "cursor-not-allowed opacity-50 hover:bg-transparent"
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
          disabled={diffStyleLocked}
          aria-disabled={diffStyleLocked || undefined}
          className={cn(
            "inline-flex items-center gap-1 border-l px-2 py-1 text-xs hover:bg-muted",
            diffStyle === "unified" && "bg-muted font-medium",
            diffStyleLocked && "cursor-not-allowed opacity-80 hover:bg-muted"
          )}
        >
          <Rows3 className="size-3.5" aria-hidden />
          Unified
        </button>
      </address>
      <address className="inline-flex overflow-hidden rounded-md border not-italic" aria-label="Theme">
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
      </address>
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

// ---------------------------------------------------------------------------
// Review mode: findings per file, tree badges, file filter, Reviewed marks.
// ---------------------------------------------------------------------------

type PRFileT = import("@/lib/api/pr-diff").PRFile;

interface ReviewDiffState {
  findingsByPath: Map<string, InlineDiffFinding[]>;
  /** Findings on paths the loaded file list does not contain. */
  missingFindings: DiffReviewFinding[];
  findingBadges: Map<string, FileFindingBadge>;
  renderFinding: (findingId: string) => ReactNode;
  anchorFindings: boolean;
  visible: (file: PRFileT) => boolean;
  filter: string;
  setFilter: (value: string) => void;
  reviewed: ReadonlySet<string>;
  setReviewed: (filename: string, next: boolean) => void;
}

function useReviewDiffState(
  review: DiffReviewOptions | undefined,
  files: PRFileT[],
  diffHeadSha: string | null,
  loaded: boolean
): ReviewDiffState | null {
  const [filter, setFilter] = useState("");
  const keyOption = review?.reviewedKey;
  const reviewedKey =
    keyOption == null ? null : typeof keyOption === "function" ? keyOption(diffHeadSha) : keyOption;
  // Marks are keyed by head SHA; a new key starts from what that key stored.
  const [reviewedState, setReviewedState] = useState<{
    key: string | null;
    files: ReadonlySet<string>;
  }>(() => ({ key: reviewedKey, files: reviewedKey ? loadReviewedFiles(reviewedKey) : new Set() }));
  const reviewed =
    reviewedState.key === reviewedKey
      ? reviewedState.files
      : reviewedKey
        ? loadReviewedFiles(reviewedKey)
        : new Set<string>();

  const setReviewed = useCallback(
    (filename: string, next: boolean) => {
      if (!reviewedKey) return;
      setReviewedState((prev) => {
        const base = prev.key === reviewedKey ? prev.files : loadReviewedFiles(reviewedKey);
        const updated = new Set(base);
        if (next) updated.add(filename);
        else updated.delete(filename);
        saveReviewedFiles(reviewedKey, updated);
        return { key: reviewedKey, files: updated };
      });
    },
    [reviewedKey]
  );

  const findings = review?.findings;
  const { findingsByPath, findingBadges } = useMemo(() => {
    const byPath = new Map<string, InlineDiffFinding[]>();
    const badges = new Map<string, FileFindingBadge>();
    for (const f of findings ?? []) {
      const list = byPath.get(f.path);
      // Lines from another commit than the loaded diff would land on unrelated code.
      const stale = !!f.anchorSha && !!diffHeadSha && f.anchorSha.toLowerCase() !== diffHeadSha.toLowerCase();
      const inline = { id: f.id, side: f.side, line: f.line, stale };
      if (list) list.push(inline);
      else byPath.set(f.path, [inline]);
      const badge = badges.get(f.path);
      if (!badge) badges.set(f.path, { count: 1, severity: f.severity });
      else {
        badge.count += 1;
        if (severityRank(f.severity) < severityRank(badge.severity)) badge.severity = f.severity;
      }
    }
    return { findingsByPath: byPath, findingBadges: badges };
  }, [findings, diffHeadSha]);

  const missingFindings = useMemo(() => {
    const paths = new Set(files.map((f) => f.filename));
    return (findings ?? []).filter((f) => !paths.has(f.path));
  }, [findings, files]);

  const needle = filter.trim().toLowerCase();
  const scopePaths = review?.scopePaths;
  const scope = useMemo(() => (scopePaths ? new Set(scopePaths) : null), [scopePaths]);
  const visible = useCallback(
    (file: PRFileT) =>
      (!scope || scope.has(file.filename)) && (!needle || file.filename.toLowerCase().includes(needle)),
    [needle, scope]
  );
  const onScopeCount = review?.onScopeCount;
  useEffect(() => {
    if (!loaded || !scope || !onScopeCount) return;
    onScopeCount(files.filter((f) => scope.has(f.filename)).length);
  }, [loaded, scope, files, onScopeCount]);

  // Scroll to the focused file, then to the finding card inside it, once the
  // files have rendered. Retries while the lazy diff islands mount.
  const focusPath = review?.focus?.path ?? null;
  const focusFinding = review?.focus?.findingId ?? null;
  const fileIndex = focusPath ? files.findIndex((f) => f.filename === focusPath) : -1;
  useEffect(() => {
    // A finding on a file the diff does not show is listed above the files.
    if ((fileIndex < 0 && !focusFinding) || typeof document === "undefined") return;
    const timers = [0, 150, 500, 1200].map((ms) =>
      window.setTimeout(() => {
        const target =
          (focusFinding && document.getElementById(`review-finding-${focusFinding}`)) ||
          document.getElementById(`file-${fileIndex}`);
        target?.scrollIntoView({ block: "start" });
      }, ms)
    );
    // The user taking over the scroll ends the re-snapping.
    const stop = () => timers.forEach((id) => window.clearTimeout(id));
    const opts = { capture: true, passive: true } as const;
    window.addEventListener("wheel", stop, opts);
    window.addEventListener("touchstart", stop, opts);
    window.addEventListener("keydown", stop, opts);
    return () => {
      stop();
      window.removeEventListener("wheel", stop, opts);
      window.removeEventListener("touchstart", stop, opts);
      window.removeEventListener("keydown", stop, opts);
    };
  }, [fileIndex, focusFinding]);

  if (!review) return null;
  return {
    findingsByPath,
    missingFindings,
    findingBadges,
    renderFinding: review.renderFinding,
    anchorFindings: review.anchorFindings ?? true,
    visible,
    filter,
    setFilter,
    reviewed,
    setReviewed,
  };
}

function reviewTreeProps(review: ReviewDiffState | null | undefined) {
  if (!review) return {};
  return {
    visible: review.visible,
    findingBadges: review.findingBadges,
    reviewed: review.reviewed,
    toolbar: (
      <div className="border-b px-2 py-1.5">
        <input
          type="search"
          value={review.filter}
          onChange={(e) => review.setFilter(e.target.value)}
          placeholder="Filter files"
          aria-label="Filter files"
          data-testid="pr-diff-file-filter"
          className="w-full rounded-md border bg-bg-field-area px-2 py-1 font-mono text-xs outline-none placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-ring"
        />
      </div>
    ),
  };
}

/** "File N of M" with a progress bar and previous/next buttons (review mode). */
function FileStepper({
  files,
  visible,
  activeFileId,
  onSelect,
}: {
  files: PRFileT[];
  visible: (file: PRFileT) => boolean;
  activeFileId: string | undefined;
  onSelect: (fileId: string) => void;
}) {
  const ids = files.flatMap((f, i) => (visible(f) ? [`file-${i}`] : []));
  const position = activeFileId ? ids.indexOf(activeFileId) : -1;
  const current = position === -1 ? 0 : position;
  const total = ids.length;
  const go = (delta: number) => {
    const next = ids[Math.max(0, Math.min(total - 1, current + delta))];
    if (next) onSelect(next);
  };
  return (
    <div
      className="mt-3 flex items-center gap-3"
      data-testid="pr-diff-file-stepper"
      aria-label="File navigation"
      role="group"
    >
      <span className="shrink-0 font-mono text-xs text-muted-foreground tabular-nums">
        File {total === 0 ? 0 : current + 1} of {total}
      </span>
      <div className="h-1 min-w-0 flex-1 overflow-hidden rounded-full bg-muted" aria-hidden>
        <div
          className="h-full w-var rounded-full bg-foreground/60"
          style={{ "--size": total === 0 ? "0%" : `${((current + 1) / total) * 100}%` } as CSSProperties}
        />
      </div>
      <Button
        type="button"
        variant="outline"
        size="icon-xs"
        onClick={() => go(-1)}
        disabled={current <= 0}
        aria-label="Previous file"
      >
        <ChevronLeft aria-hidden />
      </Button>
      <Button
        type="button"
        variant="outline"
        size="icon-xs"
        onClick={() => go(1)}
        disabled={current >= total - 1}
        aria-label="Next file"
      >
        <ChevronRight aria-hidden />
      </Button>
    </div>
  );
}
