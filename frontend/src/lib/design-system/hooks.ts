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
import { buildPath, designSystemFetcher } from "./fetcher";

const swrDefaults: SWRConfiguration = {
  keepPreviousData: true,
  revalidateOnFocus: false,
  shouldRetryOnError: false,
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

export function useTokenFamilies() {
  return useSWR<string[]>("/tokens/families", designSystemFetcher, swrDefaults);
}

export function useTokensByFamily(family: string | null | undefined) {
  return useSWR<Token[]>(
    family ? `/tokens/families/${family}` : null,
    designSystemFetcher,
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
