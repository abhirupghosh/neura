"use client";

import { MessageSquare, MessageSquarePlus, PanelLeft } from "lucide-react";
import type { Conversation } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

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
        "hidden w-72 shrink-0 border-r border-[#d6ddd4] bg-[#eef2ed] md:block",
        className
      )}
    >
      <div className="flex h-14 items-center justify-between border-b border-[#d6ddd4] px-3">
        <div className="flex items-center gap-2 text-sm font-medium text-[#424b44]">
          <PanelLeft className="h-4 w-4" />
          Chats
        </div>
        <Button type="button" variant="ghost" size="icon" className="h-8 w-8" onClick={onNew}>
          <MessageSquarePlus className="h-4 w-4" />
        </Button>
      </div>
      <nav className="space-y-1 p-2" aria-label="Chat conversations">
        {conversations.length === 0 ? (
          <div className="rounded-md border border-dashed border-[#d6ddd4] bg-white px-3 py-6 text-center">
            <MessageSquare className="mx-auto mb-2 h-4 w-4 text-[#7a847b]" />
            <p className="text-xs font-medium text-[#58645c]">No chats yet</p>
            <p className="mt-1 text-[11px] leading-4 text-[#667066]">
              Start a message to create one.
            </p>
          </div>
        ) : (
          conversations.map((conversation) => (
            <button
              key={conversation.id}
              type="button"
              className={cn(
                "w-full rounded-md px-2 py-2 text-left text-[13px] text-[#424b44]",
                activeId === conversation.id
                  ? "bg-white shadow-sm ring-1 ring-[#d6ddd4]"
                  : "hover:bg-[#e3e9e1]"
              )}
              onClick={() => onSelect(conversation.id)}
            >
              <span className="block truncate font-medium">{conversation.title}</span>
              <span className="mt-0.5 block truncate text-[11px] text-[#667066]">
                {conversation.project_id ? "Project chat" : "Personal chat"}
              </span>
            </button>
          ))
        )}
      </nav>
    </aside>
  );
}
