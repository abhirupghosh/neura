"use client";

import { useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import useSWR from "swr";
import {
  Plus,
  Terminal,
  MoreHorizontal,
  Square,
  Play,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { CLISessionStatusBadge } from "@/components/cli-session-status-badge";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  listCLISessions,
  createCLISession,
  stopCLISession,
  resumeCLISession,
  destroyCLISession,
} from "@/lib/api";
import type { CLISessionResponse, CLISessionTool, CLISessionStatus } from "@/lib/types";

const TOOL_OPTIONS: CLISessionTool[] = ["claude", "codex"];
const STATUS_OPTIONS: CLISessionStatus[] = [
  "initializing",
  "running",
  "waiting",
  "completed",
  "error",
  "stopped",
];

function formatDuration(ms: number | null): string {
  if (ms == null) return "—";
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(0)}s`;
  const mins = Math.floor(secs / 60);
  const remainSecs = Math.round(secs % 60);
  return `${mins}m ${remainSecs}s`;
}

function formatCost(usd: number | null): string {
  if (usd == null) return "—";
  return `$${usd.toFixed(4)}`;
}

function isSessionActive(status: string) {
  return status === "running" || status === "initializing" || status === "waiting";
}

export default function CLISessionsPage() {
  const router = useRouter();
  const isMobile = useIsMobile();
  const newSessionFormId = useId();
  const [toolFilter, setToolFilter] = useState<CLISessionTool | "">("");
  const [statusFilter, setStatusFilter] = useState<CLISessionStatus | "">("");
  const [newOpen, setNewOpen] = useState(false);
  const [resumeOpen, setResumeOpen] = useState(false);
  const resumeIdRef = useRef<string | null>(null);
  const [confirmDestroyId, setConfirmDestroyId] = useState<string | null>(null);

  // Form state
  const [prompt, setPrompt] = useState("");
  const [tool, setTool] = useState<CLISessionTool>("claude");
  const [name, setName] = useState("");
  const [baseBranch, setBaseBranch] = useState("main");
  const [resumePrompt, setResumePrompt] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const { data: sessions, mutate } = useSWR(
    ["cli-sessions", toolFilter, statusFilter],
    () =>
      listCLISessions(
        toolFilter || undefined,
        statusFilter || undefined
      ),
    { refreshInterval: 5000 }
  );

  async function handleCreate() {
    if (!prompt.trim() || submitting) return;
    setSubmitting(true);
    try {
      const res = await createCLISession({
        prompt: prompt.trim(),
        tool,
        name: name.trim() || undefined,
        base_branch: baseBranch.trim() || "main",
      });
      setNewOpen(false);
      setPrompt("");
      setName("");
      setBaseBranch("main");
      setTool("claude");
      mutate();
      router.push(`/cli-sessions/${res.session_id}`);
    } catch (err) {
      console.error("Failed to create session:", err);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleStop(id: string) {
    try {
      await stopCLISession(id);
      mutate();
    } catch (err) {
      console.error("Failed to stop session:", err);
    }
  }

  async function handleResume() {
    const resumeId = resumeIdRef.current;
    if (!resumeId || !resumePrompt.trim() || submitting) return;
    setSubmitting(true);
    try {
      await resumeCLISession(resumeId, { prompt: resumePrompt.trim() });
      setResumeOpen(false);
      setResumePrompt("");
      resumeIdRef.current = null;
      mutate();
      router.push(`/cli-sessions/${resumeId}`);
    } catch (err) {
      console.error("Failed to resume session:", err);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDestroy(id: string) {
    try {
      await destroyCLISession(id);
      setConfirmDestroyId(null);
      mutate();
    } catch (err) {
      console.error("Failed to destroy session:", err);
    }
  }

  return (
    <div className="flex h-full flex-col gap-4">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">CLI Sessions</h1>
          <p className="text-sm text-muted-foreground">
            Manage Claude Code and Codex agent sessions
          </p>
        </div>
        <Dialog open={newOpen} onOpenChange={setNewOpen}>
          {!isMobile && (
            <DialogTrigger asChild>
              <Button data-testid="cli-session-new">
                <Plus className="mr-2 size-4" />
                New Session
              </Button>
            </DialogTrigger>
          )}
          <DialogContent>
            <DialogHeader>
              <DialogTitle>New CLI Session</DialogTitle>
              <DialogDescription>
                Create a new agent session. The agent will work in an isolated git worktree.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-4 py-2">
              <div>
                <label
                  htmlFor={`${newSessionFormId}-prompt`}
                  className="text-sm font-medium mb-1 block"
                >
                  Prompt
                </label>
                <Textarea
                  id={`${newSessionFormId}-prompt`}
                  placeholder="Describe the task for the agent..."
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  rows={3}
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label
                    htmlFor={`${newSessionFormId}-tool`}
                    className="text-sm font-medium mb-1 block"
                  >
                    Tool
                  </label>
                  <Select value={tool} onValueChange={(v) => setTool(v as CLISessionTool)}>
                    <SelectTrigger id={`${newSessionFormId}-tool`} className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {TOOL_OPTIONS.map((t) => (
                        <SelectItem key={t} value={t}>
                          {t}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <label
                    htmlFor={`${newSessionFormId}-base-branch`}
                    className="text-sm font-medium mb-1 block"
                  >
                    Base branch
                  </label>
                  <Input
                    id={`${newSessionFormId}-base-branch`}
                    value={baseBranch}
                    onChange={(e) => setBaseBranch(e.target.value)}
                    placeholder="main"
                  />
                </div>
              </div>
              <div>
                <label
                  htmlFor={`${newSessionFormId}-name`}
                  className="text-sm font-medium mb-1 block"
                >
                  Name <span className="text-muted-foreground font-normal">(optional)</span>
                </label>
                <Input
                  id={`${newSessionFormId}-name`}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Auto-generated if empty"
                />
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setNewOpen(false)}>
                Cancel
              </Button>
              <Button onClick={handleCreate} disabled={!prompt.trim() || submitting}>
                {submitting ? "Creating..." : "Create Session"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>

      {/* Filters */}
      <div className="flex gap-3">
        <Select value={toolFilter} onValueChange={(v) => setToolFilter(v === "all" ? "" : v as CLISessionTool)}>
          <SelectTrigger className="w-36" aria-label="Filter by tool">
            <SelectValue placeholder="All tools" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All tools</SelectItem>
            {TOOL_OPTIONS.map((t) => (
              <SelectItem key={t} value={t}>
                {t}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={statusFilter} onValueChange={(v) => setStatusFilter(v === "all" ? "" : v as CLISessionStatus)}>
          <SelectTrigger className="w-40" aria-label="Filter by status">
            <SelectValue placeholder="All statuses" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All statuses</SelectItem>
            {STATUS_OPTIONS.map((s) => (
              <SelectItem key={s} value={s}>
                {s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Session list */}
      <ScrollArea className="flex-1">
        {!sessions ? (
          <div className="space-y-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <div
                key={i}
                className="flex min-h-[44px] items-center rounded-lg border px-3 py-3 gap-4 animate-pulse"
              >
                <div className="min-w-0 flex-1 space-y-2">
                  <div className="flex items-center gap-2">
                    <div className="h-3.5 w-32 rounded bg-muted" />
                    <div className="h-3.5 w-12 rounded bg-muted" />
                    <div className="h-3.5 w-14 rounded bg-muted" />
                  </div>
                  <div className="flex items-center gap-3">
                    <div className="h-3 w-20 rounded bg-muted" />
                    <div className="h-3 w-12 rounded bg-muted" />
                    <div className="h-3 w-16 rounded bg-muted" />
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : sessions.length === 0 ? (
          <EmptyState
            icon={Terminal}
            title="No sessions found"
            description="Start a new agent session to run Claude Code or Codex in an isolated worktree."
          />
        ) : (
          <div className="space-y-2">
            {sessions.map((s) => (
              <SessionRow
                key={s.session_id}
                session={s}
                onRowClick={() => router.push(`/cli-sessions/${s.session_id}`)}
                onStop={() => handleStop(s.session_id)}
                onResume={() => {
                  resumeIdRef.current = s.session_id;
                  setResumePrompt("");
                  setResumeOpen(true);
                }}
                onDestroy={() => setConfirmDestroyId(s.session_id)}
                isActive={isSessionActive(s.status)}
                isMobile={isMobile}
              />
            ))}
          </div>
        )}
      </ScrollArea>

      {/* Resume dialog */}
      <Dialog open={resumeOpen} onOpenChange={setResumeOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Resume Session</DialogTitle>
            <DialogDescription>
              Provide a new prompt to continue the session.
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
      <Dialog
        open={confirmDestroyId !== null}
        onOpenChange={(open) => { if (!open) setConfirmDestroyId(null); }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Destroy Session</DialogTitle>
            <DialogDescription>
              This will kill the process and remove the worktree. This action cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDestroyId(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={() => confirmDestroyId && handleDestroy(confirmDestroyId)}
            >
              Destroy
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

// ---- Session row component ----

function SessionRow({
  session: s,
  onRowClick,
  onStop,
  onResume,
  onDestroy,
  isActive,
  isMobile,
}: {
  session: CLISessionResponse;
  onRowClick: () => void;
  onStop: () => void;
  onResume: () => void;
  onDestroy: () => void;
  isActive: boolean;
  isMobile: boolean;
}) {
  return (
    <div
      className="flex min-h-[44px] items-center rounded-lg border transition-colors hover:bg-accent/50"
      data-testid="cli-session-row"
    >
      <button
        type="button"
        className="flex min-w-0 flex-1 items-center gap-4 p-3 text-left"
        onClick={onRowClick}
      >
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex items-center gap-2">
            <span className="truncate text-sm font-medium">
              {s.name || s.session_id.slice(0, 12)}
            </span>
            <Badge variant="secondary" className="shrink-0 text-xs">
              {s.tool}
            </Badge>
            <CLISessionStatusBadge status={s.status} />
          </div>
          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            <span className="font-mono">{s.branch}</span>
            <span>{formatCost(s.total_cost_usd)}</span>
            <span>{formatDuration(s.duration_ms)}</span>
            <span>{new Date(s.created_at * 1000).toLocaleString()}</span>
          </div>
        </div>
      </button>

      {!isMobile && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="mr-3 size-8 shrink-0"
              data-testid="cli-session-row-actions"
            >
              <MoreHorizontal className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {isActive && (
              <DropdownMenuItem onClick={onStop}>
                <Square className="mr-2 size-4" />
                Stop
              </DropdownMenuItem>
            )}
            {(s.status === "stopped" || s.status === "completed") && (
              <DropdownMenuItem onClick={onResume}>
                <Play className="mr-2 size-4" />
                Resume
              </DropdownMenuItem>
            )}
            {!isActive && (
              <DropdownMenuItem
                className="text-destructive focus:text-destructive"
                onClick={onDestroy}
              >
                <Trash2 className="mr-2 size-4" />
                Destroy
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  );
}
