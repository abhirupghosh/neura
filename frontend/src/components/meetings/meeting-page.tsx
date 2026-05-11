"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import {
  Bell,
  BellOff,
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  Loader2,
  NotebookText,
  Ticket,
  Users,
  XCircle,
} from "lucide-react";
import useSWR from "swr";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  approveMeetingActionItem,
  discardMeetingActionItem,
  getMeeting,
  setMeetingBriefPreference,
} from "@/lib/api";
import type { MeetingActionItem, MeetingPayload } from "@/lib/types";

const SECTION_CLASS = "rounded-lg border bg-card p-4 text-card-foreground";

export function MeetingPage() {
  const { meetingId } = useParams<{ meetingId: string }>();
  const { data, error, isLoading, mutate } = useSWR<MeetingPayload>(
    meetingId ? ["meeting", meetingId] : null,
    () => getMeeting(meetingId)
  );

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
        Loading meeting
      </div>
    );
  }

  const meeting = data ?? buildFallbackMeeting(meetingId);

  return (
    <MeetingSurface
      meeting={meeting}
      backendPending={Boolean(error)}
      onRefresh={() => mutate()}
    />
  );
}

export function MeetingSurface({
  meeting,
  backendPending = false,
  onRefresh,
}: {
  meeting: MeetingPayload;
  backendPending?: boolean;
  onRefresh?: () => void;
}) {
  const actionItems = meeting.action_items ?? [];
  const attendees = meeting.attendees ?? [];
  const decisions = meeting.decisions ?? [];
  const briefsEnabled = meeting.preferences?.briefs_enabled !== false;
  const [preferencePending, setPreferencePending] = useState(false);

  async function toggleBriefs() {
    setPreferencePending(true);
    try {
      await setMeetingBriefPreference(meeting.id, !briefsEnabled);
      onRefresh?.();
    } finally {
      setPreferencePending(false);
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-5">
      <header className="flex flex-wrap items-start justify-between gap-4 border-b pb-4">
        <div className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <CalendarClock className="size-4" aria-hidden />
            <span>{formatDate(meeting.starts_at)}</span>
            <span>{meeting.duration_minutes ?? 30} min</span>
            <span>{meeting.location || "Location TBD"}</span>
          </div>
          <h1 className="text-2xl font-semibold tracking-normal">{meeting.title}</h1>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Badge variant={briefsEnabled ? "default" : "outline"}>
            {briefsEnabled ? "Briefs on" : "Briefs off"}
          </Badge>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={toggleBriefs}
            disabled={preferencePending}
          >
            {preferencePending ? (
              <Loader2 className="size-4 animate-spin" aria-hidden />
            ) : briefsEnabled ? (
              <BellOff className="size-4" aria-hidden />
            ) : (
              <Bell className="size-4" aria-hidden />
            )}
            {briefsEnabled ? "Turn off" : "Turn on"}
          </Button>
        </div>
      </header>

      {backendPending ? (
        <div className="rounded-md border border-dashed bg-muted/40 p-3 text-sm text-muted-foreground">
          Meeting service is still syncing; showing the deterministic Phase 3 fixture.
        </div>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-[1.4fr_0.8fr]">
        <section className={SECTION_CLASS} aria-labelledby="action-items-heading">
          <div className="mb-3 flex items-center justify-between gap-3">
            <h2 id="action-items-heading" className="text-base font-semibold">
              Action drafts
            </h2>
            <Badge variant="outline">{actionItems.length} draft</Badge>
          </div>
          <div className="space-y-3">
            {actionItems.map((item) => (
              <ActionItemRow
                key={item.id}
                meetingId={meeting.id}
                item={item}
                onChanged={onRefresh}
              />
            ))}
          </div>
        </section>

        <section className={SECTION_CLASS} aria-labelledby="attendees-heading">
          <div className="mb-3 flex items-center gap-2">
            <Users className="size-4 text-muted-foreground" aria-hidden />
            <h2 id="attendees-heading" className="text-base font-semibold">
              Attendees
            </h2>
          </div>
          <div className="space-y-2">
            {attendees.map((attendee) => (
              <div key={attendee.id} className="flex items-center justify-between gap-3 text-sm">
                <span>{attendee.name}</span>
                {attendee.role ? <Badge variant="outline">{attendee.role}</Badge> : null}
              </div>
            ))}
          </div>
        </section>
      </div>

      <section className={SECTION_CLASS} aria-labelledby="minutes-heading">
        <div className="mb-2 flex items-center gap-2">
          <NotebookText className="size-4 text-muted-foreground" aria-hidden />
          <h2 id="minutes-heading" className="text-base font-semibold">
            Minutes
          </h2>
        </div>
        <p className="text-sm leading-6 text-muted-foreground">{meeting.minutes}</p>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className={SECTION_CLASS} aria-labelledby="decisions-heading">
          <h2 id="decisions-heading" className="mb-3 text-base font-semibold">
            Decisions
          </h2>
          <div className="space-y-2">
            {decisions.map((decision) => (
              <div key={decision.id} className="flex items-center justify-between gap-3 text-sm">
                <span>{decision.title}</span>
                <Badge variant="outline">{decision.status || "recorded"}</Badge>
              </div>
            ))}
          </div>
        </section>

        <section className={SECTION_CLASS} aria-labelledby="sources-heading">
          <h2 id="sources-heading" className="mb-3 text-base font-semibold">
            Sources
          </h2>
          <div className="space-y-2">
            {(meeting.source_links ?? []).map((source) => (
              <a
                key={`${source.label}-${source.url}`}
                href={source.url || "#"}
                target="_blank"
                rel="noreferrer"
                className="flex items-center justify-between gap-3 rounded-md border px-3 py-2 text-sm hover:bg-muted"
              >
                <span>{source.label}</span>
                <ExternalLink className="size-3.5" aria-hidden />
              </a>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}

function ActionItemRow({
  meetingId,
  item,
  onChanged,
}: {
  meetingId: string;
  item: MeetingActionItem;
  onChanged?: () => void;
}) {
  const [pending, setPending] = useState<"approve" | "discard" | null>(null);

  async function approve() {
    setPending("approve");
    try {
      await approveMeetingActionItem(meetingId, item.id);
      onChanged?.();
    } finally {
      setPending(null);
    }
  }

  async function discard() {
    setPending("discard");
    try {
      await discardMeetingActionItem(meetingId, item.id);
      onChanged?.();
    } finally {
      setPending(null);
    }
  }

  return (
    <div className="rounded-md border p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Ticket className="size-4 text-muted-foreground" aria-hidden />
            <h3 className="text-sm font-medium">{item.title}</h3>
            <Badge variant={item.status === "approved" ? "default" : "outline"}>
              {item.status}
            </Badge>
          </div>
          <p className="text-xs text-muted-foreground">
            {item.assignee || "Unassigned"} {item.due ? `- due ${item.due}` : ""}
          </p>
          {item.linear_issue ? (
            <p className="text-xs text-muted-foreground">
              Linear draft: {item.linear_issue.identifier} - {item.linear_issue.labels?.join(", ")}
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 gap-2">
          <Button
            type="button"
            size="sm"
            onClick={approve}
            disabled={pending !== null || item.status === "approved"}
          >
            {pending === "approve" ? (
              <Loader2 className="size-4 animate-spin" aria-hidden />
            ) : (
              <CheckCircle2 className="size-4" aria-hidden />
            )}
            Approve
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={discard}
            disabled={pending !== null || item.status === "discarded"}
          >
            {pending === "discard" ? (
              <Loader2 className="size-4 animate-spin" aria-hidden />
            ) : (
              <XCircle className="size-4" aria-hidden />
            )}
            Discard
          </Button>
        </div>
      </div>
    </div>
  );
}

function buildFallbackMeeting(meetingId: string): MeetingPayload {
  return {
    id: meetingId || "phase3-identity-resolver",
    title: "Identity resolver ship review",
    duration_minutes: 30,
    location: "Zoom",
    attendees: [
      { id: "person-sapna-g", name: "Sapna G", role: "owner" },
      { id: "person-priya-acme", name: "Priya from Acme", role: "guest" },
    ],
    minutes: "TODO: Sapna to ship identity resolver by Friday.",
    decisions: [
      {
        id: "decision-meeting-action-loop",
        title: "Linear drafts require approval before write-back",
        status: "accepted",
      },
    ],
    action_items: [
      {
        id: "action-identity-resolver",
        title: "Sapna to ship identity resolver by Friday",
        assignee: "Sapna G",
        due: "Friday",
        status: "draft",
      },
    ],
    source_links: [{ label: "Notion meeting notes", source_system: "notion" }],
    preferences: { briefs_enabled: true },
  };
}

function formatDate(value?: string) {
  if (!value) return "Starting soon";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Starting soon";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}
