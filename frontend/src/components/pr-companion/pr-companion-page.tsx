"use client";

import dynamic from "next/dynamic";
import Image from "next/image";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  CircleDot,
  Clock3,
  ExternalLink,
  FileText,
  GitBranch,
  Github,
  GitPullRequest,
  GitPullRequestArrow,
  Info,
  Layers3,
  Link2,
  Loader2,
  MessageSquareText,
  PlayCircle,
  ShieldAlert,
  Ticket,
  Users,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import useSWR from "swr";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SourcePillGroup } from "@/components/ui/source-pill-group";
import type { SourceEvidence } from "@/components/ui/source-evidence";
import { getPrCompanion } from "@/lib/api";
import { evidenceAnchorId } from "@/lib/api/evidence";
import { cn } from "@/lib/utils";
import { PrDiffLoading } from "@/components/pr-companion/diff/pr-diff-loading";
import { RelatedPRsRailSection } from "@/components/pr-companion/related-prs/related-prs-rail-section";
import { extractLinearIdentifiers } from "@/components/pr-companion/related-prs/extract-linear-identifiers";
import {
  companionVideoSourceType,
  resolveTestMediaKind,
} from "@/components/pr-companion/resolve-test-media-kind";
import { PRStackProvider } from "@/components/pr-companion/stack/pr-stack-context";
import type {
  PrCompanion,
  PrCompanionAddendum,
  PrCompanionClaim,
  PrCompanionDiscussion,
  PrCompanionLinkedItem,
  PrCompanionReadiness,
  PrCompanionReadinessStatus,
  PrCompanionSource,
  PrCompanionTestMedia,
  PrCompanionTimelineEvent,
} from "@/lib/types";

const SECTION_SHELL_CLASS = "rounded-lg border bg-card p-4 text-card-foreground";

// `@pierre/diffs/react` is a Shadow-DOM client island. Lazy-load to keep the
// initial PR Companion bundle slim and to avoid any SSR/hydration mismatch
// from the diff library's internal worker setup.
const PrDiffView = dynamic(
  () => import("./diff/pr-diff-view").then((mod) => mod.PrDiffView),
  { ssr: false, loading: () => <PrDiffLoading /> }
);

// Conversation panel (Phase 6) lives directly below the diff so the inline
// findings on the diff stay vertically close to the review cards that wrap
// them. Lazy-loaded to keep the initial bundle slim, matching the diff view.
const PrConversationPanel = dynamic(
  () =>
    import("./conversation/pr-conversation-panel").then(
      (mod) => mod.PrConversationPanel
    ),
  { ssr: false }
);

// CI checks panel (Phase 8) renders above the diff so a failing build is
// the first signal a reviewer sees on the PR companion. Lazy-loaded for
// the same reason as the diff/conversation islands — keep initial JS small.
const PrChecksPanel = dynamic(
  () =>
    import("./checks/pr-checks-panel").then((mod) => mod.PrChecksPanel),
  { ssr: false }
);

// neura-review panel (live contract 3.7): run, findings, explanations,
// jobs. Self-hides when the PR was never reviewed.
const ReviewPanel = dynamic(
  () => import("./review/review-panel").then((mod) => mod.ReviewPanel),
  { ssr: false }
);

// Stacked-PR sidebar (Phase 9) renders in the right rail when the
// current PR is part of a stack. Self-hides for lone PRs; lazy-loaded
// for parity with the other islands above.
const PRStackSidebar = dynamic(
  () =>
    import("./stack/pr-stack-sidebar").then((mod) => mod.PRStackSidebar),
  { ssr: false }
);

const statusStyles: Record<
  PrCompanionReadinessStatus,
  {
    icon: LucideIcon;
    label: string;
    className: string;
    iconClassName: string;
  }
> = {
  ready: {
    icon: CheckCircle2,
    label: "Ready to merge",
    className: "border-surface-success-border bg-surface-success text-surface-success-foreground",
    iconClassName: "text-surface-success-foreground",
  },
  approved_with_comments: {
    icon: Info,
    label: "Approved with comments",
    className: "border-surface-info-border bg-surface-info text-surface-info-foreground",
    iconClassName: "text-surface-info-foreground",
  },
  awaiting_approval: {
    icon: Clock3,
    label: "Awaiting approvals",
    className: "border-surface-info-border bg-surface-info text-surface-info-foreground",
    iconClassName: "text-surface-info-foreground",
  },
  not_ready: {
    icon: AlertTriangle,
    label: "Not ready to merge",
    className: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
    iconClassName: "text-surface-warning-foreground",
  },
  blocked: {
    icon: XCircle,
    label: "Blocked",
    className: "border-surface-error-border bg-surface-error text-surface-error-foreground",
    iconClassName: "text-surface-error-foreground",
  },
};

export function PrCompanionPage() {
  // The repo-aware route exposes `owner` and `repo` as path params; the
  // legacy `/pr/[prNumber]` route only has `prNumber`. `useParams` returns
  // strings or undefined depending on which route rendered us.
  const params = useParams<{
    prNumber: string;
    owner?: string;
    repo?: string;
  }>();
  const prNumber = params.prNumber;
  const owner = params.owner ?? null;
  const repo = params.repo ?? null;
  const {
    data,
    error,
    isLoading,
  } = useSWR<PrCompanion>(
    prNumber ? ["pr-companion", owner, repo, prNumber] : null,
    () => getPrCompanion(prNumber, { owner, repo })
  );

  if (isLoading) {
    return <PrCompanionLoading prNumber={prNumber} />;
  }

  const companion = data ?? buildEmptyCompanion(prNumber, { owner, repo });

  return <PrCompanionSurface companion={companion} showBackendPendingBanner={Boolean(error)} />;
}

export function PrCompanionSurface({
  companion,
  showBackendPendingBanner = false,
}: {
  companion: PrCompanion;
  showBackendPendingBanner?: boolean;
}) {
  const readiness = companion.readiness ?? buildPendingReadiness();
  const readinessStyle = getReadinessStyle(readiness.status);
  const ReadinessIcon = readinessStyle.icon;
  const timeline = ensureArray(companion.evidence_timeline);
  const linkedWork = ensureArray(companion.linked_work);
  const artifacts = ensureArray(companion.artifacts);
  const testMedia = ensureArray(companion.test_media);
  const discussions = ensureArray(companion.discussed_in);
  const compiledSummary = ensureArray(companion.compiled_summary);
  const addenda = ensureArray(companion.per_asker_addenda);
  const rail = buildSourceRail(companion);
  const diffTarget = resolveDiffTarget(companion);

  // Phase 9: wrap the entire surface with a stack provider when we know
  // the (owner, repo, number) triple. The provider returns null-safe
  // values for lone PRs (sidebar self-hides, nav bar self-hides) so the
  // wrap is free in the common case.
  const surface = (
    <PrCompanionSurfaceInner
      companion={companion}
      showBackendPendingBanner={showBackendPendingBanner}
      readiness={readiness}
      readinessStyle={readinessStyle}
      ReadinessIcon={ReadinessIcon}
      timeline={timeline}
      linkedWork={linkedWork}
      artifacts={artifacts}
      testMedia={testMedia}
      discussions={discussions}
      compiledSummary={compiledSummary}
      addenda={addenda}
      rail={rail}
      diffTarget={diffTarget}
    />
  );

  if (diffTarget) {
    return (
      <PRStackProvider
        owner={diffTarget.owner}
        repo={diffTarget.repo}
        number={diffTarget.number}
      >
        {surface}
      </PRStackProvider>
    );
  }

  return surface;
}

interface PrCompanionSurfaceInnerProps {
  companion: PrCompanion;
  showBackendPendingBanner: boolean;
  readiness: PrCompanionReadiness;
  readinessStyle: (typeof statusStyles)[PrCompanionReadinessStatus];
  ReadinessIcon: LucideIcon;
  timeline: PrCompanionTimelineEvent[];
  linkedWork: PrCompanionLinkedItem[];
  artifacts: PrCompanionLinkedItem[];
  testMedia: PrCompanionTestMedia[];
  discussions: PrCompanionDiscussion[];
  compiledSummary: PrCompanionClaim[];
  addenda: PrCompanionAddendum[];
  rail: SourceRailData;
  diffTarget: { owner: string; repo: string; number: number } | null;
}

const EVIDENCE_HASH_RETRY_MS = [80, 250, 600, 1200] as const;

function useEvidenceHashScroll(itemIds: string[]) {
  const readyKey = itemIds.join("|");
  useEffect(() => {
    if (typeof window === "undefined" || !readyKey) return;
    const hash = window.location.hash.replace(/^#/, "");
    if (!hash.startsWith("evidence-")) return;

    let cancelled = false;
    const scrollToHash = (behavior: ScrollBehavior) => {
      if (cancelled) return;
      const target = document.getElementById(hash);
      if (!target) return;
      target.scrollIntoView({ behavior, block: "start" });
    };

    // Dynamic(ssr:false) checks/diff/conversation panels mount after the
    // first paint and push #evidence-{uuid} out of view. Re-snap as the
    // column settles, then stop so we do not fight the user.
    scrollToHash("smooth");
    const timers = EVIDENCE_HASH_RETRY_MS.map((ms) =>
      window.setTimeout(() => scrollToHash("auto"), ms)
    );
    return () => {
      cancelled = true;
      timers.forEach((id) => window.clearTimeout(id));
    };
  }, [readyKey]);
}

function PrCompanionSurfaceInner({
  companion,
  showBackendPendingBanner,
  readiness,
  readinessStyle,
  ReadinessIcon,
  timeline,
  linkedWork,
  artifacts,
  testMedia,
  discussions,
  compiledSummary,
  addenda,
  rail,
  diffTarget,
}: PrCompanionSurfaceInnerProps) {
  useEvidenceHashScroll(testMedia.map((item) => item.id));
  return (
    // Phase 3 (NEURA-505): drop the 1480px clamp on `<lg` so PR Companion content
    // bleeds to the viewport edges on phone/tablet — every saved horizontal
    // pixel matters when the diff and Checks panel both stack vertically.
    // `overflow-x-clip` keeps wide diffs inside the column. `hidden` would
    // compute overflow-y to auto, and this flex child would scroll inside
    // main, which is the second vertical bar on the page.
    <div className="mx-auto flex w-full min-w-0 max-w-full flex-col gap-3 overflow-x-clip md:gap-5 lg:max-w-[1480px]">
      <header className="flex flex-wrap items-start justify-between gap-2 border-b pb-2 md:gap-4 md:pb-4">
        <div className="min-w-0 space-y-1">
          <Button asChild variant="ghost" size="xs" className="-ml-2">
            <Link href="/projects">
              <ArrowLeft className="size-3" aria-hidden />
              Back to PRs
            </Link>
          </Button>
          <h1 className="truncate text-xl font-semibold tracking-tight text-foreground sm:text-2xl">
            {companion.title}
          </h1>
          <p className="flex flex-wrap items-center gap-x-2 text-sm text-foreground">
            <span className="font-medium">#{companion.number}</span>
            <span
              className={cn(
                "inline-flex items-center gap-1 font-medium capitalize",
                (companion.state || "").toLowerCase() === "open"
                  ? "text-surface-success-foreground"
                  : "text-foreground",
              )}
            >
              <span className="size-1.5 rounded-full bg-current" aria-hidden />
              {companion.state || "Unknown"}
            </span>
            <span>{companion.author || "Unknown author"} opened this</span>
          </p>
          <p className="flex flex-wrap items-center gap-x-2 text-sm text-foreground">
            <span>{formatDate(companion.opened_at)}</span>
            <span>{formatCount(companion.commit_count, "commit")}</span>
            {companion.base_branch || companion.head_branch ? (
              <span className="inline-flex min-w-0 items-center gap-1">
                <GitBranch className="size-3.5 shrink-0" aria-hidden />
                <span className="truncate">
                  {companion.base_branch || "base"} &lt;- {companion.head_branch || "branch"}
                </span>
              </span>
            ) : null}
          </p>
        </div>
        <div className="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto">
          {diffTarget ? (
            <Button asChild nativeButton={false} variant="outline" size="sm" className="w-full sm:w-auto">
              <Link
                href={`/reviews/${encodeURIComponent(diffTarget.owner)}/${encodeURIComponent(
                  diffTarget.repo
                )}/${diffTarget.number}`}
                data-testid="pr-companion-open-review"
              >
                <GitPullRequestArrow className="size-4" aria-hidden />
                Open review
              </Link>
            </Button>
          ) : null}
          {companion.github_url ? (
            <Button asChild variant="outline" size="sm" className="w-full sm:w-auto">
              <a href={companion.github_url} target="_blank" rel="noreferrer">
                <Github className="size-4" aria-hidden />
                Open in GitHub
              </a>
            </Button>
          ) : (
            <Button variant="outline" size="sm" disabled className="w-full sm:w-auto">
              <Github className="size-4" aria-hidden />
              Open in GitHub
            </Button>
          )}
        </div>
      </header>

      {showBackendPendingBanner ? (
        <output
          className="rounded-md border border-surface-info-border bg-surface-info px-3 py-2 text-sm text-surface-info-foreground"
        >
          Backend payload is not available yet. Showing the PR Companion shell with
          empty states for TODO #2 integration.
        </output>
      ) : null}

      <div className="grid min-w-0 max-w-full gap-5 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 space-y-3 md:space-y-5">
          <section
            aria-labelledby="readiness-heading"
            className={cn("rounded-lg border px-3 py-2 sm:px-5 sm:py-4", readinessStyle.className)}
          >
            <div className="flex flex-wrap items-center gap-4">
              <div className="flex min-w-0 items-start gap-3">
                <ReadinessIcon
                  className={cn("mt-0.5 size-5 shrink-0", readinessStyle.iconClassName)}
                  aria-hidden
                />
                <div className="min-w-0">
                  <p className="text-xs font-semibold tracking-wide uppercase">
                    Readiness
                  </p>
                  <h2 id="readiness-heading" className="mt-1 text-lg font-semibold sm:text-xl">
                    {readiness.title || readinessStyle.label}
                  </h2>
                  <ReadinessBlockers blockers={readiness.blockers} />
                </div>
              </div>
              <div
                data-testid="readiness-metrics"
                className="grid w-full grid-cols-2 gap-2 text-xs xl:w-auto xl:min-w-0 xl:flex-1 xl:grid-cols-4"
              >
                <Metric label="Approvals" value={String(readiness.approvals ?? 0)} />
                <Metric
                  label="Changes requested"
                  value={String(readiness.changes_requested ?? 0)}
                />
                <Metric
                  label="Greptile"
                  value={
                    typeof readiness.greptile_score === "number"
                      ? readiness.greptile_score.toFixed(1)
                      : "none"
                  }
                />
                <Metric label="Browser test" value={readiness.browser_test_status || "none"} />
              </div>
            </div>
          </section>

          {diffTarget ? (
            <PrChecksPanel
              owner={diffTarget.owner}
              repo={diffTarget.repo}
              prNumber={diffTarget.number}
            />
          ) : null}

          {diffTarget ? (
            <ReviewPanel
              owner={diffTarget.owner}
              repo={diffTarget.repo}
              prNumber={diffTarget.number}
            />
          ) : null}

          {diffTarget ? (
            <PrDiffView
              owner={diffTarget.owner}
              repo={diffTarget.repo}
              prNumber={diffTarget.number}
            />
          ) : null}

          {diffTarget ? (
            <PrConversationPanel
              owner={diffTarget.owner}
              repo={diffTarget.repo}
              prNumber={diffTarget.number}
            />
          ) : null}

          <section
            aria-labelledby="evidence-timeline-heading"
            className={SECTION_SHELL_CLASS}
          >
            <SectionHeader
              id="evidence-timeline-heading"
              icon={CircleDot}
              title="Evidence Timeline"
              subtitle="Chronological record of PR, review, commit, and test signals."
            />
            {timeline.length > 0 ? (
              <ol className="mt-4 grid gap-2 lg:grid-cols-5">
                {timeline.map((event) => (
                  <TimelineItem key={event.id} event={event} />
                ))}
              </ol>
            ) : (
              <EmptyState text="No PR events have been compiled yet." />
            )}
          </section>

          <div className="grid gap-4 xl:grid-cols-3">
            <SectionColumn
              id="linked-work-heading"
              icon={Link2}
              title="Linked Work"
              subtitle="Linear tickets and decision records tied to the PR."
              emptyText="No Linear tickets linked. Search to link ->"
              items={linkedWork}
            />
            <SectionColumn
              id="artifacts-heading"
              icon={FileText}
              title="Artifacts"
              subtitle="Figma, Notion, docs, and generated artifacts."
              emptyText="No artifacts linked yet."
              items={artifacts}
            />
            <TestMediaColumn items={testMedia} />
          </div>

          <section aria-labelledby="discussed-in-heading" className={SECTION_SHELL_CLASS}>
            <SectionHeader
              id="discussed-in-heading"
              icon={MessageSquareText}
              title="Discussed In"
              subtitle="Meetings and threads that reference this PR."
            />
            {discussions.length > 0 ? (
              <div className="mt-4 grid gap-2 md:grid-cols-2">
                {discussions.map((discussion) => (
                  <DiscussionRow key={discussion.id} discussion={discussion} />
                ))}
              </div>
            ) : (
              <EmptyState text="No meetings reference this PR yet." />
            )}
          </section>

          <section
            aria-labelledby="compiled-summary-heading"
            className={SECTION_SHELL_CLASS}
          >
            <SectionHeader
              id="compiled-summary-heading"
              icon={ShieldAlert}
              title="Compiled Summary"
              subtitle="Canonical PR summary with inline source evidence."
            />
            {compiledSummary.length > 0 ? (
              <div className="mt-4 space-y-3">
                {compiledSummary.map((claim) => (
                  <ClaimLine key={claim.id} claim={claim} />
                ))}
              </div>
            ) : (
              <EmptyState text="No compiled summary yet. Facts will appear here with source pills." />
            )}

            <PerAskerAddenda addenda={addenda} />
          </section>
        </div>

        <div className="flex min-w-0 flex-col gap-4">
          {diffTarget ? <PRStackSidebar /> : null}
          <PrCompanionSourceRail rail={rail} />
        </div>
      </div>
    </div>
  );
}

export function PrCompanionLoading({ prNumber }: { prNumber: string }) {
  return (
    <div className="mx-auto flex w-full flex-col gap-5 lg:max-w-[1480px]">
      <div className="flex flex-col items-start gap-1 text-sm text-muted-foreground sm:flex-row sm:items-center sm:gap-2">
        <span className="inline-flex items-center gap-2">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          Building your companion
        </span>
        <span>PR #{prNumber} timeline scaffold</span>
      </div>
      <div className="h-32 animate-pulse rounded-lg border bg-muted" />
      <div className="h-28 animate-pulse rounded-lg border bg-muted" />
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="h-44 animate-pulse rounded-lg border bg-muted" />
        <div className="h-44 animate-pulse rounded-lg border bg-muted" />
        <div className="h-44 animate-pulse rounded-lg border bg-muted" />
      </div>
      <div className="h-40 animate-pulse rounded-lg border bg-muted" />
    </div>
  );
}

function ReadinessBlockers({ blockers }: { blockers: string[] }) {
  if (blockers.length === 0) {
    return (
      <p className="mt-1 text-sm sm:mt-2">
        No merge blockers are currently known.
      </p>
    );
  }

  return (
    <ul className="mt-2 space-y-1 text-sm">
      {blockers.map((blocker) => (
        <li key={blocker} className="flex items-start gap-2">
          <span aria-hidden>Blocking:</span>
          <span>{blocker}</span>
        </li>
      ))}
    </ul>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-current/15 bg-background/45 px-2.5 py-1.5">
      <p className="text-xs text-foreground/80">{label}</p>
      <p className="truncate text-sm font-semibold text-foreground">{value}</p>
    </div>
  );
}

function SectionHeader({
  id,
  icon: Mark,
  title,
  subtitle,
}: {
  id: string;
  icon: LucideIcon;
  title: string;
  subtitle: string;
}) {
  return (
    <div className="flex items-start gap-2">
      <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md bg-muted">
        <Mark className="size-4 text-muted-foreground" aria-hidden />
      </div>
      <div className="min-w-0">
        <h2 id={id} className="text-base font-semibold">
          {title}
        </h2>
        <p className="mt-0.5 text-sm text-muted-foreground">{subtitle}</p>
      </div>
    </div>
  );
}

function SectionColumn({
  id,
  icon,
  title,
  subtitle,
  emptyText,
  items,
}: {
  id: string;
  icon: LucideIcon;
  title: string;
  subtitle: string;
  emptyText: string;
  items: PrCompanionLinkedItem[];
}) {
  return (
    <section aria-labelledby={id} className={SECTION_SHELL_CLASS}>
      <SectionHeader id={id} icon={icon} title={title} subtitle={subtitle} />
      {items.length > 0 ? (
        <div className="mt-4 space-y-2">
          {items.map((item) => (
            <LinkedItemRow key={item.id} item={item} />
          ))}
        </div>
      ) : (
        <EmptyState text={emptyText} />
      )}
    </section>
  );
}

interface SourceRailItem {
  id: string;
  title: string;
  description: string | null;
  status: string | null;
  url: string | null;
  sources: PrCompanionSource[];
}

interface SourceRailContributor {
  id: string;
  name: string;
  role: string;
  detail: string | null;
}

interface SourceRailData {
  linkedArtifacts: SourceRailItem[];
  relatedPrs: SourceRailItem[];
  relatedLinearTickets: SourceRailItem[];
  contributors: SourceRailContributor[];
  sourceCount: number;
  /**
   * Linear identifiers (e.g. ["NEURA-500"]) extracted from `linked_work`.
   * Drives the live "Related PRs" rail fetch — empty means the section
   * hides itself entirely.
   */
  linkedLinearIdentifiers: string[];
  /**
   * Lowercased `${owner}/${repo}#${number}` key for the current PR,
   * used to exclude self from the related-PRs result.
   * Null when the companion payload lacks a resolvable owner/repo.
   */
  currentPRKey: string | null;
}

function PrCompanionSourceRail({ rail }: { rail: SourceRailData }) {
  return (
    <aside
      aria-labelledby="source-drawer-heading"
      data-testid="pr-companion-source-rail"
      className="min-w-0 border-t pt-4 xl:border-t-0 xl:border-l xl:pt-0 xl:pl-4"
    >
      <div className="xl:sticky xl:top-4">
        <div className="flex items-start gap-2">
          <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md bg-muted">
            <Layers3 className="size-4 text-muted-foreground" aria-hidden />
          </div>
          <div className="min-w-0">
            <h2 id="source-drawer-heading" className="text-base font-semibold">
              Source Drawer
            </h2>
            <p className="mt-0.5 text-sm text-muted-foreground">
              {rail.sourceCount} evidence {rail.sourceCount === 1 ? "source" : "sources"} across linked work.
            </p>
          </div>
        </div>

        <div className="mt-4 space-y-5">
          <SourceRailSection
            id="source-rail-artifacts"
            icon={FileText}
            title="Linked Artifacts"
            items={rail.linkedArtifacts}
            emptyText="No linked artifacts yet."
          />
          {rail.linkedLinearIdentifiers.length > 0 && rail.currentPRKey ? (
            <RelatedPRsRailSection
              linkedIdentifiers={rail.linkedLinearIdentifiers}
              currentPRKey={rail.currentPRKey}
            />
          ) : (
            // No Linear tickets linked -> fall back to the legacy evidence-
            // derived list rather than hiding the slot entirely; reviewers
            // still benefit from the PR-evidence rollup when Linear isn't
            // wired up for this repo.
            <SourceRailSection
              id="source-rail-related-prs"
              icon={GitPullRequest}
              title="Related PRs"
              items={rail.relatedPrs}
              emptyText="No related PR evidence yet."
            />
          )}
          <SourceRailSection
            id="source-rail-linear"
            icon={Ticket}
            title="Related Linear Tickets"
            items={rail.relatedLinearTickets}
            emptyText="No Linear tickets linked. Search to link ->"
          />
          <ContributorRailSection contributors={rail.contributors} />
        </div>
      </div>
    </aside>
  );
}

function SourceRailSection({
  id,
  icon: Mark,
  title,
  items,
  emptyText,
}: {
  id: string;
  icon: LucideIcon;
  title: string;
  items: SourceRailItem[];
  emptyText: string;
}) {
  return (
    <section aria-labelledby={`${id}-heading`} data-testid={id} className="min-w-0">
      <div className="flex items-center justify-between gap-3 border-b pb-2">
        <div className="flex min-w-0 items-center gap-2">
          <Mark className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          <h3 id={`${id}-heading`} className="truncate text-sm font-semibold">
            {title}
          </h3>
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">{items.length}</span>
      </div>
      {items.length > 0 ? (
        <div className="mt-2 space-y-2">
          {items.map((item) => (
            <SourceRailItemRow key={item.id} item={item} sectionTitle={title} />
          ))}
        </div>
      ) : (
        <p className="mt-2 rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground">
          {emptyText}
        </p>
      )}
    </section>
  );
}

function SourceRailItemRow({
  item,
  sectionTitle,
}: {
  item: SourceRailItem;
  sectionTitle: string;
}) {
  return (
    <div className="rounded-md border bg-background px-3 py-2.5">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{item.title}</p>
          {item.description ? (
            <p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">
              {item.description}
            </p>
          ) : null}
        </div>
        {item.status ? (
          <Badge variant="secondary" className="max-w-[7rem]">
            <span className="min-w-0 truncate text-3xs">{item.status}</span>
          </Badge>
        ) : null}
      </div>
      <RowFooter
        url={item.url}
        sources={item.sources}
        title={`${sectionTitle}: ${item.title} evidence`}
        linkLabel="Open"
      />
    </div>
  );
}

function ContributorRailSection({
  contributors,
}: {
  contributors: SourceRailContributor[];
}) {
  return (
    <section
      aria-labelledby="source-rail-contributors-heading"
      data-testid="source-rail-contributors"
      className="min-w-0"
    >
      <div className="flex items-center justify-between gap-3 border-b pb-2">
        <div className="flex min-w-0 items-center gap-2">
          <Users className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          <h3
            id="source-rail-contributors-heading"
            className="truncate text-sm font-semibold"
          >
            Contributors
          </h3>
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">
          {contributors.length}
        </span>
      </div>
      {contributors.length > 0 ? (
        <div className="mt-2 space-y-2">
          {contributors.map((contributor) => (
            <div
              key={contributor.id}
              className="rounded-md border bg-background px-3 py-2.5"
            >
              <p className="truncate text-sm font-medium">{contributor.name}</p>
              <p className="mt-1 text-xs text-muted-foreground">
                {contributor.role}
                {contributor.detail ? ` - ${contributor.detail}` : ""}
              </p>
            </div>
          ))}
        </div>
      ) : (
        <p className="mt-2 rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground">
          No contributors identified yet.
        </p>
      )}
    </section>
  );
}

function TestMediaColumn({ items }: { items: PrCompanionTestMedia[] }) {
  return (
    <section aria-labelledby="test-media-heading" className={SECTION_SHELL_CLASS}>
      <SectionHeader
        id="test-media-heading"
        icon={PlayCircle}
        title="Test Media"
        subtitle="Browser MP4s, automated reviews, and failure captions."
      />
      <GreptileReviewState items={items} />
      {items.length > 0 ? (
        <div className="mt-4 space-y-2">
          {items.map((item) => (
            <TestMediaRow key={item.id} item={item} />
          ))}
        </div>
      ) : (
        <EmptyState text="No browser test media yet." />
      )}
    </section>
  );
}

function GreptileReviewState({ items }: { items: PrCompanionTestMedia[] }) {
  const hasAutomatedReview = items.some(
    (item) => typeof item.greptile_score === "number"
  );

  if (hasAutomatedReview) return null;

  return (
    <div
      data-testid="greptile-review-empty"
      className="mt-4 rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground"
    >
      <p className="font-medium text-foreground">Greptile</p>
      <p className="mt-1">No automated review yet. Trigger review -&gt;</p>
    </div>
  );
}

function TimelineItem({ event }: { event: PrCompanionTimelineEvent }) {
  return (
    <li className="rounded-md border bg-background p-3">
      <p className="text-2xs font-medium text-muted-foreground">
        {formatDate(event.occurred_at)}
      </p>
      <p className="mt-1 text-sm font-medium">{event.title}</p>
      {event.description ? (
        <p className="mt-1 text-xs leading-5 text-muted-foreground">
          {event.description}
        </p>
      ) : null}
      {event.source ? (
        <SourcePills
          className="mt-2"
          sources={[event.source]}
          title={`${event.title} evidence`}
        />
      ) : null}
    </li>
  );
}

function LinkedItemRow({ item }: { item: PrCompanionLinkedItem }) {
  return (
    <div className="rounded-md border bg-background p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{item.title}</p>
          {item.description ? (
            <p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">
              {item.description}
            </p>
          ) : null}
        </div>
        {item.status ? (
          <Badge variant="secondary">
            <span className="text-3xs">{item.status}</span>
          </Badge>
        ) : null}
      </div>
      <RowFooter url={item.url} sources={item.sources} title={`${item.title} evidence`} />
    </div>
  );
}

function TestMediaRow({ item }: { item: PrCompanionTestMedia }) {
  return (
    <div
      id={evidenceAnchorId(item.id)}
      className="scroll-mt-6 rounded-md border bg-background p-3"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{item.title}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {item.caption || "No failure caption available."}
          </p>
        </div>
        <Badge
          variant={
            item.status === "failed"
              ? "surface-error"
              : item.status === "passed"
                ? "surface-success"
                : "outline"
          }
          data-testid={`test-media-status-${item.status || "pending"}`}
        >
          <span className="text-3xs">{item.status || "pending"}</span>
        </Badge>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span>
          Greptile:{" "}
          {typeof item.greptile_score === "number"
            ? item.greptile_score.toFixed(1)
            : "not reviewed"}
        </span>
      </div>
      <TestMediaPreview item={item} />
      <RowFooter
        url={item.media_url}
        sources={item.sources}
        title={`${item.title} evidence`}
        linkLabel={mediaLinkLabel(item)}
      />
    </div>
  );
}

function TestMediaPreview({ item }: { item: PrCompanionTestMedia }) {
  if (!item.media_url) return null;
  const mediaKind = resolveTestMediaKind(item);
  if (mediaKind === "image") {
    return (
      <a
        href={item.media_url}
        target="_blank"
        rel="noreferrer"
        className="mt-3 block overflow-hidden rounded-md border bg-muted"
      >
        <Image
          src={item.media_url}
          alt={item.title}
          width={1280}
          height={720}
          unoptimized
          className="feel-image-outline max-h-72 w-full object-contain"
          loading="lazy"
        />
      </a>
    );
  }
  if (mediaKind === "video") {
    const sourceType = companionVideoSourceType(item.content_type);
    return (
      <video
        key={`${item.media_url}|${sourceType ?? ""}`}
        controls
        preload="metadata"
        className="feel-image-outline mt-3 max-h-72 w-full rounded-md bg-muted"
      >
        <source src={item.media_url} {...(sourceType ? { type: sourceType } : {})} />
        <track kind="captions" label="No captions" />
      </video>
    );
  }
  return null;
}

function mediaLinkLabel(item: PrCompanionTestMedia): string {
  const mediaKind = resolveTestMediaKind(item);
  if (mediaKind === "image") return "Open image";
  if (mediaKind === "video") return "Watch video";
  return "Open media";
}

function DiscussionRow({ discussion }: { discussion: PrCompanionDiscussion }) {
  return (
    <div className="rounded-md border bg-background p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{discussion.title}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {[discussion.location, formatDate(discussion.occurred_at)]
              .filter(Boolean)
              .join(" - ")}
          </p>
        </div>
      </div>
      <RowFooter
        url={discussion.url}
        sources={discussion.sources}
        title={`${discussion.title} evidence`}
      />
    </div>
  );
}

function ClaimLine({ claim }: { claim: PrCompanionClaim }) {
  return (
    <p className="text-sm leading-6">
      {claim.text}{" "}
      <SourcePills
        sources={claim.sources}
        title="Compiled summary evidence"
        description="Source evidence for this compiled PR summary claim."
      />
    </p>
  );
}

function PerAskerAddenda({ addenda }: { addenda: PrCompanionAddendum[] }) {
  return (
    <div
      data-testid="per-asker-addenda"
      className="mt-6 rounded-md border border-surface-success-border bg-surface-personal p-4"
    >
      <div className="flex flex-wrap items-center gap-2 border-b pb-3">
        <p className="text-3xs font-semibold tracking-wide text-surface-success-foreground uppercase">
          Per-Asker Addenda
        </p>
        <Badge variant="surface-success">
          <span className="text-3xs">Visible only to you</span>
        </Badge>
        <span className="text-xs text-muted-foreground">
          {addenda.length} {addenda.length === 1 ? "item" : "items"}
        </span>
      </div>
      {addenda.length > 0 ? (
        <div className="mt-3 space-y-3">
          {addenda.map((item) => (
            <div key={item.id} className="text-sm leading-6">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="surface-success">
                  <span className="text-3xs">Visible only to you</span>
                </Badge>
                <span>
                  {item.text}{" "}
                  <SourcePills
                    sources={item.sources}
                    title="Per-asker addendum evidence"
                    description="Source evidence and visibility context for this personal addendum."
                  />
                </span>
              </div>
              {item.reason ? (
                <p className="mt-1 text-xs text-muted-foreground">
                  Why am I seeing this? {item.reason}
                </p>
              ) : null}
            </div>
          ))}
        </div>
      ) : (
        <p className="mt-3 text-sm text-muted-foreground">
          No personal context is available for your account on this PR yet.
        </p>
      )}
    </div>
  );
}

function RowFooter({
  url,
  sources,
  title,
  linkLabel = "Open source",
}: {
  url: string | null;
  sources: PrCompanionSource[];
  title: string;
  linkLabel?: string;
}) {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      {url ? (
        <a
          href={url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 text-xs font-medium text-sidebar-accent-foreground underline underline-offset-2"
        >
          {linkLabel}
          <ExternalLink className="size-3" aria-hidden />
        </a>
      ) : null}
      <SourcePills sources={sources} title={title} />
    </div>
  );
}

function SourcePills({
  sources,
  title,
  description,
  className,
}: {
  sources: PrCompanionSource[];
  title: string;
  description?: string;
  className?: string;
}) {
  const evidence = sources.map(toSourceEvidence);
  if (evidence.length === 0) return null;

  return (
    <SourcePillGroup
      className={className}
      sources={evidence}
      drawerTitle={title}
      drawerDescription={description || "Evidence connected to this PR Companion fact."}
      openOnHover={false}
    />
  );
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="mt-4 rounded-md border border-dashed px-3 py-6 text-center text-sm text-muted-foreground">
      {text}
    </div>
  );
}

function getReadinessStyle(status: PrCompanionReadinessStatus) {
  return statusStyles[status] ?? statusStyles.not_ready;
}

/**
 * Pull `owner` and `repo` from the companion payload so the diff view can hit
 * the repo-aware `/api/prs/{owner}/{repo}/{number}/files` endpoint.
 *
 * Prefers the structured `repository` field (`owner/repo`), then falls back to
 * parsing the canonical `github_url` of the form
 * `https://github.com/{owner}/{repo}/pull/{number}`.
 */
function resolveDiffTarget(
  companion: PrCompanion
): { owner: string; repo: string; number: number } | null {
  if (!Number.isFinite(companion.number) || companion.number <= 0) {
    return null;
  }
  const fromRepository = companion.repository?.split("/").filter(Boolean) ?? [];
  if (fromRepository.length >= 2) {
    return {
      owner: fromRepository[0],
      repo: fromRepository[1],
      number: companion.number,
    };
  }
  if (companion.github_url) {
    const match = companion.github_url.match(
      /github\.com\/([^/]+)\/([^/]+)\/(?:pull|issues)\//
    );
    if (match) {
      return { owner: match[1], repo: match[2], number: companion.number };
    }
  }
  return null;
}

function buildPendingReadiness(): PrCompanionReadiness {
  return {
    status: "not_ready",
    title: "Companion data pending",
    blockers: ["Backend PR Companion payload has not been compiled yet"],
    approvals: 0,
    changes_requested: 0,
    merge_conflicts: false,
    greptile_score: null,
    browser_test_status: null,
  };
}

function buildEmptyCompanion(
  prNumber: string,
  options: { owner?: string | null; repo?: string | null } = {}
): PrCompanion {
  const parsedNumber = Number.parseInt(prNumber, 10);
  const owner = options.owner?.trim() || null;
  const repo = options.repo?.trim() || null;
  const repository = owner && repo ? `${owner}/${repo}` : null;

  return {
    number: Number.isFinite(parsedNumber) ? parsedNumber : 0,
    title: "PR Companion",
    repository,
    author: null,
    state: "pending",
    base_branch: null,
    head_branch: null,
    opened_at: null,
    updated_at: null,
    commit_count: null,
    github_url: null,
    readiness: buildPendingReadiness(),
    evidence_timeline: [],
    linked_work: [],
    artifacts: [],
    test_media: [],
    discussed_in: [],
    compiled_summary: [],
    per_asker_addenda: [],
  };
}

function buildSourceRail(companion: PrCompanion): SourceRailData {
  const linkedArtifacts = ensureArray(companion.artifacts).map(linkedItemToRailItem);
  const linkedWork = ensureArray(companion.linked_work);
  const relatedLinearTickets: SourceRailItem[] = [];
  const linkedPrItems: SourceRailItem[] = [];
  for (const item of linkedWork) {
    if (isLinearLinkedItem(item)) relatedLinearTickets.push(linkedItemToRailItem(item));
    if (isGithubPrLinkedItem(item)) linkedPrItems.push(linkedItemToRailItem(item));
  }
  const relatedPrs = uniqueRailItems([
    buildCurrentPrRailItem(companion),
    ...linkedPrItems,
    ...linkedArtifacts.filter(isGithubPrRailItem),
    ...collectGithubPrEvidenceItems(companion),
  ]);
  const contributors = buildContributorRail(companion);
  const sourceCount = uniqueSources(collectAllSources(companion)).length;
  const linkedLinearIdentifiers = extractLinearIdentifiers(linkedWork);
  const currentPRKey = buildCurrentPRKey(companion);

  return {
    linkedArtifacts,
    relatedPrs,
    relatedLinearTickets,
    contributors,
    sourceCount,
    linkedLinearIdentifiers,
    currentPRKey,
  };
}

function buildCurrentPRKey(companion: PrCompanion): string | null {
  const target = resolveDiffTarget(companion);
  if (!target) return null;
  return `${target.owner.toLowerCase()}/${target.repo.toLowerCase()}#${target.number}`;
}

function linkedItemToRailItem(item: PrCompanionLinkedItem): SourceRailItem {
  return {
    id: item.id,
    title: item.title,
    description: item.description,
    status: item.status,
    url: item.url,
    sources: ensureArray(item.sources),
  };
}

function buildCurrentPrRailItem(companion: PrCompanion): SourceRailItem {
  return {
    id: `current-pr-${companion.number}`,
    title: `PR #${companion.number}`,
    description: companion.repository
      ? `${companion.repository} - ${companion.base_branch || "base"} <- ${companion.head_branch || "branch"}`
      : `${companion.base_branch || "base"} <- ${companion.head_branch || "branch"}`,
    status: companion.state || "current",
    url: companion.github_url,
    sources: uniqueSources(ensureArray(companion.compiled_summary).flatMap((claim) => claim.sources)),
  };
}

function collectGithubPrEvidenceItems(companion: PrCompanion): SourceRailItem[] {
  const items: SourceRailItem[] = [];
  for (const source of uniqueSources(collectAllSources(companion))) {
    if (!isGithubPrUrl(source.source_url)) continue;
    items.push({
      id: `source-pr-${source.id}`,
      title: source.metadata || source.source_label || "GitHub PR evidence",
      description: source.excerpt,
      status: source.source_system,
      url: source.source_url || null,
      sources: [source],
    });
  }
  return items;
}

function buildContributorRail(companion: PrCompanion): SourceRailContributor[] {
  if (!companion.author) return [];

  return [
    {
      id: `author-${companion.author}`,
      name: companion.author,
      role: "PR author",
      detail: companion.repository,
    },
  ];
}

function collectAllSources(companion: PrCompanion): PrCompanionSource[] {
  return [
    ...ensureArray(companion.evidence_timeline).flatMap((event) =>
      event.source ? [event.source] : []
    ),
    ...ensureArray(companion.linked_work).flatMap((item) => ensureArray(item.sources)),
    ...ensureArray(companion.artifacts).flatMap((item) => ensureArray(item.sources)),
    ...ensureArray(companion.test_media).flatMap((item) => ensureArray(item.sources)),
    ...ensureArray(companion.discussed_in).flatMap((discussion) =>
      ensureArray(discussion.sources)
    ),
    ...ensureArray(companion.compiled_summary).flatMap((claim) =>
      ensureArray(claim.sources)
    ),
    ...ensureArray(companion.per_asker_addenda).flatMap((item) =>
      ensureArray(item.sources)
    ),
  ];
}

function uniqueSources(sources: PrCompanionSource[]): PrCompanionSource[] {
  const seen = new Set<string>();
  return sources.filter((source) => {
    if (seen.has(source.id)) return false;
    seen.add(source.id);
    return true;
  });
}

function uniqueRailItems(items: SourceRailItem[]): SourceRailItem[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const key = item.url || item.id;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function isLinearLinkedItem(item: PrCompanionLinkedItem) {
  const haystack = `${item.title} ${item.url || ""} ${ensureArray(item.sources)
    .map((source) => source.source_system)
    .join(" ")}`.toLowerCase();

  return haystack.includes("linear");
}

function isGithubPrLinkedItem(item: PrCompanionLinkedItem) {
  return (
    isGithubPrUrl(item.url) ||
    ensureArray(item.sources).some((source) => isGithubPrUrl(source.source_url))
  );
}

function isGithubPrRailItem(item: SourceRailItem) {
  return isGithubPrUrl(item.url) || item.sources.some((source) => isGithubPrUrl(source.source_url));
}

function isGithubPrUrl(value: string | null | undefined) {
  return Boolean(value?.includes("github") && value.includes("/pull/"));
}

function toSourceEvidence(source: PrCompanionSource): SourceEvidence {
  return {
    id: source.id,
    sourceSystem: source.source_system,
    sourceLabel: source.source_label || undefined,
    metadata: source.metadata || undefined,
    timestamp: source.timestamp || undefined,
    excerpt: source.excerpt,
    sourceUrl: source.source_url || undefined,
    confidence: source.confidence ?? undefined,
    status: source.status,
  };
}

function ensureArray<T>(value: T[] | undefined | null): T[] {
  return Array.isArray(value) ? value : [];
}

function formatCount(value: number | null, noun: string) {
  if (typeof value !== "number") return `0 ${noun}s`;
  return `${value} ${value === 1 ? noun : `${noun}s`}`;
}

const PR_COMPANION_DATE_FORMATTER = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function formatDate(value: string | null) {
  if (!value) return "timestamp pending";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return PR_COMPANION_DATE_FORMATTER.format(date);
}
