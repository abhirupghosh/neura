"use client";

import { ThumbsDown, ThumbsUp } from "lucide-react";
import type { ConversationMessage, ConversationMessageFeedbackValue } from "@/lib/api";
import { SourcePillGroup } from "@/components/ui/source-pill-group";
import { cn } from "@/lib/utils";
import { extractMessageGrounding, isGraphGroundingToolCall, sourcePillToEvidence } from "./grounding";
import { ToolCallBlock } from "./ToolCallBlock";

export function MessageBubble({
  message,
  feedbackValue,
  onFeedback,
  onFollowupSelect,
}: {
  message: ConversationMessage;
  feedbackValue?: ConversationMessageFeedbackValue;
  onFeedback?: (message: ConversationMessage, value: ConversationMessageFeedbackValue) => void;
  onFollowupSelect?: (text: string) => void;
}) {
  const isUser = message.role === "user";
  const grounding = extractMessageGrounding(message);
  const sources = grounding.source_pills.map(sourcePillToEvidence);
  const visibleToolCalls = (message.tool_calls || []).filter(
    (call) => !isGraphGroundingToolCall(call)
  );
  return (
    <div className={isUser ? "flex justify-end" : "flex justify-start"}>
      <div
        className={
          isUser
            ? "max-w-[92%] sm:max-w-[85%] md:max-w-[78%]"
            : "max-w-[94%] sm:max-w-[88%] md:max-w-[82%]"
        }
      >
        {!isUser && message.model && (
          <div className="mb-1 text-xs text-muted-foreground">{message.model}</div>
        )}
        <div
          className={
            isUser
              ? "rounded-2xl bg-primary px-4 py-2.5 text-sm leading-6 text-primary-foreground"
              : "rounded-2xl border bg-card px-4 py-2.5 text-sm leading-6 text-card-foreground"
          }
        >
          <div className="whitespace-pre-wrap">{message.content}</div>
          {!isUser && sources.length > 0 && (
            <div className="mt-3">
              <SourcePillGroup
                sources={sources}
                drawerTitle="Chat evidence"
                drawerDescription="Review graph-grounded sources and asker visibility."
                openOnHover={false}
              />
            </div>
          )}
          {!isUser && grounding.per_asker_addenda.length > 0 && (
            <div
              data-testid="chat-per-asker-addenda"
              className="mt-3 border-l-2 border-surface-success-border bg-surface-personal px-3 py-2 text-xs text-foreground"
            >
              <div className="font-semibold uppercase tracking-wide text-muted-foreground">
                Per-Asker Addenda
              </div>
              <div className="mt-1 space-y-1">
                {grounding.per_asker_addenda.map((item) => (
                  <p key={item.id}>{item.text}</p>
                ))}
              </div>
            </div>
          )}
          {visibleToolCalls.length ? (
            <div className="mt-3 space-y-2">
              {visibleToolCalls.map((call, index) => (
                <ToolCallBlock key={index} call={call} />
              ))}
            </div>
          ) : null}
        </div>
        {!isUser && grounding.suggested_followups.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {grounding.suggested_followups.map((followup, index) => (
              <button
                key={`${index}-${followup}`}
                type="button"
                className="rounded-md border bg-background px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                onClick={() => onFollowupSelect?.(followup)}
              >
                {followup}
              </button>
            ))}
          </div>
        )}
        {!isUser && message.status === "complete" && (
          <div className="mt-2 flex items-center gap-1">
            <button
              type="button"
              className={cn(
                "flex h-7 w-7 items-center justify-center rounded-md border text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
                feedbackValue === "thumbs_up" && "border-primary bg-primary/10 text-primary"
              )}
              aria-label="Thumbs up"
              aria-pressed={feedbackValue === "thumbs_up"}
              onClick={() => onFeedback?.(message, "thumbs_up")}
            >
              <ThumbsUp className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              className={cn(
                "flex h-7 w-7 items-center justify-center rounded-md border text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
                feedbackValue === "thumbs_down" && "border-primary bg-primary/10 text-primary"
              )}
              aria-label="Thumbs down"
              aria-pressed={feedbackValue === "thumbs_down"}
              onClick={() => onFeedback?.(message, "thumbs_down")}
            >
              <ThumbsDown className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
