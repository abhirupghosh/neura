/**
 * Modal for configuring a brand-new shotgun run. Renders inputs for
 * ``count``, ``focus_prompt``, and ``image_size``, then calls
 * ``launchShotgun`` and hands the new run id back to the parent so it
 * can deep-link there.
 */
"use client";

import { useCallback, useEffect, useState } from "react";
import { useSWRConfig } from "swr";
import { Loader2, Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  launchShotgun,
  shotgunKey,
  type LaunchShotgunInput,
} from "@/lib/design-system/shotgun";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import {
  SHOTGUN_IMAGE_SIZES,
  type BlockCodeKind,
  type PrototypeRun,
  type ShotgunImageSize,
} from "@/lib/design-system/types";

interface LaunchDialogProps {
  open: boolean;
  onOpenChange: (next: boolean) => void;
  kind: BlockCodeKind;
  slug: string;
  /** Pre-fill parent_run_id when "Regenerate with feedback" opens this. */
  parentRunId?: string | null;
  /** Initial count — useful when regenerating to match the parent. */
  initialCount?: number;
  /** Initial focus prompt — pre-filled from rolled-up feedback. */
  initialFocusPrompt?: string;
  /** Called with the new run once launch succeeds. */
  onLaunched: (run: PrototypeRun) => void;
}

export function LaunchDialog({
  open,
  onOpenChange,
  kind,
  slug,
  parentRunId = null,
  initialCount = 5,
  initialFocusPrompt = "",
  onLaunched,
}: LaunchDialogProps) {
  const { mutate } = useSWRConfig();

  const [count, setCount] = useState<number>(initialCount);
  const [focusPrompt, setFocusPrompt] = useState<string>(initialFocusPrompt);
  const [imageSize, setImageSize] = useState<ShotgunImageSize>("1024x1024");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset inputs whenever the dialog opens — both parent-driven
  // (``open`` flipped to true without a Radix close event) and
  // user-driven opens go through this hook, so the form always starts
  // from the parent-supplied defaults instead of carrying state across
  // re-opens.
  useEffect(() => {
    if (open) {
      setCount(initialCount);
      setFocusPrompt(initialFocusPrompt);
      setImageSize("1024x1024");
      setError(null);
    }
  }, [open, initialCount, initialFocusPrompt]);

  const onSubmit = useCallback(async () => {
    const safeCount = Math.min(12, Math.max(1, Math.round(count)));
    const body: LaunchShotgunInput = {
      count: safeCount,
      focus_prompt: focusPrompt.trim() ? focusPrompt.trim() : undefined,
      image_size: imageSize,
      ...(parentRunId ? { parent_run_id: parentRunId } : {}),
    };
    setSubmitting(true);
    setError(null);
    try {
      const run = await launchShotgun(kind, slug, body);
      await mutate(shotgunKey.runs(kind, slug));
      onLaunched(run);
      onOpenChange(false);
    } catch (err) {
      if (err instanceof DesignSystemFetchError) {
        if (err.status === 401) {
          setError("You need to sign in to launch a shotgun run.");
        } else if (err.status === 403) {
          setError(
            "Per-user auth required — this session is using the shared service token.",
          );
        } else if (err.status === 422 || err.status === 400) {
          setError(
            `Server rejected the request (${err.status}). Check your inputs.`,
          );
        } else {
          setError(`Launch failed (${err.status}). Try again.`);
        }
      } else {
        setError("Launch failed — network error.");
      }
    } finally {
      setSubmitting(false);
    }
  }, [
    count,
    focusPrompt,
    imageSize,
    kind,
    mutate,
    onLaunched,
    onOpenChange,
    parentRunId,
    slug,
  ]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="shotgun-launch-dialog">
        <DialogHeader>
          <DialogTitle>
            {parentRunId ? "Regenerate with feedback" : "Launch shotgun"}
          </DialogTitle>
          <DialogDescription>
            {parentRunId
              ? "Spin a child run using the top-ranked feedback from the current run."
              : "Ask the image model for several variants of this block in parallel."}
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3 text-sm">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
              Variant count (1–12)
            </span>
            <Input
              type="number"
              min={1}
              max={12}
              value={count}
              onChange={(e) =>
                setCount(Number.parseInt(e.target.value, 10) || 1)
              }
              data-testid="shotgun-launch-count"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
              Focus prompt (optional)
            </span>
            <Textarea
              value={focusPrompt}
              onChange={(e) => setFocusPrompt(e.target.value)}
              placeholder="e.g. emphasize accessibility — large hit targets, high contrast"
              className="min-h-[72px]"
              data-testid="shotgun-launch-focus"
            />
          </label>

          <fieldset className="flex flex-col gap-1">
            <legend className="text-[11px] uppercase tracking-wider text-muted-foreground">
              Image size
            </legend>
            <div className="flex flex-wrap gap-2">
              {SHOTGUN_IMAGE_SIZES.map((size) => (
                <label
                  key={size}
                  className="flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs"
                >
                  <input
                    type="radio"
                    name="shotgun-image-size"
                    value={size}
                    checked={imageSize === size}
                    onChange={() => setImageSize(size)}
                    data-testid={`shotgun-launch-size-${size}`}
                  />
                  <span className="font-mono">{size}</span>
                </label>
              ))}
            </div>
          </fieldset>

          {error ? (
            <p
              className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive"
              data-testid="shotgun-launch-error"
            >
              {error}
            </p>
          ) : null}
        </div>

        <DialogFooter>
          <Button
            type="button"
            variant="ghost"
            onClick={() => onOpenChange(false)}
            disabled={submitting}
            data-testid="shotgun-launch-cancel"
          >
            Cancel
          </Button>
          <Button
            type="button"
            onClick={() => void onSubmit()}
            disabled={submitting}
            data-testid="shotgun-launch-submit"
          >
            {submitting ? (
              <>
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                Launching…
              </>
            ) : (
              <>
                <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                Launch
              </>
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
