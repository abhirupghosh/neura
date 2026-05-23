"use client";

import { useEffect, useMemo, useState } from "react";
import { X, ExternalLink, ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  getLinearIssue,
  getLinearLabels,
  getLinearUsers,
  getLinearWorkflowStates,
  updateLinearIssue,
} from "@/lib/api";
import type {
  LinearIssue,
  LinearLabel,
  LinearUser,
  LinearWorkflowState,
} from "@/lib/types";
import { IssuePriorityIcon } from "./issue-priority-icon";

interface IssueDetailPanelProps {
  issue: LinearIssue;
  projectId: string;
  onClose: () => void;
  onUpdate?: () => void;
}

export function IssueDetailPanel({
  issue,
  projectId,
  onClose,
  onUpdate,
}: IssueDetailPanelProps) {
  const [issueData, setIssueData] = useState<LinearIssue>(issue);
  const [title, setTitle] = useState(issue.title);
  const [description, setDescription] = useState(issue.description || "");
  const [stateId, setStateId] = useState(issue.state_id || "");
  const [assigneeId, setAssigneeId] = useState(issue.assignee_id || "");
  const [priority, setPriority] = useState(issue.priority || 0);
  const [selectedLabelIds, setSelectedLabelIds] = useState<string[]>([]);
  const [states, setStates] = useState<LinearWorkflowState[]>([]);
  const [users, setUsers] = useState<LinearUser[]>([]);
  const [labels, setLabels] = useState<LinearLabel[]>([]);
  const [loadingMetadata, setLoadingMetadata] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const isMobile = useIsMobile();

  useEffect(() => {
    setLoadingMetadata(true);
    Promise.all([
      getLinearIssue(issue.id).catch(() => issue),
      issue.team_id ? getLinearWorkflowStates(issue.team_id).catch(() => []) : Promise.resolve([]),
      issue.team_id ? getLinearUsers(issue.team_id).catch(() => []) : Promise.resolve([]),
      issue.team_id ? getLinearLabels(issue.team_id).catch(() => []) : Promise.resolve([]),
    ])
      .then(([freshIssue, workflowStates, assignableUsers, availableLabels]) => {
        setIssueData(freshIssue);
        setTitle(freshIssue.title);
        setDescription(freshIssue.description || "");
        setStateId(freshIssue.state_id || "");
        setAssigneeId(freshIssue.assignee_id || "");
        setPriority(freshIssue.priority || 0);
        setStates(workflowStates);
        setUsers(assignableUsers);
        setLabels(availableLabels);
        try {
          const parsedLabels = freshIssue.labels_json
            ? (JSON.parse(freshIssue.labels_json) as { id: string }[])
            : [];
          setSelectedLabelIds(parsedLabels.map((label) => label.id));
        } catch {
          setSelectedLabelIds([]);
        }
      })
      .finally(() => setLoadingMetadata(false));
  }, [issue, issue.id, issue.team_id, projectId]);

  const issueLabels = useMemo(() => {
    if (!issueData.labels_json) return [];
    try {
      return JSON.parse(issueData.labels_json) as {
        id: string;
        name: string;
        color: string;
      }[];
    } catch {
      return [];
    }
  }, [issueData.labels_json]);

  const toggleLabel = (labelId: string) => {
    setSelectedLabelIds((current) =>
      current.includes(labelId)
        ? current.filter((id) => id !== labelId)
        : [...current, labelId]
    );
  };

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const currentLabelIds = issueLabels.map((label) => label.id);
      const updatePayload: Record<string, unknown> = {};

      if (title !== issueData.title) {
        updatePayload.title = title;
      }
      if (description !== (issueData.description || "")) {
        updatePayload.description = description;
      }
      if (stateId !== issueData.state_id && stateId) {
        updatePayload.state_id = stateId;
      }
      if (assigneeId !== issueData.assignee_id) {
        updatePayload.assignee_id = assigneeId || null;
      }
      if (priority !== issueData.priority) {
        updatePayload.priority = priority;
      }
      if (JSON.stringify(selectedLabelIds) !== JSON.stringify(currentLabelIds)) {
        updatePayload.label_ids = selectedLabelIds;
      }

      if (Object.keys(updatePayload).length === 0) {
        setSaving(false);
        return;
      }

      await updateLinearIssue(issueData.id, updatePayload as Partial<LinearIssue>);
      const refreshed = await getLinearIssue(issueData.id);
      setIssueData(refreshed);
      setTitle(refreshed.title);
      setDescription(refreshed.description || "");
      setStateId(refreshed.state_id || "");
      setAssigneeId(refreshed.assignee_id || "");
      setPriority(refreshed.priority || 0);
      try {
        const parsedLabels = refreshed.labels_json
          ? (JSON.parse(refreshed.labels_json) as { id: string }[])
          : [];
        setSelectedLabelIds(parsedLabels.map((label) => label.id));
      } catch {
        setSelectedLabelIds([]);
      }
      onUpdate?.();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Failed to save changes");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className={
        isMobile
          ? "fixed inset-0 z-50 flex"
          : "fixed inset-y-0 right-0 z-50 flex"
      }
      data-testid="issue-detail-panel"
      data-mobile={isMobile ? "true" : "false"}
    >
      {/* Backdrop — desktop only. On mobile the sheet covers the full
          viewport so a backdrop would be invisible anyway. */}
      {!isMobile && (
        <div
          className="flex-1 bg-black/20"
          onClick={onClose}
          data-testid="issue-detail-backdrop"
        />
      )}

      {/* Panel: full-screen sheet on mobile, fixed-width side panel on desktop */}
      <div
        className={
          isMobile
            ? "flex h-full w-full flex-col bg-background overflow-y-auto"
            : "w-[480px] bg-background border-l shadow-xl overflow-y-auto"
        }
        data-testid="issue-detail-content"
      >
        <div className="flex items-center justify-between border-b px-4 py-3 sticky top-0 bg-background z-10">
          <div className="flex items-center gap-2 min-w-0">
            {isMobile && (
              <button
                type="button"
                onClick={onClose}
                aria-label="Back"
                data-testid="issue-detail-back"
                className="-ml-2 flex h-11 w-11 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <ArrowLeft className="h-5 w-5" />
              </button>
            )}
            <span className="text-sm text-muted-foreground truncate">
              {issueData.identifier}
            </span>
          </div>
          <div className="flex items-center gap-2">
            {issueData.url && (
              <a
                href={issueData.url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="Open in Linear"
                className="flex h-11 w-11 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <ExternalLink className="h-4 w-4" />
              </a>
            )}
            {!isMobile && (
              <button
                onClick={onClose}
                aria-label="Close"
                className="flex h-9 w-9 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>

        <div className="p-4 space-y-4">
          {/* Title */}
          <div>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full text-lg font-semibold bg-transparent border-none focus:outline-none focus:ring-0"
            />
          </div>

          {/* Meta */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-2">
              <label className="block text-sm font-medium">Status</label>
              <select
                value={stateId}
                onChange={(e) => setStateId(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                disabled={saving || loadingMetadata}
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
              <label className="block text-sm font-medium">Assignee</label>
              <select
                value={assigneeId}
                onChange={(e) => setAssigneeId(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                disabled={saving || loadingMetadata}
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
              <label className="block text-sm font-medium">Priority</label>
              <select
                value={priority}
                onChange={(e) => setPriority(Number(e.target.value))}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                disabled={saving || loadingMetadata}
              >
                <option value={0}>No priority</option>
                <option value={1}>Urgent</option>
                <option value={2}>High</option>
                <option value={3}>Medium</option>
                <option value={4}>Low</option>
              </select>
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <IssuePriorityIcon priority={priority} />
                Current priority
              </div>
            </div>

            <div className="space-y-2">
              <label className="block text-sm font-medium">Updated</label>
              <div className="rounded-md border px-3 py-2 text-sm text-muted-foreground">
                {issueData.updated_at
                  ? new Date(issueData.updated_at).toLocaleString()
                  : "Unknown"}
              </div>
            </div>
          </div>

          {/* Labels */}
          <div className="space-y-2">
            <label className="block text-sm font-medium">Labels</label>
            {labels.length > 0 ? (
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
            ) : issueLabels.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {issueLabels.map((label) => (
                  <span
                    key={label.id}
                    className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
                    style={{
                      backgroundColor: label.color ? `${label.color}20` : undefined,
                      color: label.color || undefined,
                    }}
                  >
                    {label.name}
                  </span>
                ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">No labels on this issue.</p>
            )}
          </div>

          {/* Description */}
          <div>
            <label className="block text-sm font-medium mb-1">
              Description
            </label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={8}
              className="w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>

          {/* Actions */}
          <div className="space-y-2">
            <div className="flex gap-2">
              <Button
                onClick={handleSave}
                disabled={saving}
                size="sm"
              >
                {saving ? "Saving..." : "Save Changes"}
              </Button>
              {issueData.url && (
                <Button variant="outline" size="sm" asChild>
                  <a href={issueData.url} target="_blank" rel="noopener noreferrer">
                    Open in Linear
                  </a>
                </Button>
              )}
            </div>
            {saveError && (
              <p className="text-sm text-red-600">{saveError}</p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
