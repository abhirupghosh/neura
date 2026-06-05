"use client";

import { useParams } from "next/navigation";
import useSWR from "swr";
import Link from "next/link";
import { ArrowLeft, MessageSquare, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { EmptyState } from "@/components/ui/empty-state";
import { getWorkspace } from "@/lib/api";
import type { Workspace } from "@/lib/types";

export default function WorkspaceDetailPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();

  const { data: workspace } = useSWR<Workspace>(
    workspaceId ? ["workspace", workspaceId] : null,
    () => getWorkspace(workspaceId)
  );

  if (!workspace) {
    return (
      <div className="py-12 text-center text-muted-foreground">Loading</div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <Link href="/workspaces">
          <Button variant="ghost" size="icon">
            <ArrowLeft className="size-4" />
          </Button>
        </Link>
        <div>
          <h1 className="text-2xl font-bold">{workspace.name}</h1>
          <p className="text-sm text-muted-foreground">
            {workspace.thread_count} threads
          </p>
        </div>
      </div>

      {/* Participants */}
      <Card>
        <CardContent className="py-4">
          <div className="flex items-center gap-2 mb-3">
            <Users className="size-4 text-muted-foreground" />
            <span className="text-sm font-medium">Participants</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {workspace.participants.map((p) => (
              <div
                key={p}
                className="flex items-center gap-2 rounded-full bg-muted px-3 py-1"
              >
                <Avatar className="size-5">
                  <AvatarFallback className="text-[10px]">
                    {p.slice(0, 2).toUpperCase()}
                  </AvatarFallback>
                </Avatar>
                <span className="text-sm">{p}</span>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      <Separator />

      {/* Threads placeholder */}
      <div>
        <h2 className="text-lg font-semibold mb-3">Threads</h2>
        <EmptyState
          icon={MessageSquare}
          title="Thread drill-down coming soon"
          description={`This workspace has ${workspace.thread_count} thread${workspace.thread_count === 1 ? "" : "s"}.`}
        />
      </div>
    </div>
  );
}
