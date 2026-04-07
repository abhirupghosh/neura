"use client";

import { MessageSquare } from "lucide-react";

export default function ProjectChatPage() {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
      <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-primary/10">
        <MessageSquare className="h-8 w-8 text-primary" />
      </div>
      <h3 className="text-lg font-medium">Project Chat</h3>
      <p className="mt-1 max-w-sm text-sm text-muted-foreground">
        Project-scoped chat is coming soon. You will be able to chat with Neura
        in the context of this project, with access to its tasks, issues, and
        code.
      </p>
    </div>
  );
}
