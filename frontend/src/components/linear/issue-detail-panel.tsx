"use client";

import { useState } from "react";
import { X, ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { updateLinearIssue } from "@/lib/api";
import type { LinearIssue } from "@/lib/types";
import { IssuePriorityIcon } from "./issue-priority-icon";

interface IssueDetailPanelProps {
  issue: LinearIssue;
  onClose: () => void;
  onUpdate?: () => void;
}

export function IssueDetailPanel({
  issue,
  onClose,
  onUpdate,
}: IssueDetailPanelProps) {
  const [title, setTitle] = useState(issue.title);
  const [description, setDescription] = useState(issue.description || "");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      await updateLinearIssue(issue.id, {
        title,
        description,
      } as Partial<LinearIssue>);
      onUpdate?.();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Failed to save changes");
    } finally {
      setSaving(false);
    }
  };

  const labels = (() => {
    if (!issue.labels_json) return [];
    try {
      return JSON.parse(issue.labels_json) as { id: string; name: string; color: string }[];
    } catch {
      return [];
    }
  })();

  return (
    <div className="fixed inset-y-0 right-0 z-50 flex">
      {/* Backdrop */}
      <div
        className="flex-1 bg-black/20"
        onClick={onClose}
      />

      {/* Panel */}
      <div className="w-[480px] bg-background border-l shadow-xl overflow-y-auto">
        <div className="flex items-center justify-between border-b px-4 py-3">
          <span className="text-sm text-muted-foreground">
            {issue.identifier}
          </span>
          <div className="flex items-center gap-2">
            {issue.url && (
              <a
                href={issue.url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-muted-foreground hover:text-foreground"
              >
                <ExternalLink className="h-4 w-4" />
              </a>
            )}
            <button
              onClick={onClose}
              className="text-muted-foreground hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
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
          <div className="flex flex-wrap gap-3 text-sm">
            <div className="flex items-center gap-1.5">
              <span className="text-muted-foreground">Status:</span>
              <span className="inline-flex items-center rounded-full px-2 py-0.5 text-xs bg-muted">
                {issue.state_name || "Unknown"}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-muted-foreground">Priority:</span>
              <IssuePriorityIcon priority={issue.priority} />
            </div>
            {issue.assignee_name && (
              <div className="flex items-center gap-1.5">
                <span className="text-muted-foreground">Assignee:</span>
                <span>{issue.assignee_name}</span>
              </div>
            )}
          </div>

          {/* Labels */}
          {labels.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {labels.map(
                (label) => (
                  <span
                    key={label.id}
                    className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
                    style={{
                      backgroundColor: label.color
                        ? `${label.color}20`
                        : undefined,
                      color: label.color || undefined,
                    }}
                  >
                    {label.name}
                  </span>
                )
              )}
            </div>
          )}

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
              {issue.url && (
                <Button variant="outline" size="sm" asChild>
                  <a href={issue.url} target="_blank" rel="noopener noreferrer">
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
