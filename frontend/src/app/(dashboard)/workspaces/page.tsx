"use client";

import useSWR from "swr";
import Link from "next/link";
import { Users } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { listWorkspaces } from "@/lib/api";
import type { Workspace } from "@/lib/types";

export default function WorkspacesPage() {
  const { data: workspaces } = useSWR<Workspace[]>("workspaces", listWorkspaces);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Workspaces</h1>
        <p className="text-sm text-muted-foreground">
          Shared spaces where your team interacts with Neura
        </p>
      </div>

      {!workspaces ? (
        <div className="py-12 text-center text-muted-foreground">
          Loading workspaces
        </div>
      ) : workspaces.length === 0 ? (
        <EmptyState
          icon={Users}
          title="No workspaces yet"
          description="Workspaces are created automatically from Slack interactions."
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {workspaces.map((ws) => (
            <Link key={ws.id} href={`/workspaces/${ws.id}`} className="group block h-full cursor-pointer">
              <Card className="relative h-full">
                <span
                  aria-hidden
                  className="pointer-events-none absolute inset-0 transition-colors group-hover:bg-accent/50"
                />
                <CardHeader className="relative pb-3">
                  <CardTitle className="text-base">{ws.name}</CardTitle>
                </CardHeader>
                <CardContent className="relative space-y-3">
                  <div className="flex items-center gap-2">
                    <div className="flex [&>*+*]:-ml-2">
                      {ws.participants.slice(0, 4).map((p) => (
                        <span
                          key={p}
                          className="inline-flex size-7 rounded-full border-2 border-background"
                        >
                          <Avatar className="size-full">
                            <AvatarFallback>
                              <span className="text-xs">{p.slice(0, 2).toUpperCase()}</span>
                            </AvatarFallback>
                          </Avatar>
                        </span>
                      ))}
                    </div>
                    {ws.participants.length > 4 && (
                      <span className="text-xs text-muted-foreground">
                        +{ws.participants.length - 4}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant="secondary">
                      <span className="text-xs">{ws.thread_count} threads</span>
                    </Badge>
                    <span className="text-xs text-muted-foreground">
                      {new Date(ws.created_at).toLocaleDateString()}
                    </span>
                  </div>
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
