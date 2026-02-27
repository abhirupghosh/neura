"use client";

import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { ToolCallCard } from "@/components/tool-call-card";
import { cn } from "@/lib/utils";
import type { PlaygroundMessage } from "@/lib/types";

interface ChatMessageProps {
  message: PlaygroundMessage;
  userInitials?: string;
}

export function ChatMessage({ message, userInitials = "U" }: ChatMessageProps) {
  const isUser = message.role === "user";

  return (
    <div className={cn("flex gap-3", isUser ? "justify-end" : "justify-start")}>
      {!isUser && (
        <Avatar className="h-8 w-8 shrink-0">
          <AvatarFallback className="bg-primary text-primary-foreground text-xs">
            N
          </AvatarFallback>
        </Avatar>
      )}

      <div className={cn("max-w-[75%] space-y-2", isUser && "items-end")}>
        {/* Tool calls */}
        {message.toolCalls?.map((call, i) => (
          <ToolCallCard
            key={i}
            call={call}
            result={message.toolResults?.[i]}
          />
        ))}

        {/* Agent delegations */}
        {message.agentDelegations?.map((del, i) => (
          <div
            key={i}
            className="rounded-md border border-dashed bg-muted/30 px-3 py-2 text-xs"
          >
            <span className="font-medium">Agent: {del.agent_type}</span>
            <span className="ml-2 text-muted-foreground">{del.prompt}</span>
          </div>
        ))}

        {/* Message content */}
        {message.content && (
          <div
            className={cn(
              "rounded-lg px-4 py-2 text-sm",
              isUser ? "bg-primary text-primary-foreground" : "bg-muted"
            )}
          >
            {isUser ? (
              <p className="whitespace-pre-wrap">{message.content}</p>
            ) : (
              <Streamdown
                className="prose prose-sm prose-invert max-w-none [&_pre]:bg-background [&_pre]:rounded [&_pre]:p-3 [&_code]:text-xs"
                plugins={{ code }}
                isAnimating={!!message.isStreaming}
              >
                {message.content}
              </Streamdown>
            )}
          </div>
        )}

        {/* Streaming indicator */}
        {message.isStreaming && !message.content && (
          <div className="rounded-lg bg-muted px-4 py-3">
            <div className="flex gap-1">
              <span className="h-2 w-2 rounded-full bg-muted-foreground/40 animate-bounce" />
              <span className="h-2 w-2 rounded-full bg-muted-foreground/40 animate-bounce [animation-delay:0.1s]" />
              <span className="h-2 w-2 rounded-full bg-muted-foreground/40 animate-bounce [animation-delay:0.2s]" />
            </div>
          </div>
        )}

        <p className="text-[10px] text-muted-foreground">
          {new Date(message.timestamp).toLocaleTimeString()}
        </p>
      </div>

      {isUser && (
        <Avatar className="h-8 w-8 shrink-0">
          <AvatarFallback className="text-xs">{userInitials}</AvatarFallback>
        </Avatar>
      )}
    </div>
  );
}
