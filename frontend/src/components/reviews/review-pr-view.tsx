"use client";

/**
 * PR review view (`/reviews/{owner}/{repo}/{pr}`): the queue on the left and
 * the PR on the right, with Overview, Code, Tour (when the narrative has one)
 * and Pull request tabs. Tab, focused finding and the behavior change scoping
 * the Code tab live in the URL (`?tab=code&finding=<id>&change=bc-1&nrun=<id>`;
 * `nrun` names the narrative the change id belongs to).
 *
 * Extension point: the TREX tab joins the tab list in a later slice.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, ExternalLink, GitBranch, PanelsTopLeft } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { formatTimeAgo } from "@/lib/utils/time";
import type { ReviewPanelFinding, ReviewPanelResponse } from "@/lib/api/reviews";
import { fixPromptForFindings } from "@/lib/reviews/fix-prompt";
import { isEditableTarget, isInteractiveTarget, keyAction, PR_SHORTCUTS } from "@/lib/reviews/keyboard";
import { hasTour, narrativeKey, resolveScope, sanitizeNarrative } from "@/lib/reviews/narrative";
import { deriveVerdict, isUnresolved, verdictInputFromPanel } from "@/lib/reviews/verdict";

import { CodeTab } from "./code-tab";
import { CopyFixButton, copyFixPrompt } from "./copy-fix-button";
import { OverviewTab } from "./overview-tab";
import { PullRequestTab } from "./pull-request-tab";
import { ReviewQueue, queueEntries } from "./review-queue";
import { ShortcutSheet } from "./shortcuts";
import { NarrativeBoundary } from "./narrative-boundary";
import { TourTab } from "./tour-tab";
import { PrSessionsPanel } from "./pr-sessions";
import { inboxParams, prHref, useInboxQuery, useReviewInbox, useReviewPanel } from "./use-review-data";

export type ReviewTab = "overview" | "code" | "tour" | "pr";
const TABS: { value: ReviewTab; label: string }[] = [
  { value: "overview", label: "Overview" },
  { value: "code", label: "Code" },
  { value: "tour", label: "Tour" },
  { value: "pr", label: "Pull request" },
];

export function parseTab(value: string | null): ReviewTab {
  return value === "code" || value === "pr" || value === "tour" ? value : "overview";
}

/** The tabs this PR shows: Tour only when its narrative has a non-empty tour. */
export function visibleTabs(panel: Pick<ReviewPanelResponse, "narrative">): typeof TABS {
  const tour = hasTour(panel);
  return TABS.filter((t) => t.value !== "tour" || tour);
}

export function ReviewPrView() {
  const params = useParams<{ owner: string; repo: string; prNumber: string }>();
  const owner = decodeURIComponent(params.owner);
  const repo = decodeURIComponent(params.repo);
  const prNumber = Number(params.prNumber);
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const query = useInboxQuery();
  const tab = parseTab(search.get("tab"));
  const findingId = search.get("finding");
  const changeId = search.get("change");
  const narrativeRun = search.get("nrun");

  const [queueSearch, setQueueSearch] = useState("");
  const [sheetOpen, setSheetOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);

  const inbox = useReviewInbox(inboxParams(query.tokens, query.state, { limit: 100 }));
  const entries = useMemo(
    () => queueEntries(inbox.data?.items ?? [], queueSearch),
    [inbox.data, queueSearch]
  );
  const panelQuery = useReviewPanel(owner, repo, prNumber);
  const panel = panelQuery.data;
  const activeKey = `${owner}/${repo}`.toLowerCase() + `#${prNumber}`;

  const setUrl = useCallback(
    (next: { tab?: ReviewTab; finding?: string | null; change?: { id: string; nrun: string } | null }) => {
      const sp = new URLSearchParams(search.toString());
      const t = next.tab ?? tab;
      if (t === "overview") sp.delete("tab");
      else sp.set("tab", t);
      if (next.finding !== undefined) {
        if (next.finding) sp.set("finding", next.finding);
        else sp.delete("finding");
      }
      if (next.change !== undefined) {
        if (next.change) {
          sp.set("change", next.change.id);
          sp.set("nrun", next.change.nrun);
        } else {
          sp.delete("change");
          sp.delete("nrun");
        }
      }
      const str = sp.toString();
      router.replace(`${pathname}${str ? `?${str}` : ""}`, { scroll: false });
    },
    [pathname, router, search, tab]
  );

  const viewInDiff = useCallback(
    // A finding may sit outside a behavior change's scope, so the scope is cleared.
    (f: ReviewPanelFinding) => setUrl({ tab: "code", finding: f.id, change: null }),
    [setUrl]
  );

  const pr = useMemo(() => ({ repo: `${owner}/${repo}`.toLowerCase(), number: prNumber }), [owner, repo, prNumber]);
  const unresolved = useMemo(() => panel?.findings.filter(isUnresolved) ?? [], [panel]);
  const fixAll = unresolved.length > 0 ? fixPromptForFindings(unresolved, pr) : "";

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
        surface: "pr",
      });
      if (!action || sheetOpen) return;
      const index = entries.findIndex((en) => `${en.item.repo}#${en.item.pr_number}` === activeKey);
      switch (action) {
        case "next":
        case "prev": {
          const target = entries[index + (action === "next" ? 1 : -1)] ?? (index === -1 ? entries[0] : undefined);
          if (target) {
            e.preventDefault();
            router.push(prHref(target.item, query.carry));
          }
          break;
        }
        case "search":
          e.preventDefault();
          searchRef.current?.focus();
          break;
        case "help":
          e.preventDefault();
          setSheetOpen(true);
          break;
        case "fix":
          if (fixAll) {
            e.preventDefault();
            void copyFixPrompt(fixAll);
          }
          break;
        case "tab-overview":
          setUrl({ tab: "overview" });
          break;
        case "tab-code":
          setUrl({ tab: "code" });
          break;
        case "tab-pr":
          setUrl({ tab: "pr" });
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeKey, entries, fixAll, query.carry, router, setUrl, sheetOpen]);

  return (
    <div className="flex min-h-0 flex-1 md:h-full">
      <aside className="hidden w-72 shrink-0 border-r lg:flex lg:flex-col">
        <ReviewQueue
          entries={entries}
          loading={inbox.isLoading}
          activeKey={activeKey}
          carry={query.carry}
          search={queueSearch}
          onSearch={setQueueSearch}
          searchRef={searchRef}
        />
      </aside>
      <section className="min-w-0 flex-1 overflow-y-auto p-4 md:p-6" aria-label="Pull request review">
        <div className="mx-auto min-w-0 max-w-[1200px] space-y-5">
          <Button asChild nativeButton={false} variant="ghost" size="xs" className="-ml-2 lg:hidden">
            <Link href={`/reviews${query.carry}`}>
              <ArrowLeft aria-hidden />
              Reviews
            </Link>
          </Button>
          {panelQuery.error && !panel ? (
            <div className="rounded-md border border-surface-error-border bg-surface-error px-4 py-3 text-sm text-surface-error-foreground">
              Could not load the review for {owner}/{repo}#{prNumber}.
            </div>
          ) : !panel ? (
            <ViewSkeleton />
          ) : (
            <PrBody
              owner={owner}
              repo={repo}
              prNumber={prNumber}
              panel={panel}
              tab={tab}
              findingId={findingId}
              changeId={changeId}
              narrativeRun={narrativeRun}
              fixAll={fixAll}
              openCount={unresolved.length}
              onTab={(t) => setUrl({ tab: t })}
              // A selected finding may sit outside the scoped files.
              onSelectFinding={(id) => setUrl({ finding: id, change: null })}
              onViewInDiff={viewInDiff}
              onScopeChange={(id) => {
                const n = sanitizeNarrative(panel.narrative);
                if (n) setUrl({ tab: "code", finding: null, change: { id, nrun: narrativeKey(n) } });
              }}
              onClearScope={() => setUrl({ change: null })}
              pr={pr}
            />
          )}
        </div>
      </section>
      <ShortcutSheet open={sheetOpen} onOpenChange={setSheetOpen} groups={PR_SHORTCUTS} />
    </div>
  );
}

function PrBody({
  owner,
  repo,
  prNumber,
  panel,
  tab,
  findingId,
  changeId,
  narrativeRun,
  fixAll,
  openCount,
  onTab,
  onSelectFinding,
  onViewInDiff,
  onScopeChange,
  onClearScope,
  pr,
}: {
  owner: string;
  repo: string;
  prNumber: number;
  panel: ReviewPanelResponse;
  tab: ReviewTab;
  findingId: string | null;
  changeId: string | null;
  narrativeRun: string | null;
  fixAll: string;
  openCount: number;
  onTab: (t: ReviewTab) => void;
  onSelectFinding: (id: string) => void;
  onViewInDiff: (f: ReviewPanelFinding) => void;
  onScopeChange: (changeId: string) => void;
  onClearScope: () => void;
  pr: { repo: string; number: number };
}) {
  const verdict = deriveVerdict(verdictInputFromPanel(panel));
  const meta = panel.pr;
  const tabs = visibleTabs(panel);
  // A ?tab=tour link for a PR without a tour lands on the Overview.
  const shownTab = tabs.some((t) => t.value === tab) ? tab : "overview";
  const { scope, cleared: scopeCleared } = useMemo(
    () => resolveScope(panel.narrative, changeId, narrativeRun),
    [panel.narrative, changeId, narrativeRun]
  );
  return (
    <>
      <header className="flex flex-wrap items-start justify-between gap-3" data-testid="review-pr-header">
        <div className="min-w-0 space-y-1">
          <h1 className="text-h5">
            <span className="text-muted-foreground">#{prNumber}</span>{" "}
            {meta?.title || `${owner}/${repo}`}
          </h1>
          <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-xs text-muted-foreground">
            <span>{panel.repo}</span>
            {meta?.author ? (
              <>
                <span aria-hidden>·</span>
                <span className="text-foreground">{meta.author}</span>
              </>
            ) : null}
            {meta?.head_branch || meta?.base_branch ? (
              <>
                <span aria-hidden>·</span>
                <span className="inline-flex min-w-0 items-center gap-1">
                  <GitBranch className="size-3" aria-hidden />
                  <span className="max-w-[16rem] truncate">{meta?.head_branch ?? "branch"}</span>
                  <span aria-hidden>→</span>
                  <span className="max-w-[12rem] truncate">{meta?.base_branch ?? "base"}</span>
                </span>
              </>
            ) : null}
            {meta?.additions != null ? (
              <>
                <span aria-hidden>·</span>
                <span className="text-surface-success-foreground">+{meta.additions}</span>
                <span className="text-surface-error-foreground">-{meta.deletions ?? 0}</span>
              </>
            ) : null}
            {meta?.updated_at ? (
              <>
                <span aria-hidden>·</span>
                <span>{formatTimeAgo(meta.updated_at)}</span>
              </>
            ) : null}
            {meta?.state && meta.state !== "open" ? (
              <span className="rounded border px-1">{meta.state}</span>
            ) : null}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button asChild nativeButton={false} variant="ghost" size="sm">
            <Link href={`/pr/r/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/${prNumber}`}>
              <PanelsTopLeft aria-hidden />
              Companion
            </Link>
          </Button>
          {meta?.url ? (
            <Button asChild nativeButton={false} variant="outline" size="sm">
              <a href={meta.url} target="_blank" rel="noopener noreferrer">
                GitHub
                <ExternalLink aria-hidden />
              </a>
            </Button>
          ) : null}
          {fixAll ? (
            <CopyFixButton
              label="Fix in agent"
              count={openCount}
              shortcut="F"
              variant="default"
              size="sm"
              prompt={fixAll}
              testId="review-header-fix"
            />
          ) : null}
        </div>
      </header>

      <PrSessionsPanel owner={owner} repo={repo} prNumber={prNumber} />

      <Tabs
        value={shownTab}
        onValueChange={(v) => onTab(parseTab(String(v)))}
        className="flex-col"
      >
        <TabsList variant="panel">
          {tabs.map((t) => (
            <TabsTrigger key={t.value} value={t.value} data-testid={`review-tab-${t.value}`}>
              {t.label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="overview" className="pt-4">
          <OverviewTab
            panel={panel}
            verdict={verdict}
            pr={pr}
            selectedId={findingId}
            onSelect={onSelectFinding}
            onViewInDiff={onViewInDiff}
            onScopeChange={onScopeChange}
          />
        </TabsContent>
        <TabsContent value="code" className="pt-4">
          <CodeTab
            owner={owner}
            repo={repo}
            prNumber={prNumber}
            panel={panel}
            focusFindingId={findingId}
            scope={scope}
            scopeCleared={scopeCleared}
            onClearScope={onClearScope}
          />
        </TabsContent>
        {tabs.some((t) => t.value === "tour") ? (
          <TabsContent value="tour" className="pt-4">
            <NarrativeBoundary
              resetKey={panel.narrative}
              fallback={
                <p className="rounded-lg border px-4 py-3 text-sm text-muted-foreground" data-testid="review-tour-empty">
                  Summary unavailable
                </p>
              }
            >
              <TourTab panel={panel} onScopeChange={onScopeChange} />
            </NarrativeBoundary>
          </TabsContent>
        ) : null}
        <TabsContent value="pr" className="pt-4">
          <PullRequestTab owner={owner} repo={repo} prNumber={prNumber} pr={meta} />
        </TabsContent>
      </Tabs>
    </>
  );
}

function ViewSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true">
      <Skeleton className="h-6 w-2/3" />
      <Skeleton className="h-4 w-1/2" />
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-32 w-full" />
    </div>
  );
}
