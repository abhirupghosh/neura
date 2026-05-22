"use client";

import { useEffect, useRef } from "react";
import type { ConversationMessage, ConversationMessageFeedbackValue } from "@/lib/api";
import { MessageBubble } from "./MessageBubble";

export function MessageList({
  messages,
  feedbackByMessageId = {},
  onFeedback,
  onFollowupSelect,
}: {
  messages: ConversationMessage[];
  feedbackByMessageId?: Record<number, ConversationMessageFeedbackValue>;
  onFeedback?: (message: ConversationMessage, value: ConversationMessageFeedbackValue) => void;
  onFollowupSelect?: (text: string) => void;
}) {
  const bottomRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div className="flex-1 overflow-y-auto px-4 py-5 md:px-8">
      <div className="mx-auto flex max-w-3xl flex-col gap-5">
        {messages.map((message) => (
          <MessageBubble
            key={message.id}
            message={message}
            feedbackValue={feedbackByMessageId[message.id]}
            onFeedback={onFeedback}
            onFollowupSelect={onFollowupSelect}
          />
        ))}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
