"use client";

import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  Database,
  ExternalLink,
  Inbox,
  ListChecks,
  MessageCircle,
  ScrollText,
  Search,
  X,
} from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  useTicketClaimHistory,
  useTicketTimeline,
  type ClaimHistoryEntry,
  type ClaimHistoryResponse,
  type TimelineLearningEntry,
  type TimelineProgressEntry,
  type TimelineQuestionEntry,
  type TimelineResponse,
} from "@/lib/api/agent-orchestrator";

interface Props {
  /** Pass ``null`` to keep the drawer closed (also pauses SWR polling). */
  linearIssueId: string | null;
  onClose: () => void;
  /**
   * Optional Linear URL for the selected ticket (e.g.
   * ``https://linear.app/platform/issue/NEURA-123``). When provided, the
   * drawer header renders a "View in Linear" link next to the ticket id
   * so the user can jump to the upstream record in one click. Sourced
   * from ``issue.url`` on the board / overlay payload.
   */
  linearUrl?: string | null;
  /**
   * Optional human-readable identifier (e.g. ``NEURA-123``). When provided
   * the drawer header shows this instead of the raw UUID — the UUID is
   * an internal id no human types.
   */
  linearIdentifier?: string | null;
}

type TabId = "all" | "progress" | "questions" | "learnings" | "claims";

const KIND_COLORS: Record<string, string> = {
  gotcha: "bg-surface-warning text-surface-warning-foreground",
  pattern: "bg-surface-info text-surface-info-foreground",
  root_cause: "bg-surface-error text-surface-error-foreground",
  decision: "bg-surface-info text-surface-info-foreground",
  reference: "bg-surface-success text-surface-success-foreground",
  surprise: "bg-surface-warning text-surface-warning-foreground",
};

const SEVERITY_COLORS: Record<string, string> = {
  info: "bg-muted text-muted-foreground",
  warn: "bg-surface-warning text-surface-warning-foreground",
  blocker: "bg-surface-error text-surface-error-foreground",
};

const LEARNING_BODY_PREVIEW_CHARS = 160;

/**
 * Right-side detail drawer for one Linear ticket. Renders a filterable
 * timeline:
 *
 * - Tab strip across the top (All · Progress · Questions · Learnings)
 *   that scopes the visible sections + drives the counts.
 * - Free-text search filtering across summary/details/prompt/body/title.
 * - Tag chips toolbar for learnings — clicking a chip narrows the
 *   learning list to entries with that tag.
 * - Learning bodies collapse past ~160 chars behind a "Show more"
 *   toggle to keep the drawer scannable.
 *
 * Data still comes from ``/api/proxy/tickets/{id}/timeline`` (SWR, 15s
 * poll). Closing the drawer flips ``linearIssueId`` to ``null`` which
 * tells SWR to drop the subscription. Filter state lives in component
 * state — closing + reopening the drawer resets the view to All.
 */
export function AgentOrchestratorDetailDrawer({
  linearIssueId,
  onClose,
  linearUrl,
  linearIdentifier,
}: Props) {
  const { data, isLoading } = useTicketTimeline(linearIssueId);
  const { data: claimHistory } = useTicketClaimHistory(linearIssueId);
  const open = linearIssueId !== null;

  const [tab, setTab] = useState<TabId>("all");
  const [query, setQuery] = useState("");
  const [activeTag, setActiveTag] = useState<string | null>(null);

  const filtered = useMemo(
    () => applyFilters(data, { query, activeTag }),
    [data, query, activeTag]
  );

  const filteredClaims = useMemo(() => {
    const entries = claimHistory?.entries ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return entries;
    return entries.filter((c) => {
      const hay = [
        c.claimed_by_user_name,
        c.claimed_by_user_id,
        c.released_reason,
        c.claim_token,
      ]
        .filter((x): x is string => Boolean(x))
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [claimHistory, query]);

  const allTags = useMemo(() => collectTags(data?.learnings ?? []), [data]);

  const counts = filtered
    ? {
        progress: filtered.progress.length,
        questions: filtered.open_questions.length,
        learnings: filtered.learnings.length,
        claims: filteredClaims.length,
      }
    : { progress: 0, questions: 0, learnings: 0, claims: filteredClaims.length };

  const showProgress = tab === "all" || tab === "progress";
  const showQuestions = tab === "all" || tab === "questions";
  const showLearnings = tab === "all" || tab === "learnings";
  const showClaims = tab === "all" || tab === "claims";

  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          // Reset filter state when the drawer closes so the next open
          // doesn't surprise the user with a stale filter.
          setTab("all");
          setQuery("");
          setActiveTag(null);
          onClose();
        }
      }}
    >
      <SheetContent
        side="right"
        className="flex w-full max-w-md flex-col gap-0 p-0 sm:max-w-lg"
      >
        <SheetHeader className="border-b px-6 py-4">
          <SheetTitle>
            <span className="text-xs font-normal text-muted-foreground">
              Ticket timeline
            </span>
            <br />
            <span className="inline-flex items-center gap-2">
              <span className="feel-tabular text-base font-semibold">
                {linearIdentifier || linearIssueId || ""}
              </span>
              {linearUrl ? (
                <a
                  href={linearUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="timeline-linear-link"
                  aria-label="View in Linear"
                  title="View in Linear"
                  className="inline-flex size-5 items-center justify-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground"
                >
                  <ExternalLink className="size-3.5" />
                </a>
              ) : null}
            </span>
          </SheetTitle>
        </SheetHeader>

        {/* Tab strip + search */}
        {!isLoading && data && (
          <DrawerFilterBar
            tab={tab}
            onTabChange={setTab}
            query={query}
            onQueryChange={setQuery}
            activeTag={activeTag}
            onActiveTagChange={setActiveTag}
            allTags={allTags}
            counts={counts}
          />
        )}

        <div className="flex-1 overflow-y-auto px-6 py-4">
          {isLoading && <TimelineSkeleton />}

          {!isLoading && filtered && (
            <div className="space-y-5">
              {showProgress && (
                <Section
                  icon={<ListChecks className="size-3.5" />}
                  label="Progress"
                  count={filtered.progress.length}
                  emptyHint="No progress entries match."
                >
                  <ol className="space-y-2">
                    {filtered.progress.map((p) => (
                      <ProgressRow key={p.id} entry={p} />
                    ))}
                  </ol>
                </Section>
              )}

              {showQuestions && (
                <Section
                  icon={<MessageCircle className="size-3.5" />}
                  label="Open Questions"
                  count={filtered.open_questions.length}
                  emptyHint="No open questions."
                >
                  <ol className="space-y-2">
                    {filtered.open_questions.map((q) => (
                      <QuestionRow key={q.question_id} entry={q} />
                    ))}
                  </ol>
                </Section>
              )}

              {showLearnings && (
                <Section
                  icon={<ScrollText className="size-3.5" />}
                  label="Recent learnings"
                  count={filtered.learnings.length}
                  emptyHint="No learnings match."
                >
                  <ol className="space-y-2">
                    {filtered.learnings.map((lr) => (
                      <LearningRow
                        key={lr.id}
                        entry={lr}
                        activeTag={activeTag}
                        onTagClick={(t) =>
                          setActiveTag((cur) => (cur === t ? null : t))
                        }
                      />
                    ))}
                  </ol>
                </Section>
              )}

              {showClaims && (
                <Section
                  icon={<Bot className="size-3.5" />}
                  label="Claim history"
                  count={filteredClaims.length}
                  emptyHint="No claim activity yet — the ticket is open."
                >
                  <ol className="space-y-2">
                    {filteredClaims.map((c) => (
                      <ClaimRow key={c.id} entry={c} />
                    ))}
                  </ol>
                </Section>
              )}
            </div>
          )}

          {claimHistory && <DrawerSourceFooter claimHistory={claimHistory} />}
        </div>
      </SheetContent>
    </Sheet>
  );
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function TabButton(props: {
  id: TabId;
  label: string;
  count: number;
  active: boolean;
  emphasis?: "warn";
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={props.active}
      onClick={props.onClick}
      data-testid={`timeline-tab-${props.id}`}
      data-active={props.active}
      className={`inline-flex h-7 items-center gap-1.5 rounded px-2 text-xs font-medium transition-colors duration-150 ease-out ${
        props.active
          ? "bg-background text-foreground shadow-sm"
          : "text-muted-foreground hover:text-foreground"
      }`}
    >
      <span>{props.label}</span>
      <span
        className={`feel-tabular rounded px-1 text-[10px] ${
          props.emphasis === "warn"
            ? "bg-surface-warning text-surface-warning-foreground"
            : "bg-muted-foreground/15"
        }`}
      >
        {props.count}
      </span>
    </button>
  );
}

function Section({
  icon,
  label,
  count,
  emptyHint,
  children,
}: {
  icon: React.ReactNode;
  label: string;
  count: number;
  emptyHint: string;
  children: React.ReactNode;
}) {
  return (
    <section>
      <h3 className="mb-2 inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        <span className="flex size-5 items-center justify-center rounded bg-muted/60 text-muted-foreground">
          {icon}
        </span>
        <span>{label}</span>
        <span className="feel-tabular rounded bg-muted px-1.5 py-0.5 text-[10px] font-normal normal-case tracking-normal text-muted-foreground">
          {count}
        </span>
      </h3>
      {count === 0 ? (
        <div className="flex items-center gap-2 rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
          <Inbox className="size-3.5" />
          <span>{emptyHint}</span>
        </div>
      ) : (
        children
      )}
    </section>
  );
}

function ProgressRow({ entry }: { entry: TimelineProgressEntry }) {
  return (
    <li
      className="rounded-md border bg-card p-3 text-sm"
      data-testid="timeline-progress-entry"
    >
      <div className="flex items-start gap-2">
        <div className="flex shrink-0 flex-col items-center gap-0.5 pt-0.5">
          <MirrorIcon ok={entry.mirrored_to_linear} label="Linear" />
          <MirrorIcon ok={entry.mirrored_to_slack} label="Slack" />
        </div>
        <div className="flex-1 min-w-0">
          <p className="font-medium text-pretty">{entry.summary}</p>
          {entry.details && (
            <p className="mt-0.5 whitespace-pre-wrap text-xs text-muted-foreground text-pretty">
              {entry.details}
            </p>
          )}
          <p className="feel-tabular mt-1 text-[10px] uppercase tracking-wider text-muted-foreground">
            {new Date(entry.created_at).toLocaleString()}
          </p>
        </div>
      </div>
    </li>
  );
}

function MirrorIcon({ ok, label }: { ok: boolean; label: string }) {
  return ok ? (
    <CheckCircle2
      className="size-3.5 text-surface-success-foreground"
      aria-label={`Mirrored to ${label}`}
    />
  ) : (
    <AlertTriangle
      className="size-3.5 text-surface-warning-foreground"
      aria-label={`${label} mirror skipped`}
    />
  );
}

function QuestionRow({ entry }: { entry: TimelineQuestionEntry }) {
  return (
    <li
      className="rounded-md border border-surface-warning-border bg-surface-warning p-3 text-sm"
      data-testid="timeline-open-question"
    >
      <div className="flex items-start gap-2">
        <MessageCircle className="mt-0.5 size-4 shrink-0 text-surface-warning-foreground" />
        <div className="flex-1 min-w-0">
          <p className="font-medium text-pretty">{entry.prompt}</p>
          <p className="feel-tabular mt-1 flex items-center gap-2 text-[10px] uppercase tracking-wider text-muted-foreground">
            <span>{new Date(entry.created_at).toLocaleString()}</span>
            {entry.slack_message_ts && (
              <span className="text-primary underline">Answer in Slack</span>
            )}
          </p>
        </div>
      </div>
    </li>
  );
}

function ClaimRow({ entry }: { entry: ClaimHistoryEntry }) {
  const isActive = entry.released_at === null;
  const claimedBy =
    entry.claimed_by_user_name ||
    entry.claimed_by_user_id.slice(0, 8) ||
    "agent";
  const claimedAt = new Date(entry.claimed_at);
  const releasedAt = entry.released_at ? new Date(entry.released_at) : null;
  const heartbeatAt = entry.last_heartbeat_at
    ? new Date(entry.last_heartbeat_at)
    : null;

  return (
    <li
      className={`rounded-md border p-3 text-sm ${
        isActive
          ? "border-surface-info-border bg-surface-info"
          : "border-border bg-card"
      }`}
      data-testid="claim-history-entry"
      data-active={isActive ? "true" : "false"}
    >
      <div className="flex items-start gap-2">
        <Bot
          className={`mt-0.5 size-4 shrink-0 ${
            isActive ? "text-surface-info-foreground" : "text-muted-foreground"
          }`}
        />
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium">{claimedBy}</span>
            <span
              className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider ${
                isActive
                  ? "bg-surface-info text-surface-info-foreground"
                  : "bg-muted text-muted-foreground"
              }`}
            >
              {isActive ? "active" : (entry.released_reason ?? "released")}
            </span>
          </div>
          <p className="feel-tabular mt-1 text-[10px] uppercase tracking-wider text-muted-foreground">
            claimed {claimedAt.toLocaleString()}
            {releasedAt ? (
              <>
                {" · released "}
                {releasedAt.toLocaleString()}
              </>
            ) : heartbeatAt ? (
              <>
                {" · last heartbeat "}
                {heartbeatAt.toLocaleString()}
              </>
            ) : null}
          </p>
          <p
            className="feel-tabular mt-0.5 text-[10px] text-muted-foreground/70"
            title={entry.claim_token}
          >
            token <span className="feel-tabular">{entry.claim_token.slice(0, 8)}</span>
          </p>
        </div>
      </div>
    </li>
  );
}

function LearningRow({
  entry,
  activeTag,
  onTagClick,
}: {
  entry: TimelineLearningEntry;
  activeTag: string | null;
  onTagClick: (tag: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const showToggle = entry.body.length > LEARNING_BODY_PREVIEW_CHARS;
  const body =
    expanded || !showToggle
      ? entry.body
      : entry.body.slice(0, LEARNING_BODY_PREVIEW_CHARS).trimEnd() + "…";
  const kindClass =
    KIND_COLORS[entry.kind] || "bg-muted text-muted-foreground";
  const sevClass =
    SEVERITY_COLORS[entry.severity] || SEVERITY_COLORS.info;

  return (
    <li
      className="rounded-md border bg-card p-3 text-sm"
      data-testid="timeline-learning-entry"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span
          className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider ${kindClass}`}
        >
          {entry.kind}
        </span>
        {entry.severity !== "info" && (
          <span
            className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider ${sevClass}`}
          >
            {entry.severity}
          </span>
        )}
      </div>
      {entry.title && <p className="mt-1 font-medium text-pretty">{entry.title}</p>}
      <p className="mt-0.5 whitespace-pre-wrap text-sm text-pretty">{body}</p>
      {showToggle && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          data-testid="learning-expand-toggle"
          className="mt-1 inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
        >
          <ChevronDown
            className={`size-3 transition-transform ${expanded ? "rotate-180" : ""}`}
          />
          {expanded ? "Show less" : "Show more"}
        </button>
      )}
      {entry.tags.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {entry.tags.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => onTagClick(t)}
              data-testid="learning-tag-chip"
              className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] transition-colors ${
                activeTag === t
                  ? "bg-primary/15 text-primary"
                  : "bg-muted text-muted-foreground hover:bg-muted/70"
              }`}
            >
              {t}
            </button>
          ))}
        </div>
      )}
    </li>
  );
}

function TimelineSkeleton() {
  return (
    <div className="space-y-5" data-testid="timeline-skeleton">
      {[0, 1, 2].map((i) => (
        <div key={i} className="space-y-2">
          <div className="h-3 w-24 animate-pulse rounded bg-muted" />
          <div className="space-y-2">
            <div className="h-14 animate-pulse rounded-md border bg-card" />
            <div className="h-14 animate-pulse rounded-md border bg-card" />
          </div>
        </div>
      ))}
    </div>
  );
}

interface TabCounts {
  progress: number;
  questions: number;
  learnings: number;
  claims: number;
}

function DrawerFilterBar({
  tab,
  onTabChange,
  query,
  onQueryChange,
  activeTag,
  onActiveTagChange,
  allTags,
  counts,
}: {
  tab: TabId;
  onTabChange: (t: TabId) => void;
  query: string;
  onQueryChange: (q: string) => void;
  activeTag: string | null;
  onActiveTagChange: (tag: string | null | ((cur: string | null) => string | null)) => void;
  allTags: string[];
  counts: TabCounts;
}) {
  return (
    <div className="space-y-3 border-b px-6 py-3" data-testid="timeline-filter-bar">
      <div
        role="tablist"
        aria-label="Timeline sections"
        className="inline-flex rounded-md border bg-muted/40 p-0.5"
      >
        <TabButton
          id="all"
          label="All"
          count={counts.progress + counts.questions + counts.learnings + counts.claims}
          active={tab === "all"}
          onClick={() => onTabChange("all")}
        />
        <TabButton
          id="progress"
          label="Progress"
          count={counts.progress}
          active={tab === "progress"}
          onClick={() => onTabChange("progress")}
        />
        <TabButton
          id="questions"
          label="Questions"
          count={counts.questions}
          emphasis={counts.questions > 0 ? "warn" : undefined}
          active={tab === "questions"}
          onClick={() => onTabChange("questions")}
        />
        <TabButton
          id="learnings"
          label="Learnings"
          count={counts.learnings}
          active={tab === "learnings"}
          onClick={() => onTabChange("learnings")}
        />
        <TabButton
          id="claims"
          label="Claims"
          count={counts.claims}
          active={tab === "claims"}
          onClick={() => onTabChange("claims")}
        />
      </div>

      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          type="search"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder="Filter timeline…"
          aria-label="Search timeline"
          data-testid="timeline-search"
          className="h-8 w-full rounded-md border bg-background pl-8 pr-7 text-xs outline-none transition-colors focus:border-primary"
        />
        {query && (
          <button
            type="button"
            onClick={() => onQueryChange("")}
            aria-label="Clear search"
            className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-muted"
          >
            <X className="size-3" />
          </button>
        )}
      </div>

      {/* Tag chips show on the Learnings tab + when All has any learnings */}
      {(tab === "learnings" || (tab === "all" && allTags.length > 0)) &&
        allTags.length > 0 && (
          <div className="flex flex-wrap gap-1" data-testid="timeline-tag-filter">
            <button
              type="button"
              onClick={() => onActiveTagChange(null)}
              aria-pressed={activeTag === null}
              data-active={activeTag === null}
              className={`feel-lift inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium transition-colors ${
                activeTag === null
                  ? "bg-primary/15 text-primary"
                  : "bg-muted text-muted-foreground hover:bg-muted/70"
              }`}
            >
              all tags
            </button>
            {allTags.map((tag) => (
              <button
                key={tag}
                type="button"
                onClick={() => onActiveTagChange((cur) => (cur === tag ? null : tag))}
                aria-pressed={activeTag === tag}
                data-active={activeTag === tag}
                data-testid="timeline-tag-chip"
                className={`feel-lift inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium transition-colors ${
                  activeTag === tag
                    ? "bg-primary/15 text-primary"
                    : "bg-muted text-muted-foreground hover:bg-muted/70"
                }`}
              >
                {tag}
              </button>
            ))}
          </div>
        )}
    </div>
  );
}

function DrawerSourceFooter({ claimHistory }: { claimHistory: ClaimHistoryResponse }) {
  return (
    <p
      className="mt-6 flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-muted-foreground"
      data-testid="timeline-source-footer"
    >
      <Database className="size-3" />
      <span>
        source: <span className="feel-tabular">{claimHistory.source}</span>
        {claimHistory.fetched_at ? (
          <>
            {" @ "}
            <span className="feel-tabular">
              {new Date(claimHistory.fetched_at).toLocaleTimeString()}
            </span>
          </>
        ) : null}
      </span>
    </p>
  );
}

// ---------------------------------------------------------------------------
// Filter helpers
// ---------------------------------------------------------------------------

interface Filters {
  query: string;
  activeTag: string | null;
}

function applyFilters(
  data: TimelineResponse | undefined,
  { query, activeTag }: Filters
): TimelineResponse | null {
  if (!data) return null;
  const q = query.trim().toLowerCase();
  const matches = (s: string | undefined | null) =>
    !q || (s ?? "").toLowerCase().includes(q);

  return {
    linear_issue_id: data.linear_issue_id,
    progress: data.progress.filter((p) => matches(p.summary) || matches(p.details)),
    open_questions: data.open_questions.filter((qq) => matches(qq.prompt)),
    learnings: data.learnings.filter((lr) => {
      if (activeTag && !lr.tags.includes(activeTag)) return false;
      return matches(lr.title) || matches(lr.body) || matches(lr.kind);
    }),
  };
}

function collectTags(learnings: TimelineLearningEntry[]): string[] {
  const set = new Set<string>();
  for (const lr of learnings) for (const t of lr.tags) set.add(t);
  return Array.from(set).sort();
}
