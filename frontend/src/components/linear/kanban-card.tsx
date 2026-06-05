"use client";

import {
  Bot,
  ChevronRight,
  ExternalLink,
  FolderGit2,
  HelpCircle,
  Layers,
  MessageSquareText,
} from "lucide-react";
import type { LinearIssueSummary } from "@/lib/types";
import type { IssueOverlay } from "@/lib/api/agent-orchestrator";
import { IssuePriorityIcon } from "./issue-priority-icon";

interface KanbanCardProps {
  issue: LinearIssueSummary;
  onClick?: () => void;
  /**
   * Optional agent-orchestrator overlay. When present the card renders
   * compact badges (claim avatar, latest progress, open questions,
   * linked repos) below the title. Absent overlay renders the legacy
   * card shape — keeps the Linear-only board untouched.
   */
  overlay?: IssueOverlay;
  /**
   * When true, the card renders a primary-ring highlight so the user
   * can see which ticket the timeline drawer is showing. Driven by the
   * ``selectedIssueId`` lifted to the page level.
   */
  isSelected?: boolean;
  /**
   * Number of direct Linear sub-issues for this card. When > 0 the
   * card renders a "N sub-issues →" chip and a subtle outer ring so
   * the user can tell it's drillable. Used by the team-board surface
   * where root issues drill into ``/tickets/{identifier}/board``;
   * card-level clicks elsewhere still open the timeline drawer.
   */
  childCount?: number;
}

function relativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

function truncate(text: string, max: number): string {
  if (text.length <= max) return text;
  return text.slice(0, max - 1).trimEnd() + "…";
}

function ClaimBadge({ overlay }: { overlay: IssueOverlay }) {
  if (overlay.claim.status !== "claimed") return null;
  const label =
    overlay.claim.claimed_by_user_name ||
    overlay.claim.claimed_by_user_id?.slice(0, 8) ||
    "agent";
  const when = relativeTime(overlay.claim.claimed_at);
  return (
    <div
      className="flex items-center gap-1.5 text-xs text-muted-foreground"
      data-testid="kanban-card-claim-badge"
    >
      <Bot className="size-3.5 text-surface-info-foreground" />
      <span className="truncate">
        claimed by {label}
        {when ? (
          <>
            , <span className="feel-tabular">{when}</span>
          </>
        ) : (
          ""
        )}
      </span>
    </div>
  );
}

function ProgressBadge({ overlay }: { overlay: IssueOverlay }) {
  const p = overlay.latest_progress;
  if (!p) return null;
  return (
    <div
      className="flex items-start gap-1.5 text-xs text-muted-foreground"
      data-testid="kanban-card-progress-badge"
    >
      <MessageSquareText className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
      <span className="line-clamp-2 text-pretty">
        {truncate(p.summary, 60)}{" "}
        <span className="feel-tabular text-muted-foreground/70">
          · {relativeTime(p.created_at)}
        </span>
      </span>
    </div>
  );
}

function QuestionBadge({ overlay }: { overlay: IssueOverlay }) {
  if (overlay.open_questions_count <= 0) return null;
  return (
    <div
      className="inline-flex items-center gap-1 rounded-full bg-surface-warning px-2 py-0.5 text-xs font-medium text-surface-warning-foreground"
      data-testid="kanban-card-question-badge"
      aria-label={`${overlay.open_questions_count} open question${overlay.open_questions_count === 1 ? "" : "s"}`}
    >
      <HelpCircle className="size-3" />
      <span className="feel-tabular">{overlay.open_questions_count}</span>
    </div>
  );
}

function RepoBadge({ overlay }: { overlay: IssueOverlay }) {
  if (overlay.linked_repos.length === 0) return null;
  return (
    <div
      className="inline-flex items-center gap-1 text-xs text-muted-foreground"
      data-testid="kanban-card-repo-badge"
      title={overlay.linked_repos.join(", ")}
    >
      <FolderGit2 className="size-3" />
      <span className="feel-tabular">{overlay.linked_repos.length}</span>
    </div>
  );
}

function SubIssueChip({ count }: { count: number }) {
  return (
    <div
      className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary"
      data-testid="kanban-card-sub-issues-chip"
      aria-label={`Has ${count} sub-issue${count === 1 ? "" : "s"}; opens nested board`}
    >
      <Layers className="size-3" />
      <span>
        <span className="feel-tabular">{count}</span> sub-issue
        {count === 1 ? "" : "s"}
      </span>
      <ChevronRight className="feel-chevron-glide size-3" />
    </div>
  );
}

export function KanbanCard({
  issue,
  onClick,
  overlay,
  isSelected = false,
  childCount = 0,
}: KanbanCardProps) {
  const labels = (() => {
    if (!issue.labels_json) return [];
    try {
      return JSON.parse(issue.labels_json) as { id: string; name: string; color: string }[];
    } catch {
      return [];
    }
  })();

  const hasOverlay =
    overlay !== undefined &&
    (overlay.claim.status === "claimed" ||
      overlay.latest_progress !== null ||
      overlay.open_questions_count > 0 ||
      overlay.linked_repos.length > 0);

  const hasChildren = childCount > 0;

  return (
    <div
      role="button"
      tabIndex={0}
      className={`group feel-lift feel-fade-in-up min-h-[44px] w-full cursor-pointer rounded-md border bg-card p-3 text-left shadow-sm hover:shadow-md active:bg-accent/40 ${
        isSelected
          ? "border-primary ring-2 ring-primary/40"
          : hasChildren
            ? "border-primary/40 ring-1 ring-primary/20"
            : ""
      }`}
      data-testid="kanban-card"
      data-issue-id={issue.id}
      data-child-count={childCount}
      data-selected={isSelected ? "true" : "false"}
      onClick={onClick}
      onKeyDown={(e) => {
        // Native button keyboard activation, restored after reverting from
        // <button> (which cannot legally wrap the external-link <a>).
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onClick?.();
        }
      }}
    >
      <div className="flex items-start gap-2">
        <IssuePriorityIcon priority={issue.priority} />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5">
            <p className="feel-tabular text-xs text-muted-foreground">{issue.identifier}</p>
            {issue.url ? (
              <a
                href={issue.url}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => e.stopPropagation()}
                data-testid="kanban-card-linear-link"
                aria-label={`View ${issue.identifier} in Linear`}
                title="View in Linear"
                className="inline-flex size-3.5 items-center justify-center rounded text-muted-foreground/60 transition-colors hover:text-foreground"
              >
                <ExternalLink className="size-3" />
              </a>
            ) : null}
          </div>
          <p className="text-sm font-medium leading-snug mt-0.5 text-pretty">
            {issue.title}
          </p>
          {hasChildren && (
            <div className="mt-1.5">
              <SubIssueChip count={childCount} />
            </div>
          )}
        </div>
      </div>

      {hasOverlay && overlay && (
        <div
          className="mt-2 space-y-1 border-t border-border/50 pt-2"
          data-testid="kanban-card-overlay"
        >
          <ClaimBadge overlay={overlay} />
          <ProgressBadge overlay={overlay} />
          {(overlay.open_questions_count > 0 ||
            overlay.linked_repos.length > 0) && (
            <div className="flex flex-wrap items-center gap-2">
              <QuestionBadge overlay={overlay} />
              <RepoBadge overlay={overlay} />
            </div>
          )}
        </div>
      )}

      <div className="mt-2 flex items-center gap-2 flex-wrap">
        {labels.map(
          (label) => (
            <span
              key={label.id}
              className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
              style={{
                backgroundColor: label.color ? `${label.color}20` : undefined,
                color: label.color || undefined,
              }}
            >
              {label.name}
            </span>
          )
        )}
      </div>

      {issue.assignee_name && (
        <div className="mt-2 flex items-center gap-1.5">
          <div className="flex size-5 items-center justify-center rounded-full bg-muted text-[10px] font-medium">
            {issue.assignee_name
              .split(" ")
              .map((n) => n[0])
              .join("")
              .toUpperCase()
              .slice(0, 2)}
          </div>
          <span className="text-xs text-muted-foreground">
            {issue.assignee_name}
          </span>
        </div>
      )}
    </div>
  );
}
