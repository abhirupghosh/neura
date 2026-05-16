"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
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
  createLinearIssue,
  getLinearLabels,
  getLinearUsers,
  getLinearWorkflowStates,
  getProject,
} from "@/lib/api";
import type {
  LinearIssue,
  LinearLabel,
  LinearUser,
  LinearWorkflowState,
  Project,
} from "@/lib/types";

const PRIORITY_OPTIONS = [
  { value: 0, label: "No priority" },
  { value: 1, label: "Urgent" },
  { value: 2, label: "High" },
  { value: 3, label: "Medium" },
  { value: 4, label: "Low" },
];

interface CreateIssueDialogProps {
  projectId: string;
  onCreated?: (issue: LinearIssue) => void;
  triggerLabel?: string;
}

export function CreateIssueDialog({
  projectId,
  onCreated,
  triggerLabel = "New issue",
}: CreateIssueDialogProps) {
  const [open, setOpen] = useState(false);
  const [project, setProject] = useState<Project | null>(null);
  const [states, setStates] = useState<LinearWorkflowState[]>([]);
  const [users, setUsers] = useState<LinearUser[]>([]);
  const [labels, setLabels] = useState<LinearLabel[]>([]);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [stateId, setStateId] = useState("");
  const [assigneeId, setAssigneeId] = useState("");
  const [priority, setPriority] = useState(0);
  const [selectedLabelIds, setSelectedLabelIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [metadataLoading, setMetadataLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;

    setMetadataLoading(true);
    setProject(null);
    setStates([]);
    setUsers([]);
    setLabels([]);
    getProject(projectId)
      .then(async (currentProject) => {
        setProject(currentProject);
        if (!currentProject.linear_team_id) return;

        const [workflowStates, assignableUsers, issueLabels] = await Promise.all([
          getLinearWorkflowStates(currentProject.linear_team_id).catch(() => []),
          getLinearUsers(currentProject.linear_team_id).catch(() => []),
          getLinearLabels(currentProject.linear_team_id).catch(() => []),
        ]);
        setStates(workflowStates);
        setUsers(assignableUsers);
        setLabels(issueLabels);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load issue metadata");
      })
      .finally(() => setMetadataLoading(false));
  }, [open, projectId]);

  const defaultStateId = useMemo(() => {
    const preferred =
      states.find((state) => state.type === "unstarted") ?? states[0] ?? null;
    return preferred?.id ?? "";
  }, [states]);

  useEffect(() => {
    if (!stateId && defaultStateId) {
      setStateId(defaultStateId);
    }
  }, [defaultStateId, stateId]);

  const resetForm = () => {
    setTitle("");
    setDescription("");
    setStateId("");
    setAssigneeId("");
    setPriority(0);
    setSelectedLabelIds([]);
    setError("");
  };

  const toggleLabel = (labelId: string) => {
    setSelectedLabelIds((current) =>
      current.includes(labelId)
        ? current.filter((id) => id !== labelId)
        : [...current, labelId]
    );
  };

  const handleSubmit = async () => {
    if (!project?.linear_team_id || !title.trim()) return;

    setLoading(true);
    setError("");
    try {
      const issue = await createLinearIssue({
        title: title.trim(),
        description: description.trim(),
        team_id: project.linear_team_id,
        state_id: stateId || defaultStateId,
        assignee_id: assigneeId || undefined,
        priority,
        project_id: project.linear_project_id || undefined,
        label_ids: selectedLabelIds,
      });
      onCreated?.(issue);
      setOpen(false);
      resetForm();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create issue");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        setOpen(nextOpen);
        if (!nextOpen) resetForm();
      }}
    >
      <DialogTrigger asChild>
        <Button size="sm">
          <Plus className="mr-2 h-4 w-4" />
          {triggerLabel}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-md:!fixed max-md:!inset-0 max-md:!top-0 max-md:!left-0 max-md:!translate-x-0 max-md:!translate-y-0 max-md:!h-[100dvh] max-md:!max-h-[100dvh] max-md:!w-screen max-md:!max-w-none max-md:!rounded-none max-md:!border-0 max-md:overflow-y-auto sm:max-w-2xl"
        data-testid="create-issue-dialog"
      >
        <DialogHeader>
          <DialogTitle>Create issue</DialogTitle>
          <DialogDescription>
            Create a new issue in Neura and sync it to Linear.
          </DialogDescription>
        </DialogHeader>

        {metadataLoading ? (
          <div className="flex items-center gap-2 rounded-md border p-3 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading Linear issue metadata…
          </div>
        ) : project && !project.linear_team_id ? (
          <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            Bind this Neura project to a Linear team before creating issues.
          </div>
        ) : (
          <div className="space-y-4">
            <div className="space-y-2">
              <label className="text-sm font-medium">Title</label>
              <Input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Short issue title"
                disabled={loading}
              />
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium">Description</label>
              <Textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Describe the issue"
                rows={5}
                disabled={loading}
              />
            </div>

            <div className="grid gap-4 md:grid-cols-3">
              <div className="space-y-2">
                <label className="text-sm font-medium">Status</label>
                <select
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                  value={stateId}
                  onChange={(e) => setStateId(e.target.value)}
                  disabled={loading}
                >
                  <option value="">Select a status</option>
                  {states.map((state) => (
                    <option key={state.id} value={state.id}>
                      {state.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-2">
                <label className="text-sm font-medium">Assignee</label>
                <select
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                  value={assigneeId}
                  onChange={(e) => setAssigneeId(e.target.value)}
                  disabled={loading}
                >
                  <option value="">Unassigned</option>
                  {users.map((user) => (
                    <option key={user.id} value={user.id}>
                      {user.display_name || user.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-2">
                <label className="text-sm font-medium">Priority</label>
                <select
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                  value={priority}
                  onChange={(e) => setPriority(Number(e.target.value))}
                  disabled={loading}
                >
                  {PRIORITY_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium">Labels</label>
              {labels.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No labels available for this Linear team.
                </p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {labels.map((label) => {
                    const selected = selectedLabelIds.includes(label.id);
                    return (
                      <button
                        key={label.id}
                        type="button"
                        onClick={() => toggleLabel(label.id)}
                        className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                          selected ? "border-primary bg-primary/10" : "border-border"
                        }`}
                        style={{
                          borderColor: selected ? label.color || undefined : undefined,
                          color: label.color || undefined,
                        }}
                      >
                        {label.name}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        {error && <p className="text-sm text-red-600">{error}</p>}

        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)} disabled={loading}>
            Cancel
          </Button>
          <Button
            onClick={handleSubmit}
            disabled={loading || !project?.linear_team_id || !title.trim()}
          >
            {loading ? "Creating…" : "Create issue"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
