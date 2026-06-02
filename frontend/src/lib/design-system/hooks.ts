/**
 * SWR hooks over the design-system contract. Each hook owns a stable
 * cache key shape so multiple lens components fetching the same data
 * dedupe naturally. `keepPreviousData: true` keeps the UI calm during
 * filter changes.
 */

"use client";

import useSWR, { type SWRConfiguration } from "swr";
import {
  type ActionSequence,
  type ActionSequenceWithSteps,
  type ComponentFilters,
  type ComponentFull,
  type DSComponent,
  type DesignSystemConfig,
  type Flow,
  type FlowFull,
  type HealthReport,
  type Page,
  type PageFull,
  type Prototype,
  type Screen,
  type ScreenFull,
  type Section,
  type SectionFull,
  type Token,
} from "./types";
import { buildPath, designSystemFetcher, DesignSystemFetchError } from "./fetcher";

const swrDefaults: SWRConfiguration = {
  keepPreviousData: true,
  revalidateOnFocus: false,
  // NEURA-533 item 14: differentiate "offline" from "rate-limited".
  // For 429s we DO want to retry with exponential backoff so the UI
  // recovers automatically; for other errors we keep the original
  // "fail fast and surface the error" behaviour (designers prefer a
  // visible error over a silent retry loop on a 500).
  shouldRetryOnError: (err: unknown) => {
    return err instanceof DesignSystemFetchError && err.status === 429;
  },
  errorRetryInterval: 2_000,
  errorRetryCount: 4,
  onErrorRetry: (err, _key, _config, revalidate, { retryCount }) => {
    if (!(err instanceof DesignSystemFetchError) || err.status !== 429) return;
    // Exponential backoff: 2s, 4s, 8s, 16s, capped at 30s.
    const delay = Math.min(2_000 * 2 ** retryCount, 30_000);
    setTimeout(() => revalidate({ retryCount }), delay);
  },
};

// ---------- Meta ----------

export function useHealth() {
  return useSWR<HealthReport>("/health", designSystemFetcher, {
    ...swrDefaults,
    refreshInterval: 30_000,
  });
}

export function useDesignSystemConfig() {
  return useSWR<DesignSystemConfig>("/config", designSystemFetcher, swrDefaults);
}

// ---------- Components ----------

export function useComponents(filters?: ComponentFilters) {
  const key = buildPath("/components", {
    status: filters?.status || undefined,
    category: filters?.category || undefined,
    search: filters?.search || undefined,
  });
  return useSWR<DSComponent[]>(key, designSystemFetcher, swrDefaults);
}

export function useComponent(slug: string | null | undefined) {
  return useSWR<DSComponent>(
    slug ? `/components/${slug}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

export function useComponentFull(slug: string | null | undefined) {
  return useSWR<ComponentFull>(
    slug ? `/components/${slug}/full` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------- Sections ----------

export function useSections(filters?: { status?: string; search?: string }) {
  const key = buildPath("/sections", filters);
  return useSWR<Section[]>(key, designSystemFetcher, swrDefaults);
}

export function useSection(slug: string | null | undefined) {
  return useSWR<Section>(
    slug ? `/sections/${slug}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

export function useSectionFull(slug: string | null | undefined) {
  return useSWR<SectionFull>(
    slug ? `/sections/${slug}/full` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------- Screens ----------

export function useScreens(filters?: {
  status?: string;
  surface?: string;
  search?: string;
}) {
  const key = buildPath("/screens", filters);
  return useSWR<Screen[]>(key, designSystemFetcher, swrDefaults);
}

export function useScreen(slug: string | null | undefined) {
  return useSWR<Screen>(
    slug ? `/screens/${slug}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

export function useScreenFull(slug: string | null | undefined) {
  return useSWR<ScreenFull>(
    slug ? `/screens/${slug}/full` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------- Pages ----------

export function usePages(filters?: {
  status?: string;
  surface?: string;
  search?: string;
}) {
  const key = buildPath("/pages", filters);
  return useSWR<Page[]>(key, designSystemFetcher, swrDefaults);
}

export function usePage(slug: string | null | undefined) {
  return useSWR<Page>(
    slug ? `/pages/${slug}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

export function usePageFull(slug: string | null | undefined) {
  return useSWR<PageFull>(
    slug ? `/pages/${slug}/full` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------- Flows ----------

export function useFlows(filters?: {
  status?: string;
  surface?: string;
  search?: string;
}) {
  const key = buildPath("/flows", filters);
  return useSWR<Flow[]>(key, designSystemFetcher, swrDefaults);
}

export function useFlow(slug: string | null | undefined) {
  return useSWR<Flow>(
    slug ? `/flows/${slug}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

export function useFlowFull(slug: string | null | undefined) {
  return useSWR<FlowFull>(
    slug ? `/flows/${slug}/full` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------- Tokens ----------

/**
 * Build-time fallback for design tokens. When the live API returns an empty
 * payload (today's production case — `design_tokens` is empty), we lazy-load
 * the JSON manifest produced by `frontend/scripts/sync-design-tokens.ts`.
 *
 * Once tokens are seeded server-side, the live API will return them and the
 * fallback path simply does nothing — no flag flip required.
 */
interface GeneratedTokenEntry {
  family: string;
  name: string;
  css_var: string | null;
  value: unknown;
  status: string;
}

async function loadGeneratedManifest(): Promise<GeneratedTokenEntry[]> {
  try {
    const mod = await import("../../styles/tokens.generated.json");
    const data = (mod as { default?: unknown }).default ?? mod;
    return Array.isArray(data) ? (data as GeneratedTokenEntry[]) : [];
  } catch {
    return [];
  }
}

function toToken(entry: GeneratedTokenEntry): Token {
  // The generated manifest has fewer fields than the API's `Token`. Fill the
  // gaps with defaults so consumer components don't need to special-case
  // the fallback shape.
  return {
    id: `generated:${entry.family}:${entry.name}`,
    family: entry.family as Token["family"],
    name: entry.name,
    value: (entry.value as Record<string, unknown>) ?? {},
    description: null,
    usage_notes: null,
    alias_of: null,
    canonical_prototype_id: null,
    status: (entry.status as Token["status"]) ?? "approved",
    version: 1,
    created_at: null,
    updated_at: null,
  };
}

export function useTokenFamilies() {
  return useSWR<string[]>(
    "/tokens/families",
    async (path: string) => {
      const live = await designSystemFetcher<string[]>(path);
      if (live && live.length > 0) return live;
      // Fall back to the build-time manifest so the UI shows seeded families.
      const manifest = await loadGeneratedManifest();
      if (manifest.length === 0) return live ?? [];
      return Array.from(new Set(manifest.map((m) => m.family))).sort();
    },
    swrDefaults,
  );
}

export function useTokensByFamily(family: string | null | undefined) {
  return useSWR<Token[]>(
    family ? `/tokens/families/${family}` : null,
    async (path: string) => {
      const live = await designSystemFetcher<Token[]>(path);
      if (live && live.length > 0) return live;
      const manifest = await loadGeneratedManifest();
      const tokens: Token[] = [];
      for (const entry of manifest) {
        if (entry.family === family) {
          tokens.push(toToken(entry));
        }
      }
      return tokens;
    },
    swrDefaults,
  );
}

// ---------- Sequences ----------

export function useSequences(filters?: { status?: string }) {
  const key = buildPath("/sequences", filters);
  return useSWR<ActionSequence[]>(key, designSystemFetcher, swrDefaults);
}

export function useSequence(slug: string | null | undefined) {
  return useSWR<ActionSequenceWithSteps>(
    slug ? `/sequences/${slug}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------- Prototypes ----------

export function usePrototypes(
  targetKind: string | null | undefined,
  targetId: string | null | undefined,
) {
  const key =
    targetKind && targetId
      ? buildPath("/prototypes", {
          target_kind: targetKind,
          target_id: targetId,
        })
      : null;
  return useSWR<Prototype[]>(key, designSystemFetcher, swrDefaults);
}
