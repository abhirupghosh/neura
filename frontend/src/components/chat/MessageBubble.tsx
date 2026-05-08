"use client";

import type { ConversationMessage } from "@/lib/api";
import { ToolCallBlock } from "./ToolCallBlock";

export function MessageBubble({ message }: { message: ConversationMessage }) {
  const isUser = message.role === "user";
  return (
    <div className={isUser ? "flex justify-end" : "flex justify-start"}>
      <div className={isUser ? "max-w-[78%]" : "max-w-[82%]"}>
        {!isUser && message.model && (
          <div className="mb-1 text-xs text-[#667066]">{message.model}</div>
        )}
        <div
          className={
            isUser
              ? "rounded-2xl bg-[#1f3d33] px-4 py-2.5 text-sm leading-6 text-white"
              : "rounded-2xl border border-[#dce2d9] bg-white px-4 py-2.5 text-sm leading-6 text-[#202420]"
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
