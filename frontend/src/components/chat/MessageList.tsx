"use client";

import { useEffect, useRef } from "react";
import type { ConversationMessage, ConversationMessageFeedbackValue } from "@/lib/api";
import { AutomationRunPill } from "@/components/brief/AutomationRunPill";
import { AutomationSystemBanner } from "@/components/brief/AutomationSystemBanner";
import { isAutomationSystemMessage } from "@/components/brief/message-routing";
import { MessageBubble } from "./MessageBubble";

const EMPTY_FEEDBACK_BY_MESSAGE_ID: Record<
  number,
  ConversationMessageFeedbackValue
> = {};

export function MessageList({
  messages,
  feedbackByMessageId = EMPTY_FEEDBACK_BY_MESSAGE_ID,
  onFeedback,
  onFollowupSelect,
  automationRunId = null,
}: {
  messages: ConversationMessage[];
  feedbackByMessageId?: Record<number, ConversationMessageFeedbackValue>;
  onFeedback?: (message: ConversationMessage, value: ConversationMessageFeedbackValue) => void;
  onFollowupSelect?: (text: string) => void;
  // When the surrounding chat is backed by an automation run, the
  // top-of-thread metadata pill renders and tool-call blocks open by
  // default. ``null`` skips both.
  automationRunId?: string | null;
}) {
  const bottomRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const isAutomationChat = automationRunId !== null;

  return (
    <div className="flex-1 overflow-y-auto px-4 py-5 md:px-8">
      <div className="mx-auto flex max-w-3xl flex-col gap-5">
        {automationRunId && <AutomationRunPill runId={automationRunId} />}
        {messages.map((message) => {
          if (isAutomationSystemMessage(message)) {
            return (
              <AutomationSystemBanner
                key={message.id}
                content={message.content}
              />
            );
          }
          return (
            <MessageBubble
              key={message.id}
              message={message}
              feedbackValue={feedbackByMessageId[message.id]}
              onFeedback={onFeedback}
              onFollowupSelect={onFollowupSelect}
              isAutomationChat={isAutomationChat}
            />
          );
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
