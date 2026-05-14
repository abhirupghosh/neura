"use client";

// TODO(design-system): Replace these mock hooks with the foundation hooks at
// @/lib/design-system/hooks. A type-mapping shim is required because Table
// defined its own ComponentRow/SectionRow/ComponentStatus shapes (e.g.
// "in_review" vs foundation's "proposed"). Tracked as a follow-up.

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
