"use client";

/**
 * Confirmation modal for deleting (soft-deprecating) a token. The
 * actual DELETE happens in the parent so it can refresh SWR — we just
 * wrap the prompt.
 */

import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { Token } from "@/lib/design-system/types";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  token: Token;
  onConfirm: () => Promise<void> | void;
}

export function DeleteTokenDialog({ open, onOpenChange, token, onConfirm }: Props) {
  const [busy, setBusy] = useState(false);
  const handle = async () => {
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete token?</DialogTitle>
          <DialogDescription>
            <span>This will soft-deprecate </span>
            <code className="rounded bg-muted px-1 font-mono text-xs">
              {token.family} · {token.name}
            </code>
            <span>. The row is removed from </span>
            <code className="font-mono">design_tokens</code>
            <span>{" "}and a revision audit row is written.</span>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="ghost" disabled={busy}>
              Cancel
            </Button>
          </DialogClose>
          <Button
            type="button"
            variant="destructive"
            onClick={handle}
            disabled={busy}
            data-testid="delete-token-confirm"
          >
            {busy ? "Deleting…" : "Delete"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
