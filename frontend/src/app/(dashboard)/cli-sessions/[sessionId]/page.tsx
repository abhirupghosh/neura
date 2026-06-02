"use client";

import { useCallback, useEffect, useRef, useReducer } from "react";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import {
  ArrowLeft,
  Clock,
  DollarSign,
  GitBranch,
  Hash,
  Play,
  Square,
  Trash2,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import { CLIOutputEventItem } from "@/components/cli-output-event";
import { CLISessionStatusBadge } from "@/components/cli-session-status-badge";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  connectCLISSE,
  destroyCLISession,
  getCLISession,
  resumeCLISession,
  stopCLISession,
} from "@/lib/api";
import type { CLIOutputEvent, CLISessionResponse } from "@/lib/types";

const ACTIVE_STATUSES = new Set(["initializing", "running", "waiting"]);

interface CLISessionViewState {
  events: CLIOutputEvent[];
  resumeOpen: boolean;
  resumePrompt: string;
  confirmDestroy: boolean;
  submitting: boolean;
}

type CLISessionViewAction =
  | { type: "append-event"; event: CLIOutputEvent }
  | { type: "resume-open"; open: boolean }
  | { type: "resume-prompt"; prompt: string }
  | { type: "destroy-open"; open: boolean }
  | { type: "submitting"; submitting: boolean }
  | { type: "resume-submitted"; event: CLIOutputEvent };

const INITIAL_VIEW_STATE: CLISessionViewState = {
  events: [],
  resumeOpen: false,
  resumePrompt: "",
  confirmDestroy: false,
  submitting: false,
};

function cliSessionViewReducer(
  state: CLISessionViewState,
  action: CLISessionViewAction,
): CLISessionViewState {
  switch (action.type) {
    case "append-event":
      return { ...state, events: [...state.events, action.event] };
    case "resume-open":
      return {
        ...state,
        resumeOpen: action.open,
        resumePrompt: action.open ? state.resumePrompt : "",
      };
    case "resume-prompt":
      return { ...state, resumePrompt: action.prompt };
    case "destroy-open":
      return { ...state, confirmDestroy: action.open };
    case "submitting":
      return { ...state, submitting: action.submitting };
    case "resume-submitted":
      return {
        ...state,
        events: [...state.events, action.event],
        resumeOpen: false,
        resumePrompt: "",
        submitting: false,
      };
  }
}

function formatDuration(ms: number | null): string {
  if (ms == null) return "Unknown";
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(0)}s`;
  const mins = Math.floor(secs / 60);
  const remainSecs = Math.round(secs % 60);
  return `${mins}m ${remainSecs}s`;
}

function eventKey(event: CLIOutputEvent): string {
  const data = "data" in event && typeof event.data === "string" ? event.data : "";
  return `${event.timestamp}-${event.type}-${data.length}-${data.slice(0, 32)}`;
}

export default function CLISessionDetailPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const router = useRouter();
  const isMobile = useIsMobile();
  const [viewState, dispatchViewState] = useReducer(
    cliSessionViewReducer,
    INITIAL_VIEW_STATE,
  );
  const scrollRef = useRef<HTMLDivElement>(null);
  const esRef = useRef<EventSource | null>(null);

  const { data: session, mutate } = useSWR<CLISessionResponse>(
    sessionId ? ["cli-session", sessionId] : null,
    () => getCLISession(sessionId),
    { refreshInterval: 3000 },
  );
  const isActive = session ? ACTIVE_STATUSES.has(session.status) : false;

  useEffect(() => {
    if (!sessionId || !session || !ACTIVE_STATUSES.has(session.status)) return;
    if (esRef.current) return;

    const source = connectCLISSE(
      sessionId,
      (event) => {
        dispatchViewState({ type: "append-event", event });
        if (event.type === "exit") {
          source.close();
          if (esRef.current === source) esRef.current = null;
          void mutate();
        }
      },
      () => {
        source.close();
        if (esRef.current === source) esRef.current = null;
      },
    );
    esRef.current = source;

    return () => {
      source.close();
      if (esRef.current === source) esRef.current = null;
    };
  }, [mutate, session, sessionId]);

  useEffect(() => {
    scrollRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [viewState.events]);

  const handleStop = useCallback(async () => {
    try {
      await stopCLISession(sessionId);
      esRef.current?.close();
      esRef.current = null;
      void mutate();
    } catch (err) {
      console.error("Failed to stop session:", err);
    }
  }, [mutate, sessionId]);

  const handleResume = useCallback(async () => {
    const prompt = viewState.resumePrompt.trim();
    if (!prompt || viewState.submitting) return;
    dispatchViewState({ type: "submitting", submitting: true });
    try {
      await resumeCLISession(sessionId, { prompt });
      dispatchViewState({
        type: "resume-submitted",
        event: {
          type: "stdout",
          data: `\n--- Resumed with: ${prompt} ---\n`,
          timestamp: Date.now() / 1000,
        },
      });
      void mutate();
    } catch (err) {
      console.error("Failed to resume session:", err);
      dispatchViewState({ type: "submitting", submitting: false });
    }
  }, [mutate, sessionId, viewState.resumePrompt, viewState.submitting]);

  const handleDestroy = useCallback(async () => {
    try {
      await destroyCLISession(sessionId);
      dispatchViewState({ type: "destroy-open", open: false });
      router.push("/cli-sessions");
    } catch (err) {
      console.error("Failed to destroy session:", err);
    }
  }, [router, sessionId]);

  if (!session) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        Loading session
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col gap-4 lg:flex-row">
      <SessionOutputPanel
        session={session}
        events={viewState.events}
        isActive={isActive}
        scrollRef={scrollRef}
        onBack={() => router.push("/cli-sessions")}
      />
      <SessionSidebar
        session={session}
        isActive={isActive}
        isMobile={isMobile}
        onStop={handleStop}
        onResume={() => dispatchViewState({ type: "resume-open", open: true })}
        onDestroy={() => dispatchViewState({ type: "destroy-open", open: true })}
      />
      <ResumeSessionDialog
        open={viewState.resumeOpen}
        prompt={viewState.resumePrompt}
        submitting={viewState.submitting}
        onOpenChange={(open) =>
          dispatchViewState({ type: "resume-open", open })
        }
        onPromptChange={(prompt) =>
          dispatchViewState({ type: "resume-prompt", prompt })
        }
        onResume={handleResume}
      />
      <DestroySessionDialog
        open={viewState.confirmDestroy}
        onOpenChange={(open) =>
          dispatchViewState({ type: "destroy-open", open })
        }
        onDestroy={handleDestroy}
      />
    </div>
  );
}

function SessionOutputPanel({
  session,
  events,
  isActive,
  scrollRef,
  onBack,
}: {
  session: CLISessionResponse;
  events: CLIOutputEvent[];
  isActive: boolean;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  onBack: () => void;
}) {
  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="mb-3 flex items-center gap-2">
        <Button
          variant="ghost"
          size="icon"
          className="size-8"
          onClick={onBack}
        >
          <ArrowLeft className="size-4" />
        </Button>
        <h1 className="truncate text-lg font-semibold">
          {session.name || session.session_id.slice(0, 12)}
        </h1>
        <CLISessionStatusBadge status={session.status} />
      </div>
      <ScrollArea
        className="flex-1 rounded-lg border bg-muted/20"
        data-testid="cli-session-output"
      >
        <div className="py-3">
          {events.length === 0 && !isActive ? (
            <p className="py-8 text-center text-sm text-muted-foreground">
              No output events
            </p>
          ) : (
            events.map((event) => (
              <CLIOutputEventItem key={eventKey(event)} event={event} />
            ))
          )}
          {isActive && <StreamingIndicator />}
          <div ref={scrollRef} />
        </div>
      </ScrollArea>
    </div>
  );
}

function StreamingIndicator() {
  return (
    <div className="px-3 py-2">
      <div className="flex gap-1" aria-hidden="true">
        <span className="size-2 rounded-full bg-muted-foreground/40 animate-pulse" />
        <span className="size-2 rounded-full bg-muted-foreground/40 animate-pulse [animation-delay:0.16s]" />
        <span className="size-2 rounded-full bg-muted-foreground/40 animate-pulse [animation-delay:0.32s]" />
      </div>
    </div>
  );
}

function SessionSidebar({
  session,
  isActive,
  isMobile,
  onStop,
  onResume,
  onDestroy,
}: {
  session: CLISessionResponse;
  isActive: boolean;
  isMobile: boolean;
  onStop: () => void;
  onResume: () => void;
  onDestroy: () => void;
}) {
  return (
    <div className="w-full shrink-0 space-y-4 lg:w-72">
      <SessionMetadataCard session={session} />
      {!isMobile && (
        <SessionActions
          session={session}
          isActive={isActive}
          onStop={onStop}
          onResume={onResume}
          onDestroy={onDestroy}
        />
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
  );
}

function SessionMetadataCard({ session }: { session: CLISessionResponse }) {
  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div>
        <p className="mb-1 text-xs text-muted-foreground">Tool</p>
        <Badge variant="secondary">{session.tool}</Badge>
      </div>
      <Separator />
      <div className="space-y-2">
        <div>
          <p className="mb-1 text-xs text-muted-foreground">Branch</p>
          <div className="flex items-center gap-1.5">
            <GitBranch className="size-3 text-muted-foreground" />
            <code className="font-mono text-xs">{session.branch}</code>
          </div>
        </div>
        <div>
          <p className="mb-1 text-xs text-muted-foreground">Base branch</p>
          <code className="font-mono text-xs">{session.base_branch}</code>
        </div>
        <div>
          <p className="mb-1 text-xs text-muted-foreground">Base commit</p>
          <code className="font-mono text-xs">
            {session.base_commit.slice(0, 8)}
          </code>
        </div>
      </div>
      <Separator />
      <div className="space-y-2">
        <MetricRow
          icon={<DollarSign className="size-3 text-muted-foreground" />}
          label="Cost"
          value={
            session.total_cost_usd != null
              ? `$${session.total_cost_usd.toFixed(4)}`
              : "Unknown"
          }
        />
        <MetricRow
          icon={<Clock className="size-3 text-muted-foreground" />}
          label="Duration"
          value={formatDuration(session.duration_ms)}
        />
        {session.exit_code != null && (
          <MetricRow
            icon={<Hash className="size-3 text-muted-foreground" />}
            label="Exit code"
            value={String(session.exit_code)}
            mono
          />
        )}
      </div>
      <Separator />
      <div>
        <p className="mb-1 text-xs text-muted-foreground">Created</p>
        <p className="text-xs">
          {new Date(session.created_at * 1000).toLocaleString()}
        </p>
      </div>
    </div>
  );
}

function MetricRow({
  icon,
  label,
  value,
  mono = false,
}: {
  icon: React.ReactNode;
  label: string;
  value: string;
  mono?: boolean;
}) {
  return (
    <div className="flex items-center gap-2">
      {icon}
      <span className="text-xs text-muted-foreground">{label}:</span>
      <span className={mono ? "font-mono text-xs font-medium" : "text-xs font-medium"}>
        {value}
      </span>
    </div>
  );
}

function SessionActions({
  session,
  isActive,
  onStop,
  onResume,
  onDestroy,
}: {
  session: CLISessionResponse;
  isActive: boolean;
  onStop: () => void;
  onResume: () => void;
  onDestroy: () => void;
}) {
  return (
    <div className="space-y-2" data-testid="cli-session-actions">
      {isActive && (
        <Button variant="outline" className="w-full" onClick={onStop}>
          <Square className="mr-2 size-4" />
          Stop Session
        </Button>
      )}
      {(session.status === "stopped" || session.status === "completed") && (
        <Button variant="outline" className="w-full" onClick={onResume}>
          <Play className="mr-2 size-4" />
          Resume Session
        </Button>
      )}
      {!isActive && (
        <Button
          variant="outline"
          className="w-full text-destructive hover:text-destructive"
          onClick={onDestroy}
        >
          <Trash2 className="mr-2 size-4" />
          Destroy Session
        </Button>
      )}
    </div>
  );
}

function ResumeSessionDialog({
  open,
  prompt,
  submitting,
  onOpenChange,
  onPromptChange,
  onResume,
}: {
  open: boolean;
  prompt: string;
  submitting: boolean;
  onOpenChange: (open: boolean) => void;
  onPromptChange: (prompt: string) => void;
  onResume: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Resume Session</DialogTitle>
          <DialogDescription>
            Provide a new prompt to continue this session.
          </DialogDescription>
        </DialogHeader>
        <Textarea
          placeholder="Continue working on..."
          value={prompt}
          onChange={(event) => onPromptChange(event.target.value)}
          rows={3}
        />
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={onResume} disabled={!prompt.trim() || submitting}>
            {submitting ? "Resuming..." : "Resume"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function DestroySessionDialog({
  open,
  onOpenChange,
  onDestroy,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDestroy: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Destroy Session</DialogTitle>
          <DialogDescription>
            This will kill the process and remove the worktree. This cannot be
            undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onDestroy}>
            Destroy
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
