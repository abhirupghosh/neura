/**
 * Junction REST writes for the Phase-12 composition editor.
 *
 * Mirrors the four "junction" surfaces shipped in Phase 9
 * (``src/neura/design_system/router.py``):
 *
 *   - ``section_components``  (components inside a section)
 *   - ``screen_sections``     (sections inside a screen)
 *   - ``flow_pages``          (pages inside a flow)
 *   - ``flow_flows``          (child flows inside a parent flow)
 *
 * Each surface has the same four shapes:
 *
 *   POST   /<parent>/{slug}/<children>            → add a row at the end
 *   PATCH  /<junction-name>/{junction_id}         → mutate one row
 *   DELETE /<junction-name>/{junction_id}         → remove + re-densify
 *   POST   /<parent>/{slug}/<children>/reorder    → batch reorder
 *
 * Per-user identity is attached server-side by ``/api/proxy/...`` from the
 * Better-Auth session — callers never touch the bearer.
 */

import { designSystemMutate } from "./fetcher";

// ---------------------------------------------------------------------------
// Junction row shapes
// ---------------------------------------------------------------------------

/** A row of the ``section_components`` junction returned by every write. */
export interface SectionComponentRow {
  id: string;
  section_id: string;
  component_id: string;
  position: number;
  slot_name: string | null;
  props_override: Record<string, unknown> | null;
  agent_notes: string | null;
}

export interface ScreenSectionRow {
  id: string;
  screen_id: string;
  section_id: string;
  position: number;
  slot_name: string | null;
  shell_area: string | null;
  config_override: Record<string, unknown> | null;
  props_override: Record<string, unknown> | null;
}

export interface FlowPageRow {
  id: string;
  flow_id: string;
  page_id: string;
  position: number;
  is_entry: boolean;
  is_exit: boolean;
  transitions: Record<string, unknown> | null;
}

export interface FlowFlowRow {
  id: string;
  parent_id: string;
  child_id: string;
  position: number;
  branch_label: string | null;
}

// ---------------------------------------------------------------------------
// Write inputs
// ---------------------------------------------------------------------------

export interface SectionComponentCreateInput {
  component_slug: string;
  position?: number | null;
  slot_name?: string | null;
  props_override?: Record<string, unknown> | null;
  agent_notes?: string | null;
}

export interface SectionComponentPatchInput {
  position?: number | null;
  slot_name?: string | null;
  props_override?: Record<string, unknown> | null;
  agent_notes?: string | null;
}

export interface ScreenSectionCreateInput {
  section_slug: string;
  position?: number | null;
  slot_name?: string | null;
  props_override?: Record<string, unknown> | null;
}

export interface ScreenSectionPatchInput {
  position?: number | null;
  slot_name?: string | null;
  props_override?: Record<string, unknown> | null;
}

export interface FlowPageCreateInput {
  page_slug: string;
  position?: number | null;
  is_entry?: boolean;
  is_exit?: boolean;
  transition_kind?: string | null;
  transition_params?: Record<string, unknown> | null;
}

export interface FlowPagePatchInput {
  position?: number | null;
  is_entry?: boolean | null;
  is_exit?: boolean | null;
  transition_kind?: string | null;
  transition_params?: Record<string, unknown> | null;
}

export interface FlowFlowCreateInput {
  child_slug: string;
  branch_label?: string | null;
  position?: number | null;
}

export interface FlowFlowPatchInput {
  position?: number | null;
  branch_label?: string | null;
}

// ---------------------------------------------------------------------------
// section_components
// ---------------------------------------------------------------------------

export async function addSectionComponent(
  sectionSlug: string,
  input: SectionComponentCreateInput,
): Promise<SectionComponentRow> {
  return designSystemMutate<SectionComponentRow>(
    "POST",
    `/sections/${encodeURIComponent(sectionSlug)}/components`,
    input,
  );
}

export async function patchSectionComponent(
  junctionId: string,
  patch: SectionComponentPatchInput,
): Promise<SectionComponentRow> {
  return designSystemMutate<SectionComponentRow>(
    "PATCH",
    `/section-components/${encodeURIComponent(junctionId)}`,
    patch,
  );
}

export async function deleteSectionComponent(
  junctionId: string,
): Promise<void> {
  await designSystemMutate<null>(
    "DELETE",
    `/section-components/${encodeURIComponent(junctionId)}`,
  );
}

export async function reorderSectionComponents(
  sectionSlug: string,
  orderedJunctionIds: string[],
): Promise<SectionComponentRow[]> {
  return designSystemMutate<SectionComponentRow[]>(
    "POST",
    `/sections/${encodeURIComponent(sectionSlug)}/components/reorder`,
    { ordered_junction_ids: orderedJunctionIds },
  );
}

// ---------------------------------------------------------------------------
// screen_sections
// ---------------------------------------------------------------------------

export async function addScreenSection(
  screenSlug: string,
  input: ScreenSectionCreateInput,
): Promise<ScreenSectionRow> {
  return designSystemMutate<ScreenSectionRow>(
    "POST",
    `/screens/${encodeURIComponent(screenSlug)}/sections`,
    input,
  );
}

export async function patchScreenSection(
  junctionId: string,
  patch: ScreenSectionPatchInput,
): Promise<ScreenSectionRow> {
  return designSystemMutate<ScreenSectionRow>(
    "PATCH",
    `/screen-sections/${encodeURIComponent(junctionId)}`,
    patch,
  );
}

export async function deleteScreenSection(junctionId: string): Promise<void> {
  await designSystemMutate<null>(
    "DELETE",
    `/screen-sections/${encodeURIComponent(junctionId)}`,
  );
}

export async function reorderScreenSections(
  screenSlug: string,
  orderedJunctionIds: string[],
): Promise<ScreenSectionRow[]> {
  return designSystemMutate<ScreenSectionRow[]>(
    "POST",
    `/screens/${encodeURIComponent(screenSlug)}/sections/reorder`,
    { ordered_junction_ids: orderedJunctionIds },
  );
}

// ---------------------------------------------------------------------------
// flow_pages
// ---------------------------------------------------------------------------

export async function addFlowPage(
  flowSlug: string,
  input: FlowPageCreateInput,
): Promise<FlowPageRow> {
  return designSystemMutate<FlowPageRow>(
    "POST",
    `/flows/${encodeURIComponent(flowSlug)}/pages`,
    input,
  );
}

export async function patchFlowPage(
  junctionId: string,
  patch: FlowPagePatchInput,
): Promise<FlowPageRow> {
  return designSystemMutate<FlowPageRow>(
    "PATCH",
    `/flow-pages/${encodeURIComponent(junctionId)}`,
    patch,
  );
}

export async function deleteFlowPage(junctionId: string): Promise<void> {
  await designSystemMutate<null>(
    "DELETE",
    `/flow-pages/${encodeURIComponent(junctionId)}`,
  );
}

export async function reorderFlowPages(
  flowSlug: string,
  orderedJunctionIds: string[],
): Promise<FlowPageRow[]> {
  return designSystemMutate<FlowPageRow[]>(
    "POST",
    `/flows/${encodeURIComponent(flowSlug)}/pages/reorder`,
    { ordered_junction_ids: orderedJunctionIds },
  );
}

// ---------------------------------------------------------------------------
// flow_flows
// ---------------------------------------------------------------------------

export async function addFlowFlow(
  parentSlug: string,
  input: FlowFlowCreateInput,
): Promise<FlowFlowRow> {
  return designSystemMutate<FlowFlowRow>(
    "POST",
    `/flows/${encodeURIComponent(parentSlug)}/flows`,
    input,
  );
}

export async function patchFlowFlow(
  junctionId: string,
  patch: FlowFlowPatchInput,
): Promise<FlowFlowRow> {
  return designSystemMutate<FlowFlowRow>(
    "PATCH",
    `/flow-flows/${encodeURIComponent(junctionId)}`,
    patch,
  );
}

export async function deleteFlowFlow(junctionId: string): Promise<void> {
  await designSystemMutate<null>(
    "DELETE",
    `/flow-flows/${encodeURIComponent(junctionId)}`,
  );
}

export async function reorderFlowFlows(
  parentSlug: string,
  orderedJunctionIds: string[],
): Promise<FlowFlowRow[]> {
  return designSystemMutate<FlowFlowRow[]>(
    "POST",
    `/flows/${encodeURIComponent(parentSlug)}/flows/reorder`,
    { ordered_junction_ids: orderedJunctionIds },
  );
}
