"use client";

import * as React from "react";
import { Copy, MoreHorizontal, Pencil, RotateCcw, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import type { DatabaseSavedView } from "@/lib/api/database-views";

export interface ViewTabMenuProps {
  view: DatabaseSavedView;
  /** Whether the current user may rename/delete/duplicate-as-project this view. */
  canEdit: boolean;
  /** True when the active view carries a per-user override that can be reset. */
  hasOverride: boolean;
  onRename?: (view: DatabaseSavedView, name: string) => void;
  onDuplicate?: (view: DatabaseSavedView) => void;
  onDelete?: (view: DatabaseSavedView) => void;
  onResetOverride?: (view: DatabaseSavedView) => void;
}

/**
 * Per-view-tab context menu (Linear/Notion feel). A quiet `⋯` trigger that opens
 * Rename / Duplicate / Delete / Reset-to-shared-default. Rename uses a focused
 * dialog so the inline tab label never has to swap into an editable field mid-row
 * (which fights the horizontally scrolling tab strip). Destructive actions and
 * project-scoped mutations are hidden/disabled when the user lacks permission —
 * the backend is the real gate, this just keeps the surface honest.
 */
export function ViewTabMenu({
  view,
  canEdit,
  hasOverride,
  onRename,
  onDuplicate,
  onDelete,
  onResetOverride,
}: ViewTabMenuProps) {
  const [open, setOpen] = React.useState(false);
  const [renameOpen, setRenameOpen] = React.useState(false);
  const [confirmOpen, setConfirmOpen] = React.useState(false);
  // Seeded from the view name only when the rename dialog opens (see startRename),
  // so this is a true draft buffer rather than a copy of the prop.
  const [draftName, setDraftName] = React.useState("");

  function startRename() {
    setDraftName(view.name);
    setRenameOpen(true);
  }

  function submitRename() {
    const next = draftName.trim();
    if (next && next !== view.name) onRename?.(view, next);
    setRenameOpen(false);
  }

  // Reset is only meaningful for a project-shared view the user has locally
  // overridden — it deletes the sidecar override row and restores the baseline.
  const showResetOverride = hasOverride && Boolean(onResetOverride);

  return (
    <>
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={`View options for ${view.name}`}
            data-testid="database-view-menu-trigger"
            className="group/menu size-6"
          >
            <MoreHorizontal className="size-3.5 text-muted-foreground group-hover/menu:text-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-48">
          <DropdownMenuItem
            data-testid="database-view-rename"
            disabled={!canEdit || !onRename}
            // `closeOnClick={false}` keeps the menu mounted while the rename
            // dialog takes focus, matching the pre-Base-UI behaviour.
            closeOnClick={false}
            onClick={startRename}
          >
            <Pencil className="size-4" />
            Rename
          </DropdownMenuItem>
          <DropdownMenuItem
            data-testid="database-view-duplicate"
            disabled={!onDuplicate}
            onClick={() => onDuplicate?.(view)}
          >
            <Copy className="size-4" />
            Duplicate
          </DropdownMenuItem>
          {showResetOverride && (
            <DropdownMenuItem
              data-testid="database-view-reset-override"
              onClick={() => onResetOverride?.(view)}
            >
              <RotateCcw className="size-4" />
              Reset to shared default
            </DropdownMenuItem>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem
            data-testid="database-view-delete"
            variant="destructive"
            disabled={!canEdit || !onDelete}
            // As with Rename: hold the menu open so the confirm dialog owns focus.
            closeOnClick={false}
            onClick={() => setConfirmOpen(true)}
          >
            <Trash2 className="size-4" />
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent className="sm:max-w-sm" aria-label="Rename view">
          <DialogHeader>
            <DialogTitle>Rename view</DialogTitle>
            <DialogDescription>Give this saved view a clear, scannable name.</DialogDescription>
          </DialogHeader>
          <Input
            autoFocus
            aria-label="View name"
            data-testid="database-view-rename-input"
            value={draftName}
            spellCheck={false}
            onChange={(event) => setDraftName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                submitRename();
              }
            }}
          />
          <DialogFooter>
            <Button variant="ghost" size="sm" onClick={() => setRenameOpen(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              data-testid="database-view-rename-save"
              disabled={!draftName.trim() || draftName.trim() === view.name}
              onClick={submitRename}
            >
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent className="sm:max-w-sm" aria-label="Delete view">
          <DialogHeader>
            <DialogTitle>Delete &ldquo;{view.name}&rdquo;?</DialogTitle>
            <DialogDescription>
              {view.scope === "project"
                ? "This removes the shared view for everyone on the project. This cannot be undone."
                : "This permanently removes your saved view. This cannot be undone."}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" size="sm" onClick={() => setConfirmOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              size="sm"
              data-testid="database-view-delete-confirm"
              onClick={() => {
                onDelete?.(view);
                setConfirmOpen(false);
              }}
            >
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
