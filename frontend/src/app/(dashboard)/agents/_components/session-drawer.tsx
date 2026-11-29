"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useSWRConfig } from "swr";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Select, type SelectOption } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import {
  AGENT_REACH_LABEL,
  AGENT_REACH_TITLE,
  AGENT_STATE_LABEL,
  AgentMeshApiError,
  MESSAGE_KINDS,
  sendAgentMessage,
  sessionMessagesKey,
  useSessionMessages,
  type DeliveryView,
  type HostOwner,
  type MessageKind,
  type MessageView,
  type SessionView,
} from "@/lib/api/agent-mesh";
import { formatRelative } from "@/lib/format-relative";

const KIND_OPTIONS: SelectOption[] = MESSAGE_KINDS.map((kind) => ({ value: kind, label: kind }));

function makeIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `mesh-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function senderName(
  message: MessageView,
  session: SessionView,
  owner: HostOwner | null,
  knownOwners?: Map<string, HostOwner>,
): string {
  if (message.from_session_id === session.session_id) return session.name || session.tool;
  const known = knownOwners?.get(message.from_user_id) ?? (owner && owner.user_id === message.from_user_id ? owner : null);
  const label = known ? known.name || known.email || known.user_id : message.from_user_id;
  return message.from_type === "agent" ? `${label}'s agent` : label;
}

export function deliveryChipLabels(delivery: DeliveryView): string[] {
  const waiting = delivery.status === "pending" || delivery.status === "dispatched";
  const labels: string[] = [];
  if (delivery.route === "hook" && waiting) labels.push("Queued for next turn");
  else if (delivery.route === "wake" && waiting) labels.push("Waking");
  else if (delivery.route === "slack" && waiting) labels.push("Sending to Slack");
  else if (delivery.route === "slack" && delivery.status === "delivered") labels.push("Sent to Slack");
  else if (delivery.status === "delivered") labels.push("Delivered");
  else if (delivery.status === "failed") labels.push("Failed");
  else if (delivery.status === "expired") labels.push("Expired");
  if (delivery.escalated_at) labels.push("Owner notified in Slack");
  return labels;
}

export function SessionDrawer({
  session,
  owner,
  knownOwners,
  onMessageSent,
  onOpenChange,
}: {
  session: SessionView | null;
  owner: HostOwner | null;
  knownOwners?: Map<string, HostOwner>;
  onMessageSent?: () => void;
  onOpenChange: (open: boolean) => void;
}) {
  const { mutate: globalMutate } = useSWRConfig();
  const { data, error } = useSessionMessages(session?.session_id ?? null);
  const [body, setBody] = useState("");
  const [kind, setKind] = useState<MessageKind>("note");
  const [wake, setWake] = useState(true);
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [sendError, setSendError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const activeSessionRef = useRef<string | null>(session?.session_id ?? null);
  const canWake = session?.reach === "wake";

  useEffect(() => {
    activeSessionRef.current = session?.session_id ?? null;
    setBody("");
    setKind("note");
    setWake(true);
    setReplyTo(null);
    setSendError(null);
    setSending(false);
  }, [session?.session_id]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const text = body.trim();
    if (!session || !text || sending) return;
    const targetId = session.session_id;
    const effectiveWake = canWake && wake;
    setSending(true);
    setSendError(null);
    try {
      await sendAgentMessage({
        to: { session_id: targetId },
        kind,
        body: text,
        wake: effectiveWake,
        idempotency_key: makeIdempotencyKey(),
        ...(replyTo ? { reply_to: replyTo } : {}),
      });
      if (activeSessionRef.current === targetId) {
        setBody("");
        setKind("note");
        setWake(true);
        setReplyTo(null);
      }
      await globalMutate(sessionMessagesKey(targetId));
      onMessageSent?.();
    } catch (err) {
      if (activeSessionRef.current === targetId) {
        setSendError(err instanceof AgentMeshApiError ? err.message : "send_failed");
      }
    } finally {
      if (activeSessionRef.current === targetId) {
        setSending(false);
      }
    }
  }

  const messages = [...(data?.messages ?? [])].sort(
    (a, b) => Date.parse(a.created_at) - Date.parse(b.created_at),
  );

  return (
    <Sheet open={session !== null} onOpenChange={onOpenChange}>
      {session ? (
        <SheetContent side="right" data-testid="session-drawer" className="w-full sm:max-w-md">
          <SheetHeader>
            <SheetTitle>{session.name || session.tool}</SheetTitle>
            <SheetDescription>
              {session.tool} · {AGENT_STATE_LABEL[session.state]} ·{" "}
              <span title={AGENT_REACH_TITLE[session.reach]}>{AGENT_REACH_LABEL[session.reach]}</span>
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4">
            {error ? <p className="text-body-sm text-destructive">{error.message}</p> : null}
            {!error && !data ? <p className="text-body-sm text-muted-foreground">Loading messages</p> : null}
            {data && messages.length === 0 ? (
              <p className="text-body-sm text-muted-foreground">No messages yet.</p>
            ) : null}
            <ol className="flex flex-col gap-4">
              {messages.map((message) => {
                const received = message.from_session_id === session.session_id;
                const when = new Date(message.created_at);
                const relevantDeliveries = message.deliveries.filter(
                  (d) => d.session_id === session.session_id || d.session_id === null,
                );
                return (
                  <li key={message.id} data-testid="mesh-message" className="flex flex-col gap-1">
                    <div className="flex flex-wrap items-baseline gap-2 text-caption text-muted-foreground">
                      <span className="text-body-sm text-foreground">
                        {senderName(message, session, owner, knownOwners)}
                      </span>
                      <span>{message.kind}</span>
                      <time dateTime={message.created_at}>
                        {Number.isNaN(when.getTime()) ? message.created_at : formatRelative(when)}
                      </time>
                    </div>
                    <p className="whitespace-pre-wrap break-words text-body-sm">{message.body}</p>
                    {received ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        onClick={() => {
                          setReplyTo(message.id);
                          setKind("reply");
                        }}
                      >
                        Reply
                      </Button>
                    ) : (
                      <div className="flex flex-wrap gap-1">
                        {relevantDeliveries.flatMap((delivery) =>
                          deliveryChipLabels(delivery).map((label) => (
                            <Badge
                              key={`${delivery.delivery_id}-${label}`}
                              variant={label === "Failed" ? "destructive" : "outline-muted"}
                              data-testid="delivery-chip"
                            >
                              {label}
                            </Badge>
                          )),
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
          </div>
          <form className="flex flex-col gap-2 border-t p-4" onSubmit={(event) => void onSubmit(event)}>
            {replyTo ? (
              <div className="flex items-center justify-between text-caption text-muted-foreground">
                <span>Replying</span>
                <Button type="button" variant="ghost" size="xs" onClick={() => setReplyTo(null)}>
                  Cancel
                </Button>
              </div>
            ) : null}
            <Textarea
              required
              maxLength={8000}
              aria-label="Message"
              placeholder="Write a message..."
              className="max-h-40 overflow-y-auto"
              value={body}
              onChange={(event) => setBody(event.target.value)}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Select
                size="sm"
                className="w-36"
                aria-label="Kind"
                value={kind}
                items={KIND_OPTIONS}
                options={KIND_OPTIONS}
                onValueChange={(value) => {
                  if (value) setKind(value as MessageKind);
                }}
              />
              <label
                className="flex items-center gap-2 text-body-sm"
                title={canWake ? undefined : AGENT_REACH_TITLE[session.reach]}
              >
                <Checkbox
                  checked={canWake && wake}
                  disabled={!canWake}
                  aria-label="Wake if idle"
                  onCheckedChange={(value) => {
                    if (canWake) setWake(value === true);
                  }}
                />
                Wake if idle
              </label>
              <Button type="submit" size="sm" disabled={sending || !body.trim()} className="ml-auto">
                Send
              </Button>
            </div>
            {sendError ? (
              <p role="alert" className="text-body-sm text-destructive">
                {sendError}
              </p>
            ) : null}
          </form>
        </SheetContent>
      ) : null}
    </Sheet>
  );
}
