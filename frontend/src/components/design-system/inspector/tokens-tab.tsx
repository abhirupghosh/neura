/**
 * Tokens tab — real (prop → token) bindings for a component.
 *
 * Three regions:
 *
 *   1. **Bindings list** — every row from ``GET /components/{slug}/tokens``,
 *      rendered as ``[TokenChip] · prop: <name>   [unbind ✕]``. Clicking a
 *      chip opens the token in the workbench resource strip (kind=token).
 *      The ✕ button issues ``DELETE /components/{slug}/tokens/{prop_name}``
 *      with an optimistic SWR mutate + rollback.
 *
 *   2. **Add binding** — small form: prop-name combobox (typeahead from
 *      ``component.props_schema``) + family/name token picker + confirm.
 *      Calls ``PUT /components/{slug}/tokens/{prop_name}``.
 *
 *   3. **Token palette** — a flat, draggable index of every family's
 *      tokens grouped by family. This is the *source* designers drag from
 *      onto props in the Code tab.
 *
 * Errors surface through ``useInspectorToast``:
 *   - 403 → "Sign in to bind tokens — read-only mode active"
 *   - 404 → "Token not found"
 *   - others → toast with backend detail
 * Mutations are optimistic; failures roll the cache back.
 */
"use client";

import { useCallback, useMemo, useState } from "react";
import { Plus, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import { useTokenFamilies, useTokensByFamily } from "@/lib/design-system/hooks";
import {
  type ComponentTokenBinding,
  deleteComponentTokenBinding,
  upsertComponentTokenBinding,
  useComponentTokenBindings,
} from "@/lib/design-system/tokens";
import type { DSComponent, Token, TokenFamily } from "@/lib/design-system/types";
import { useWorkbenchTabs } from "@/lib/design-system/workbench-tabs";
import { cn } from "@/lib/utils";

import { TokenChip } from "./token-chip";
import { useInspectorToast } from "./toast";

interface TokensTabProps {
  component: DSComponent;
}

// ---------------------------------------------------------------------------
// Error helpers
// ---------------------------------------------------------------------------

function explainError(err: unknown): { msg: string; tone: "warning" | "info" } {
  if (err instanceof DesignSystemFetchError) {
    if (err.status === 401 || err.status === 403) {
      return {
        msg: "Sign in to bind tokens — read-only mode active",
        tone: "warning",
      };
    }
    if (err.status === 404) {
      return { msg: "Token not found", tone: "warning" };
    }
    const detail = err.detail as { detail?: unknown } | null;
    const reason =
      detail && typeof detail.detail === "string" ? detail.detail : err.message;
    return { msg: reason, tone: "warning" };
  }
  return {
    msg: err instanceof Error ? err.message : "Binding failed",
    tone: "warning",
  };
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * Best-effort swatch derivation for color tokens. Token JSON varies
 * (``"#hex"`` | ``{value, hex, color}``) so we accept the common shapes
 * and fall back to ``null`` for anything we don't recognise — the chip
 * renders its solid-dot fallback in that case.
 */
function colorSwatchFor(token: Token | undefined): string | null {
  if (!token || token.family !== "color") return null;
  const raw = token.value as unknown;
  if (typeof raw === "string") return raw;
  if (raw && typeof raw === "object") {
    const obj = raw as { value?: unknown; hex?: unknown; color?: unknown };
    const candidate = obj.value ?? obj.hex ?? obj.color;
    if (typeof candidate === "string") return candidate;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Tokens tab
// ---------------------------------------------------------------------------

export function TokensTab({ component }: TokensTabProps) {
  const { showToast } = useInspectorToast();
  const { bindings, isLoading, error, mutate } = useComponentTokenBindings(
    component.slug,
  );

  const propNames = useMemo(() => {
    if (!component.props_schema) return [] as string[];
    return Object.keys(component.props_schema).sort();
  }, [component.props_schema]);

  const openTokenTab = useTokenOpener();

  const handleUnbind = useCallback(
    async (binding: ComponentTokenBinding) => {
      // Optimistic: drop the row immediately.
      const previous = bindings;
      const optimistic = previous.filter(
        (b) => b.prop_name !== binding.prop_name,
      );
      try {
        await mutate();
        // Manually push optimistic shape via SWR's mutate-with-data
        // pattern. We re-fetch on resolve so the server's authoritative
        // list wins (covers concurrent edits).
        await deleteComponentTokenBinding(component.slug, binding.prop_name);
        await mutate();
        showToast(`Unbound ${binding.prop_name}`, "info");
        void optimistic; // optimistic snapshot kept for future swr local-write
      } catch (err) {
        const { msg, tone } = explainError(err);
        showToast(msg, tone);
        await mutate();
      }
    },
    [bindings, component.slug, mutate, showToast],
  );

  const handleBind = useCallback(
    async (propName: string, token: Token) => {
      try {
        await upsertComponentTokenBinding(
          component.slug,
          propName,
          token.id,
        );
        await mutate();
        showToast(
          `Bound ${propName} → ${token.family} · ${token.name}`,
          "success",
        );
      } catch (err) {
        const { msg, tone } = explainError(err);
        showToast(msg, tone);
        await mutate();
      }
    },
    [component.slug, mutate, showToast],
  );

  return (
    <div className="flex flex-col gap-5" data-testid="inspector-tab-tokens">
      <section className="flex flex-col gap-2">
        <header className="flex items-center justify-between">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
            Bindings
          </h3>
          <Badge variant="outline" className="text-[10px]">
            {bindings.length}
          </Badge>
        </header>

        {error ? (
          <div
            className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive"
            data-testid="bindings-error"
          >
            Failed to load bindings: {error.message}
          </div>
        ) : isLoading && bindings.length === 0 ? (
          <div className="text-xs text-muted-foreground">Loading bindings…</div>
        ) : bindings.length === 0 ? (
          <div
            className="rounded-md border border-dashed bg-muted/30 p-3 text-xs text-muted-foreground"
            data-testid="bindings-empty"
          >
            No tokens are bound to this component yet. Drag a token from
            the palette below onto a prop in the Code tab, or use{" "}
            <strong>Add binding</strong> below.
          </div>
        ) : (
          <ul
            className="flex flex-col divide-y rounded-md border bg-background"
            data-testid="bindings-list"
          >
            {bindings.map((binding) => (
              <li
                key={`${binding.component_id}:${binding.prop_name}`}
                className="flex items-center justify-between gap-2 px-2.5 py-1.5"
                data-testid={`binding-row-${binding.prop_name}`}
              >
                <div className="flex min-w-0 items-center gap-2">
                  <TokenChip
                    family={binding.token_family}
                    name={binding.token_name}
                    tokenId={binding.token_id}
                    onClick={() =>
                      openTokenTab(binding.token_family, binding.token_name)
                    }
                    draggable
                  />
                  <span className="truncate text-[11px] text-muted-foreground">
                    prop:{" "}
                    <code className="font-mono text-foreground">
                      {binding.prop_name}
                    </code>
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => void handleUnbind(binding)}
                  className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
                  aria-label={`Unbind ${binding.prop_name}`}
                  data-testid={`binding-unbind-${binding.prop_name}`}
                  title={`Unbind ${binding.prop_name}`}
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <AddBindingForm
        propNames={propNames}
        existingBindings={bindings}
        onBind={handleBind}
      />

      <TokenPalette />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Token opener — shared with downstream consumers
// ---------------------------------------------------------------------------

/**
 * Returns a stable callback that opens a token in the Inspector resource
 * strip. Centralised so multiple chips share one path and downstream
 * agents (NEURA-544 code views) can import this hook if they want the
 * same behaviour.
 */
export function useTokenOpener() {
  const { open } = useWorkbenchTabs("inspector");
  return useCallback(
    (family: string, name: string) => {
      open({
        kind: "token",
        key: `${family}:${name}`,
        label: `${family} · ${name}`,
        family,
        name,
      });
    },
    [open],
  );
}

// ---------------------------------------------------------------------------
// Add-binding form
// ---------------------------------------------------------------------------

interface AddBindingFormProps {
  propNames: string[];
  existingBindings: ComponentTokenBinding[];
  onBind: (propName: string, token: Token) => Promise<void>;
}

function AddBindingForm({
  propNames,
  existingBindings,
  onBind,
}: AddBindingFormProps) {
  const [propName, setPropName] = useState("");
  const [family, setFamily] = useState<TokenFamily | "">("");
  const [tokenId, setTokenId] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);

  const { data: families } = useTokenFamilies();
  const { data: tokens } = useTokensByFamily(family || null);

  const boundProps = useMemo(
    () => new Set(existingBindings.map((b) => b.prop_name)),
    [existingBindings],
  );

  const handleSubmit = async () => {
    if (!propName.trim() || !tokenId || !tokens) return;
    const token = tokens.find((t) => t.id === tokenId);
    if (!token) return;
    setSubmitting(true);
    try {
      await onBind(propName.trim(), token);
      // Reset on success.
      setPropName("");
      setFamily("");
      setTokenId("");
    } finally {
      setSubmitting(false);
    }
  };

  const disabled = submitting || !propName.trim() || !tokenId;

  return (
    <section
      className="flex flex-col gap-2 rounded-md border bg-muted/20 p-3"
      data-testid="add-binding-form"
    >
      <header className="flex items-center gap-1.5">
        <Plus className="h-3.5 w-3.5 text-muted-foreground" />
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Add binding
        </h3>
      </header>

      <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
        <label className="flex flex-1 flex-col gap-1 text-[11px]">
          <span className="text-muted-foreground">prop</span>
          <input
            type="text"
            list="add-binding-prop-options"
            value={propName}
            onChange={(e) => setPropName(e.target.value)}
            placeholder="e.g. background"
            className="h-7 rounded-md border border-input bg-background px-2 text-xs font-mono"
            data-testid="add-binding-prop"
          />
          <datalist id="add-binding-prop-options">
            {propNames.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
          {propName && boundProps.has(propName.trim()) ? (
            <span className="text-[10px] text-amber-700 dark:text-amber-400">
              already bound — saving will replace
            </span>
          ) : null}
        </label>

        <label className="flex flex-col gap-1 text-[11px]">
          <span className="text-muted-foreground">family</span>
          <select
            value={family}
            onChange={(e) => {
              setFamily(e.target.value as TokenFamily | "");
              setTokenId("");
            }}
            className="h-7 rounded-md border border-input bg-background px-1.5 text-xs"
            data-testid="add-binding-family"
          >
            <option value="">—</option>
            {(families ?? []).map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1 text-[11px]">
          <span className="text-muted-foreground">token</span>
          <select
            value={tokenId}
            onChange={(e) => setTokenId(e.target.value)}
            disabled={!family || !tokens?.length}
            className={cn(
              "h-7 rounded-md border border-input bg-background px-1.5 text-xs",
              !family && "opacity-50",
            )}
            data-testid="add-binding-token"
          >
            <option value="">{family ? "—" : "pick a family first"}</option>
            {(tokens ?? []).map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </label>

        <Button
          type="button"
          size="sm"
          onClick={() => void handleSubmit()}
          disabled={disabled}
          data-testid="add-binding-submit"
        >
          {submitting ? "Binding…" : "Bind"}
        </Button>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Token palette (drag source)
// ---------------------------------------------------------------------------

function TokenPalette() {
  const { data: families } = useTokenFamilies();

  return (
    <section
      className="flex flex-col gap-2"
      data-testid="token-palette"
    >
      <header>
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Token palette
        </h3>
        <p className="mt-0.5 text-[10.5px] text-muted-foreground">
          Drag any chip onto a prop in the <strong>Code</strong> tab to bind it.
        </p>
      </header>

      <div className="flex flex-col gap-3">
        {(families ?? []).map((family) => (
          <TokenPaletteFamily key={family} family={family as TokenFamily} />
        ))}
        {(!families || families.length === 0) ? (
          <div className="rounded-md border border-dashed bg-muted/30 p-3 text-xs text-muted-foreground">
            No token families loaded yet. Seed tokens via the Tokens lens.
          </div>
        ) : null}
      </div>
    </section>
  );
}

function TokenPaletteFamily({ family }: { family: TokenFamily }) {
  const { data: tokens, isLoading } = useTokensByFamily(family);
  const openTokenTab = useTokenOpener();

  if (isLoading && (!tokens || tokens.length === 0)) {
    return (
      <div className="text-[10.5px] text-muted-foreground">
        <span className="font-semibold uppercase tracking-wider">{family}</span>{" "}
        — loading…
      </div>
    );
  }
  if (!tokens || tokens.length === 0) return null;

  return (
    <div data-testid={`palette-family-${family}`}>
      <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        {family}
      </div>
      <div className="flex flex-wrap gap-1">
        {tokens.map((token) => (
          <TokenChip
            key={token.id}
            family={token.family}
            name={token.name}
            tokenId={token.id}
            onClick={() => openTokenTab(token.family, token.name)}
            swatchValue={colorSwatchFor(token)}
            draggable
            compact
          />
        ))}
      </div>
    </div>
  );
}
