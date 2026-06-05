/**
 * Prose tab — the four agent-facing fields rendered as labelled
 * sections, each with a schema-docs.json tooltip on hover.
 *
 * Phase 10 (NEURA-521) makes each field inline-editable:
 *   - Click (or Tab-focus) to expand the read-only chip into a
 *     ``<Textarea>`` pre-filled with the current value.
 *   - Edits autosave on blur with a 600ms keystroke debounce so
 *     rapid edits batch into a single PATCH.
 *   - A "Saving…" indicator appears while the request is in flight.
 *   - 4xx/5xx revert the optimistic SWR cache write and toast a
 *     human-readable error.
 *   - 403 ``per_user_required`` flips the field back to read-only
 *     with a tooltip nudging the user to sign in — mirrors the
 *     Phase 4 behaviour on the Code tab.
 *
 * The status dropdown that lives above the four fields uses the
 * same PATCH plumbing and the same 403 gating.
 */
"use client";

import { Info, Loader2 } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { useSWRConfig } from "swr";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import {
  blockCacheKey,
  blockFullCacheKey,
  isPerUserRequiredError,
  patchBlock,
  type BlockPatchBody,
  type EditableBlockKind,
} from "@/lib/design-system/block-edit";
import { getFieldDocs } from "@/lib/design-system/schema-docs";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";
import { useInspectorToast } from "./toast";

interface ProseTabProps {
  component: DSComponent;
  /** Defaults to ``"component"`` — exposed so the same surface can mount
   *  for section / screen / page Inspectors once those land. */
  kind?: EditableBlockKind;
}

type ProseField = "when_used" | "how_behaves" | "interactions" | "information";

const FIELDS: Array<{ key: ProseField; label: string }> = [
  { key: "when_used", label: "When used" },
  { key: "how_behaves", label: "How it behaves" },
  { key: "interactions", label: "Interactions" },
  { key: "information", label: "Information" },
];

const STATUS_OPTIONS: ReadonlyArray<{ value: BlockStatus; label: string }> = [
  { value: "draft", label: "Draft" },
  { value: "proposed", label: "Proposed" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "deprecated", label: "Deprecated" },
];

const DEBOUNCE_MS = 600;

export function ProseTab({ component, kind = "component" }: ProseTabProps) {
  return (
    <TooltipProvider>
      <div className="flex flex-col gap-5" data-testid="prose-tab-root">
        <StatusRow component={component} kind={kind} />
        {FIELDS.map(({ key, label }) => (
          <EditableProseField
            key={key}
            component={component}
            kind={kind}
            fieldKey={key}
            label={label}
          />
        ))}
      </div>
    </TooltipProvider>
  );
}

// ---------- Status row ----------

function StatusRow({
  component,
  kind,
}: {
  component: DSComponent;
  kind: EditableBlockKind;
}) {
  const selectId = useId();
  const { mutate } = useSWRConfig();
  const { showToast } = useInspectorToast();
  const [saving, setSaving] = useState(false);
  const [locked, setLocked] = useState(false);

  const onChange = useCallback(
    async (next: BlockStatus) => {
      if (next === component.status) return;
      const cacheKey = blockCacheKey(kind, component.slug);
      const fullKey = blockFullCacheKey(kind, component.slug);
      const optimistic: DSComponent = { ...component, status: next };
      // Optimistic write — populate cache and tell SWR not to revalidate
      // while the PATCH is in flight; we replace with the server row on
      // success below.
      mutate(cacheKey, optimistic, { revalidate: false });
      setSaving(true);
      try {
        const updated = await patchBlock(kind, component.slug, { status: next });
        mutate(cacheKey, updated, { revalidate: false });
        // Materialized-view backed shape — invalidate so revisions tab
        // picks up the new audit row on next mount.
        mutate(fullKey);
      } catch (err) {
        // Revert the optimistic cache write.
        mutate(cacheKey, component, { revalidate: false });
        if (isPerUserRequiredError(err)) {
          setLocked(true);
          showToast("Sign in to change status", "warning");
        } else {
          const msg =
            err instanceof Error ? err.message : "Failed to save status";
          showToast(msg, "warning");
          console.error("[prose-tab] status PATCH failed", err);
        }
      } finally {
        setSaving(false);
      }
    },
    [component, kind, mutate, showToast],
  );

  if (locked) {
    return (
      <header
        data-testid="prose-status-row"
        className="flex items-center gap-2 border-b pb-3"
      >
        <label
          htmlFor={selectId}
          className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground"
        >
          Status
        </label>
        <Tooltip>
          <TooltipTrigger asChild>
            <span
              data-testid="prose-status-locked"
              className="rounded border bg-muted px-2 py-1 font-mono text-[11px] text-muted-foreground"
            >
              {component.status}
            </span>
          </TooltipTrigger>
          <TooltipContent>
            <p className="text-[11px]">Sign in to edit</p>
          </TooltipContent>
        </Tooltip>
      </header>
    );
  }

  return (
    <header
      data-testid="prose-status-row"
      className="flex items-center gap-2 border-b pb-3"
    >
      <label
        htmlFor={selectId}
        className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground"
      >
        Status
      </label>
      <select
        id={selectId}
        data-testid="prose-status-select"
        value={component.status}
        onChange={(e) => void onChange(e.target.value as BlockStatus)}
        disabled={saving}
        // Phone tap target: ``min-h-11`` (44px) so the dropdown clears
        // the iOS hit-target floor. The wider sm:h-7 reverts to the
        // compact desktop chrome above the ``md`` breakpoint.
        className={cn(
          "min-h-11 rounded border border-input bg-background px-2 font-mono text-[11px]",
          "sm:h-7 sm:min-h-0",
          "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
          saving && "opacity-60",
        )}
      >
        {STATUS_OPTIONS.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
      {saving ? (
        <span
          data-testid="prose-status-saving"
          className="flex items-center gap-1 text-[11px] text-muted-foreground"
        >
          <Loader2 className="size-3 animate-spin" />
          Saving…
        </span>
      ) : null}
    </header>
  );
}

// ---------- Editable prose field ----------

interface EditableProseFieldProps {
  component: DSComponent;
  kind: EditableBlockKind;
  fieldKey: ProseField;
  label: string;
}

function EditableProseField({
  component,
  kind,
  fieldKey,
  label,
}: EditableProseFieldProps) {
  const initial = (component[fieldKey] as string | null | undefined) ?? "";
  const fieldDoc = getFieldDocs("components", fieldKey);
  const { mutate } = useSWRConfig();
  const { showToast } = useInspectorToast();

  // Local draft so debounced edits don't fight SWR re-renders. The
  // chip-vs-editor toggle is controlled by ``editing``; an ``open`` field
  // shows the textarea even when the value is empty.
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [locked, setLocked] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSavedRef = useRef<string>(initial);
  // Phase 17 / NEURA-530: virtual-keyboard dismiss on mobile fires a
  // ``blur`` even when the user only tapped to look at the value. Track
  // whether the user actually mutated the draft so we don't PATCH an
  // unchanged row on every keyboard-dismiss.
  const touchedRef = useRef<boolean>(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  // Mirror the draft into a ref so the blur handler reads the latest
  // value rather than the closure snapshot at the time of mount /
  // re-render. Without this, fast type→blur sequences fire a PATCH
  // against the prior render's draft (an empty string on first edit).
  const draftRef = useRef<string>(initial);
  // Sync ref baselines when SWR hands us a new payload (e.g. another tab
  // edited the same row). We intentionally only adopt the server value when
  // the user isn't actively typing. Draft state is NOT set here — the
  // displayed value is derived from ``initial`` when not editing, so there
  // is no need to mirror it into state (fixes no-derived-state).
  useEffect(() => {
    if (!editing) {
      draftRef.current = initial;
      lastSavedRef.current = initial;
      // Adopting a fresh server value resets the touched flag so the
      // next edit session starts from a clean slate.
      touchedRef.current = false;
    }
  }, [initial, editing]);

  // When the textarea mounts (the chip was tapped), scroll it into the
  // visible viewport so the on-screen keyboard doesn't hide the input
  // on mobile. ``block: "center"`` keeps a bit of breathing room above
  // and below; ``inline: "nearest"`` is a no-op for vertical layouts
  // but avoids horizontal jumps when the page is in an off-axis state.
  useEffect(() => {
    if (!editing) return;
    const el = textareaRef.current;
    if (!el || typeof el.scrollIntoView !== "function") return;
    // Defer one tick so the textarea has rendered + measured.
    const id = window.setTimeout(() => {
      try {
        el.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
      } catch {
        // Older browsers without the smooth-scroll option fall back to the
        // boolean form. Quietly best-effort.
        el.scrollIntoView();
      }
    }, 50);
    return () => window.clearTimeout(id);
  }, [editing]);

  const flush = useCallback(
    async (next: string) => {
      const trimmed = next.trim();
      if (trimmed === lastSavedRef.current.trim()) return;
      const cacheKey = blockCacheKey(kind, component.slug);
      const fullKey = blockFullCacheKey(kind, component.slug);
      const optimistic = { ...component, [fieldKey]: trimmed } as DSComponent;
      mutate(cacheKey, optimistic, { revalidate: false });
      setSaving(true);
      const patch: BlockPatchBody = { [fieldKey]: trimmed } as BlockPatchBody;
      try {
        const updated = await patchBlock(kind, component.slug, patch);
        mutate(cacheKey, updated, { revalidate: false });
        mutate(fullKey);
        lastSavedRef.current = trimmed;
      } catch (err) {
        mutate(cacheKey, component, { revalidate: false });
        setDraft(lastSavedRef.current);
        if (isPerUserRequiredError(err)) {
          setLocked(true);
          showToast("Sign in to edit", "warning");
        } else {
          const msg =
            err instanceof Error ? err.message : `Failed to save ${label}`;
          showToast(msg, "warning");
          console.error(`[prose-tab] ${fieldKey} PATCH failed`, err);
        }
      } finally {
        setSaving(false);
      }
    },
    [component, fieldKey, kind, label, mutate, showToast],
  );

  // Ref that always points to the latest ``flush`` so event handlers
  // (onBlur, scheduleFlush's callback) can read the current version
  // without closing over a potentially-stale useCallback snapshot —
  // fixes the no-event-handler diagnostic.
  const flushRef = useRef(flush);
  useEffect(() => {
    flushRef.current = flush;
  });

  const scheduleFlush = useCallback(
    (next: string) => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
      debounceRef.current = setTimeout(() => {
        debounceRef.current = null;
        void flushRef.current(next);
      }, DEBOUNCE_MS);
    },
    [],
  );

  // Clean up the debounce timer on unmount so a tab-switch doesn't
  // dangle an in-flight PATCH against stale state. The dep array is
  // intentionally empty: ``debounceRef`` is a stable object whose
  // identity never changes — only its ``.current`` mutates.
  useEffect(() => {
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, []);

  const onChange = useCallback(
    (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      const next = e.target.value;
      draftRef.current = next;
      // First real keystroke flips the touched flag — distinguishes a
      // genuine edit from a virtual-keyboard dismiss on mobile.
      touchedRef.current = true;
      setDraft(next);
      scheduleFlush(next);
    },
    [scheduleFlush],
  );

  const onBlur = useCallback(() => {
    // Cancel the debounce + fire immediately so blur is the canonical
    // "I'm done" signal. Read the latest draft from the ref so a
    // type→blur sequence saves the value the user just typed, not a
    // stale closure snapshot.
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
    // Phase 17 / NEURA-530: only PATCH when the user actually edited the
    // value. On mobile the virtual keyboard dismiss fires a blur even
    // when no characters changed, and we don't want that to round-trip
    // an unnecessary PATCH (or worse, blow the optimistic cache away).
    if (touchedRef.current) {
      // Read flush via ref so this handler never needs to be re-created
      // when flush's identity changes (no-event-handler fix).
      void flushRef.current(draftRef.current);
      touchedRef.current = false;
    }
    setEditing(false);
  }, []);

  return (
    <section
      data-testid={`prose-section-${fieldKey}`}
      className="flex flex-col gap-1.5"
    >
      <header className="flex items-center gap-1.5">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          {label}
        </h3>
        {fieldDoc?.description ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                className="rounded-full p-0.5 text-muted-foreground/60 hover:text-foreground"
                aria-label={`What is ${label}?`}
                data-testid={`prose-tooltip-${fieldKey}`}
              >
                <Info className="size-3" />
              </button>
            </TooltipTrigger>
            <TooltipContent className="max-w-[280px]">
              <p className="text-[11px] leading-snug">
                <span className="font-mono opacity-70">
                  components.{fieldKey}
                </span>
                <br />
                {fieldDoc.description}
              </p>
            </TooltipContent>
          </Tooltip>
        ) : null}
        {saving ? (
          <span
            data-testid={`prose-saving-${fieldKey}`}
            className="ml-auto flex items-center gap-1 text-[10px] text-muted-foreground"
          >
            <Loader2 className="size-3 animate-spin" />
            Saving…
          </span>
        ) : (
          <span className="ml-auto font-mono text-[10px] text-muted-foreground/60">
            {(editing ? draft : initial) ? `${(editing ? draft : initial).length} chars` : "empty"}
          </span>
        )}
      </header>

      {locked ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <div
              data-testid={`prose-locked-${fieldKey}`}
              className={cn(
                "whitespace-pre-wrap rounded-md border bg-muted/40 px-3 py-2.5 text-[13px] leading-relaxed text-muted-foreground",
                !initial && "italic",
              )}
            >
              {initial || "—"}
            </div>
          </TooltipTrigger>
          <TooltipContent>
            <p className="text-[11px]">Sign in to edit</p>
          </TooltipContent>
        </Tooltip>
      ) : editing ? (
        <Textarea
          data-testid={`prose-editor-${fieldKey}`}
          data-touched={touchedRef.current ? "true" : "false"}
          ref={textareaRef}
          autoFocus
          value={draft}
          onChange={onChange}
          onBlur={onBlur}
          rows={4}
          className="text-[13px] leading-relaxed"
        />
      ) : (
        <button
          type="button"
          data-testid={`prose-display-${fieldKey}`}
          onClick={() => { setDraft(initial); setEditing(true); }}
          onFocus={() => { setDraft(initial); setEditing(true); }}
          className={cn(
            "whitespace-pre-wrap rounded-md border bg-background px-3 py-2.5 text-left text-[13px] leading-relaxed",
            "hover:border-ring focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
            !initial && "italic text-muted-foreground",
          )}
        >
          {initial || "—"}
        </button>
      )}
    </section>
  );
}
