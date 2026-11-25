"use client";

/**
 * Reviews inbox (`/reviews`): every PR neura-review has reviewed, with its
 * merge verdict first. Token filters, an Open/Closed toggle, a selectable
 * table and keyboard control (J/K, Space, Enter, /, ?, F, Cmd/Ctrl+A).
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { GitPullRequest, GitPullRequestClosed } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";
import {
  fetchReviewPanel,
  prSessionKey,
  type ReviewInboxItem,
  type ReviewPrSessionGroup,
} from "@/lib/api/reviews";
import { fixPromptForFindings } from "@/lib/reviews/fix-prompt";
import { matchesText, searchText as toSearchText, type InboxState } from "@/lib/reviews/filters";
import {
  INBOX_SHORTCUTS,
  INITIAL_LIST_STATE,
  isEditableTarget,
  isInteractiveTarget,
  keyAction,
  listReducer,
  type ListAction,
  type ListState,
} from "@/lib/reviews/keyboard";
import { deriveVerdict, verdictInputFromInbox, type Verdict } from "@/lib/reviews/verdict";

import { CopyFixButton, copyFixPrompt } from "./copy-fix-button";
import { FilterBar, draftText } from "./filter-bar";
import { VerdictIcon } from "./review-glyphs";
import { ShortcutSheet, ShortcutStrip } from "./shortcuts";
import { PrSessionLinks } from "./pr-sessions";
import { inboxParams, prHref, useInboxQuery, useReviewInbox, useReviewPrSessions } from "./use-review-data";

const PAGE_SIZE = 50;
const SEARCH_DEBOUNCE_MS = 250;
const STRIP_KEY = "neura.reviews.shortcut-strip.hidden";

export function rowKey(item: Pick<ReviewInboxItem, "repo" | "pr_number">): string {
  return `${item.repo}#${item.pr_number}`;
}

/** Fix prompt for one PR: fetches its findings when asked (the inbox has counts only). */
export async function fetchFixPrompt(item: Pick<ReviewInboxItem, "repo" | "pr_number">) {
  const [owner, name] = item.repo.split("/");
  const panel = await fetchReviewPanel(owner, name, item.pr_number);
  return fixPromptForFindings(panel.findings, { repo: item.repo, number: item.pr_number });
}

export function ReviewsInbox() {
  const router = useRouter();
  const query = useInboxQuery();
  const [draft, setDraft] = useState("");
  const [offset, setOffset] = useState({ key: "", value: 0 });
  const [sheetOpen, setSheetOpen] = useState(false);
  const stripStored = useSyncExternalStore(noopSubscribe, () => readFlag(STRIP_KEY), () => false);
  const [stripDismissed, setStripDismissed] = useState(false);
  const stripHidden = stripStored || stripDismissed;
  const inputRef = useRef<HTMLInputElement | null>(null);
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>());

  // The server searches every page; the rows on screen narrow at once while it
  // answers, with the same words it searches.
  const text = toSearchText(draftText(draft));
  const searchText = useDebounced(text, SEARCH_DEBOUNCE_MS);
  const baseParams = inboxParams(query.tokens, query.state, {
    limit: PAGE_SIZE,
    ...(searchText ? { text: searchText } : {}),
  });
  const paramsKey = JSON.stringify(baseParams);
  const pageOffset = offset.key === paramsKey ? offset.value : 0;
  const { data, error, isLoading } = useReviewInbox({ ...baseParams, offset: pageOffset });

  const items = useMemo(
    () => (data?.items ?? []).filter((i) => matchesText(i, text)),
    [data, text]
  );
  const sessionQuery = useMemo(
    () => items.map((item) => ({ repo: item.repo, pr_number: item.pr_number })),
    [items],
  );
  const sessions = useReviewPrSessions(sessionQuery);
  const sessionGroups = useMemo(() => {
    const map = new Map<string, ReviewPrSessionGroup>();
    for (const group of sessions.data?.items ?? []) {
      map.set(prSessionKey(group.repo, group.pr_number), group);
    }
    return map;
  }, [sessions.data]);
  // Hide the column when session storage cannot be read, and when no visible
  // row has a thread. An empty column is a wide blank, not a status.
  const showSessions =
    sessions.error == null &&
    sessions.data?.available !== false &&
    items.some((item) => {
      const group = sessionGroups.get(prSessionKey(item.repo, item.pr_number));
      return (group?.session_count ?? 0) > 0 && (group?.sessions.length ?? 0) > 0;
    });
  const keys = useMemo(() => items.map(rowKey), [items]);
  const verdicts = useMemo(
    () => new Map(items.map((i) => [rowKey(i), deriveVerdict(verdictInputFromInbox(i))])),
    [items]
  );
  const showActions = useMemo(
    () =>
      items.some((item) => {
        const verdict = verdicts.get(rowKey(item));
        return verdict?.kind === "blocked" && item.open_total > 0;
      }),
    [items, verdicts],
  );
  const columns = 3 + (showSessions ? 1 : 0) + (showActions ? 1 : 0);
  const known = useMemo(
    () => ({
      authors: (data?.items ?? []).flatMap((i) => (i.author ? [i.author] : [])),
      repos: (data?.items ?? []).map((i) => i.repo),
    }),
    [data]
  );

  const [rawList, dispatchList] = useReducer(
    (s: ListState, a: { action: ListAction; visible: readonly string[] }) =>
      listReducer(listReducer(s, { type: "sync", keys: a.visible }, a.visible), a.action, a.visible),
    INITIAL_LIST_STATE
  );
  const dispatch = useCallback(
    (action: ListAction) => dispatchList({ action, visible: keys }),
    [keys]
  );
  // Rows change under the state (filter, page, refresh): read it clamped to them.
  const list = useMemo(
    () => listReducer(rawList, { type: "sync", keys }, keys),
    [rawList, keys]
  );
  // And store the clamp, so a row hidden by a filter stays unselected once it
  // shows again (adjusting state while rendering, when the rows changed). Not
  // while a page loads: no rows yet is not "every row hidden".
  const keysId = data === undefined ? null : keys.join("\n");
  const [syncedKeys, setSyncedKeys] = useState<string | null>(null);
  if (keysId !== null && keysId !== syncedKeys) {
    setSyncedKeys(keysId);
    dispatchList({ action: { type: "sync", keys }, visible: keys });
  }

  const cursorItem = list.cursor >= 0 ? items[list.cursor] : undefined;
  const open = useCallback(
    (item: ReviewInboxItem) => router.push(prHref(item, query.carry)),
    [router, query.carry]
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const action = keyAction({
        key: e.key,
        metaKey: e.metaKey,
        ctrlKey: e.ctrlKey,
        altKey: e.altKey,
        shiftKey: e.shiftKey,
        editable: isEditableTarget(e.target),
        interactive: isInteractiveTarget(e.target),
      });
      if (!action || sheetOpen) return;
      switch (action) {
        case "next":
        case "prev":
          e.preventDefault();
          dispatch({ type: action });
          break;
        case "toggle-select":
          if (cursorItem) {
            e.preventDefault();
            dispatch({ type: "toggle", key: rowKey(cursorItem) });
          }
          break;
        case "select-all":
          e.preventDefault();
          dispatch({ type: "select-all" });
          break;
        case "open":
          if (cursorItem) {
            e.preventDefault();
            open(cursorItem);
          }
          break;
        case "search":
          e.preventDefault();
          inputRef.current?.focus();
          break;
        case "help":
          e.preventDefault();
          setSheetOpen(true);
          break;
        case "fix":
          if (cursorItem && verdicts.get(rowKey(cursorItem))?.kind === "blocked") {
            e.preventDefault();
            void copyFixPrompt(fetchFixPrompt(cursorItem));
          }
          break;
        case "escape":
          if (list.selected.size > 0) dispatch({ type: "clear" });
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cursorItem, dispatch, list.selected.size, open, sheetOpen, verdicts]);

  useEffect(() => {
    if (!cursorItem) return;
    rowRefs.current.get(rowKey(cursorItem))?.scrollIntoView({ block: "nearest" });
  }, [cursorItem]);

  const selectedItems = items.filter((i) => list.selected.has(rowKey(i)));
  const total = data?.total ?? 0;
  const allSelected = keys.length > 0 && keys.every((k) => list.selected.has(k));

  return (
    <div className="mx-auto flex min-h-full w-full max-w-[1280px] flex-col gap-4">
      <PageHeader
        title="Reviews"
        description="Pull requests reviewed by neura-review, verdict first."
      />

      <div className="flex flex-wrap items-start gap-2">
        <FilterBar
          tokens={query.tokens}
          onTokensChange={(tokens, state) => query.setFilters({ tokens, state })}
          draft={draft}
          onDraftChange={setDraft}
          known={known}
          inputRef={inputRef}
        />
        <StateToggle value={query.state} onChange={query.setState} />
      </div>

      {list.selected.size > 0 ? (
        <div className="flex min-h-8 items-center justify-between gap-2 text-sm">
          <span className="text-muted-foreground" data-testid="review-selected-count">
            {list.selected.size} selected
          </span>
          <CopyFixButton
            label="Copy fixes"
            count={selectedItems.length}
            size="sm"
            testId="review-copy-selected"
            prompt={async () =>
              (await Promise.all(selectedItems.map(fetchFixPrompt))).filter(Boolean).join("\n\n---\n\n")
            }
          />
        </div>
      ) : null}

      <div className="-mx-3 w-[calc(100%+1.5rem)] overflow-x-auto rounded-lg border">
        <table className="w-full min-w-[720px] border-collapse text-sm" data-testid="review-inbox-table">
          <thead>
            <tr className="border-b bg-muted/40 text-left font-mono text-[11px] tracking-wide text-muted-foreground uppercase">
              <th className="w-12 px-3 py-2">
                <input
                  type="checkbox"
                  aria-label="Select all"
                  checked={allSelected}
                  onChange={() => dispatch({ type: "select-all" })}
                  className="size-3.5 accent-primary"
                />
              </th>
              <th className="px-3 py-2 font-normal">Pull request</th>
              {showSessions ? (
                <th className="w-[24%] px-3 py-2 font-normal">Sessions</th>
              ) : null}
              <th className="w-[30%] px-3 py-2 font-normal">Merge status</th>
              {showActions ? <th className="w-32 px-3 py-2 font-normal">Actions</th> : null}
            </tr>
          </thead>
          <tbody>
            {isLoading && !data ? (
              <SkeletonRows showSessions={showSessions} showActions={showActions} />
            ) : error && !data ? (
              <tr>
                <td colSpan={columns} className="bg-surface-error px-3 py-6 text-center text-surface-error-foreground">
                  Could not load reviews. {error instanceof Error ? error.message.slice(0, 200) : ""}
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={columns} className="px-3 py-10 text-center text-muted-foreground">
                  {query.tokens.length || text
                    ? "No reviewed pull requests match these filters."
                    : query.state === "closed"
                      ? "No closed pull requests have been reviewed."
                      : "No open pull requests have been reviewed yet."}
                </td>
              </tr>
            ) : (
              items.map((item, index) => {
                const key = rowKey(item);
                return (
                  <InboxRow
                    key={key}
                    item={item}
                    verdict={verdicts.get(key)!}
                    href={prHref(item, query.carry)}
                    sessions={
                      showSessions
                        ? {
                            loading: sessions.isLoading && !sessions.data,
                            group: sessionGroups.get(prSessionKey(item.repo, item.pr_number)),
                          }
                        : null
                    }
                    focused={index === list.cursor}
                    selected={list.selected.has(key)}
                    onToggle={() => dispatch({ type: "toggle", key })}
                    onFocusRow={() => dispatch({ type: "set-cursor", index })}
                    showActions={showActions}
                    rowRef={(node) => {
                      if (node) rowRefs.current.set(key, node);
                      else rowRefs.current.delete(key);
                    }}
                  />
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {total > PAGE_SIZE ? (
        <div className="flex items-center justify-end gap-2 text-sm text-muted-foreground">
          <span className="tabular-nums">
            {pageOffset + 1}-{Math.min(pageOffset + PAGE_SIZE, total)} of {total}
          </span>
          <Button
            variant="outline"
            size="xs"
            disabled={pageOffset === 0}
            onClick={() => setOffset({ key: paramsKey, value: Math.max(0, pageOffset - PAGE_SIZE) })}
          >
            Previous
          </Button>
          <Button
            variant="outline"
            size="xs"
            disabled={pageOffset + PAGE_SIZE >= total}
            onClick={() => setOffset({ key: paramsKey, value: pageOffset + PAGE_SIZE })}
          >
            Next
          </Button>
        </div>
      ) : null}

      {stripHidden ? null : (
        <ShortcutStrip
          items={[
            { keys: ["J", "K"], label: "navigate" },
            { keys: ["Space"], label: "select" },
            { keys: ["Enter"], label: "open" },
            { keys: ["F"], label: "copy fix" },
            { keys: ["/"], label: "search" },
          ]}
          onViewAll={() => setSheetOpen(true)}
          onDismiss={() => {
            setStripDismissed(true);
            writeFlag(STRIP_KEY);
          }}
        />
      )}
      <ShortcutSheet open={sheetOpen} onOpenChange={setSheetOpen} groups={INBOX_SHORTCUTS} />
    </div>
  );
}

function StateToggle({ value, onChange }: { value: InboxState; onChange: (s: InboxState) => void }) {
  const options: { value: InboxState; label: string; Icon: typeof GitPullRequest }[] = [
    { value: "open", label: "Open", Icon: GitPullRequest },
    { value: "closed", label: "Closed", Icon: GitPullRequestClosed },
  ];
  return (
    <div className="inline-flex h-9 overflow-hidden rounded-md border" role="radiogroup" aria-label="PR state">
      {options.map(({ value: v, label, Icon }, i) => (
        <button
          key={v}
          type="button"
          role="radio"
          aria-checked={value === v}
          onClick={() => onChange(v)}
          data-testid={`review-state-${v}`}
          className={cn(
            "inline-flex items-center gap-1.5 px-3 text-sm hover:bg-bg-hover focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none",
            i > 0 && "border-l",
            value === v ? "bg-primary font-medium text-primary-foreground" : "text-muted-foreground"
          )}
        >
          <Icon className="size-3.5" aria-hidden />
          {label}
        </button>
      ))}
    </div>
  );
}

function InboxRow({
  item,
  verdict,
  href,
  sessions,
  focused,
  selected,
  onToggle,
  onFocusRow,
  showActions,
  rowRef,
}: {
  item: ReviewInboxItem;
  verdict: Verdict;
  href: string;
  /** Null hides the column. A group is this PR's coding threads. */
  sessions: { loading: boolean; group: ReviewPrSessionGroup | undefined } | null;
  focused: boolean;
  selected: boolean;
  onToggle: () => void;
  onFocusRow: () => void;
  showActions: boolean;
  rowRef: (node: HTMLTableRowElement | null) => void;
}) {
  return (
    <tr
      ref={rowRef}
      data-testid={`review-inbox-row-${item.pr_number}`}
      data-focused={focused || undefined}
      aria-selected={selected}
      onMouseDown={onFocusRow}
      className={cn(
        "border-b last:border-b-0 hover:bg-bg-hover",
        focused && "bg-bg-hover shadow-[inset_2px_0_0_var(--foreground)]",
        selected && "bg-bg-selected/40"
      )}
    >
      <td className="px-3 py-3 align-top">
        <input
          type="checkbox"
          aria-label={`Select #${item.pr_number}`}
          checked={selected}
          onChange={onToggle}
          className="mt-0.5 size-3.5 accent-primary"
        />
      </td>
      <td className="min-w-0 px-3 py-3">
        <Link href={href} className="font-medium hover:underline focus-visible:underline focus-visible:outline-none">
          {item.title || `Pull request #${item.pr_number}`}
        </Link>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-xs text-muted-foreground">
          <span>#{item.pr_number}</span>
          <span aria-hidden>·</span>
          <span>{item.repo}</span>
          {item.author ? (
            <>
              <span aria-hidden>·</span>
              <span>{item.author}</span>
            </>
          ) : null}
          {item.updated_at ? (
            <>
              <span aria-hidden>·</span>
              <span>{formatTimeAgo(item.updated_at)}</span>
            </>
          ) : null}
          {item.additions != null ? (
            <>
              <span aria-hidden>·</span>
              <span className="text-surface-success-foreground">+{item.additions}</span>
              <span className="text-surface-error-foreground">-{item.deletions ?? 0}</span>
            </>
          ) : null}
          {item.draft ? <span className="rounded border px-1">draft</span> : null}
          {item.state === "merged" || item.state === "closed" ? (
            <span className="rounded border px-1">{item.state}</span>
          ) : null}
        </div>
      </td>
      {sessions ? (
        <td className="max-w-56 px-3 py-3 align-top">
          {sessions.loading ? (
            <Skeleton className="h-4 w-28" />
          ) : (
            <PrSessionLinks group={sessions.group} prHref={href} />
          )}
        </td>
      ) : null}
      <td className="px-3 py-3 align-top">
        <span className="inline-flex items-center gap-2" data-testid="review-merge-status">
          <VerdictIcon kind={verdict.kind} />
          <span>{verdict.short}</span>
          {item.score != null ? (
            <span className="font-mono text-xs text-muted-foreground">· {item.score}/5</span>
          ) : null}
        </span>
        {verdict.kind === "blocked" && item.open_total > 0 ? (
          <div className="mt-0.5 pl-6 font-mono text-xs text-muted-foreground">
            {item.open_total} open
          </div>
        ) : null}
      </td>
      {showActions ? (
        <td className="px-3 py-3 align-top">
          {verdict.kind === "blocked" && item.open_total > 0 ? (
            <CopyFixButton
              prompt={() => fetchFixPrompt(item)}
              variant="ghost"
              testId={`review-copy-fix-${item.pr_number}`}
            />
          ) : null}
        </td>
      ) : null}
    </tr>
  );
}

function SkeletonRows({
  showSessions,
  showActions,
}: {
  showSessions: boolean;
  showActions: boolean;
}) {
  return (
    <>
      {Array.from({ length: 6 }, (_, i) => (
        <tr key={i} className="border-b last:border-b-0">
          <td className="px-3 py-3" />
          <td className="px-3 py-3">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="mt-2 h-3 w-1/3" />
          </td>
          {showSessions ? (
            <td className="px-3 py-3">
              <Skeleton className="h-4 w-28" />
            </td>
          ) : null}
          <td className="px-3 py-3">
            <Skeleton className="h-4 w-32" />
          </td>
          {showActions ? <td className="px-3 py-3" /> : null}
        </tr>
      ))}
    </>
  );
}

function noopSubscribe(): () => void {
  return () => {};
}

function readFlag(key: string): boolean {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function writeFlag(key: string): void {
  try {
    window.localStorage.setItem(key, "1");
  } catch {
    // Storage blocked: the strip comes back on the next visit.
  }
}

/** `value`, once it has stayed the same for `ms`. */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}
