"use client";

import { useEffect, useRef } from "react";
import type { ConversationMessage } from "@/lib/api";
import { MessageBubble } from "./MessageBubble";

export function MessageList({
  messages,
  onFollowupSelect,
}: {
  messages: ConversationMessage[];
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
            onFollowupSelect={onFollowupSelect}
          />
        ))}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
