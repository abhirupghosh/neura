"use client";

import { ExternalLink, Loader2, PlayCircle, TriangleAlert, User } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { StatusBadge } from "@/components/ui/status-badge";
import {
  processingStatusLabel,
  processingStatusTone,
  replayLinkState,
  useWebsiteInquiry,
  NO_RECORDING_HINT,
  UNCONFIRMED_RECORDING_HINT,
  type PostHogSnapshotEvent,
  type WebsiteInquiry,
} from "@/lib/api/website-inquiries";
import { cn } from "@/lib/utils";

/**
 * Right-side detail drawer for one inquiry — the full message, the page
 * context that produced it, and the PostHog interaction set once the
 * deferred pull has landed.
 *
 * The row already in hand renders the header immediately; the detail
 * fetch only supplies `context` + `posthog_snapshot`, so the drawer is
 * never blank while it loads.
 */
export function InquiryDetailPanel({
  inquiry,
  open,
  onOpenChange,
}: {
  inquiry: WebsiteInquiry | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  // Skip the fetch entirely while closed so opening/closing the drawer
  // doesn't queue a request per row the user brushed past.
  const { data, error, isLoading } = useWebsiteInquiry(
    open && inquiry ? inquiry.id : null,
  );

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="flex w-full flex-col gap-0 p-0 sm:max-w-md md:max-w-lg"
      >
        <SheetHeader className="relative p-5">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 border-b border-border"
          />
          <SheetTitle className="font-heading text-xl">
            {inquiry?.name ?? "Inquiry"}
          </SheetTitle>
          <SheetDescription>
            {inquiry
              ? `${inquiry.company} · ${inquiry.work_email}`
              : "Website inquiry detail"}
          </SheetDescription>
        </SheetHeader>

        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-6 p-5">
            {inquiry && <SummarySection inquiry={inquiry} />}

            {error ? (
              <p className="flex items-center gap-2 text-sm text-surface-error-foreground">
                <TriangleAlert aria-hidden className="size-4" />
                Couldn&rsquo;t load the full inquiry ({error.message}).
              </p>
            ) : isLoading ? (
              <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 aria-hidden className="size-4 animate-spin" />
                Loading context…
              </p>
            ) : data ? (
              <>
                <ContextSection detail={data} />
                <SnapshotSection detail={data} />
              </>
            ) : null}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  );
}

function SummarySection({ inquiry }: { inquiry: WebsiteInquiry }) {
  const body = inquiry.form_type === "demo" ? inquiry.systems : inquiry.message;
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="secondary">
          <span className="font-normal">{inquiry.form_type}</span>
        </Badge>
        <StatusBadge tone={processingStatusTone(inquiry.processing_status)}>
          {processingStatusLabel(inquiry.processing_status)}
        </StatusBadge>
        <span className="text-xs text-muted-foreground">
          {new Date(inquiry.received_at).toLocaleString()}
        </span>
      </div>

      {inquiry.topic && <Field label="Topic" value={inquiry.topic} />}
      {body && (
        <div className="space-y-1">
          <p className="text-xs text-muted-foreground">
            {inquiry.form_type === "demo" ? "Systems" : "Message"}
          </p>
          <p className="whitespace-pre-wrap text-sm text-foreground">{body}</p>
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        {/* Same rule as the table: a visitor with no PostHog identity at
            all gets no row of PostHog affordances, rather than a lone
            "No recording" pill explaining an absence nobody asked about. */}
        {(inquiry.posthog_replay_url || inquiry.posthog_person_url) && (
          <ReplayPill inquiry={inquiry} />
        )}
        {inquiry.posthog_person_url && (
          <ExternalPill
            href={inquiry.posthog_person_url}
            icon={<User aria-hidden className="size-3.5" />}
            label="PostHog person"
          />
        )}
      </div>
    </section>
  );
}

/**
 * The replay affordance, in whichever of its three states applies.
 *
 * A session id exists for every visitor; a *recording* does not. Linking
 * to a session PostHog never recorded lands the salesperson on
 * "Recording not found", which reads as a broken dashboard rather than
 * as an ad blocker doing its job — so a ruled-out recording is muted
 * text, and an unresolved one is a link that says so.
 */
function ReplayPill({ inquiry }: { inquiry: WebsiteInquiry }) {
  const state = replayLinkState(inquiry);

  if (state === "none") {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-border px-2.5 py-1 text-xs text-muted-foreground"
        title={NO_RECORDING_HINT}
      >
        <PlayCircle aria-hidden className="size-3.5" />
        No recording
      </span>
    );
  }
  if (!inquiry.posthog_replay_url) return null;
  return (
    <ExternalPill
      href={inquiry.posthog_replay_url}
      icon={<PlayCircle aria-hidden className="size-3.5" />}
      label="Session replay"
      title={state === "unconfirmed" ? UNCONFIRMED_RECORDING_HINT : undefined}
      provisional={state === "unconfirmed"}
    />
  );
}

function ContextSection({
  detail,
}: {
  detail: { page_path: string | null; referrer: string | null; attribution: Record<string, string> };
}) {
  const utm = Object.entries(detail.attribution);
  const hasAny = detail.page_path || detail.referrer || utm.length > 0;
  if (!hasAny) return null;
  return (
    <section className="space-y-3 border-t border-border pt-5">
      <h3 className="font-heading text-base text-foreground">Where they came from</h3>
      {detail.page_path && <Field label="Page" value={detail.page_path} />}
      {detail.referrer && <Field label="Referrer" value={detail.referrer} />}
      {utm.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs text-muted-foreground">Attribution</p>
          <div className="flex flex-wrap gap-1">
            {utm.map(([key, value]) => (
              <Badge key={key} variant="outline">
                <span className="font-normal">
                  {key}: {value}
                </span>
              </Badge>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

function SnapshotSection({
  detail,
}: {
  detail: {
    processing_status: WebsiteInquiry["processing_status"];
    posthog_snapshot: {
      personEvents?: PostHogSnapshotEvent[];
      sessionEvents?: PostHogSnapshotEvent[];
      hasSessionRecording?: boolean;
    } | null;
  };
}) {
  const snapshot = detail.posthog_snapshot;

  if (!snapshot) {
    return (
      <section className="space-y-2 border-t border-border pt-5">
        <h3 className="font-heading text-base text-foreground">Interaction set</h3>
        <p className="text-sm text-muted-foreground">
          {detail.processing_status === "pending"
            ? "Not pulled yet — PostHog is queried about 30 minutes after a submission so recordings have time to land."
            : detail.processing_status === "snapshot_skipped"
              ? "No PostHog identity was attached to this submission, so there is nothing to pull."
              : "The PostHog pull failed for this inquiry."}
        </p>
      </section>
    );
  }

  const sessionEvents = snapshot.sessionEvents ?? [];
  const personEvents = snapshot.personEvents ?? [];

  return (
    <section className="space-y-4 border-t border-border pt-5">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-heading text-base text-foreground">Interaction set</h3>
        {snapshot.hasSessionRecording && (
          <StatusBadge tone="info">Replay available</StatusBadge>
        )}
      </div>
      <EventList
        title="This session"
        emptyLabel="No events captured for the submitting session."
        events={sessionEvents}
      />
      <EventList
        title="Earlier activity"
        emptyLabel="No earlier events for this visitor."
        events={personEvents}
      />
    </section>
  );
}

function EventList({
  title,
  events,
  emptyLabel,
}: {
  title: string;
  events: PostHogSnapshotEvent[];
  emptyLabel: string;
}) {
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {title}
        {events.length > 0 && (
          <span className="feel-tabular ml-1 rounded-full bg-muted px-1.5">
            {events.length}
          </span>
        )}
      </p>
      {events.length === 0 ? (
        <p className="text-sm text-muted-foreground">{emptyLabel}</p>
      ) : (
        <ol className="max-h-64 space-y-1 overflow-y-auto rounded-md border border-border bg-muted/30 p-2">
          {events.map((event, i) => (
            <li
              key={event.uuid ?? `${event.timestamp ?? "t"}-${i}`}
              className="flex items-baseline gap-2 text-xs"
            >
              <span className="feel-tabular shrink-0 text-muted-foreground">
                {event.timestamp
                  ? new Date(event.timestamp).toLocaleTimeString()
                  : "—"}
              </span>
              <span className="shrink-0 font-medium text-foreground">
                {event.event ?? "event"}
              </span>
              <span className="truncate text-muted-foreground" title={event.url ?? ""}>
                {event.pathname ?? event.url ?? ""}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-1">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="break-words text-sm text-foreground">{value}</p>
    </div>
  );
}

function ExternalPill({
  href,
  icon,
  label,
  title,
  provisional = false,
}: {
  href: string;
  icon: React.ReactNode;
  label: string;
  title?: string;
  /** Dim the affordance when the link is not yet known to resolve. */
  provisional?: boolean;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      title={title}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border border-border px-2.5 py-1 text-xs text-foreground transition-colors hover:bg-muted",
        provisional && "text-muted-foreground opacity-70",
      )}
    >
      {icon}
      {label}
      <ExternalLink aria-hidden className="size-3 shrink-0" />
    </a>
  );
}
