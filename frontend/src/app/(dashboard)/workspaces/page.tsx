"use client";

import useSWR from "swr";
import Link from "next/link";
import { Users } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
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
          Loading workspaces...
        </div>
      ) : workspaces.length === 0 ? (
        <div className="py-12 text-center text-muted-foreground">
          <Users className="mx-auto mb-3 h-10 w-10 opacity-40" />
          <p>No workspaces found</p>
          <p className="text-xs mt-1">
            Workspaces are created automatically from Slack interactions
          </p>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {workspaces.map((ws) => (
            <Link key={ws.id} href={`/workspaces/${ws.id}`}>
              <Card className="transition-colors hover:bg-accent/50 cursor-pointer h-full">
                <CardHeader className="pb-3">
                  <CardTitle className="text-base">{ws.name}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="flex items-center gap-2">
                    <div className="flex -space-x-2">
                      {ws.participants.slice(0, 4).map((p) => (
                        <Avatar
                          key={p}
                          className="h-7 w-7 border-2 border-background"
                        >
                          <AvatarFallback className="text-xs">
                            {p.slice(0, 2).toUpperCase()}
                          </AvatarFallback>
                        </Avatar>
                      ))}
                    </div>
                    {ws.participants.length > 4 && (
                      <span className="text-xs text-muted-foreground">
                        +{ws.participants.length - 4}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant="secondary" className="text-xs">
                      {ws.thread_count} threads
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
