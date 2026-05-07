"use client";

import { useParams } from "next/navigation";
import { ChatWorkspace } from "@/components/chat/ChatWorkspace";

export default function ProjectChatPage() {
  const params = useParams();
  return <ChatWorkspace projectId={params.projectId as string} title="Project chat" />;
}
