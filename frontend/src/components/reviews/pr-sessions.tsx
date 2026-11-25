"use client";

/**
 * The coding threads involved in one reviewed pull request. Each row is a
 * family root (the transcript you open). Agent runs inside that thread are
 * a count, not more rows.
 */
import { useEffect } from "react";
import Link from "next/link";

import { sessionDisplayTitle } from "@/app/(dashboard)/transcripts/_components/session-title";
import { ToolMark } from "@/components/tool-mark";
import { Skeleton } from "@/components/ui/skeleton";
import {
  prSessionKey,
  type ReviewPrSession,
  type ReviewPrSessionGroup,
} from "@/lib/api/reviews";
import { linkReason, reviewSessionHref } from "@/lib/reviews/pr-session-link";
import { formatTimeAgo } from "@/lib/utils/time";

import { useReviewPrSessions } from "./use-review-data";

export function sessionLabel(session: ReviewPrSession): string {
  const title = sessionDisplayTitle(session).title.trim();
  return title || "Untitled session";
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
  const first = group.sessions[0];
  const title = sessionLabel(first);
  return (
    <div className="min-w-0">
      <Link
        href={reviewSessionHref(first)}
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
        <span className="font-mono text-xs text-muted-foreground">{linkReason(first)}</span>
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

  useEffect(() => {
    if (!ready || window.location.hash !== "#sessions") return;
    document.getElementById("sessions")?.scrollIntoView({ block: "start" });
  }, [ready]);

  if (res.error || res.data?.available === false) return null;
  return (
    <section id="sessions" aria-labelledby="review-sessions-heading" data-testid="review-sessions">
      <h2 id="review-sessions-heading" className="text-sm">
        Sessions
      </h2>
      {!res.data ? (
        <Skeleton className="mt-2 h-12 w-full max-w-md" />
      ) : !group || group.sessions.length === 0 ? (
        <p className="mt-2 text-sm text-muted-foreground">
          No coding session is linked to this pull request. A session shows up when it opened the
          PR, worked on its branch, or committed on it.
        </p>
      ) : (
        <ul className="mt-2 divide-y rounded-lg border">
          {group.sessions.map((session) => (
            <SessionRow key={session.session_id} session={session} />
          ))}
        </ul>
      )}
      {group && group.session_count > group.sessions.length ? (
        <p className="mt-2 font-mono text-xs text-muted-foreground">
          Showing {group.sessions.length} of {group.session_count}
        </p>
      ) : null}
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
