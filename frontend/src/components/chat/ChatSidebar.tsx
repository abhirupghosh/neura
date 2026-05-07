"use client";

import { MessageSquarePlus, PanelLeft } from "lucide-react";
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
        "hidden w-72 shrink-0 border-r border-slate-200 bg-slate-50 md:block",
        className
      )}
    >
      <div className="flex h-14 items-center justify-between border-b border-slate-200 px-3">
        <div className="flex items-center gap-2 text-sm font-medium text-slate-700">
          <PanelLeft className="h-4 w-4" />
          Chats
        </div>
        <Button type="button" variant="ghost" size="icon" className="h-8 w-8" onClick={onNew}>
          <MessageSquarePlus className="h-4 w-4" />
        </Button>
      </div>
      <nav className="space-y-1 p-2" aria-label="Chat conversations">
        {conversations.map((conversation) => (
          <button
            key={conversation.id}
            type="button"
            className={cn(
              "w-full truncate rounded-md px-2 py-2 text-left text-[13px] text-slate-700",
              activeId === conversation.id ? "bg-white shadow-sm" : "hover:bg-slate-100"
            )}
            onClick={() => onSelect(conversation.id)}
          >
            {conversation.title}
          </button>
        ))}
      </nav>
    </aside>
  );
}
