"use client";

import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import type { BrowserTestRun } from "@/lib/types";
import { getBrowserTestVideoUrl, getBrowserTestScreenshotUrl } from "@/lib/api";
import { VideoPlayer } from "./video-player";

interface RunHistoryPanelProps {
  runs: BrowserTestRun[];
}

export function RunHistoryPanel({ runs }: RunHistoryPanelProps) {
  const [expandedRun, setExpandedRun] = useState<string | null>(null);

  const statusColor: Record<string, string> = {
    passed: "bg-green-500/10 text-green-500",
    failed: "bg-red-500/10 text-red-500",
    errored: "bg-red-500/10 text-red-500",
    running: "bg-blue-500/10 text-blue-500",
    pending: "bg-yellow-500/10 text-yellow-500",
    cancelled: "bg-gray-500/10 text-gray-500",
  };

  if (runs.length === 0) {
    return (
      <p className="py-4 text-center text-xs text-muted-foreground">
        No runs yet
      </p>
    );
  }

  return (
    <ScrollArea className="max-h-[400px]">
      <div className="space-y-2">
        {runs.map((run) => (
          <div key={run.id} className="rounded border p-2 text-xs space-y-2">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Badge className={statusColor[run.status] || ""}>
                  {run.status}
                </Badge>
                <span className="text-muted-foreground">{run.trigger}</span>
                {run.duration_ms != null && (
                  <span className="text-muted-foreground">
                    {(run.duration_ms / 1000).toFixed(1)}s
                  </span>
                )}
              </div>
              <Button
                size="sm"
                variant="ghost"
                className="text-xs h-6 px-2"
                onClick={() =>
                  setExpandedRun(expandedRun === run.id ? null : run.id)
                }
              >
                {expandedRun === run.id ? "Collapse" : "Details"}
              </Button>
            </div>

            {run.error_message && (
              <p className="text-red-500">{run.error_message}</p>
            )}

            {expandedRun === run.id && (
              <div className="space-y-3 pt-2 border-t">
                {/* Assertions */}
                {run.report.assertions && run.report.assertions.length > 0 && (
                  <div>
                    <p className="font-medium mb-1">Assertions</p>
                    <ul className="space-y-1">
                      {run.report.assertions.map((a, i) => (
                        <li key={i} className="flex items-center gap-1">
                          <span>{a.passed ? "\u2713" : "\u2717"}</span>
                          <span
                            className={
                              a.passed ? "text-green-600" : "text-red-600"
                            }
                          >
                            {a.assertion}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Video */}
                {run.video_path && (
                  <div>
                    <p className="font-medium mb-1">Recording</p>
                    <VideoPlayer src={getBrowserTestVideoUrl(run.id)} />
                  </div>
                )}

                {/* Screenshots */}
                {run.screenshots.length > 0 && (
                  <div>
                    <p className="font-medium mb-1">Screenshots</p>
                    <div className="grid grid-cols-3 gap-2">
                      {run.screenshots.map((_, idx) => (
                        <img
                          key={idx}
                          src={getBrowserTestScreenshotUrl(run.id, idx)}
                          alt={`Step ${idx}`}
                          className="rounded border w-full"
                        />
                      ))}
                    </div>
                  </div>
                )}

                {/* Timing */}
                <div className="text-muted-foreground">
                  {run.created_at && (
                    <span>
                      Created: {new Date(run.created_at).toLocaleString()}
                    </span>
                  )}
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
    </ScrollArea>
  );
}
