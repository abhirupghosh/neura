"use client";

import type { ConversationMessage } from "@/lib/api";
import { ToolCallBlock } from "./ToolCallBlock";

export function MessageBubble({ message }: { message: ConversationMessage }) {
  const isUser = message.role === "user";
  return (
    <div className={isUser ? "flex justify-end" : "flex justify-start"}>
      <div className={isUser ? "max-w-[78%]" : "max-w-[82%]"}>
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
          {message.tool_calls?.length ? (
            <div className="mt-3 space-y-2">
              {message.tool_calls.map((call, index) => (
                <ToolCallBlock key={index} call={call} />
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
