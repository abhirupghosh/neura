"use client";

/**
 * Common shell for every per-family editable token card.
 *
 * Owns the layout the spec calls for — name header, status pill +
 * dropdown, description textarea, raw JSON disclosure, and a delete
 * button — but delegates the family-specific value editor to its children.
 *
 * Status changes: the live `design_tokens` table has no `status` column,
 * so the dropdown is mostly read-only. Selecting `deprecated` triggers
 * the delete flow (consistent with the spec's "soft-deprecate via DELETE").
 * Other transitions surface a tooltip explaining the limitation.
 */

import { useCallback, useState } from "react";
import { ChevronDown, ChevronUp, Trash2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import {
  BLOCK_STATUSES,
  deprecateToken,
  isStatusEditable,
  patchToken,
} from "@/lib/design-system/tokens";
import type { BlockStatus, Token } from "@/lib/design-system/types";

import { DeleteTokenDialog } from "../delete-token-dialog";

const STATUS_COLORS: Record<BlockStatus, string> = {
  draft: "bg-amber-500/10 text-amber-600 border-amber-500/30",
  proposed: "bg-sky-500/10 text-sky-600 border-sky-500/30",
  approved: "bg-emerald-500/10 text-emerald-600 border-emerald-500/30",
  rejected: "bg-rose-500/10 text-rose-600 border-rose-500/30",
  deprecated: "bg-muted text-muted-foreground border-muted-foreground/30",
};

export interface TokenCardShellProps {
  token: Token;
  /** Family-specific value editor. */
  children: React.ReactNode;
  /** Called after any successful mutation so the parent can refetch. */
  onMutate: () => void;
}

export function TokenCardShell({
  token,
  children,
  onMutate,
}: TokenCardShellProps) {
  const [showJson, setShowJson] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [description, setDescription] = useState(token.description ?? "");
  const [savingDescription, setSavingDescription] = useState(false);
  const [statusSaving, setStatusSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleDescriptionBlur = useCallback(async () => {
    const next = description.trim();
    if ((token.description ?? "") === next) return;
    setSavingDescription(true);
    setError(null);
    try {
      await patchToken(token.id, { description: next || null });
      onMutate();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save description");
    } finally {
      setSavingDescription(false);
    }
  }, [description, token.description, token.id, onMutate]);

  const handleStatusChange = useCallback(
    async (next: BlockStatus) => {
      if (next === token.status) return;
      if (next === "deprecated") {
        setDeleteOpen(true);
        return;
      }
      // Other status transitions are not supported by the backend.
      // Reset the select; surface the limitation via error banner.
      setError(
        `Status transitions other than "deprecated" are not supported yet (the design_tokens table has no status column).`,
      );
    },
    [token.status],
  );

  const handleDeleteConfirm = useCallback(async () => {
    setStatusSaving(true);
    setError(null);
    try {
      await deprecateToken(token.id);
      onMutate();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to deprecate token");
    } finally {
      setStatusSaving(false);
      setDeleteOpen(false);
    }
  }, [token.id, onMutate]);

  return (
    <article
      data-testid={`token-card-${token.family}-${token.name}`}
      data-token-id={token.id}
      className="flex flex-col gap-3 rounded-lg border bg-card/70 p-4"
    >
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div
            className="truncate font-mono text-sm font-medium"
            title={token.name}
          >
            {token.name}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground">
            <span className="font-mono">{token.family}</span>
            <span className="mx-1.5">·</span>
            <span>v{token.version}</span>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <Badge
            variant="outline"
            className={cn(
              "px-1.5 py-0 text-[10px] uppercase tracking-wider",
              STATUS_COLORS[token.status] ?? STATUS_COLORS.approved,
            )}
          >
            {token.status}
          </Badge>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={`Delete token ${token.name}`}
                onClick={() => setDeleteOpen(true)}
                disabled={statusSaving}
                // Phase 17: ``min-h-11 min-w-11`` keeps the delete affordance
                // tappable on phone; collapses to the compact ``h-7 w-7``
                // chrome on ``md+`` so card density doesn't suffer.
                className="h-11 w-11 text-muted-foreground hover:text-rose-600 sm:h-7 sm:w-7"
                data-testid={`token-card-${token.name}-delete`}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden />
              </Button>
            </TooltipTrigger>
            <TooltipContent side="left">Delete token</TooltipContent>
          </Tooltip>
        </div>
      </header>

      <div>{children}</div>

      <div className="flex flex-col gap-1.5">
        <label
          htmlFor={`description-${token.id}`}
          className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
        >
          Description
        </label>
        <Textarea
          id={`description-${token.id}`}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          onBlur={handleDescriptionBlur}
          placeholder="Optional — explain when to reach for this token."
          rows={2}
          // Phase 17: ``min-h-11`` keeps the textarea tappable on phone
          // even before the user expands it; desktop stays compact.
          // NEURA-533 item 15: `[overflow-wrap:anywhere]` lets long
          // unbroken CSS paths like `frontend/src/app/globals.css` wrap
          // at any character rather than overflowing the textarea (and
          // by extension the card) when there are no spaces to break on.
          className="min-h-11 resize-none text-base [overflow-wrap:anywhere] sm:min-h-0 sm:text-xs"
          data-testid={`token-card-${token.name}-description`}
        />
        {savingDescription ? (
          <span className="text-[10px] text-muted-foreground">Saving…</span>
        ) : null}
      </div>

      <div className="flex items-center justify-between gap-2">
        <label
          htmlFor={`status-${token.id}`}
          className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
        >
          Status
        </label>
        <select
          id={`status-${token.id}`}
          value={token.status}
          onChange={(e) => handleStatusChange(e.target.value as BlockStatus)}
          disabled={statusSaving}
          // Phase 17: bump to ``h-11`` on phone for the iOS tap floor.
          className="h-11 rounded-md border bg-background px-2 text-sm sm:h-7 sm:text-xs"
          data-testid={`token-card-${token.name}-status`}
        >
          {BLOCK_STATUSES.map((s) => (
            <option
              key={s}
              value={s}
              disabled={!isStatusEditable(s) && s !== token.status}
            >
              {s}
            </option>
          ))}
        </select>
      </div>

      {error ? (
        <div
          role="alert"
          className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1.5 text-[11px] text-rose-600"
        >
          {error}
        </div>
      ) : null}

      <button
        type="button"
        onClick={() => setShowJson((v) => !v)}
        className="flex items-center justify-between gap-1 text-[10px] text-muted-foreground hover:text-foreground"
        aria-expanded={showJson}
        data-testid={`token-card-${token.name}-raw-toggle`}
      >
        <span className="font-mono uppercase tracking-wider">Raw JSON</span>
        {showJson ? (
          <ChevronUp className="h-3 w-3" aria-hidden />
        ) : (
          <ChevronDown className="h-3 w-3" aria-hidden />
        )}
      </button>
      {showJson ? (
        <pre className="overflow-x-auto rounded bg-muted/50 px-2 py-1.5 font-mono text-[10px] leading-relaxed text-muted-foreground">
          {JSON.stringify(token.value, null, 2)}
        </pre>
      ) : null}

      <DeleteTokenDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        token={token}
        onConfirm={handleDeleteConfirm}
      />
    </article>
  );
}

/**
 * Helper: wraps PATCH /tokens/{id} {value: …} with optimistic local
 * state. Returns the latest persisted value (or `null` on error).
 */
export function useTokenValueWriter(token: Token, onMutate: () => void) {
  const [saving, setSaving] = useState(false);
  const [writeError, setWriteError] = useState<string | null>(null);

  const save = useCallback(
    async (value: Record<string, unknown>) => {
      setSaving(true);
      setWriteError(null);
      try {
        await patchToken(token.id, { value });
        onMutate();
      } catch (err) {
        setWriteError(
          err instanceof Error ? err.message : "Failed to save token value",
        );
      } finally {
        setSaving(false);
      }
    },
    [token.id, onMutate],
  );

  return { save, saving, writeError };
}
