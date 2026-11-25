"use client";

import type { ReactNode } from "react";
import { ChevronRight, PlayCircle, User } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { StatusBadge } from "@/components/ui/status-badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatRelative } from "@/lib/format-relative";
import {
  inquiryExcerpt,
  processingStatusLabel,
  processingStatusTone,
  replayLinkState,
  NO_RECORDING_HINT,
  UNCONFIRMED_RECORDING_HINT,
  type WebsiteInquiry,
} from "@/lib/api/website-inquiries";
import { cn } from "@/lib/utils";

/**
 * The inquiries table. Presentational — the page owns fetching, paging,
 * and which row the detail drawer is showing.
 */
export function InquiriesTable({
  inquiries,
  activeId,
  onSelect,
}: {
  inquiries: WebsiteInquiry[];
  activeId?: string | null;
  onSelect: (inquiry: WebsiteInquiry) => void;
}) {
  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card shadow-sm">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-px">Received</TableHead>
            <TableHead className="w-px">Form</TableHead>
            <TableHead className="w-px">Name</TableHead>
            <TableHead className="w-px">Company</TableHead>
            <TableHead className="w-px">Work email</TableHead>
            <TableHead>Details</TableHead>
            <TableHead className="w-px">Snapshot</TableHead>
            <TableHead className="w-px">PostHog</TableHead>
            <TableHead className="w-8" aria-label="Open inquiry" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {inquiries.map((inquiry) => {
            const isActive = activeId === inquiry.id;
            const excerpt = inquiryExcerpt(inquiry);
            return (
              <TableRow
                key={inquiry.id}
                onClick={() => onSelect(inquiry)}
                tabIndex={0}
                role="button"
                aria-label={`Open inquiry from ${inquiry.name} at ${inquiry.company}`}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelect(inquiry);
                  }
                }}
                className={cn(
                  "group cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                  isActive && "bg-accent/60",
                )}
              >
                <TableCell className="w-px whitespace-nowrap text-muted-foreground">
                  <time
                    dateTime={inquiry.received_at}
                    title={new Date(inquiry.received_at).toLocaleString()}
                  >
                    {formatRelative(new Date(inquiry.received_at))}
                  </time>
                </TableCell>
                <TableCell className="w-px">
                  <Badge variant="secondary" className="font-normal">
                    {inquiry.form_type}
                  </Badge>
                </TableCell>
                <TableCell className="w-px font-medium text-foreground">
                  {inquiry.name}
                </TableCell>
                <TableCell className="w-px text-foreground">{inquiry.company}</TableCell>
                <TableCell className="w-px text-muted-foreground">
                  {inquiry.work_email}
                </TableCell>
                <TableCell className="whitespace-nowrap">
                  {excerpt ? (
                    <span className="text-muted-foreground">{excerpt}</span>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </TableCell>
                <TableCell className="w-px">
                  <StatusBadge tone={processingStatusTone(inquiry.processing_status)}>
                    {processingStatusLabel(inquiry.processing_status)}
                  </StatusBadge>
                </TableCell>
                <TableCell className="w-px">
                  <PostHogLinks inquiry={inquiry} />
                </TableCell>
                <TableCell>
                  <ChevronRight className="size-4 text-muted-foreground transition-transform feel-chevron-glide group-hover:translate-x-0.5 group-hover:text-foreground" />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

/**
 * Replay + person links, rendered only when the backend derived one.
 * A visitor with analytics blocked has neither, and an empty cell is
 * more honest than a dead link.
 *
 * The replay slot has three states, not one (see `replayLinkState`):
 * PostHog mints a session id for every visitor whether or not it ever
 * records one, so a well-formed replay URL can still land on "Recording
 * not found" — which reads to a salesperson as a broken feature. When
 * the snapshot job has ruled a recording out we render muted text
 * instead of an anchor; when it has not looked yet we render the link
 * but mark it provisional. The person link is unconditional either way:
 * the person page resolves regardless of whether a replay exists.
 *
 * Both `onClick` and `onKeyDown` stop propagation. Click alone is not
 * enough: the row is a `role="button"` with its own `onKeyDown` that
 * calls `preventDefault()` on Enter/Space, so a keyboard user tabbing
 * to a link and pressing Enter would have the anchor suppressed and the
 * detail Sheet opened instead — the PostHog links would be unreachable
 * without a mouse. Same fix as `RosterTable`.
 */
export function PostHogLinks({ inquiry }: { inquiry: WebsiteInquiry }) {
  const { posthog_replay_url: replay, posthog_person_url: person } = inquiry;
  if (!replay && !person) {
    return <span className="text-muted-foreground">—</span>;
  }
  const replayState = replayLinkState(inquiry);
  return (
    <div className="flex items-center gap-1">
      {replayState === "none" ? (
        <span
          className="text-xs text-muted-foreground"
          title={NO_RECORDING_HINT}
        >
          No recording
        </span>
      ) : (
        replay && (
          <PostHogLink
            href={replay}
            label={`Open PostHog replay for ${inquiry.name}`}
            icon={<PlayCircle aria-hidden className="size-3.5" />}
            title={
              replayState === "unconfirmed"
                ? UNCONFIRMED_RECORDING_HINT
                : undefined
            }
            provisional={replayState === "unconfirmed"}
          />
        )
      )}
      {person && (
        <PostHogLink
          href={person}
          label={`Open PostHog person for ${inquiry.name}`}
          icon={<User aria-hidden className="size-3.5" />}
        />
      )}
    </div>
  );
}

function PostHogLink({
  href,
  label,
  icon,
  title,
  provisional = false,
}: {
  href: string;
  label: string;
  icon: ReactNode;
  title?: string;
  /** Dim the affordance when the link is not yet known to resolve. */
  provisional?: boolean;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={label}
      title={title}
      onClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => e.stopPropagation()}
      className={cn(
        "relative z-10 inline-flex size-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-[0.96]",
        provisional && "opacity-60",
      )}
      style={{
        transitionProperty: "background-color, color, transform",
        transitionDuration: "120ms",
      }}
    >
      {icon}
    </a>
  );
}

/** Skeleton rows while the first page loads. */
export function InquiriesTableSkeleton() {
  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card shadow-sm">
      {[0, 1, 2, 3, 4].map((i) => (
        <div
          key={i}
          className="flex items-center gap-4 border-b border-border px-4 py-3 last:border-0"
        >
          <div className="h-4 w-20 animate-pulse rounded bg-muted" />
          <div className="h-4 w-16 animate-pulse rounded bg-muted" />
          <div className="h-4 w-32 animate-pulse rounded bg-muted" />
          <div className="h-4 w-40 animate-pulse rounded bg-muted" />
          <div className="ml-auto h-4 w-24 animate-pulse rounded bg-muted" />
        </div>
      ))}
      <span className="sr-only">Loading inquiries</span>
    </div>
  );
}
