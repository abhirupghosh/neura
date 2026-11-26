"use client";

import { useRef, useState } from "react";
import useSWR from "swr";
import {
  ExternalLink,
  FileCode,
  FileText,
  Link2,
  Loader2,
  Lock,
  Pencil,
  Plus,
  Trash2,
  Unlock,
  Upload,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  deleteDocument,
  documentContentProxyPath,
  listDocuments,
  updateDocument,
  uploadDocument,
} from "@/lib/api";
import type { DocumentMeta, DocVisibility } from "@/lib/types";
import { cn, formatBytes } from "@/lib/utils";

const ACCEPTED_EXTENSIONS = [".md", ".markdown", ".html", ".htm"];

type Toast = { type: "success" | "error"; message: string };

function ToastBanner({
  toast,
  onDismiss,
}: {
  toast: Toast | null;
  onDismiss: () => void;
}) {
  if (!toast) return null;
  return (
    <output
      aria-live="polite"
      className={`block rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "border border-surface-success-border bg-surface-success text-surface-success-foreground"
          : "border border-surface-error-border bg-surface-error text-surface-error-foreground"
      }`}
    >
      {toast.message}
      <button
        type="button"
        className="ml-4 underline text-xs"
        onClick={onDismiss}
      >
        dismiss
      </button>
    </output>
  );
}

function hasAcceptedExtension(filename: string): boolean {
  const lower = filename.toLowerCase();
  return ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

function formatDate(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString();
}

export function DocumentLibrary({ projectId }: { projectId: string }) {
  const { data: documents = [], mutate } = useSWR(
    ["documents", projectId],
    () => listDocuments({ projectId })
  );

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [uploadName, setUploadName] = useState("");
  const [uploadVisibility, setUploadVisibility] =
    useState<DocVisibility>("project");
  const [uploading, setUploading] = useState(false);
  const [uploadingName, setUploadingName] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  // Rename dialog state.
  const [renaming, setRenaming] = useState<DocumentMeta | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renameBusy, setRenameBusy] = useState(false);

  // Delete confirm state.
  const [pendingDelete, setPendingDelete] = useState<DocumentMeta | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);

  async function handleUpload(file: File) {
    setToast(null);
    if (!hasAcceptedExtension(file.name)) {
      setToast({
        type: "error",
        message: `Unsupported file type. Upload a Markdown (${ACCEPTED_EXTENSIONS.slice(
          0,
          2
        ).join(", ")}) or HTML (${ACCEPTED_EXTENSIONS.slice(2).join(
          ", "
        )}) file.`,
      });
      return;
    }
    setUploading(true);
    setUploadingName(file.name);
    try {
      await uploadDocument({
        projectId,
        file,
        name: uploadName.trim() || undefined,
        visibility: uploadVisibility,
      });
      setUploadName("");
      await mutate();
      setToast({ type: "success", message: "Document uploaded." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Upload failed.",
      });
    } finally {
      setUploading(false);
      setUploadingName(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  }

  function handleOpen(doc: DocumentMeta) {
    const url =
      doc.visibility === "public" && doc.share_url
        ? doc.share_url
        : documentContentProxyPath(doc.id);
    window.open(url, "_blank", "noopener,noreferrer");
  }

  async function handleCopyLink(doc: DocumentMeta) {
    setToast(null);
    const url = doc.share_url;
    if (!url) {
      setToast({
        type: "error",
        message: "No shareable link available for this document.",
      });
      return;
    }
    try {
      await navigator.clipboard.writeText(url);
      setToast({ type: "success", message: "Link copied" });
    } catch {
      setToast({ type: "error", message: "Could not copy link to clipboard." });
    }
  }

  async function handleToggleVisibility(doc: DocumentMeta) {
    setToast(null);
    setBusyId(doc.id);
    const next: DocVisibility =
      doc.visibility === "public" ? "project" : "public";
    try {
      await updateDocument(doc.id, { visibility: next });
      await mutate();
      setToast({
        type: "success",
        message: next === "public" ? "Document is now public." : "Document is now project-only.",
      });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Update failed.",
      });
    } finally {
      setBusyId(null);
    }
  }

  function openRename(doc: DocumentMeta) {
    setRenaming(doc);
    setRenameValue(doc.name);
  }

  async function handleRename() {
    if (!renaming) return;
    const value = renameValue.trim();
    if (!value || value === renaming.name) {
      setRenaming(null);
      return;
    }
    setRenameBusy(true);
    try {
      await updateDocument(renaming.id, { name: value });
      await mutate();
      setRenaming(null);
      setToast({ type: "success", message: "Document renamed." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Rename failed.",
      });
    } finally {
      setRenameBusy(false);
    }
  }

  async function handleDelete() {
    if (!pendingDelete) return;
    setDeleteBusy(true);
    try {
      await deleteDocument(pendingDelete.id);
      await mutate();
      setPendingDelete(null);
      setToast({ type: "success", message: "Document deleted." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Delete failed.",
      });
    } finally {
      setDeleteBusy(false);
    }
  }

  const isEmpty = documents.length === 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold text-foreground">Docs</h1>
        <p className="text-sm text-muted-foreground">
          Host Markdown or HTML documents for this project. Project docs are
          visible to members; public docs get a shareable link anyone can open.
        </p>
      </div>

      <ToastBanner toast={toast} onDismiss={() => setToast(null)} />

      <div className="grid gap-5 xl:grid-cols-[1fr_360px]">
        <div className="overflow-hidden rounded-md border bg-card">
          <div className="grid grid-cols-[1fr_90px_110px_120px] border-b bg-muted px-4 py-2 text-xs font-medium text-muted-foreground">
            <span>Name</span>
            <span>Size</span>
            <span>Visibility</span>
            <span className="text-right">Actions</span>
          </div>
          {isEmpty ? (
            <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
              <div className="mb-2 flex size-10 items-center justify-center rounded-full border bg-muted text-muted-foreground">
                <FileText className="size-5" />
              </div>
              <p className="text-sm font-medium text-foreground">No docs yet</p>
              <p className="max-w-sm text-xs leading-5 text-muted-foreground">
                Upload a Markdown or HTML file to publish it. Public docs get a
                shareable link; project docs stay visible to members only.
              </p>
            </div>
          ) : (
            documents.map((doc) => (
              <div
                key={doc.id}
                className="grid grid-cols-[1fr_90px_110px_120px] items-center gap-3 border-b px-4 py-3 last:border-b-0"
              >
                <button
                  type="button"
                  onClick={() => handleOpen(doc)}
                  className="flex min-w-0 items-center gap-3 text-left hover:text-foreground"
                >
                  {doc.doc_type === "html" ? (
                    <FileCode className="size-4 shrink-0 text-muted-foreground" />
                  ) : (
                    <FileText className="size-4 shrink-0 text-muted-foreground" />
                  )}
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium text-foreground">
                      {doc.name}
                    </div>
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <Badge variant="outline">
                        <span className="capitalize">{doc.doc_type}</span>
                      </Badge>
                      <span>{formatDate(doc.created_at)}</span>
                    </div>
                  </div>
                </button>
                <span className="text-xs text-muted-foreground">
                  {formatBytes(doc.size_bytes)}
                </span>
                <Badge variant="outline" className="w-fit">
                  <span className="capitalize">{doc.visibility}</span>
                </Badge>
                <div className="flex justify-end gap-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="group/doc"
                    onClick={() => handleOpen(doc)}
                    title="Open"
                  >
                    <ExternalLink className="size-4 text-muted-foreground group-hover/doc:text-foreground" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="group/doc"
                    onClick={() => handleCopyLink(doc)}
                    title="Copy link"
                  >
                    <Link2 className="size-4 text-muted-foreground group-hover/doc:text-foreground" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="group/doc"
                    onClick={() => openRename(doc)}
                    title="Rename"
                  >
                    <Pencil className="size-4 text-muted-foreground group-hover/doc:text-foreground" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="group/doc"
                    disabled={busyId === doc.id}
                    onClick={() => handleToggleVisibility(doc)}
                    title={
                      doc.visibility === "public"
                        ? "Make project-only"
                        : "Make public"
                    }
                  >
                    {busyId === doc.id ? (
                      <Loader2 className="size-4 animate-spin text-muted-foreground group-hover/doc:text-foreground" />
                    ) : doc.visibility === "public" ? (
                      <Lock className="size-4 text-muted-foreground group-hover/doc:text-foreground" />
                    ) : (
                      <Unlock className="size-4 text-muted-foreground group-hover/doc:text-foreground" />
                    )}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="group/doc"
                    onClick={() => setPendingDelete(doc)}
                    title="Delete"
                  >
                    <Trash2 className="size-4 text-muted-foreground group-hover/doc:text-foreground" />
                  </Button>
                </div>
              </div>
            ))
          )}
        </div>

        <div className="space-y-5">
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
              Add document
            </div>

            <div className="space-y-2">
              <div className="text-xs font-medium uppercase text-muted-foreground">
                Display name (optional)
              </div>
              <Input
                placeholder="Onboarding guide"
                value={uploadName}
                onChange={(event) => setUploadName(event.target.value)}
              />
            </div>

            <div className="space-y-2">
              <div className="text-xs font-medium uppercase text-muted-foreground">
                Visibility
              </div>
              <div className="flex gap-2">
                {(["project", "public"] as const).map((value) => (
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
                  ? "Anyone with the link can view."
                  : "Visible only to project members."}
              </p>
            </div>

            <input
              ref={fileInputRef}
              type="file"
              accept=".md,.markdown,.html,.htm"
              aria-label="Upload document file"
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
              {uploading ? "Uploading…" : "Upload document"}
            </Button>

            <p className="text-center text-xs text-muted-foreground">
              or drop a .md / .html file anywhere on this card
            </p>

            {uploading && uploadingName && (
              <div className="rounded-md border bg-muted/40 px-3 py-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-medium text-foreground">
                    {uploadingName}
                  </span>
                </div>
                <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-muted">
                  <div className="h-full w-1/2 animate-pulse rounded-full bg-primary" />
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <Dialog
        open={renaming !== null}
        onOpenChange={(open) => {
          if (!open && !renameBusy) setRenaming(null);
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Rename document</DialogTitle>
          </DialogHeader>
          <Input
            value={renameValue}
            onChange={(event) => setRenameValue(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void handleRename();
              }
            }}
            placeholder="Document name"
            autoFocus
          />
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setRenaming(null)}
              disabled={renameBusy}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={handleRename}
              disabled={renameBusy || !renameValue.trim()}
            >
              {renameBusy ? (
                <>
                  <Loader2 className="size-4 animate-spin" /> Saving…
                </>
              ) : (
                "Save"
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open && !deleteBusy) setPendingDelete(null);
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Delete document?</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            {pendingDelete
              ? `“${pendingDelete.name}” will be permanently deleted. Any share links will stop working.`
              : ""}
          </p>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setPendingDelete(null)}
              disabled={deleteBusy}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={handleDelete}
              disabled={deleteBusy}
            >
              {deleteBusy ? (
                <>
                  <Loader2 className="size-4 animate-spin" /> Deleting…
                </>
              ) : (
                "Delete"
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
