"use client";

import { useMemo, useReducer, useRef, useState } from "react";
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
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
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

// ---------------------------------------------------------------------------
// Upload progress state machine
// ---------------------------------------------------------------------------

type UploadState =
  | { uploading: false; name: null; size: null }
  | { uploading: true; name: string; size: number };

type UploadAction =
  | { type: "start"; name: string; size: number }
  | { type: "finish" };

function uploadReducer(_state: UploadState, action: UploadAction): UploadState {
  switch (action.type) {
    case "start":
      return { uploading: true, name: action.name, size: action.size };
    case "finish":
      return { uploading: false, name: null, size: null };
  }
}

const UPLOAD_IDLE: UploadState = { uploading: false, name: null, size: null };

// ---------------------------------------------------------------------------
// Extracted child components
// ---------------------------------------------------------------------------

function FileRow({
  file,
  onOpen,
  onCopyLink,
  onDelete,
}: {
  file: FileMeta;
  onOpen: (file: FileMeta) => void;
  onCopyLink: (file: FileMeta) => void;
  onDelete: (file: FileMeta) => void;
}) {
  return (
    <div className="grid min-w-[36rem] grid-cols-[1fr_90px_110px_96px] items-center gap-3 border-b px-4 py-3 last:border-b-0">
      <button
        type="button"
        onClick={() => onOpen(file)}
        className="flex min-w-0 items-center gap-3 text-left hover:text-foreground"
      >
        <FileText className="size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0">
          <div className="truncate text-sm font-medium text-foreground">{file.name}</div>
          <div className="truncate text-xs text-muted-foreground">
            {file.content_type || "application/octet-stream"}
          </div>
        </div>
      </button>
      <span className="text-xs text-muted-foreground">{formatBytes(file.size_bytes)}</span>
      <Badge variant="outline" className="w-fit">
        <span className="capitalize">{file.visibility}</span>
      </Badge>
      <div className="flex justify-end gap-1">
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="group/file"
          onClick={() => onCopyLink(file)}
          title="Copy link"
          aria-label={`Copy link for ${file.name}`}
        >
          <Link2 className="size-4 text-muted-foreground group-hover/file:text-foreground" />
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="group/file"
          onClick={() => onDelete(file)}
          title="Delete"
          aria-label={`Delete ${file.name}`}
        >
          <Trash2 className="size-4 text-muted-foreground group-hover/file:text-foreground" />
        </Button>
      </div>
    </div>
  );
}

function ArtifactRow({
  artifact,
  saving,
  onDelete,
}: {
  artifact: Artifact;
  saving: boolean;
  onDelete: (artifact: Artifact) => void;
}) {
  return (
    <div className="grid min-w-[28rem] grid-cols-[1fr_110px_48px] items-center gap-3 border-b px-4 py-3 last:border-b-0">
      <div className="flex min-w-0 items-center gap-3">
        <Library className="size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0">
          <div className="truncate text-sm font-medium text-foreground">{artifact.name}</div>
          <div className="truncate text-xs text-muted-foreground">
            {artifact.content.slice(0, 100)}
          </div>
        </div>
      </div>
      <Badge variant="outline" className="w-fit">
        <span className="capitalize">{artifact.scope}</span>
      </Badge>
      <div className="flex justify-end">
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="group/artifact"
          disabled={saving}
          aria-label={`Delete ${artifact.name}`}
          onClick={() => onDelete(artifact)}
        >
          <Trash2 className="size-4 text-muted-foreground group-hover/artifact:text-foreground" />
        </Button>
      </div>
    </div>
  );
}

function UploadPanel({
  uploadState,
  uploadVisibility,
  isDragging,
  error,
  fileInputRef,
  onVisibilityChange,
  onUpload,
  onDraggingChange,
  layout = "card",
}: {
  uploadState: UploadState;
  uploadVisibility: FileVisibility;
  isDragging: boolean;
  error: string | null;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  onVisibilityChange: (v: FileVisibility) => void;
  onUpload: (file: File) => void;
  onDraggingChange: (dragging: boolean) => void;
  layout?: "card" | "bar";
}) {
  if (layout === "bar") {
    return (
      <div
        className={cn(
          "flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card px-4 py-3 transition-colors",
          isDragging && "border-primary bg-accent/40",
        )}
        onDragOver={(event) => {
          event.preventDefault();
          if (!isDragging) onDraggingChange(true);
        }}
        onDragLeave={(event) => {
          event.preventDefault();
          onDraggingChange(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          onDraggingChange(false);
          const dropped = event.dataTransfer.files?.[0];
          if (dropped && !uploadState.uploading) onUpload(dropped);
        }}
      >
        <div className="min-w-0">
          <div className="text-sm font-medium text-foreground">Add file</div>
          <p className="text-xs text-muted-foreground">
            {uploadVisibility === "public"
              ? "Anyone with the link can download."
              : "Accessible only via signed link."}{" "}
            Drop a file here, max {formatBytes(MAX_UPLOAD_BYTES)}.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div role="group" aria-label="Visibility" className="inline-flex h-8 items-center rounded-md border p-0.5">
            {(["private", "public"] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={uploadVisibility === value}
                onClick={() => onVisibilityChange(value)}
                className={cn(
                  "h-full rounded px-3 text-sm font-medium capitalize",
                  uploadVisibility === value
                    ? "bg-button-cta-bg text-button-cta-fg"
                    : "text-muted-foreground hover:bg-accent hover:text-foreground",
                )}
              >
                {value}
              </button>
            ))}
          </div>
          <input
            ref={fileInputRef}
            type="file"
            aria-label="Upload artifact file"
            className="hidden"
            onChange={(event) => {
              const selected = event.target.files?.[0];
              if (selected) onUpload(selected);
            }}
          />
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={uploadState.uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="mr-2 size-4" />
            {uploadState.uploading ? "Uploading…" : "Upload file"}
          </Button>
        </div>
        {error ? <p className="w-full text-sm text-destructive">{error}</p> : null}
      </div>
    );
  }
  return (
    <div
      className={cn(
        "space-y-3 rounded-md border bg-card p-4 transition-colors",
        isDragging && "border-primary bg-accent/40"
      )}
      onDragOver={(event) => {
        event.preventDefault();
        if (!isDragging) onDraggingChange(true);
      }}
      onDragLeave={(event) => {
        event.preventDefault();
        onDraggingChange(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        onDraggingChange(false);
        const dropped = event.dataTransfer.files?.[0];
        if (dropped && !uploadState.uploading) {
          onUpload(dropped);
        }
      }}
    >
      <div className="flex items-center gap-2 text-sm font-medium text-foreground">
        <Plus className="size-4" />
        Add file
      </div>

      <div className="space-y-2">
        <div className="text-xs font-medium uppercase text-muted-foreground">Visibility</div>
        <div role="group" aria-label="Visibility" className="inline-flex h-8 items-center rounded-md border p-0.5">
          {(["private", "public"] as const).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={uploadVisibility === value}
              onClick={() => onVisibilityChange(value)}
              className={cn(
                "h-full rounded px-3 text-sm font-medium capitalize",
                uploadVisibility === value
                  ? "bg-button-cta-bg text-button-cta-fg"
                  : "text-muted-foreground hover:bg-accent hover:text-foreground",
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
            onUpload(selected);
          }
        }}
      />

      <Button
        type="button"
        variant="outline"
        className="w-full"
        disabled={uploadState.uploading}
        onClick={() => fileInputRef.current?.click()}
      >
        <Upload className="mr-2 size-4" />
        {uploadState.uploading ? "Uploading…" : "Upload file"}
      </Button>

      <p className="text-center text-xs text-muted-foreground">
        or drop a file anywhere on this card (max {formatBytes(MAX_UPLOAD_BYTES)})
      </p>

      {uploadState.uploading && uploadState.name && (
        <div className="rounded-md border bg-muted/40 px-3 py-2 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate font-medium text-foreground">{uploadState.name}</span>
            <span className="text-muted-foreground">{formatBytes(uploadState.size)}</span>
          </div>
          <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-muted">
            <div className="h-full w-1/2 animate-pulse rounded-full bg-primary" />
          </div>
        </div>
      )}

      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  );
}

function PromptFormPanel({
  name,
  content,
  saving,
  error,
  onNameChange,
  onContentChange,
  onSave,
}: {
  name: string;
  content: string;
  saving: boolean;
  error: string | null;
  onNameChange: (v: string) => void;
  onContentChange: (v: string) => void;
  onSave: () => void;
}) {
  return (
    <div className="space-y-3 rounded-md border bg-card p-4">
      <div className="flex items-center gap-2 text-sm font-medium text-foreground">
        <Plus className="size-4" />
        Add prompt
      </div>
      <Input
        placeholder="PR review prompt"
        value={name}
        onChange={(event) => onNameChange(event.target.value)}
      />
      <Textarea
        className="min-h-40"
        placeholder="Write reusable prompt"
        value={content}
        onChange={(event) => onContentChange(event.target.value)}
      />
      <Button
        type="button"
        className="w-full"
        disabled={saving || !name.trim() || !content.trim()}
        onClick={onSave}
      >
        Save
      </Button>
      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  );
}

function PersonalPromptsPanel({
  kind,
  artifacts,
  onPromote,
}: {
  kind: ArtifactKind;
  artifacts: Artifact[];
  onPromote: (artifact: Artifact) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="text-xs font-medium uppercase text-muted-foreground">
        Personal {kind}s
      </div>
      {artifacts.map((artifact) => (
        <button
          key={artifact.id}
          type="button"
          className="flex w-full items-center justify-between gap-3 rounded-md border bg-card px-3 py-2 text-left text-sm hover:bg-accent hover:text-accent-foreground"
          onClick={() => onPromote(artifact)}
        >
          <span className="min-w-0 truncate">{artifact.name}</span>
          <span className="flex items-center gap-1 text-xs text-primary">
            Promote <ArrowUpRight className="size-3" />
          </span>
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main export
// ---------------------------------------------------------------------------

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
  const promptsKey = showPrompts ? ["artifacts", scope, projectId, kind] : null;
  const { data: artifactData, mutate: mutateArtifacts } = useSWR(promptsKey, () =>
    listArtifacts({ scope, projectId: projectId || undefined, kind })
  );
  const artifacts = Array.isArray(artifactData) ? artifactData : [];
  const { data: personalData, mutate: mutatePersonal } = useSWR(
    showPrompts && scope === "project" ? ["artifacts", "user", kind] : null,
    () => listArtifacts({ scope: "user", kind })
  );
  const personalArtifacts = Array.isArray(personalData) ? personalData : [];

  const availablePersonal = useMemo(() => {
    const projectNames = new Set(artifacts.map((artifact) => artifact.name));
    return personalArtifacts.filter((artifact) => !projectNames.has(artifact.name));
  }, [artifacts, personalArtifacts]);

  // ---- Files ----
  const showFiles = kind === "file";
  const filesKey = showFiles ? ["files", scope, projectId] : null;
  const { data: fileData, mutate: mutateFiles } = useSWR(filesKey, () =>
    listFiles({
      scope,
      projectId: scope === "project" && projectId ? projectId : undefined,
    })
  );
  const files = Array.isArray(fileData) ? fileData : [];

  // File upload state
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [uploadVisibility, setUploadVisibility] = useState<FileVisibility>("private");
  const [uploadState, dispatchUpload] = useReducer(uploadReducer, UPLOAD_IDLE);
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
    dispatchUpload({ type: "start", name: file.name, size: file.size });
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
      dispatchUpload({ type: "finish" });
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
    <div className="mx-auto w-full max-w-6xl space-y-6">
      <PageHeader
        title="Library"
        description={
          scope === "project"
            ? "Shared files and prompts available to project members."
            : "Personal files and prompts available across your chats."
        }
      />

      <div className="border-b">
      <div className="-mx-4 flex gap-1">
        {KINDS.map((entry) => (
          <button
            key={entry.value}
            type="button"
            className={cn(
              "relative inline-flex h-10 items-center px-4 text-sm font-medium transition-colors",
              kind === entry.value
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
            onClick={() => setKind(entry.value)}
          >
            {entry.label}
            <span
              aria-hidden
              className={cn(
                "absolute -bottom-px left-4 right-4 h-0.5 rounded-full bg-foreground",
                kind === entry.value ? "opacity-100" : "opacity-0",
              )}
            />
          </button>
        ))}
      </div>
      </div>

      {showFiles ? (
        <div className="flex flex-col gap-4">
          <UploadPanel
            uploadState={uploadState}
            uploadVisibility={uploadVisibility}
            isDragging={isDragging}
            error={error}
            fileInputRef={fileInputRef}
            onVisibilityChange={setUploadVisibility}
            onUpload={(file) => void handleUpload(file)}
            onDraggingChange={setIsDragging}
            layout="bar"
          />
          <div className="w-full min-w-0 overflow-x-auto rounded-md border bg-card">
            {fileListEmpty ? null : (
            <div className="grid min-w-[36rem] grid-cols-[1fr_90px_110px_96px] gap-3 border-b bg-muted px-4 py-2 text-xs font-normal text-muted-foreground">
              <span className="flex items-center gap-3">
                <span className="size-4 shrink-0" aria-hidden />
                Name
              </span>
              <span>Size</span>
              <span>Visibility</span>
              <span className="text-right">Actions</span>
            </div>
            )}
            {fileListEmpty ? (
              <EmptyState
                icon={EmptyIcon}
                title={emptyHeadline}
                description={emptyDescription}
                variant="bare"
                className="py-16"
                action={
                  <Button
                    type="button"
                    size="sm"
                    disabled={uploadState.uploading}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Upload className="mr-2 size-4" />
                    Upload file
                  </Button>
                }
              />
            ) : (
              files.map((file) => (
                <FileRow
                  key={file.id}
                  file={file}
                  onOpen={handleOpenFile}
                  onCopyLink={handleCopyLink}
                  onDelete={handleDeleteFile}
                />
              ))
            )}
          </div>
        </div>
      ) : (
        <div className="grid items-start gap-5 xl:grid-cols-[1fr_360px]">
          <div className="min-w-0 overflow-x-auto rounded-md border bg-card">
            <div className="grid min-w-[28rem] grid-cols-[1fr_110px_48px] gap-3 border-b bg-muted px-4 py-2 text-xs font-normal text-muted-foreground">
              <span className="flex items-center gap-3">
                <span className="size-4 shrink-0" aria-hidden />
                Name
              </span>
              <span>Scope</span>
              <span className="text-right">Delete</span>
            </div>
            {promptListEmpty ? (
              <EmptyState
                icon={EmptyIcon}
                title={emptyHeadline}
                description={emptyDescription}
                variant="bare"
                className="py-16"
              />
            ) : (
              artifacts.map((artifact) => (
                <ArtifactRow
                  key={artifact.id}
                  artifact={artifact}
                  saving={saving}
                  onDelete={handleDeleteArtifact}
                />
              ))
            )}
          </div>
          <div className="space-y-5">
            <PromptFormPanel
              name={name}
              content={content}
              saving={saving}
              error={error}
              onNameChange={setName}
              onContentChange={setContent}
              onSave={handleCreate}
            />
            {showPrompts && scope === "project" && availablePersonal.length > 0 && (
              <PersonalPromptsPanel
                kind={kind}
                artifacts={availablePersonal}
                onPromote={promote}
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
