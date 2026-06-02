"use client";

import { useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  ArrowUpRight,
  FileText,
  Library,
  Link2,
  Plus,
  Trash2,
  Upload,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  createArtifact,
  deleteArtifact,
  deleteFile,
  getFile,
  listArtifacts,
  listFiles,
  patchArtifact,
  uploadFile,
} from "@/lib/api";
import type {
  Artifact,
  ArtifactKind,
  ArtifactScope,
  FileMeta,
  FileVisibility,
} from "@/lib/types";
import { cn, formatBytes } from "@/lib/utils";

const KINDS: Array<{ value: ArtifactKind; label: string }> = [
  { value: "file", label: "Files" },
  { value: "prompt", label: "Prompts" },
];

const MAX_UPLOAD_BYTES = 100 * 1024 * 1024; // 100 MB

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

  // ---- Prompts (artifacts) ----
  const showPrompts = kind === "prompt";
  const promptsKey = showPrompts
    ? ["artifacts", scope, projectId, kind]
    : null;
  const { data: artifacts = [], mutate: mutateArtifacts } = useSWR(
    promptsKey,
    () => listArtifacts({ scope, projectId: projectId || undefined, kind })
  );
  const { data: personalArtifacts = [], mutate: mutatePersonal } = useSWR(
    showPrompts && scope === "project" ? ["artifacts", "user", kind] : null,
    () => listArtifacts({ scope: "user", kind })
  );

  const availablePersonal = useMemo(() => {
    const projectNames = new Set(artifacts.map((artifact) => artifact.name));
    return personalArtifacts.filter((artifact) => !projectNames.has(artifact.name));
  }, [artifacts, personalArtifacts]);

  // ---- Files ----
  const showFiles = kind === "file";
  const filesKey = showFiles ? ["files", scope, projectId] : null;
  const { data: files = [], mutate: mutateFiles } = useSWR(filesKey, () =>
    listFiles({
      scope,
      projectId: scope === "project" && projectId ? projectId : undefined,
    })
  );

  // File upload state
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [uploadVisibility, setUploadVisibility] = useState<FileVisibility>("private");
  const [uploading, setUploading] = useState(false);
  const [uploadingName, setUploadingName] = useState<string | null>(null);
  const [uploadingSize, setUploadingSize] = useState<number | null>(null);
  const [isDragging, setIsDragging] = useState(false);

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
        metadata: null,
      });
      setName("");
      setContent("");
      await mutateArtifacts();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleDeleteArtifact(artifact: Artifact) {
    setSaving(true);
    setError(null);
    try {
      await deleteArtifact(artifact.id);
      await mutateArtifacts();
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
      await Promise.all([mutateArtifacts(), mutatePersonal()]);
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleUpload(file: File) {
    setError(null);
    if (file.size > MAX_UPLOAD_BYTES) {
      setError(
        `File is ${formatBytes(file.size)}; the maximum upload size is ${formatBytes(MAX_UPLOAD_BYTES)}.`
      );
      return;
    }
    setUploading(true);
    setUploadingName(file.name);
    setUploadingSize(file.size);
    try {
      await uploadFile({
        file,
        projectId: scope === "project" ? projectId : null,
        visibility: uploadVisibility,
      });
      await mutateFiles();
    } catch (err) {
      setError(String(err));
    } finally {
      setUploading(false);
      setUploadingName(null);
      setUploadingSize(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  }

  async function handleDeleteFile(file: FileMeta) {
    setError(null);
    try {
      await deleteFile(file.id);
      await mutateFiles();
    } catch (err) {
      setError(String(err));
    }
  }

  async function handleOpenFile(file: FileMeta) {
    if (file.visibility === "public" && file.public_url) {
      window.open(file.public_url, "_blank", "noopener,noreferrer");
      return;
    }
    try {
      const fresh = await getFile(file.id);
      const url = fresh.download_url || fresh.public_url;
      if (url) {
        window.open(url, "_blank", "noopener,noreferrer");
      } else {
        setError("No download URL available for this file.");
      }
    } catch (err) {
      setError(String(err));
    }
  }

  async function handleCopyLink(file: FileMeta) {
    setError(null);
    try {
      let url = file.public_url;
      if (!url) {
        const fresh = await getFile(file.id);
        url = fresh.download_url || fresh.public_url;
      }
      if (!url) {
        setError("No shareable link available for this file.");
        return;
      }
      await navigator.clipboard.writeText(url);
    } catch (err) {
      setError(String(err));
    }
  }

  const EmptyIcon = showFiles ? FileText : Library;
  const emptyHeadline = showFiles ? "No files yet" : "No prompts yet";
  const emptyDescription = showFiles
    ? "Upload PDFs, images, specs, or any binary. Public files get a shareable URL; private files are accessible only via signed link."
    : "Save reusable prompts to attach across chats — code review checklists, writing templates, anything you want to reuse.";

  const fileListEmpty = files.length === 0;
  const promptListEmpty = artifacts.length === 0;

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
        {showFiles ? (
          <div className="overflow-hidden rounded-md border bg-card">
            <div className="grid grid-cols-[1fr_90px_110px_96px] border-b bg-muted px-4 py-2 text-xs font-medium text-muted-foreground">
              <span>Name</span>
              <span>Size</span>
              <span>Visibility</span>
              <span className="text-right">Actions</span>
            </div>
            {fileListEmpty ? (
              <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
                <div className="mb-2 flex size-10 items-center justify-center rounded-full border bg-muted text-muted-foreground">
                  <EmptyIcon className="size-5" />
                </div>
                <p className="text-sm font-medium text-foreground">{emptyHeadline}</p>
                <p className="max-w-sm text-xs leading-5 text-muted-foreground">
                  {emptyDescription}
                </p>
              </div>
            ) : (
              files.map((file) => (
                <div
                  key={file.id}
                  className="grid grid-cols-[1fr_90px_110px_96px] items-center gap-3 border-b px-4 py-3 last:border-b-0"
                >
                  <button
                    type="button"
                    onClick={() => handleOpenFile(file)}
                    className="flex min-w-0 items-center gap-3 text-left hover:text-foreground"
                  >
                    <FileText className="size-4 shrink-0 text-muted-foreground" />
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-foreground">
                        {file.name}
                      </div>
                      <div className="truncate text-xs text-muted-foreground">
                        {file.content_type || "application/octet-stream"}
                      </div>
                    </div>
                  </button>
                  <span className="text-xs text-muted-foreground">
                    {formatBytes(file.size_bytes)}
                  </span>
                  <Badge variant="outline" className="w-fit capitalize">
                    {file.visibility}
                  </Badge>
                  <div className="flex justify-end gap-1">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8 text-muted-foreground hover:text-foreground"
                      onClick={() => handleCopyLink(file)}
                      title="Copy link"
                    >
                      <Link2 className="size-4" />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8 text-muted-foreground hover:text-foreground"
                      onClick={() => handleDeleteFile(file)}
                      title="Delete"
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
              ))
            )}
          </div>
        ) : (
          <div className="overflow-hidden rounded-md border bg-card">
            <div className="grid grid-cols-[1fr_110px_48px] border-b bg-muted px-4 py-2 text-xs font-medium text-muted-foreground">
              <span>Name</span>
              <span>Scope</span>
              <span className="text-right">Delete</span>
            </div>
            {promptListEmpty ? (
              <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
                <div className="mb-2 flex size-10 items-center justify-center rounded-full border bg-muted text-muted-foreground">
                  <EmptyIcon className="size-5" />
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
                    <Library className="size-4 shrink-0 text-muted-foreground" />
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
                      className="size-8 text-muted-foreground hover:text-foreground"
                      disabled={saving}
                      onClick={() => handleDeleteArtifact(artifact)}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
              ))
            )}
          </div>
        )}

        <div className="space-y-5">
          {showFiles ? (
            <div
              className={cn(
                "space-y-3 rounded-md border bg-card p-4 transition-colors",
                isDragging && "border-primary bg-accent/40"
              )}
              onDragOver={(event) => {
                event.preventDefault();
                if (!isDragging) setIsDragging(true);
              }}
              onDragLeave={(event) => {
                event.preventDefault();
                setIsDragging(false);
              }}
              onDrop={(event) => {
                event.preventDefault();
                setIsDragging(false);
                const dropped = event.dataTransfer.files?.[0];
                if (dropped && !uploading) {
                  void handleUpload(dropped);
                }
              }}
            >
              <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                <Plus className="size-4" />
                Add file
              </div>

              <div className="space-y-2">
                <div className="text-xs font-medium uppercase text-muted-foreground">
                  Visibility
                </div>
                <div className="flex gap-2">
                  {(["private", "public"] as const).map((value) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => setUploadVisibility(value)}
                      className={cn(
                        "flex-1 rounded-md border px-3 py-1.5 text-xs font-medium capitalize transition-colors",
                        uploadVisibility === value
                          ? "border-primary bg-primary/10 text-foreground"
                          : "border-border text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {value}
                    </button>
                  ))}
                </div>
                <p className="text-xs text-muted-foreground">
                  {uploadVisibility === "public"
                    ? "Anyone with the link can download."
                    : "Accessible only via signed link to project members."}
                </p>
              </div>

              <input
                ref={fileInputRef}
                type="file"
                aria-label="Upload artifact file"
                className="hidden"
                onChange={(event) => {
                  const selected = event.target.files?.[0];
                  if (selected) {
                    void handleUpload(selected);
                  }
                }}
              />

              <Button
                type="button"
                className="w-full"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                <Upload className="mr-2 size-4" />
                {uploading ? "Uploading…" : "Upload file"}
              </Button>

              <p className="text-center text-xs text-muted-foreground">
                or drop a file anywhere on this card (max {formatBytes(MAX_UPLOAD_BYTES)})
              </p>

              {uploading && uploadingName && (
                <div className="rounded-md border bg-muted/40 px-3 py-2 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-foreground">
                      {uploadingName}
                    </span>
                    {uploadingSize !== null && (
                      <span className="text-muted-foreground">
                        {formatBytes(uploadingSize)}
                      </span>
                    )}
                  </div>
                  <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-muted">
                    <div className="h-full w-1/2 animate-pulse rounded-full bg-primary" />
                  </div>
                </div>
              )}

              {error && <p className="text-sm text-destructive">{error}</p>}
            </div>
          ) : (
            <div className="space-y-3 rounded-md border bg-card p-4">
              <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                <Plus className="size-4" />
                Add prompt
              </div>
              <Input
                placeholder="PR review prompt"
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
              <Textarea
                className="min-h-40"
                placeholder="Write reusable prompt"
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
          )}

          {showPrompts && scope === "project" && availablePersonal.length > 0 && (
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
                    Promote <ArrowUpRight className="size-3" />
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
