"use client";

/**
 * Step 5 — Review.
 *
 * Surfaces every field from the prior steps in a compact summary
 * card, then exposes the "Create draft" button that fires the POST.
 * The submit handler — and the optional follow-up ``PUT
 * /components/{slug}/code/react_tsx`` — is implemented here so the
 * wizard shell stays a thin orchestrator.
 */

import { useState } from "react";
import { Loader2, Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { saveBlockCode } from "@/lib/design-system/block-code";
import { createComponent } from "@/lib/design-system/create-component";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import type { DSComponent } from "@/lib/design-system/types";

import { rowsToPayload } from "./props-schema-builder";
import type { WizardState } from "./wizard-state";

interface StepReviewProps {
  state: WizardState;
  onCreated: (component: DSComponent) => void;
}

function describeError(err: unknown): string {
  if (err instanceof DesignSystemFetchError) {
    if (err.status === 401) return "Sign in to create a component.";
    if (err.status === 403) {
      return "Per-user auth required — this session is using the shared service token.";
    }
    if (err.status === 409) return "A component with this slug already exists.";
    if (err.status === 422 || err.status === 400) {
      return `Server rejected the request (${err.status}). Check your inputs.`;
    }
    return `Create failed (${err.status}). Try again.`;
  }
  return "Create failed — network error.";
}

export function StepReview({ state, onCreated }: StepReviewProps) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const payload = rowsToPayload(state.propRows);
  const propsSummary = state.propsSkipped
    ? "Skipped"
    : Object.keys(payload.props_schema).length === 0
      ? "No props declared"
      : `${Object.keys(payload.props_schema).length} prop${
          Object.keys(payload.props_schema).length === 1 ? "" : "s"
        }`;
  const codeIncluded = !state.codeSkipped && state.code.trim().length > 0;

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const created = await createComponent({
        slug: state.slug.trim(),
        name: state.name.trim(),
        category: state.category,
        when_used: state.when_used.trim(),
        how_behaves: state.how_behaves.trim(),
        interactions: state.interactions.trim(),
        information: state.information.trim(),
        props_schema: payload.props_schema,
        default_props: payload.default_props,
      });
      if (codeIncluded) {
        try {
          await saveBlockCode("component", created.slug, "react_tsx", {
            source: state.code,
          });
        } catch (codeErr) {
          // Code save is best-effort — the component is already
          // created, so we surface a softer warning instead of
          // blocking the user. They can re-paste from the Inspector
          // code tab.
          console.warn("[create-component] initial code PUT failed", codeErr);
        }
      }
      onCreated(created);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex flex-col gap-5" data-testid="step-review">
      <div
        className="rounded-md border bg-card/40 p-4 text-sm"
        data-testid="step-review-summary"
      >
        <dl className="grid grid-cols-[140px_1fr] gap-x-4 gap-y-2">
          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Name
          </dt>
          <dd>{state.name}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Slug
          </dt>
          <dd className="font-mono text-xs">{state.slug}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Category
          </dt>
          <dd>
            <Badge variant="secondary" className="font-mono text-[11px]">
              {state.category}
            </Badge>
          </dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            When used
          </dt>
          <dd className="whitespace-pre-line text-xs">{state.when_used}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            How behaves
          </dt>
          <dd className="whitespace-pre-line text-xs">{state.how_behaves}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Interactions
          </dt>
          <dd className="whitespace-pre-line text-xs">{state.interactions}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Information
          </dt>
          <dd className="whitespace-pre-line text-xs">{state.information}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Props
          </dt>
          <dd data-testid="step-review-props-summary">{propsSummary}</dd>

          <dt className="text-xs uppercase tracking-wider text-muted-foreground">
            Initial code
          </dt>
          <dd data-testid="step-review-code-summary">
            {codeIncluded
              ? `${state.code.split("\n").length} lines of TSX`
              : "None"}
          </dd>
        </dl>
      </div>

      {error ? (
        <p
          className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive"
          data-testid="step-review-error"
        >
          {error}
        </p>
      ) : null}

      <div className="flex items-center justify-end">
        <Button
          type="button"
          onClick={() => void handleSubmit()}
          disabled={submitting}
          data-testid="step-review-submit"
        >
          {submitting ? (
            <>
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              Creating…
            </>
          ) : (
            <>
              <Sparkles className="mr-1.5 h-3.5 w-3.5" />
              Create draft
            </>
          )}
        </Button>
      </div>
    </div>
  );
}
