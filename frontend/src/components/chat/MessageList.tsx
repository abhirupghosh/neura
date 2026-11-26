"use client";

import { useEffect, useRef } from "react";
import type { ConversationMessage, ConversationMessageFeedbackValue } from "@/lib/api";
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
  // When the surrounding chat is backed by an automation run, tool-call
  // blocks open by default. Brief product chrome was removed (PR3).
  automationRunId?: string | null;
}) {
  const bottomRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const isAutomationChat = automationRunId !== null;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-none px-4 py-5 md:px-8">
      <div className="mx-auto flex max-w-3xl flex-col gap-5">
        {messages.map((message) => (
          <MessageBubble
            key={message.id}
            message={message}
            feedbackValue={feedbackByMessageId[message.id]}
            onFeedback={onFeedback}
            onFollowupSelect={onFollowupSelect}
            isAutomationChat={isAutomationChat}
          />
        ))}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
