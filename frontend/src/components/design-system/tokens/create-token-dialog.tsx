"use client";

/**
 * "Create token" dialog. Scoped to a single family — the family is
 * passed in by the parent (the currently-selected family on the tokens
 * page) and is read-only inside the dialog.
 *
 * The form has three inputs: name, description (optional), and a JSON
 * textarea seeded with a family-specific template pulled from
 * `family-constants.ts` so designers have something to start from. The
 * JSON is validated client-side before POST.
 *
 * On success we call `onCreated` so the parent can refresh SWR and pop
 * a toast / focus the new card.
 */

import { useEffect, useMemo, useState } from "react";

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
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { createToken } from "@/lib/design-system/tokens";
import type { Token, TokenFamily } from "@/lib/design-system/types";

import { getFamilyMeta } from "./family-constants";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  family: TokenFamily;
  onCreated: (token: Token) => void;
}

export function CreateTokenDialog({ open, onOpenChange, family, onCreated }: Props) {
  const meta = useMemo(() => getFamilyMeta(family), [family]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [valueText, setValueText] = useState(meta.jsonShape);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Reset the form whenever the dialog opens or the active family changes.
  useEffect(() => {
    if (!open) return;
    setName("");
    setDescription("");
    setValueText(meta.jsonShape);
    setSubmitError(null);
    setSubmitting(false);
  }, [open, meta.jsonShape]);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitError(null);
    const trimmedName = name.trim();
    if (!trimmedName) {
      setSubmitError("Token name is required.");
      return;
    }
    let parsedValue: Record<string, unknown>;
    try {
      const raw = JSON.parse(valueText);
      if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
        setSubmitError("Value must be a JSON object.");
        return;
      }
      parsedValue = raw as Record<string, unknown>;
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "Invalid JSON");
      return;
    }
    setSubmitting(true);
    try {
      const token = await createToken({
        family,
        name: trimmedName,
        value: parsedValue,
        description: description.trim() || null,
      });
      onCreated(token);
      onOpenChange(false);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "Failed to create token");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>Create {meta.label.toLowerCase()} token</DialogTitle>
            <DialogDescription>
              <span>Adds a new row to </span>
              <code className="font-mono">design_tokens</code>
              <span>{" "}in family </span>
              <code className="font-mono">{family}</code>.
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="create-token-name"
              className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Name
            </label>
            <Input
              id="create-token-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={meta.exampleName}
              spellCheck={false}
              autoComplete="off"
              required
              data-testid="create-token-name"
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="create-token-description"
              className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Description (optional)
            </label>
            <Textarea
              id="create-token-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Explain when to reach for this token."
              rows={2}
              data-testid="create-token-description"
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="create-token-value"
              className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Value (JSON)
            </label>
            <Textarea
              id="create-token-value"
              value={valueText}
              onChange={(e) => setValueText(e.target.value)}
              rows={8}
              spellCheck={false}
              className="font-mono text-[11px]"
              data-testid="create-token-value"
            />
          </div>

          {submitError ? (
            <div
              role="alert"
              className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1.5 text-xs text-rose-600"
            >
              {submitError}
            </div>
          ) : null}

          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="ghost" disabled={submitting}>
                Cancel
              </Button>
            </DialogClose>
            <Button
              type="submit"
              disabled={submitting}
              data-testid="create-token-submit"
            >
              {submitting ? "Creating…" : "Create token"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
