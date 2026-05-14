"use client";

// Local data hooks for the Table lens. Mirrors the shape that
// `src/lib/design-system/*` will eventually export (useComponents,
// useSections, ...). Kept inside the Table lens folder so this lens
// stays self-contained and the foundation hooks layer is free to evolve.

import { useMemo } from "react";

import { MOCK_COMPONENTS, MOCK_SECTIONS } from "./mock-data";
import type {
  ComponentRow,
  EntityKind,
  FlowRow,
  PageRow,
  ScreenRow,
  SectionRow,
  SequenceRow,
  TokenFamily,
  TokenRow,
} from "./types";

interface ListResult<T> {
  data: T[];
  total: number;
  isLoading: boolean;
  error: Error | null;
}

export function useComponents(): ListResult<ComponentRow> {
  const data = useMemo(() => MOCK_COMPONENTS, []);
  return { data, total: data.length, isLoading: false, error: null };
}

export function useSections(): ListResult<SectionRow> {
  const data = useMemo(() => MOCK_SECTIONS, []);
  return { data, total: data.length, isLoading: false, error: null };
}

export function useScreens(): ListResult<ScreenRow> {
  return { data: [], total: 0, isLoading: false, error: null };
}

export function usePages(): ListResult<PageRow> {
  return { data: [], total: 0, isLoading: false, error: null };
}

export function useFlows(): ListResult<FlowRow> {
  return { data: [], total: 0, isLoading: false, error: null };
}

export function useSequences(): ListResult<SequenceRow> {
  return { data: [], total: 0, isLoading: false, error: null };
}

export function useTokensByFamily(family: TokenFamily): ListResult<TokenRow> {
  void family; // family-scoped fetching arrives once the foundation hooks exist.
  return { data: [], total: 0, isLoading: false, error: null };
}

export function useEntityCount(kind: EntityKind): number {
  switch (kind) {
    case "components":
      return MOCK_COMPONENTS.length;
    case "sections":
      return MOCK_SECTIONS.length;
    default:
      return 0;
  }
}
