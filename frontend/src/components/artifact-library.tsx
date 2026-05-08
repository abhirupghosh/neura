"use client";

import { useMemo, useState } from "react";
import useSWR from "swr";
import { ArrowUpRight, FileText, Library, Plus, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  createArtifact,
  deleteArtifact,
  listArtifacts,
  patchArtifact,
} from "@/lib/api";
import type { Artifact, ArtifactKind, ArtifactScope } from "@/lib/types";
import { cn } from "@/lib/utils";

const KINDS: Array<{ value: ArtifactKind; label: string }> = [
  { value: "file", label: "Files" },
  { value: "prompt", label: "Prompts" },
];

export function ArtifactLibrary({
  scope,
  projectId = null,
}: {
  scope: ArtifactScope;
  projectId?: string | null;
}) {
  const [kind, setKind] = useState<ArtifactKind>("file");
  const [name, setName] = useState("");
  const [content, setContent] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const artifactsKey = ["artifacts", scope, projectId, kind];
  const { data: artifacts = [], mutate } = useSWR(artifactsKey, () =>
    listArtifacts({ scope, projectId: projectId || undefined, kind })
  );
  const { data: personalArtifacts = [], mutate: mutatePersonal } = useSWR(
    scope === "project" ? ["artifacts", "user", kind] : null,
    () => listArtifacts({ scope: "user", kind })
  );

  const availablePersonal = useMemo(() => {
    const projectNames = new Set(artifacts.map((artifact) => artifact.name));
    return personalArtifacts.filter((artifact) => !projectNames.has(artifact.name));
  }, [artifacts, personalArtifacts]);

  async function handleCreate() {
    if (!name.trim() || !content.trim()) return;
    setSaving(true);
    setError(null);
    try {
      await createArtifact({
        scope,
        project_id: scope === "project" ? projectId : null,
        kind,
        name: name.trim(),
        content,
        metadata:
          kind === "file"
            ? { size_bytes: new TextEncoder().encode(content).length }
            : null,
      });
      setName("");
      setContent("");
      await mutate();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(artifact: Artifact) {
    setSaving(true);
    setError(null);
    try {
      await deleteArtifact(artifact.id);
      await mutate();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  async function promote(artifact: Artifact) {
    if (!projectId) return;
    setSaving(true);
    setError(null);
    try {
      await patchArtifact(artifact.id, { scope: "project", project_id: projectId });
      await mutate();
      await mutatePersonal();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  const EmptyIcon = kind === "file" ? FileText : Library;
  const emptyHeadline = kind === "file" ? "No files yet" : "No prompts yet";
  const emptyDescription =
    kind === "file"
      ? "Drop reusable text snippets, specs, or notes here. They'll be available to attach in any chat."
      : "Save reusable prompts to attach across chats — code review checklists, writing templates, anything you want to reuse.";

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold text-foreground">Library</h1>
        <p className="text-sm text-muted-foreground">
          {scope === "project"
            ? "Shared files and prompts available to project members."
            : "Personal files and prompts available across your chats."}
        </p>
      </div>

      <div className="flex gap-1 border-b">
        {KINDS.map((entry) => (
          <button
            key={entry.value}
            type="button"
            className={cn(
              "border-b-2 px-4 py-2 text-sm font-medium transition-colors",
              kind === entry.value
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            )}
            onClick={() => setKind(entry.value)}
          >
            {entry.label}
          </button>
        ))}
      </div>

      <div className="grid gap-5 xl:grid-cols-[1fr_360px]">
        <div className="overflow-hidden rounded-md border bg-card">
          <div className="grid grid-cols-[1fr_110px_48px] border-b bg-muted px-4 py-2 text-xs font-medium text-muted-foreground">
            <span>Name</span>
            <span>Scope</span>
            <span className="text-right">Delete</span>
          </div>
          {artifacts.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
              <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-full border bg-muted text-muted-foreground">
                <EmptyIcon className="h-5 w-5" />
              </div>
              <p className="text-sm font-medium text-foreground">{emptyHeadline}</p>
              <p className="max-w-sm text-xs leading-5 text-muted-foreground">
                {emptyDescription}
              </p>
            </div>
          ) : (
            artifacts.map((artifact) => (
              <div
                key={artifact.id}
                className="grid grid-cols-[1fr_110px_48px] items-center gap-3 border-b px-4 py-3 last:border-b-0"
              >
                <div className="flex min-w-0 items-center gap-3">
                  {artifact.kind === "file" ? (
                    <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                  ) : (
                    <Library className="h-4 w-4 shrink-0 text-muted-foreground" />
                  )}
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium text-foreground">
                      {artifact.name}
                    </div>
                    <div className="truncate text-xs text-muted-foreground">
                      {artifact.content.slice(0, 100)}
                    </div>
                  </div>
                </div>
                <Badge variant="outline" className="w-fit capitalize">
                  {artifact.scope}
                </Badge>
                <div className="flex justify-end">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 text-muted-foreground hover:text-foreground"
                    disabled={saving}
                    onClick={() => handleDelete(artifact)}
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
              </div>
            ))
          )}
        </div>

        <div className="space-y-5">
          <div className="space-y-3 rounded-md border bg-card p-4">
            <div className="flex items-center gap-2 text-sm font-medium text-foreground">
              <Plus className="h-4 w-4" />
              Add {kind}
            </div>
            <Input
              placeholder={kind === "file" ? "spec.md" : "PR review prompt"}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
            <Textarea
              className="min-h-40"
              placeholder={kind === "file" ? "Paste file text" : "Write reusable prompt"}
              value={content}
              onChange={(event) => setContent(event.target.value)}
            />
            <Button
              type="button"
              className="w-full"
              disabled={saving || !name.trim() || !content.trim()}
              onClick={handleCreate}
            >
              Save
            </Button>
            {error && <p className="text-sm text-destructive">{error}</p>}
          </div>

          {scope === "project" && availablePersonal.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs font-medium uppercase text-muted-foreground">
                Personal {kind}s
              </div>
              {availablePersonal.map((artifact) => (
                <button
                  key={artifact.id}
                  type="button"
                  className="flex w-full items-center justify-between gap-3 rounded-md border bg-card px-3 py-2 text-left text-sm hover:bg-accent hover:text-accent-foreground"
                  onClick={() => promote(artifact)}
                >
                  <span className="min-w-0 truncate">{artifact.name}</span>
                  <span className="flex items-center gap-1 text-xs text-primary">
                    Promote <ArrowUpRight className="h-3 w-3" />
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
