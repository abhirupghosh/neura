"use client";

/**
 * Composer — the (dimension × window × bucket × filters) controller
 * for `/transcripts/analytics` (NEURA-652).
 *
 * Renders three dropdowns (Dimension / Window / Bucket) plus a filter
 * row (Repo / User / Errors). Every one of them changes a value the
 * backend actually receives; nothing here is decorative. The active
 * `primitive` is shown read-only, because the preset owns it — the
 * user picks a preset, not an aggregate — but it still drives which
 * dimensions are offered, mirroring the backend's `_validate_group_by`
 * rules in `api_telemetry.py`.
 *
 * Wires every change into the URL so the view is a shareable link.
 *
 * The composer is *controlled* by the parent — it takes `state` +
 * `onChange`. The parent owns URL writes via `next/navigation`.
 */

import { Check, ChevronDown, Copy, Share2 } from "lucide-react";
import { useCallback, useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  BUCKET_LABELS,
  DIMENSION_LABELS,
  PRIMITIVE_LABELS,
  VALID_DIMENSIONS,
  WINDOW_LABELS,
  type Bucket,
  type ComposerState,
  type Window,
} from "@/lib/composer";
import { cn } from "@/lib/utils";

// `VALID_DIMENSIONS` lives in `@/lib/composer` because
// `deserializeFromUrl` clamps against it too — the dropdown is not the
// only way a dimension arrives.

const WINDOWS: Window[] = ["24h", "7d", "30d", "90d"];
const BUCKETS: Bucket[] = ["hour", "day", "week"];

// ---------------------------------------------------------------------------
// Picker — generic dropdown
// ---------------------------------------------------------------------------

interface PickerProps<T extends string> {
  label: string;
  value: T;
  options: readonly T[];
  optionLabels: Record<T, string>;
  onChange: (next: T) => void;
  disabledOptions?: readonly T[];
}

const EMPTY_DISABLED_OPTIONS: readonly string[] = [];
const EMPTY_REPO_OPTIONS: string[] = [];

function Picker<T extends string>({
  label,
  value,
  options,
  optionLabels,
  onChange,
  disabledOptions = EMPTY_DISABLED_OPTIONS as readonly T[],
}: PickerProps<T>) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="shrink-0 text-xs text-muted-foreground">{label}</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            className={cn(
              "h-9 justify-between gap-2 px-3 text-sm",
              // Tactile press feedback per make-interfaces-feel-better.
              "active:scale-[0.96]",
              // No transition: all — only transform + colors.
              "transition-[transform,background-color,border-color]",
              "duration-150",
            )}
            style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
          >
            <span className="truncate font-medium">{optionLabels[value]}</span>
            <ChevronDown aria-hidden className="size-3.5 opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="min-w-44">
          {options.map((opt) => {
            const isDisabled = disabledOptions.includes(opt);
            const isSelected = opt === value;
            return (
              // `onClick`, NOT `onSelect`: `DropdownMenuItem` wraps Base UI's
              // `Menu.Item`, which has no `onSelect` and spreads unknown props
              // onto the underlying div — where React binds `onSelect` to the
              // DOM text-selection event. It type-checks, the menu closes on
              // click, and the handler never runs.
              <DropdownMenuItem
                key={opt}
                disabled={isDisabled}
                onClick={() => onChange(opt)}
                className="flex items-center justify-between gap-3 text-sm"
              >
                <span className={isDisabled ? "opacity-50" : ""}>{optionLabels[opt]}</span>
                {isSelected ? (
                  <Check aria-hidden className="size-3.5 text-foreground/70" />
                ) : null}
              </DropdownMenuItem>
            );
          })}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Composer
// ---------------------------------------------------------------------------

export interface ComposerProps {
  state: ComposerState;
  onChange: (next: ComposerState) => void;
  /** Click handler for "Save preset" — null hides the action. */
  onSavePreset?: () => void;
  /** Optional list of distinct repos to populate the repo filter. */
  repoOptions?: string[];
  /**
   * The active preset hardcodes its `group_by`, so the Dimension
   * dropdown would change the URL and nothing else. Render it as a
   * read-only statement instead — the same treatment `primitive`
   * already gets, and for the same reason.
   */
  dimensionLocked?: boolean;
  /**
   * Whether the caller may read other users' rows (admin role,
   * resolved server-side by the page). Without it the user filter is
   * not a control the caller can use, so it renders locked rather than
   * advertising "anyone" — see `UserPill`.
   */
  canReadOrg?: boolean;
  className?: string;
}

export function Composer({
  state,
  onChange,
  onSavePreset,
  repoOptions = EMPTY_REPO_OPTIONS,
  dimensionLocked = false,
  canReadOrg = false,
  className,
}: ComposerProps) {
  const [copied, setCopied] = useState(false);

  const validDims = VALID_DIMENSIONS[state.primitive];

  // "" is the "Any" sentinel; the active repo is appended when the
  // fetched list doesn't already carry it (see the Picker below).
  const repoChoices = useMemo(() => {
    const active = state.filters.repo;
    const base = ["", ...repoOptions];
    return active && !base.includes(active) ? [...base, active] : base;
  }, [repoOptions, state.filters.repo]);

  const handleCopyShareLink = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      // Cubic-bezier cross-fade timing matches the chart hover dim,
      // so the copied state feels in-family with everything else.
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      // Clipboard API can fail in HTTP / sandbox contexts — degrade
      // silently; the URL is still in the address bar.
    }
  }, []);

  return (
    <div
      className={cn(
        // Card-style surface with a soft shadow over a 1px border —
        // shadows-over-borders for natural depth.
        "rounded-2xl border bg-card/50 p-4 shadow-[0_1px_2px_-1px_oklch(0_0_0/0.06),0_4px_8px_-2px_oklch(0_0_0/0.04)]",
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        {/* Read-only: the preset chooses the aggregate, so this is a
            statement of what you're looking at, not a control. */}
        <Badge variant="outline" className="h-9 px-3 text-xs font-normal">
          {/* "Primitive" is our word for it, not the reader's — they
              are looking at a measure. The URL key stays `primitive`. */}
          <span className="text-muted-foreground">Measure:&nbsp;</span>
          <span className="font-medium text-foreground">
            {PRIMITIVE_LABELS[state.primitive]}
          </span>
        </Badge>
        {dimensionLocked ? (
          <Badge variant="outline" className="h-9 px-3 text-xs font-normal">
            <span className="text-muted-foreground">Dimension:&nbsp;</span>
            <span className="font-medium text-foreground">
              {DIMENSION_LABELS[state.dimension]}
            </span>
          </Badge>
        ) : (
          <Picker
            label="Dimension"
            value={state.dimension}
            options={validDims}
            optionLabels={DIMENSION_LABELS}
            onChange={(d) => onChange({ ...state, dimension: d })}
          />
        )}
        <Picker
          label="Window"
          value={state.window}
          options={WINDOWS}
          optionLabels={WINDOW_LABELS}
          onChange={(w) => onChange({ ...state, window: w })}
        />
        <Picker
          label="Bucket"
          value={state.bucket}
          options={BUCKETS}
          optionLabels={BUCKET_LABELS}
          onChange={(b) => onChange({ ...state, bucket: b })}
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2 border-t pt-3">
        <span className="text-xs text-muted-foreground">Filters</span>

        {repoOptions.length > 0 ? (
          <Picker
            label="Repo"
            value={state.filters.repo ?? ""}
            // A shared link can carry a `repo` the caller's own repo
            // list doesn't contain (someone else's repo, or one that
            // aged out of the window). Keep it in the options so the
            // trigger has a label to render and the user can still
            // clear it, rather than showing a blank button.
            options={repoChoices}
            optionLabels={
              Object.fromEntries(
                repoChoices.map((r) => [r, r === "" ? "Any" : r]),
              ) as Record<string, string>
            }
            onChange={(repo) =>
              onChange({
                ...state,
                filters: { ...state.filters, repo: repo || undefined },
              })
            }
          />
        ) : null}

        <UserPill
          userId={state.filters.user}
          canReadOrg={canReadOrg}
          onClear={() =>
            onChange({
              ...state,
              filters: { ...state.filters, user: undefined },
            })
          }
        />

        <Button
          type="button"
          variant={state.filters.error ? "default" : "outline"}
          size="sm"
          className={cn(
            "h-9 px-3 active:scale-[0.96]",
            "transition-[transform,background-color,border-color] duration-150",
          )}
          style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
          onClick={() =>
            onChange({
              ...state,
              filters: { ...state.filters, error: !state.filters.error || undefined },
            })
          }
        >
          {state.filters.error ? "Errors only" : "Errors: any"}
        </Button>

        <div className="ml-auto flex items-center gap-2">
          {onSavePreset ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-9 active:scale-[0.96]"
              onClick={onSavePreset}
            >
              Save preset
            </Button>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-9 gap-2 active:scale-[0.96]"
            onClick={handleCopyShareLink}
            aria-label="Copy share link"
          >
            {/* Cross-fade between the share + check icons via opacity
                so they don't visually pop (per
                make-interfaces-feel-better #7). */}
            <span className="relative inline-flex size-3.5">
              <Share2
                aria-hidden
                className={cn(
                  "absolute inset-0 size-3.5",
                  "transition-[opacity,transform] duration-200",
                )}
                style={{
                  opacity: copied ? 0 : 1,
                  transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                  transform: copied ? "scale(0.25)" : "scale(1)",
                }}
              />
              <Check
                aria-hidden
                className={cn(
                  "absolute inset-0 size-3.5 text-surface-success-foreground",
                  "transition-[opacity,transform] duration-200",
                )}
                style={{
                  opacity: copied ? 1 : 0,
                  transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                  transform: copied ? "scale(1)" : "scale(0.25)",
                  filter: copied ? "blur(0px)" : "blur(4px)",
                }}
              />
            </span>
            {copied ? "Copied" : "Share link"}
          </Button>
        </div>
      </div>
    </div>
  );
}

function UserPill({
  userId,
  canReadOrg,
  onClear,
}: {
  userId: string | undefined;
  canReadOrg: boolean;
  onClear: () => void;
}) {
  if (!userId) {
    // "anyone" is only true for an admin. For everybody else the
    // unfiltered view *is* the self-scoped view, so the chip states
    // that and explains why it can't be changed, rather than naming a
    // breadth the queries behind it never had.
    return canReadOrg ? (
      <Badge variant="outline" className="text-xs font-normal text-muted-foreground">
        User: anyone
      </Badge>
    ) : (
      <Badge
        variant="outline"
        className="text-xs font-normal text-muted-foreground"
        title="Admins can filter by teammate."
      >
        User: you
      </Badge>
    );
  }
  // Truncate the user id to first 6 chars — UUIDs are long and the
  // filter chip is for context, not lookup.
  const short = userId.slice(0, 8);
  return (
    <button
      type="button"
      onClick={onClear}
      className={cn(
        "inline-flex h-9 items-center gap-1.5 rounded-md border px-2.5 text-xs",
        "active:scale-[0.96] transition-transform duration-150",
      )}
      style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
      aria-label="Clear user filter"
    >
      <span className="text-muted-foreground">User:</span>
      <span style={{ fontVariantNumeric: "tabular-nums" }}>{short}…</span>
      <Copy aria-hidden className="size-3 opacity-50" />
    </button>
  );
}
