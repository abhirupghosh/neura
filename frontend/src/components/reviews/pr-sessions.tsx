"use client";

/**
 * The coding threads involved in one reviewed pull request. Each row is a
 * family root (the transcript you open). A run folded under a captured parent
 * is a count on that root. A root an agent or a program started is listed
 * under Agent runs, not as a session a person led.
 */
import { useEffect, useState } from "react";
import Link from "next/link";
import { ChevronRight } from "lucide-react";

import { sessionDisplayTitle } from "@/app/(dashboard)/transcripts/_components/session-title";
import { ToolMark } from "@/components/tool-mark";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import {
  prSessionKey,
  type ReviewPrSession,
  type ReviewPrSessionGroup,
} from "@/lib/api/reviews";
import {
  agentSessionLabel,
  isAgentLedSession,
  linkReason,
  partitionPrSessions,
  reviewSessionHref,
  sessionsStartOpen,
} from "@/lib/reviews/pr-session-link";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";

import { useReviewPrSessions } from "./use-review-data";

export function sessionLabel(session: ReviewPrSession): string {
  const title = sessionDisplayTitle(session).title.trim();
  return title || "Untitled session";
}

function sessionsSummary(human: number, agents: number): string {
  const parts: string[] = [];
  if (human > 0) parts.push(`${human} ${human === 1 ? "session" : "sessions"}`);
  if (agents > 0) parts.push(`${agents} ${agents === 1 ? "agent run" : "agent runs"}`);
  return parts.join(", ");
}

export function PrSessionLinks({
  group,
  prHref,
}: {
  group: ReviewPrSessionGroup | undefined;
  /** Review page for this PR, where the full list lives. */
  prHref: string;
}) {
  if (!group || group.session_count === 0 || group.sessions.length === 0) {
    return <span className="text-xs text-muted-foreground">No session</span>;
  }
  const lead = group.sessions.find((session) => !isAgentLedSession(session));
  if (!lead) {
    return (
      <div className="min-w-0">
        <Link
          href={`${prHref}#sessions`}
          className="block truncate hover:underline focus-visible:underline focus-visible:outline-none"
          data-testid="review-session-link"
        >
          Agent runs
        </Link>
        <span className="font-mono text-xs text-muted-foreground">
          {group.session_count === 1 ? "Agent run" : `${group.session_count} sessions`}
        </span>
      </div>
    );
  }
  const title = sessionLabel(lead);
  return (
    <div className="min-w-0">
      <Link
        href={reviewSessionHref(lead)}
        className="block truncate hover:underline focus-visible:underline focus-visible:outline-none"
        title={title}
        data-testid="review-session-link"
      >
        {title}
      </Link>
      {group.session_count > 1 ? (
        <Link
          href={`${prHref}#sessions`}
          className="font-mono text-xs text-muted-foreground hover:underline"
        >
          {group.session_count} sessions
        </Link>
      ) : (
        <span className="font-mono text-xs text-muted-foreground">{linkReason(lead)}</span>
      )}
    </div>
  );
}

export function PrSessionsPanel({
  owner,
  repo,
  prNumber,
}: {
  owner: string;
  repo: string;
  prNumber: number;
}) {
  const fullName = `${owner}/${repo}`;
  const res = useReviewPrSessions([{ repo: fullName, pr_number: prNumber }], 25);
  const wanted = prSessionKey(fullName, prNumber);
  const group = res.data?.items.find(
    (item) => prSessionKey(item.repo, item.pr_number) === wanted,
  );
  const ready = res.data?.available === true;
  const { human, agents } = partitionPrSessions(group?.sessions ?? []);
  const [override, setOverride] = useState<boolean | null>(null);
  const [agentsOpen, setAgentsOpen] = useState(false);
  const hash = typeof window === "undefined" ? "" : window.location.hash;
  const open = override ?? sessionsStartOpen(human.length, hash);

  useEffect(() => {
    if (!ready || window.location.hash !== "#sessions") return;
    document.getElementById("sessions")?.scrollIntoView({ block: "start" });
  }, [ready]);

  if (res.error || res.data?.available === false) return null;
  const rows = group?.sessions.length ?? 0;
  return (
    <section id="sessions" aria-labelledby="review-sessions-heading" data-testid="review-sessions">
      {!res.data ? (
        <>
          <h2 id="review-sessions-heading" className="text-sm">
            Sessions
          </h2>
          <Skeleton className="mt-2 h-12 w-full max-w-md" />
        </>
      ) : rows === 0 ? (
        <>
          <h2 id="review-sessions-heading" className="text-sm">
            Sessions
          </h2>
          <p className="mt-2 text-sm text-muted-foreground">
            No coding session is linked to this pull request. A session shows up when it opened the
            PR, worked on its branch, or committed on it.
          </p>
        </>
      ) : (
        <Collapsible open={open} onOpenChange={setOverride}>
          <h2 id="review-sessions-heading" className="text-sm">
            <CollapsibleTrigger
              data-testid="review-sessions-trigger"
              className="flex items-center gap-1.5 text-left"
            >
              <ChevronRight
                aria-hidden
                className={cn(
                  "size-3.5 shrink-0 text-muted-foreground transition-transform duration-150 motion-reduce:transition-none",
                  open && "rotate-90",
                )}
              />
              Sessions
              <span className="font-mono text-xs text-muted-foreground">
                {sessionsSummary(human.length, agents.length)}
              </span>
            </CollapsibleTrigger>
          </h2>
          <CollapsibleContent>
            <ul className="mt-2 divide-y rounded-lg border">
              {human.map((session) => (
                <SessionRow key={session.session_id} session={session} />
              ))}
              {agents.length > 0 ? (
                <li className="px-3 py-2">
                  <Collapsible open={agentsOpen} onOpenChange={setAgentsOpen}>
                    <CollapsibleTrigger
                      data-testid="review-agent-runs"
                      className="flex items-center gap-1.5 text-left"
                    >
                      <ChevronRight
                        aria-hidden
                        className={cn(
                          "size-3.5 shrink-0 text-muted-foreground transition-transform duration-150 motion-reduce:transition-none",
                          agentsOpen && "rotate-90",
                        )}
                      />
                      <span className="text-sm">Agent runs</span>
                      <span className="font-mono text-xs text-muted-foreground">{agents.length}</span>
                    </CollapsibleTrigger>
                    <CollapsibleContent>
                      <ul className="mt-2 divide-y rounded-lg border">
                        {agents.map((session) => (
                          <AgentRow key={session.session_id} session={session} />
                        ))}
                      </ul>
                    </CollapsibleContent>
                  </Collapsible>
                </li>
              ) : null}
            </ul>
            {group && group.session_count > group.sessions.length ? (
              <p className="mt-2 font-mono text-xs text-muted-foreground">
                Showing {group.sessions.length} of {group.session_count}
              </p>
            ) : null}
          </CollapsibleContent>
        </Collapsible>
      )}
    </section>
  );
}

function SessionRow({ session }: { session: ReviewPrSession }) {
  const title = sessionLabel(session);
  const when = session.last_event_at ?? session.started_at;
  return (
    <li className="px-3 py-2">
      <Link
        href={reviewSessionHref(session)}
        className="font-medium hover:underline focus-visible:underline focus-visible:outline-none"
      >
        {title}
      </Link>
      <p className="mt-0.5 flex flex-wrap items-center gap-x-2 font-mono text-xs text-muted-foreground">
        {session.owner_name ? <span>{session.owner_name}</span> : null}
        {session.tool ? <ToolMark tool={session.tool} /> : null}
        <span>{linkReason(session)}</span>
        {session.linked_session_count > 1 ? (
          <span>{session.linked_session_count} runs in this thread</span>
        ) : null}
        {when ? <span>{formatTimeAgo(when)}</span> : null}
      </p>
    </li>
  );
}

function AgentRow({ session }: { session: ReviewPrSession }) {
  const title = agentSessionLabel(session);
  const when = session.last_event_at ?? session.started_at;
  const stance =
    session.orphan_reason === "parent_not_captured" ? "Launcher not on record" : "Agent run";
  const fromDigest = title === session.digest_title?.trim();
  return (
    <li className="px-3 py-2">
      <Link
        href={reviewSessionHref(session)}
        className="font-medium hover:underline focus-visible:underline focus-visible:outline-none"
      >
        {title}
      </Link>
      <p className="mt-0.5 flex flex-wrap items-center gap-x-2 font-mono text-xs text-muted-foreground">
        <span>{stance}</span>
        {fromDigest && session.tool ? <ToolMark tool={session.tool} /> : null}
        <span>{linkReason(session)}</span>
        {session.linked_session_count > 1 ? (
          <span>{session.linked_session_count} runs in this thread</span>
        ) : null}
        {when ? <span>{formatTimeAgo(when)}</span> : null}
      </p>
    </li>
  );
}
