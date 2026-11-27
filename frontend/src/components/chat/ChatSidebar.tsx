"use client";

import { MessageSquarePlus } from "lucide-react";
import type { Conversation } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";

export function ChatSidebar({
  conversations,
  activeId,
  onSelect,
  onNew,
  className,
}: {
  conversations: Conversation[];
  activeId: number | null;
  onSelect: (id: number) => void;
  onNew: () => void;
  className?: string;
}) {
  return (
    <aside
      className={cn(
        // Tablets at exactly 768px (iPad Mini) already eat 240+px of width
        // for the global Neura rail; adding a 288px ChatSidebar leaves the
        // chat column ~270px wide, which crushes the composer pickers.
        // Keep the inline ChatSidebar for >=lg; tablet/phone use the Sheet.
        "hidden h-full min-h-0 w-72 shrink-0 border-r border-foreground/70 bg-muted lg:block",
        className
      )}
    >
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex h-14 shrink-0 items-center justify-between border-b border-foreground/70 px-3">
          <div className="text-sm font-medium text-foreground">Chats</div>
          <Button type="button" variant="outline-strong" size="icon-sm" aria-label="New chat" onClick={onNew}>
            <MessageSquarePlus className="size-4" />
          </Button>
        </div>
        <nav
          className="min-h-0 flex-1 space-y-1 overflow-y-auto overscroll-contain px-3 py-2"
          aria-label="Chat conversations"
        >
          {conversations.length === 0 ? (
            <p className="py-6 text-body-sm text-pretty text-muted-foreground">
              No chats yet. Start a message to create one.
            </p>
          ) : (
            conversations.map((conversation) => (
              <button
                key={conversation.id}
                type="button"
                className={cn(
                  "w-full rounded-md px-0 py-2 text-left text-13 text-foreground",
                  activeId === conversation.id
                    ? "bg-card shadow-sm ring-1 ring-border"
                    : "hover:bg-accent hover:text-accent-foreground"
                )}
                onClick={() => onSelect(conversation.id)}
              >
                <span className="block truncate font-medium">{conversation.title}</span>
                <span className="mt-0.5 block truncate text-2xs text-muted-foreground">
                  {conversation.updated_at
                    ? formatTimeAgo(conversation.updated_at)
                    : conversation.project_id
                      ? "Project chat"
                      : "Personal chat"}
                </span>
              </button>
            ))
          )}
        </nav>
      </div>
    </aside>
  );
}
