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

import { useCallback, useEffect, useMemo, useReducer } from "react";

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

interface CreateTokenFormState {
  name: string;
  description: string;
  valueText: string;
  submitError: string | null;
  submitting: boolean;
}

type CreateTokenFormAction =
  | { type: "reset"; valueText: string }
  | { type: "field"; field: "name" | "description" | "valueText"; value: string }
  | { type: "error"; message: string | null }
  | { type: "submitting"; submitting: boolean };

function createInitialForm(valueText: string): CreateTokenFormState {
  return {
    name: "",
    description: "",
    valueText,
    submitError: null,
    submitting: false,
  };
}

function createTokenFormReducer(
  state: CreateTokenFormState,
  action: CreateTokenFormAction,
): CreateTokenFormState {
  switch (action.type) {
    case "reset":
      return createInitialForm(action.valueText);
    case "field":
      return { ...state, [action.field]: action.value };
    case "error":
      return { ...state, submitError: action.message };
    case "submitting":
      return { ...state, submitting: action.submitting };
  }
}

export function CreateTokenDialog({ open, onOpenChange, family, onCreated }: Props) {
  const meta = useMemo(() => getFamilyMeta(family), [family]);
  const [form, dispatchForm] = useReducer(
    createTokenFormReducer,
    meta.jsonShape,
    createInitialForm,
  );
  const { name, description, valueText, submitError, submitting } = form;

  // Reset the form whenever the dialog opens or the active family changes.
  useEffect(() => {
    if (open) {
      dispatchForm({ type: "reset", valueText: meta.jsonShape });
    }
  }, [open, meta.jsonShape, dispatchForm]);

  const handleSubmit = useCallback(
    async (event: React.FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      dispatchForm({ type: "error", message: null });
      const trimmedName = name.trim();
      if (!trimmedName) {
        dispatchForm({ type: "error", message: "Token name is required." });
        return;
      }
      let parsedValue: Record<string, unknown>;
      try {
        const raw = JSON.parse(valueText);
        if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
          dispatchForm({ type: "error", message: "Value must be a JSON object." });
          return;
        }
        parsedValue = raw as Record<string, unknown>;
      } catch (err) {
        dispatchForm({
          type: "error",
          message: err instanceof Error ? err.message : "Invalid JSON",
        });
        return;
      }
      dispatchForm({ type: "submitting", submitting: true });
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
        dispatchForm({
          type: "error",
          message: err instanceof Error ? err.message : "Failed to create token",
        });
      } finally {
        dispatchForm({ type: "submitting", submitting: false });
      }
    },
    [name, valueText, description, family, onCreated, onOpenChange],
  );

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
              onChange={(e) =>
                dispatchForm({
                  type: "field",
                  field: "name",
                  value: e.target.value,
                })
              }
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
              onChange={(e) =>
                dispatchForm({
                  type: "field",
                  field: "description",
                  value: e.target.value,
                })
              }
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
              onChange={(e) =>
                dispatchForm({
                  type: "field",
                  field: "valueText",
                  value: e.target.value,
                })
              }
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
