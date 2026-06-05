"use client";

/**
 * Step 1 — Identity.
 *
 * Captures ``name``, ``slug``, and ``category``. As the user types
 * into ``name``, the slug auto-derives until the user manually edits
 * the slug (at which point auto-derivation is disabled). The slug is
 * validated against the server-side regex inline and probed for
 * availability via ``GET /components/{slug}`` (debounced).
 */

import { useCallback, useEffect, useRef } from "react";
import { AlertCircle, Check, Loader2 } from "lucide-react";

import { Input } from "@/components/ui/input";
import {
  checkSlugAvailable,
  deriveSlugFromName,
  isValidSlug,
} from "@/lib/design-system/create-component";
import type { ComponentCategory } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

import type { WizardState } from "./wizard-state";

const CATEGORIES: ReadonlyArray<ComponentCategory> = [
  "form",
  "navigation",
  "feedback",
  "data_display",
  "layout",
  "overlay",
  "utility",
  "typography",
  "media",
  "disclosure",
  "action",
];

interface StepIdentityProps {
  state: WizardState;
  onChange: (patch: Partial<WizardState>) => void;
}

const DEBOUNCE_MS = 400;

export function StepIdentity({ state, onChange }: StepIdentityProps) {
  // Track the latest in-flight slug probe so a stale response can't
  // overwrite a fresher status. Pure ref state — no re-renders.
  const probeIdRef = useRef(0);

  // Keep a stable ref to the latest onChange so the slug-probe effect
  // can call it without taking onChange as a dependency (which would
  // refire the debounced probe on every parent re-render).
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  });

  const onNameChange = useCallback(
    (next: string) => {
      const patch: Partial<WizardState> = { name: next };
      if (state.slugAuto) {
        patch.slug = deriveSlugFromName(next);
      }
      onChange(patch);
    },
    [state.slugAuto, onChange],
  );

  const onSlugChange = useCallback(
    (next: string) => {
      onChange({
        slug: next,
        // The user touched the slug — stop tracking the name.
        slugAuto: false,
      });
    },
    [onChange],
  );

  // Slug availability probe — debounced, race-safe.
  useEffect(() => {
    const slug = state.slug.trim();
    if (slug === "") {
      onChangeRef.current({ slugAvailability: { state: "idle" } });
      return;
    }
    if (!isValidSlug(slug)) {
      // Don't probe an invalid slug — the syntax error is the louder
      // signal; we'd just generate a 404 anyway.
      onChangeRef.current({ slugAvailability: { state: "idle" } });
      return;
    }
    const myId = ++probeIdRef.current;
    onChangeRef.current({ slugAvailability: { state: "checking" } });
    const handle = setTimeout(() => {
      if (myId !== probeIdRef.current) return;
      void checkSlugAvailable(slug)
        .then((free) => {
          if (myId !== probeIdRef.current) return;
          onChangeRef.current({
            slugAvailability: { state: free ? "free" : "taken" },
          });
        })
        .catch((err: unknown) => {
          if (myId !== probeIdRef.current) return;
          onChangeRef.current({
            slugAvailability: {
              state: "error",
              message: err instanceof Error ? err.message : "Lookup failed",
            },
          });
        });
    }, DEBOUNCE_MS);
    return () => clearTimeout(handle);
  }, [state.slug]);

  const slugSyntaxValid = state.slug === "" || isValidSlug(state.slug);

  return (
    <div className="flex flex-col gap-5" data-testid="step-identity">
      <label htmlFor="step-identity-name" className="flex flex-col gap-1.5">
        <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
          Name <span className="text-destructive">*</span>
        </span>
        <Input
          id="step-identity-name"
          value={state.name}
          onChange={(e) => onNameChange(e.target.value)}
          placeholder="Action button"
          maxLength={200}
          autoFocus
          data-testid="step-identity-name"
        />
        <span className="text-[11px] text-muted-foreground">
          Display name shown in the catalog and inspector. 1–200 chars.
        </span>
      </label>

      <label className="flex flex-col gap-1.5">
        <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
          Slug <span className="text-destructive">*</span>
        </span>
        <div className="relative">
          <Input
            value={state.slug}
            onChange={(e) => onSlugChange(e.target.value)}
            placeholder="action-button"
            aria-invalid={!slugSyntaxValid}
            data-testid="step-identity-slug"
            className={cn(
              "pr-9 font-mono text-sm",
              !slugSyntaxValid && "border-destructive",
            )}
          />
          <div className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2">
            {state.slugAvailability.state === "checking" ? (
              <Loader2
                className="size-4 animate-spin text-muted-foreground"
                data-testid="step-identity-slug-checking"
              />
            ) : state.slugAvailability.state === "free" ? (
              <Check
                className="size-4 text-surface-success-foreground"
                data-testid="step-identity-slug-free"
              />
            ) : state.slugAvailability.state === "taken" ? (
              <AlertCircle
                className="size-4 text-destructive"
                data-testid="step-identity-slug-taken"
              />
            ) : null}
          </div>
        </div>

        {!slugSyntaxValid ? (
          <span
            className="text-[11px] text-destructive"
            data-testid="step-identity-slug-syntax-error"
          >
            Must match <code className="font-mono">^[a-z][a-z0-9-]*$</code>:
            lowercase letters, digits, and dashes only; first char a letter.
          </span>
        ) : state.slugAvailability.state === "taken" ? (
          <span
            className="text-[11px] text-destructive"
            data-testid="step-identity-slug-taken-msg"
          >
            Already exists. Pick another slug.
          </span>
        ) : state.slugAvailability.state === "free" ? (
          <span className="text-[11px] text-surface-success-foreground">
            Slug is available.
          </span>
        ) : (
          <span className="text-[11px] text-muted-foreground">
            Auto-derived from the name. Edit to override.
          </span>
        )}
      </label>

      <label className="flex flex-col gap-1.5">
        <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
          Category
        </span>
        <select
          value={state.category}
          onChange={(e) =>
            onChange({ category: e.target.value as ComponentCategory })
          }
          data-testid="step-identity-category"
          className={cn(
            "h-9 cursor-pointer rounded-md border border-input bg-background px-2 text-sm",
            "focus:outline-none focus:ring-2 focus:ring-ring",
          )}
        >
          {CATEGORIES.map((cat) => (
            <option key={cat} value={cat}>
              {cat}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}
