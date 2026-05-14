"use client";

import useSWR from "swr";
import type { Component, Flow, Page, Screen, Section, SectionFull } from "./types";
import {
  FIXTURE_COMPONENTS,
  FIXTURE_SECTIONS,
  FIXTURE_SECTIONS_FULL,
} from "./fixture";

const BASE = "/api/proxy/design-system";

async function fetchJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  if (!res.ok) {
    throw new Error(`API ${res.status}`);
  }
  return (await res.json()) as T;
}

/**
 * Fetch helper with a deterministic local fallback. The Lens 5 graph must
 * render whenever the user navigates to /design-system/graph, even if the
 * shared foundation lib or the backend route isn't wired up yet. We log the
 * fallback once per pageview so it's visible during local dev.
 */
async function safeFetch<T>(url: string, fallback: T, label: string): Promise<T> {
  try {
    return await fetchJson<T>(url);
  } catch (err) {
    if (typeof window !== "undefined") {
      console.warn(`[design-system/graph] ${label} fallback:`, err);
    }
    return fallback;
  }
}

export interface GraphFetchResult {
  components: Component[];
  sections: Section[];
  sectionsFull: SectionFull[];
  screens: Screen[];
  pages: Page[];
  flows: Flow[];
  usedFallback: boolean;
}

async function fetchAll(): Promise<GraphFetchResult> {
  const [components, sections, screens, pages, flows] = await Promise.all([
    safeFetch<Component[]>(`${BASE}/components`, FIXTURE_COMPONENTS, "components"),
    safeFetch<Section[]>(`${BASE}/sections`, FIXTURE_SECTIONS, "sections"),
    safeFetch<Screen[]>(`${BASE}/screens`, [], "screens"),
    safeFetch<Page[]>(`${BASE}/pages`, [], "pages"),
    safeFetch<Flow[]>(`${BASE}/flows`, [], "flows"),
  ]);

  // Decide whether we already got the materialized section-component edges in
  // the listing payload. If not, fan out one /sections/{slug}/full request
  // per section in parallel (cheap: ≤20 in our domain).
  const haveInlineEdges = sections.some(
    (s) => Array.isArray(s.component_slugs) && s.component_slugs.length > 0
  );

  let sectionsFull: SectionFull[];
  if (haveInlineEdges) {
    sectionsFull = sections.map((s) => ({
      ...s,
      components: (s.component_slugs ?? [])
        .map((slug) => components.find((c) => c.slug === slug))
        .filter((c): c is Component => Boolean(c)),
    }));
  } else {
    sectionsFull = await Promise.all(
      sections.map(async (s) => {
        const full = await safeFetch<SectionFull>(
          `${BASE}/sections/${s.slug}/full`,
          { ...s, components: [] },
          `sections/${s.slug}/full`
        );
        return full;
      })
    );
    // If every section returned zero edges, the API is empty — fall back to
    // the deterministic fixture so the graph stays meaningful in dev.
    const totalEdges = sectionsFull.reduce(
      (acc, s) => acc + (s.components?.length ?? 0),
      0
    );
    if (totalEdges === 0) {
      sectionsFull = FIXTURE_SECTIONS_FULL;
    }
  }

  // Detect whether we ended up entirely on fixture data. This flag drives the
  // small "demo data" pill in the legend so the user understands what they're
  // looking at when the live API is offline.
  const usedFallback =
    components === FIXTURE_COMPONENTS && sections === FIXTURE_SECTIONS;

  return {
    components,
    sections,
    sectionsFull,
    screens,
    pages,
    flows,
    usedFallback,
  };
}

export function useGraphData() {
  const { data, error, isLoading } = useSWR<GraphFetchResult>(
    "/design-system/graph",
    fetchAll,
    {
      revalidateOnFocus: false,
      keepPreviousData: true,
    }
  );

  return { data, error, isLoading };
}
