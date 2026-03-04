"use client";

import { useParams } from "next/navigation";
import { KanbanBoard } from "@/components/linear/kanban-board";

export default function BoardPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return <KanbanBoard projectId={projectId} />;
}
