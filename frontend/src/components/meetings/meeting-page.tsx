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
    () => getMeeting(meetingId),
  );

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
        Loading meeting
      </div>
    );
  }

  if (error) {
    return (
      <div className="mx-auto flex w-full max-w-[720px] flex-col gap-3 rounded-md border border-destructive/30 bg-destructive/5 p-4 text-sm">
        <h1 className="text-base font-semibold text-destructive">
          Meeting unavailable
        </h1>
        <p className="text-muted-foreground">
          This meeting could not be loaded. It may not exist yet, or your
          account may not have access to it.
        </p>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="mx-auto flex w-full max-w-[720px] flex-col gap-3 rounded-md border p-4 text-sm">
        <h1 className="text-base font-semibold">No meeting data</h1>
        <p className="text-muted-foreground">
          Neura has not populated this meeting page yet.
        </p>
      </div>
    );
  }

  return <MeetingSurface meeting={data} onRefresh={() => mutate()} />;
}

function MeetingSurface({
  meeting,
  onRefresh,
}: {
  meeting: MeetingPayload;
  onRefresh?: () => void;
}) {
  const actionItems = meeting.action_items ?? [];
  const attendees = meeting.attendees ?? [];
  const decisions = meeting.decisions ?? [];
  const briefsEnabled = meeting.preferences?.briefs_enabled !== false;
  const [preferencePending, setPreferencePending] = useState(false);
  const [preferenceError, setPreferenceError] = useState<string | null>(null);

  async function toggleBriefs() {
    setPreferencePending(true);
    setPreferenceError(null);
    try {
      await setMeetingBriefPreference(meeting.id, !briefsEnabled);
      onRefresh?.();
    } catch (err) {
      setPreferenceError(errorMessage(err, "Brief preference update failed"));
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
          <h1 className="text-2xl font-semibold tracking-normal">
            {meeting.title}
          </h1>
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
        {preferenceError ? (
          <p className="basis-full text-sm text-destructive" role="alert">
            {preferenceError}
          </p>
        ) : null}
      </header>

      <div className="grid gap-4 lg:grid-cols-[1.4fr_0.8fr]">
        <section
          className={SECTION_CLASS}
          aria-labelledby="action-items-heading"
        >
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
              <div
                key={attendee.id}
                className="flex items-center justify-between gap-3 text-sm"
              >
                <span>{attendee.name}</span>
                {attendee.role ? (
                  <Badge variant="outline">{attendee.role}</Badge>
                ) : null}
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
        <p className="text-sm leading-6 text-muted-foreground">
          {meeting.minutes}
        </p>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className={SECTION_CLASS} aria-labelledby="decisions-heading">
          <h2 id="decisions-heading" className="mb-3 text-base font-semibold">
            Decisions
          </h2>
          <div className="space-y-2">
            {decisions.map((decision) => (
              <div
                key={decision.id}
                className="flex items-center justify-between gap-3 text-sm"
              >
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
  const [actionError, setActionError] = useState<string | null>(null);

  async function approve() {
    setPending("approve");
    setActionError(null);
    try {
      await approveMeetingActionItem(meetingId, item.id);
      onChanged?.();
    } catch (err) {
      setActionError(errorMessage(err, "Approval failed"));
    } finally {
      setPending(null);
    }
  }

  async function discard() {
    setPending("discard");
    setActionError(null);
    try {
      await discardMeetingActionItem(meetingId, item.id);
      onChanged?.();
    } catch (err) {
      setActionError(errorMessage(err, "Discard failed"));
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
            {item.assignee || "Unassigned"}{" "}
            {item.due ? `- due ${item.due}` : ""}
          </p>
          {item.linear_issue ? (
            <p className="text-xs text-muted-foreground">
              Linear draft: {item.linear_issue.identifier} -{" "}
              {item.linear_issue.labels?.join(", ")}
            </p>
          ) : null}
          {actionError ? (
            <p className="text-sm text-destructive" role="alert">
              {actionError}
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 gap-2">
          <Button
            type="button"
            size="sm"
            onClick={approve}
            disabled={
              pending !== null ||
              item.status === "approved" ||
              item.status === "discarded"
            }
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
            disabled={
              pending !== null ||
              item.status === "discarded" ||
              item.status === "approved"
            }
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

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

const MEETING_DATE_FORMATTER = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

function formatDate(value?: string) {
  if (!value) return "Starting soon";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Starting soon";
  return MEETING_DATE_FORMATTER.format(date);
}
