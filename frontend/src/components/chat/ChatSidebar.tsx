"use client";

import { MessageSquare, MessageSquarePlus, PanelLeft } from "lucide-react";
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
        "hidden h-full min-h-0 w-72 shrink-0 border-r bg-muted lg:block",
        className
      )}
    >
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex h-14 shrink-0 items-center justify-between border-b px-3">
          <div className="flex items-center gap-2 text-sm font-medium text-foreground">
            <PanelLeft className="size-4" />
            Chats
          </div>
          <Button type="button" variant="ghost" size="icon" className="size-10" onClick={onNew}>
            <MessageSquarePlus className="size-4" />
          </Button>
        </div>
        <nav
          className="min-h-0 flex-1 space-y-1 overflow-y-auto overscroll-contain p-2"
          aria-label="Chat conversations"
        >
          {conversations.length === 0 ? (
            <div className="rounded-md border border-dashed bg-card px-3 py-6 text-center">
              <MessageSquare className="mx-auto mb-2 size-4 text-muted-foreground" />
              <p className="text-xs font-medium text-muted-foreground">No chats yet</p>
              <p className="mt-1 text-[11px] leading-4 text-muted-foreground">
                Start a message to create one.
              </p>
            </div>
          ) : (
            conversations.map((conversation) => (
              <button
                key={conversation.id}
                type="button"
                className={cn(
                  "w-full rounded-md px-2 py-2 text-left text-[13px] text-foreground",
                  activeId === conversation.id
                    ? "bg-card shadow-sm ring-1 ring-border"
                    : "hover:bg-accent hover:text-accent-foreground"
                )}
                onClick={() => onSelect(conversation.id)}
              >
                <span className="block truncate font-medium">{conversation.title}</span>
                <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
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
