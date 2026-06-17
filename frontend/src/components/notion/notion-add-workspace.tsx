"use client";

import { useState } from "react";

import { Loader2Icon, PlusIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { addIntegration, type AddIntegrationInput } from "@/lib/api";
import type { ProjectIntegration } from "@/lib/types";

interface NotionAddWorkspaceProps {
  projectId: string;
  onAdded: (integration: ProjectIntegration) => void;
}

export function NotionAddWorkspace({ projectId, onAdded }: NotionAddWorkspaceProps) {
  const [expanded, setExpanded] = useState(false);
  const [workspaceId, setWorkspaceId] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
  const [token, setToken] = useState("");
  const [label, setLabel] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reset = () => {
    setWorkspaceId("");
    setWorkspaceName("");
    setToken("");
    setLabel("");
    setError(null);
  };

  const canSubmit = workspaceId.trim().length > 0 && token.trim().length > 0;

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setSaving(true);
    setError(null);
    try {
      const payload: AddIntegrationInput = {
        type: "notion",
        workspace_id: workspaceId.trim(),
        workspace_name: workspaceName.trim() || undefined,
        notion_token: token.trim(),
        label: label.trim() || undefined,
      };
      const created = await addIntegration(projectId, payload);
      onAdded(created);
      reset();
      setExpanded(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add workspace");
    } finally {
      setSaving(false);
    }
  };

  if (!expanded) {
    return (
      <Button variant="outline" size="sm" onClick={() => setExpanded(true)}>
        <PlusIcon />
        Add Notion workspace
      </Button>
    );
  }

  return (
    <div className="space-y-3 rounded-md border border-dashed p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">
            Workspace ID
          </label>
          <Input
            value={workspaceId}
            onChange={(e) => setWorkspaceId(e.target.value)}
            placeholder="e.g. 1a2b3c…"
          />
        </div>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">
            Display name (optional)
          </label>
          <Input
            value={workspaceName}
            onChange={(e) => setWorkspaceName(e.target.value)}
            placeholder="e.g. Customer Ops"
          />
        </div>
      </div>
      <div className="space-y-1">
        <label className="text-xs font-medium text-muted-foreground">
          Integration token
        </label>
        <Input
          type="password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          placeholder="secret_…"
          autoComplete="off"
        />
        <p className="text-[11px] text-muted-foreground">
          Stored encrypted server-side and never shown again.
        </p>
      </div>
      <div className="space-y-1">
        <label className="text-xs font-medium text-muted-foreground">
          Label (optional)
        </label>
        <Input
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          placeholder="How this workspace shows in lists"
        />
      </div>

      {error && (
        <p className="text-xs text-surface-error-foreground" role="alert">
          {error}
        </p>
      )}

      <div className="flex justify-end gap-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            reset();
            setExpanded(false);
          }}
        >
          Cancel
        </Button>
        <Button size="sm" onClick={handleSubmit} disabled={!canSubmit || saving}>
          {saving && <Loader2Icon className="animate-spin" />}
          Add workspace
        </Button>
      </div>
    </div>
  );
}
