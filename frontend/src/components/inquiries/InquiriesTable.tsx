"use client";

import type { ReactNode } from "react";
import { ChevronRight, PlayCircle, User } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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

function InquiryCell({
  active,
  className,
  children,
}: {
  active: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <TableCell className={cn("p-0", className)}>
      <div className={cn("px-3 py-2", active && "bg-accent/60")}>{children}</div>
    </TableCell>
  );
}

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
    <>
    <ul className="flex flex-col gap-2 md:hidden">
      {inquiries.map((inquiry) => {
        const excerpt = inquiryExcerpt(inquiry);
        return (
          <li key={inquiry.id}>
            <button
              type="button"
              onClick={() => onSelect(inquiry)}
              className={cn(
                "flex w-full flex-col gap-1 rounded-lg border border-border bg-card p-4 text-left shadow-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                activeId === inquiry.id && "bg-accent/60",
              )}
            >
              <span className="flex items-start justify-between gap-3">
                <span className="min-w-0">
                  <span className="block text-body text-foreground">{inquiry.name}</span>
                  <span className="block text-body-sm text-muted-foreground">{inquiry.company}</span>
                </span>
                <StatusBadge tone={processingStatusTone(inquiry.processing_status)}>
                  {processingStatusLabel(inquiry.processing_status)}
                </StatusBadge>
              </span>
              {excerpt ? (
                <span className="text-pretty text-body-sm text-muted-foreground">{excerpt}</span>
              ) : null}
            </button>
          </li>
        );
      })}
    </ul>
    <div className="hidden overflow-hidden rounded-lg border border-border bg-card shadow-sm md:block">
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
                className="group cursor-pointer"
              >
                <InquiryCell active={isActive} className="w-px whitespace-nowrap">
                  <time
                    className="text-muted-foreground"
                    dateTime={inquiry.received_at}
                    title={new Date(inquiry.received_at).toLocaleString()}
                  >
                    {formatRelative(new Date(inquiry.received_at))}
                  </time>
                </InquiryCell>
                <InquiryCell active={isActive} className="w-px">
                  <Badge variant="secondary">
                    <span className="font-normal">{inquiry.form_type}</span>
                  </Badge>
                </InquiryCell>
                <InquiryCell active={isActive} className="w-px font-medium">
                  <span className="text-foreground">{inquiry.name}</span>
                </InquiryCell>
                <InquiryCell active={isActive} className="w-px">
                  <span className="text-foreground">{inquiry.company}</span>
                </InquiryCell>
                <InquiryCell active={isActive} className="w-px">
                  <span className="text-muted-foreground">{inquiry.work_email}</span>
                </InquiryCell>
                <InquiryCell active={isActive} className="max-w-md whitespace-normal">
                  {excerpt ? (
                    <span className="text-muted-foreground">{excerpt}</span>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </InquiryCell>
                <InquiryCell active={isActive} className="w-px">
                  <StatusBadge tone={processingStatusTone(inquiry.processing_status)}>
                    {processingStatusLabel(inquiry.processing_status)}
                  </StatusBadge>
                </InquiryCell>
                <InquiryCell active={isActive} className="w-px">
                  <PostHogLinks inquiry={inquiry} />
                </InquiryCell>
                <InquiryCell active={isActive}>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    aria-label={`Open inquiry from ${inquiry.name}`}
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelect(inquiry);
                    }}
                  >
                    <ChevronRight className="size-4" />
                  </Button>
                </InquiryCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
    </>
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
 * Clicks stop at the link so the row's open handler does not run too.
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
        "relative z-10 inline-flex size-6 items-center justify-center rounded-md text-muted-foreground transition-color-move duration-120 hover:bg-muted hover:text-foreground active:scale-[0.96]",
        provisional && "opacity-60",
      )}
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
