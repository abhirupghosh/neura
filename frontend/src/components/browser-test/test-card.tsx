"use client";

import { useState } from "react";
import { Play, ChevronDown, ChevronUp, Trash2, Globe } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { BrowserTest, BrowserTestRun } from "@/lib/types";
import { triggerBrowserTestRun, deleteBrowserTest } from "@/lib/api";
import { RunHistoryPanel } from "./run-history-panel";

interface TestCardProps {
  test: BrowserTest;
  runs: BrowserTestRun[];
  onRefresh: () => void;
}

export function TestCard({ test, runs, onRefresh }: TestCardProps) {
  const [showHistory, setShowHistory] = useState(false);
  const [triggering, setTriggering] = useState(false);

  const lastRun = runs[0];
  const statusColor: Record<string, string> = {
    passed: "bg-green-500/10 text-green-500",
    failed: "bg-red-500/10 text-red-500",
    errored: "bg-red-500/10 text-red-500",
    running: "bg-blue-500/10 text-blue-500",
    pending: "bg-yellow-500/10 text-yellow-500",
    cancelled: "bg-gray-500/10 text-gray-500",
  };

  async function handleRun() {
    setTriggering(true);
    try {
      await triggerBrowserTestRun(test.id);
      onRefresh();
    } finally {
      setTriggering(false);
    }
  }

  async function handleDelete() {
    await deleteBrowserTest(test.id);
    onRefresh();
  }

  return (
    <Card>
      <CardContent className="py-4 space-y-3">
        <div className="flex items-start justify-between gap-2">
          <div className="flex-1 min-w-0">
            <p className="text-sm font-medium truncate">{test.name}</p>
            <div className="flex items-center gap-1 mt-1 text-xs text-muted-foreground">
              <Globe className="h-3 w-3" />
              <span className="truncate">{test.target_url}</span>
            </div>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            {lastRun && (
              <Badge className={statusColor[lastRun.status] || ""}>
                {lastRun.status}
              </Badge>
            )}
            <Button size="sm" variant="ghost" onClick={handleRun} disabled={triggering}>
              <Play className="h-4 w-4" />
            </Button>
            <Button size="sm" variant="ghost" onClick={handleDelete}>
              <Trash2 className="h-4 w-4 text-muted-foreground" />
            </Button>
          </div>
        </div>

        {test.tags.length > 0 && (
          <div className="flex gap-1 flex-wrap">
            {test.tags.map((tag) => (
              <Badge key={tag} variant="secondary" className="text-xs">
                {tag}
              </Badge>
            ))}
          </div>
        )}

        {test.description && (
          <p className="text-xs text-muted-foreground line-clamp-2">
            {test.description}
          </p>
        )}

        <Button
          size="sm"
          variant="ghost"
          className="w-full text-xs"
          onClick={() => setShowHistory(!showHistory)}
        >
          {showHistory ? (
            <>
              <ChevronUp className="mr-1 h-3 w-3" /> Hide History
            </>
          ) : (
            <>
              <ChevronDown className="mr-1 h-3 w-3" /> Run History ({runs.length})
            </>
          )}
        </Button>

        {showHistory && <RunHistoryPanel runs={runs} />}
      </CardContent>
    </Card>
  );
}
