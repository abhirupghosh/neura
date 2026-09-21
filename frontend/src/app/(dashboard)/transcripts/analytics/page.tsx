"use client";

/**
 * `/transcripts/analytics`, composer-driven analytics surface (NEURA-652).
 *
 * Layout per the Phase 5.5 wireframe:
 *
 *   ┌────────────┬──────────────────────────────────────┐
 *   │  PRESETS   │  Composer (primitive x dim x …)     │
 *   │  ▸ Roadmap │  ─────────────────────────────────  │
 *   │  ▸ Team    │                                     │
 *   │  ▸ Failure │  Active preset's chart(s)           │
 *   │  ▸ Coach   │                                     │
 *   │  …saved   │                                     │
 *   │  + new    │                                     │
 *   └────────────┴──────────────────────────────────────┘
 *
 * URL state contract:
 *   ?preset=<key>&primitive=<…>&dim=<…>&window=<…>&bucket=<…>&repo=<…>&user_id=<…>&err=1
 *
 * - The state is fully owned by the URL (search params). Changes from
 *   the Composer / Preset Rail call `router.replace()` so the back
 *   button restores the previous tuple.
 * - Default preset (no params): Team productivity, 7d window.
 * - Saved + recent presets are stashed in `localStorage`; this is a
 *   v1 substitute for a server-side persistence row.
 */

import { Suspense, useCallback, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  DEFAULT_PRESET,
  PRESETS_WITH_FIXED_DIMENSION,
  PRESET_LABELS,
  deserializeFromUrl,
  presetTemplates,
  serializeToUrl,
  type ComposerState,
  type PresetKey,
} from "@/lib/composer";
import { useCanReadOrg, useOwnUserId } from "@/lib/api/telemetry-agg";
import { UNATTRIBUTED_REPO_KEY, useTelemetryRepos } from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import { ActiveFilters } from "../_components/active-filters";
import { Composer } from "../_components/composer";
import { PRESET_COMPONENTS } from "../_components/presets";
import { TranscriptsTabs } from "../_components/transcripts-tabs";

const SAVED_PRESETS_KEY = "neura:transcripts:saved-presets";
const RECENT_PRESETS_KEY = "neura:transcripts:recent-presets";

interface SavedPreset {
  id: string;
  name: string;
  /** Snapshot of the composer state when saved. */
  state: ComposerState;
  createdAt: string;
}

export default function AnalyticsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading…</div>}>
      <AnalyticsPageInner />
    </Suspense>
  );
}

function AnalyticsPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const { state: urlState, presetKey } = useMemo(() => {
    return deserializeFromUrl(new URLSearchParams(searchParams.toString()));
  }, [searchParams]);

  const activePresetKey: PresetKey = presetKey ?? DEFAULT_PRESET;
  const ActivePreset = PRESET_COMPONENTS[activePresetKey];

  // ---- Repo filter options ---------------------------------------
  //
  // `repo_key` is exactly what the agg endpoints filter on: the
  // backend derives it as COALESCE(s.repo_name, '__none__') and the
  // composer's `filters.repo` is threaded straight through as
  // `repo_name`. Two kinds of key can't match a CAGG row, and both are
  // dropped here rather than offered and then silently matching
  // nothing:
  //
  // - The `__none__` sentinel stands for "no repo attribution" and is
  //   not a real `repo_name`.
  // - An extra-only key (`is_primary === false`). The CAGGs stamp
  //   `telemetry_fact_events.repo_name` from the session's *primary*
  //   repo, and extras are recorded precisely when they differ from
  //   it, so an extra-only key matches zero rows by construction.
  //
  // While the SWR call is loading or errored, `data` is undefined and
  // this is `[]`, which the Composer reads as "no repo filter to
  // offer" and simply doesn't render the control.
  const { data: reposData } = useTelemetryRepos();
  const repoOptions = useMemo(
    () =>
      reposData?.repos
        ?.filter((r) => r.repo_key !== UNATTRIBUTED_REPO_KEY)
        .filter((r) => r.is_primary !== false)
        .map((r) => r.repo_key) ?? [],
    [reposData],
  );

  // ---- User filter: only if the caller may actually read that user -
  //
  // `?user_id=` can name anybody — a link shared by an admin, a saved
  // preset, a hand-edited URL. Reading someone else's rows needs the
  // admin role, resolved server-side. Without it we drop the filter
  // *at the single point every consumer reads from*, so the chip
  // strip, the Composer and the preset all agree, and say so in a
  // banner.
  //
  // The alternative shapes are both dishonest: forwarding it renders
  // "Couldn't load…" on every panel with no explanation of why, and
  // keeping the chip while quietly querying `self` puts the caller's
  // own numbers under another engineer's label.
  const canReadOrg = useCanReadOrg();
  const ownUserId = useOwnUserId();
  const foreignUserFilter =
    !canReadOrg &&
    Boolean(urlState.filters.user) &&
    // `ownUserId` is undefined while the probe is in flight; treat the
    // filter as foreign until we know otherwise (fail closed, and the
    // banner disappears on its own if it turns out to be the caller).
    urlState.filters.user !== ownUserId;
  const state: ComposerState = useMemo(
    () =>
      foreignUserFilter
        ? { ...urlState, filters: { ...urlState.filters, user: undefined } }
        : urlState,
    [urlState, foreignUserFilter],
  );

  // ---- URL writers ------------------------------------------------
  const writeState = useCallback(
    (nextState: ComposerState, nextPreset?: PresetKey | undefined) => {
      const qs = serializeToUrl(nextState, nextPreset ?? presetKey);
      router.replace(`/transcripts/analytics?${qs.toString()}`, { scroll: false });
    },
    [router, presetKey],
  );

  const onComposerChange = useCallback(
    (next: ComposerState) => writeState(next, presetKey),
    [writeState, presetKey],
  );

  // ---- Saved + recent (localStorage) -----------------------------
  //
  // Lazy initializer guard for SSR: `window` is undefined on the
  // server. We return `[]` for the first render and then read the
  // localStorage value on the client via a layout effect. Using the
  // lazy form (instead of reading inside a useEffect that calls
  // setState) avoids the `react-hooks/set-state-in-effect` lint
  // warning and the cascading-render perf cost it flags.
  const [saved, setSaved] = useState<SavedPreset[]>(() => {
    if (typeof window === "undefined") return [];
    try {
      const raw = window.localStorage.getItem(SAVED_PRESETS_KEY);
      return raw ? (JSON.parse(raw) as SavedPreset[]) : [];
    } catch {
      return [];
    }
  });
  const [recent, setRecent] = useState<PresetKey[]>(() => {
    if (typeof window === "undefined") return [];
    try {
      const raw = window.localStorage.getItem(RECENT_PRESETS_KEY);
      return raw ? (JSON.parse(raw) as PresetKey[]) : [];
    } catch {
      return [];
    }
  });

  const pushRecent = useCallback(
    (key: PresetKey) => {
      setRecent((prev) => {
        const next = [key, ...prev.filter((k) => k !== key)].slice(0, 5);
        try {
          window.localStorage.setItem(RECENT_PRESETS_KEY, JSON.stringify(next));
        } catch {
          /* private mode / quota, silently degrade */
        }
        return next;
      });
    },
    [],
  );

  const onPresetSelect = useCallback(
    (key: PresetKey) => {
      const template = presetTemplates[key];
      writeState(template, key);
      pushRecent(key);
    },
    [writeState, pushRecent],
  );

  const onSavePreset = useCallback(() => {
    const name = window.prompt("Name this view:")?.trim();
    if (!name) return;
    const next: SavedPreset = {
      id: `s_${Date.now().toString(36)}`,
      name,
      state,
      createdAt: new Date().toISOString(),
    };
    const all = [next, ...saved].slice(0, 12);
    setSaved(all);
    try {
      window.localStorage.setItem(SAVED_PRESETS_KEY, JSON.stringify(all));
    } catch {
      /* private mode / quota, silently degrade */
    }
  }, [saved, state]);

  const onLoadSaved = useCallback(
    (s: SavedPreset) => {
      writeState(s.state, undefined);
    },
    [writeState],
  );

  const onDeleteSaved = useCallback(
    (id: string) => {
      const next = saved.filter((s) => s.id !== id);
      setSaved(next);
      try {
        window.localStorage.setItem(SAVED_PRESETS_KEY, JSON.stringify(next));
      } catch {
        /* see above */
      }
    },
    [saved],
  );

  // ---- Drilldown (chart bar / legend → URL mutation) -------------
  const onDrilldown = useCallback(
    (mut: Partial<ComposerState>) => writeState({ ...state, ...mut }, presetKey),
    [writeState, state, presetKey],
  );

  const onClearFilter = useCallback(
    (key: keyof ComposerState["filters"]) => {
      writeState(
        { ...state, filters: { ...state.filters, [key]: undefined } },
        presetKey,
      );
    },
    [writeState, state, presetKey],
  );

  const onClearAllFilters = useCallback(() => {
    writeState({ ...state, filters: {} }, presetKey);
  }, [writeState, state, presetKey]);

  return (
    <div className="flex h-full flex-col gap-4">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Transcripts</h1>
          <p className="text-sm text-muted-foreground [text-wrap:pretty]">
            Composer-driven views over the team&apos;s coding telemetry.
          </p>
        </div>
      </header>

      <TranscriptsTabs />

      <div className="grid flex-1 min-h-0 grid-cols-1 gap-4 lg:grid-cols-[minmax(0,220px)_minmax(0,1fr)]">
        <aside className="flex flex-col gap-4">
          <PresetRail
            activeKey={activePresetKey}
            recent={recent}
            saved={saved}
            onSelect={onPresetSelect}
            onLoadSaved={onLoadSaved}
            onDeleteSaved={onDeleteSaved}
          />
        </aside>

        <section className="flex min-h-0 flex-col gap-4">
          <Composer
            state={state}
            onChange={onComposerChange}
            onSavePreset={onSavePreset}
            repoOptions={repoOptions}
            dimensionLocked={PRESETS_WITH_FIXED_DIMENSION.has(activePresetKey)}
          />
          <ScrollArea className="flex-1 rounded-2xl border bg-card/30 p-4 shadow-[0_1px_2px_-1px_oklch(0_0_0/0.06)]">
            <div className="mb-3 flex items-baseline justify-between gap-3">
              <h2 className="text-sm font-semibold [text-wrap:balance]">
                {PRESET_LABELS[activePresetKey]}
              </h2>
              <ActiveFilters
                filters={state.filters}
                onClear={onClearFilter}
                onClearAll={onClearAllFilters}
              />
            </div>
            {foreignUserFilter ? (
              // Named, not implied: the URL asked for someone else and
              // this page is not showing them.
              <p
                role="status"
                className="mb-3 rounded-xl border border-dashed px-3 py-2 text-xs text-muted-foreground [text-wrap:pretty]"
              >
                Showing your own sessions. Viewing another engineer&apos;s
                telemetry requires an admin role, so the{" "}
                <span style={{ fontVariantNumeric: "tabular-nums" }}>
                  user = {urlState.filters.user?.slice(0, 8)}…
                </span>{" "}
                filter was not applied.
              </p>
            ) : null}
            <ActivePreset state={state} onDrilldown={onDrilldown} />
          </ScrollArea>
        </section>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Preset rail
// ---------------------------------------------------------------------------

interface PresetRailProps {
  activeKey: PresetKey;
  recent: PresetKey[];
  saved: SavedPreset[];
  onSelect: (key: PresetKey) => void;
  onLoadSaved: (s: SavedPreset) => void;
  onDeleteSaved: (id: string) => void;
}

function PresetRail({
  activeKey,
  recent,
  saved,
  onSelect,
  onLoadSaved,
  onDeleteSaved,
}: PresetRailProps) {
  const presetKeys = Object.keys(presetTemplates) as PresetKey[];
  return (
    <nav
      aria-label="Analytics presets"
      className="flex h-full flex-col rounded-2xl border bg-card/40 p-2"
    >
      <Section title="Presets">
        <ul className="space-y-0.5">
          {presetKeys.map((key) => (
            <li key={key}>
              <RailButton
                active={key === activeKey}
                onClick={() => onSelect(key)}
              >
                {PRESET_LABELS[key]}
              </RailButton>
            </li>
          ))}
        </ul>
      </Section>

      {saved.length > 0 ? (
        <Section title="Saved">
          <ul className="space-y-0.5">
            {saved.map((s) => (
              <li key={s.id} className="group relative">
                <RailButton onClick={() => onLoadSaved(s)} compact>
                  {s.name}
                </RailButton>
                <button
                  type="button"
                  onClick={() => onDeleteSaved(s.id)}
                  className={cn(
                    "absolute right-1 top-1.5 inline-flex size-6 items-center justify-center rounded text-xs text-muted-foreground",
                    "opacity-0 group-hover:opacity-100 active:scale-[0.96]",
                    "transition-[opacity,transform] duration-150",
                  )}
                  style={{
                    transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                  }}
                  aria-label={`Delete preset ${s.name}`}
                  title="Delete"
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {recent.length > 0 ? (
        <Section title="Recent">
          <ul className="space-y-0.5">
            {recent.slice(0, 5).map((key) => (
              <li key={key}>
                <RailButton onClick={() => onSelect(key)} compact>
                  {PRESET_LABELS[key]}
                </RailButton>
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      <div className="mt-auto px-2 pb-2 pt-3 text-xs text-muted-foreground">
        <Button
          variant="ghost"
          size="sm"
          className="h-8 w-full justify-start gap-2 active:scale-[0.96]"
          style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
          onClick={() => onSelect("team-productivity")}
        >
          <Plus aria-hidden className="size-3.5" /> Reset to default
        </Button>
      </div>
    </nav>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mb-2">
      <h3 className="px-2 pb-1 pt-2 text-xs uppercase tracking-wide text-muted-foreground">
        {title}
      </h3>
      {children}
    </div>
  );
}

function RailButton({
  active = false,
  compact = false,
  onClick,
  children,
}: {
  active?: boolean;
  compact?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "block w-full rounded-md px-2 py-1.5 text-left",
        // Tactile press feedback per make-interfaces-feel-better (exact
        // 0.96, matches every other tappable surface in the analytics
        // view, including the composer dropdowns and the share button).
        "active:scale-[0.96]",
        "transition-[transform,background-color,color] duration-150",
        active
          ? "bg-muted text-foreground"
          : "text-foreground/80 hover:bg-muted/50 hover:text-foreground",
        compact ? "text-xs" : "text-sm",
      )}
      style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
    >
      <span className="block truncate [text-wrap:pretty]">{children}</span>
    </button>
  );
}
