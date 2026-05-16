"use client";

import { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import {
  ArrowLeft,
  Play,
  Square,
  Trash2,
  GitBranch,
  Clock,
  DollarSign,
  Hash,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { CLISessionStatusBadge } from "@/components/cli-session-status-badge";
import { CLIOutputEventItem } from "@/components/cli-output-event";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  getCLISession,
  connectCLISSE,
  stopCLISession,
  resumeCLISession,
  destroyCLISession,
} from "@/lib/api";
import type { CLISessionResponse, CLIOutputEvent } from "@/lib/types";

const ACTIVE_STATUSES = new Set(["initializing", "running", "waiting"]);

function formatDuration(ms: number | null): string {
  if (ms == null) return "—";
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(0)}s`;
  const mins = Math.floor(secs / 60);
  const remainSecs = Math.round(secs % 60);
  return `${mins}m ${remainSecs}s`;
}

export default function CLISessionDetailPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const router = useRouter();
  const isMobile = useIsMobile();

  const [events, setEvents] = useState<CLIOutputEvent[]>([]);
  const [resumeOpen, setResumeOpen] = useState(false);
  const [resumePrompt, setResumePrompt] = useState("");
  const [confirmDestroy, setConfirmDestroy] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const esRef = useRef<EventSource | null>(null);

  // Fetch session metadata with polling
  const { data: session, mutate } = useSWR<CLISessionResponse>(
    sessionId ? ["cli-session", sessionId] : null,
    () => getCLISession(sessionId),
    { refreshInterval: 3000 }
  );

  const isActive = session ? ACTIVE_STATUSES.has(session.status) : false;

  // SSE connection — connect when session is active
  useEffect(() => {
    if (!sessionId || !session) return;
    if (!ACTIVE_STATUSES.has(session.status)) return;

    // Already connected
    if (esRef.current) return;

    esRef.current = connectCLISSE(
      sessionId,
      (event) => {
        setEvents((prev) => [...prev, event]);

        // On exit event, close the EventSource
        if (event.type === "exit") {
          esRef.current?.close();
          esRef.current = null;
          mutate();
        }
      },
      () => {
        esRef.current?.close();
        esRef.current = null;
      }
    );

    return () => {
      esRef.current?.close();
      esRef.current = null;
    };
  }, [sessionId, session?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-scroll on new events
  useEffect(() => {
    scrollRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [events]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      esRef.current?.close();
      esRef.current = null;
    };
  }, []);

  async function handleStop() {
    try {
      await stopCLISession(sessionId);
      esRef.current?.close();
      esRef.current = null;
      mutate();
    } catch (err) {
      console.error("Failed to stop session:", err);
    }
  }

  async function handleResume() {
    if (!resumePrompt.trim() || submitting) return;
    setSubmitting(true);
    try {
      await resumeCLISession(sessionId, { prompt: resumePrompt.trim() });
      setResumeOpen(false);
      setResumePrompt("");
      // Add a resume marker in the event stream
      setEvents((prev) => [
        ...prev,
        {
          type: "stdout",
          data: `\n--- Resumed with: ${resumePrompt.trim()} ---\n`,
          timestamp: Date.now() / 1000,
        },
      ]);
      mutate();
    } catch (err) {
      console.error("Failed to resume session:", err);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDestroy() {
    try {
      await destroyCLISession(sessionId);
      setConfirmDestroy(false);
      router.push("/cli-sessions");
    } catch (err) {
      console.error("Failed to destroy session:", err);
    }
  }

  if (!session) {
    return (
      <div className="flex items-center justify-center h-full text-sm text-muted-foreground">
        Loading session...
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col lg:flex-row gap-4">
      {/* Output stream panel */}
      <div className="flex flex-1 flex-col min-w-0">
        {/* Back nav */}
        <div className="flex items-center gap-2 mb-3">
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8"
            onClick={() => router.push("/cli-sessions")}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <h1 className="text-lg font-semibold truncate">
            {session.name || session.session_id.slice(0, 12)}
          </h1>
          <CLISessionStatusBadge status={session.status} />
        </div>

        {/* Stream output */}
        <ScrollArea
          className="flex-1 rounded-lg border bg-muted/20"
          data-testid="cli-session-output"
        >
          <div className="py-3">
            {events.length === 0 && !isActive ? (
              <p className="text-sm text-muted-foreground text-center py-8">
                No output events
              </p>
            ) : (
              <>
                {events.map((evt, i) => (
                  <CLIOutputEventItem key={i} event={evt} />
                ))}
              </>
            )}

            {/* Streaming indicator */}
            {isActive && (
              <div className="px-3 py-2">
                <div className="flex gap-1">
                  <span className="h-2 w-2 rounded-full bg-muted-foreground/40 animate-bounce" />
                  <span className="h-2 w-2 rounded-full bg-muted-foreground/40 animate-bounce [animation-delay:0.1s]" />
                  <span className="h-2 w-2 rounded-full bg-muted-foreground/40 animate-bounce [animation-delay:0.2s]" />
                </div>
              </div>
            )}

            <div ref={scrollRef} />
          </div>
        </ScrollArea>
      </div>

      {/* Metadata sidebar */}
      <div className="w-full lg:w-72 shrink-0 space-y-4">
        <div className="rounded-lg border p-4 space-y-4">
          {/* Tool & Status */}
          <div>
            <p className="text-xs text-muted-foreground mb-1">Tool</p>
            <Badge variant="secondary">{session.tool}</Badge>
          </div>

          <Separator />

          {/* Branch info */}
          <div className="space-y-2">
            <div>
              <p className="text-xs text-muted-foreground mb-1">Branch</p>
              <div className="flex items-center gap-1.5">
                <GitBranch className="h-3 w-3 text-muted-foreground" />
                <code className="text-xs font-mono">{session.branch}</code>
              </div>
            </div>
            <div>
              <p className="text-xs text-muted-foreground mb-1">Base branch</p>
              <code className="text-xs font-mono">{session.base_branch}</code>
            </div>
            <div>
              <p className="text-xs text-muted-foreground mb-1">Base commit</p>
              <code className="text-xs font-mono">{session.base_commit.slice(0, 8)}</code>
            </div>
          </div>

          <Separator />

          {/* Metrics */}
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <DollarSign className="h-3 w-3 text-muted-foreground" />
              <span className="text-xs text-muted-foreground">Cost:</span>
              <span className="text-xs font-medium">
                {session.total_cost_usd != null
                  ? `$${session.total_cost_usd.toFixed(4)}`
                  : "—"}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <Clock className="h-3 w-3 text-muted-foreground" />
              <span className="text-xs text-muted-foreground">Duration:</span>
              <span className="text-xs font-medium">
                {formatDuration(session.duration_ms)}
              </span>
            </div>
            {session.exit_code != null && (
              <div className="flex items-center gap-2">
                <Hash className="h-3 w-3 text-muted-foreground" />
                <span className="text-xs text-muted-foreground">Exit code:</span>
                <span className="text-xs font-mono font-medium">{session.exit_code}</span>
              </div>
            )}
          </div>

          <Separator />

          {/* Timestamps */}
          <div>
            <p className="text-xs text-muted-foreground mb-1">Created</p>
            <p className="text-xs">
              {new Date(session.created_at * 1000).toLocaleString()}
            </p>
          </div>
        </div>

        {/* Action buttons — hidden on phones (read-only mobile experience) */}
        {!isMobile && (
          <div className="space-y-2" data-testid="cli-session-actions">
            {isActive && (
              <Button
                variant="outline"
                className="w-full"
                onClick={handleStop}
              >
                <Square className="mr-2 h-4 w-4" />
                Stop Session
              </Button>
            )}
            {(session.status === "stopped" || session.status === "completed") && (
              <Button
                variant="outline"
                className="w-full"
                onClick={() => {
                  setResumePrompt("");
                  setResumeOpen(true);
                }}
              >
                <Play className="mr-2 h-4 w-4" />
                Resume Session
              </Button>
            )}
            {!isActive && (
              <Button
                variant="outline"
                className="w-full text-destructive hover:text-destructive"
                onClick={() => setConfirmDestroy(true)}
              >
                <Trash2 className="mr-2 h-4 w-4" />
                Destroy Session
              </Button>
            )}
          </div>
        )}
        {isMobile && (
          <p
            className="text-xs text-muted-foreground"
            data-testid="cli-session-readonly-notice"
          >
            Read-only on mobile. Open this session on a larger screen to stop,
            resume, or destroy it.
          </p>
        )}
      </div>

      {/* Resume dialog */}
      <Dialog open={resumeOpen} onOpenChange={setResumeOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Resume Session</DialogTitle>
            <DialogDescription>
              Provide a new prompt to continue this session.
            </DialogDescription>
          </DialogHeader>
          <Textarea
            placeholder="Continue working on..."
            value={resumePrompt}
            onChange={(e) => setResumePrompt(e.target.value)}
            rows={3}
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setResumeOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleResume} disabled={!resumePrompt.trim() || submitting}>
              {submitting ? "Resuming..." : "Resume"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Destroy confirmation dialog */}
      <Dialog open={confirmDestroy} onOpenChange={setConfirmDestroy}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Destroy Session</DialogTitle>
            <DialogDescription>
              This will kill the process and remove the worktree. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDestroy(false)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={handleDestroy}>
              Destroy
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
