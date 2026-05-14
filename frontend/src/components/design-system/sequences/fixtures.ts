/**
 * Fixture used only when the detail page is loaded with `?demo=1`.
 *
 * Today the `action_sequences` table is empty. We still want screenshots,
 * Playwright coverage, and a visual sanity check of the timeline UI, so we
 * embed the canonical "QA agent uses an AI-suggested reply draft" journey
 * here as a fully-formed `ActionSequenceWithSteps` value. This is the
 * journey the seed-handoff brief asks an LLM to generate; encoding it as
 * a fixture lets us preview the result before the real seed lands.
 *
 * NOTE: UUIDs and IDs are placeholders. The fixture is never persisted,
 * never sent to the backend, never reused by the populated index gallery —
 * it only feeds the demo detail page.
 */

import type { ActionSequenceWithSteps } from "@/lib/design-system/types";

const NOW = "2026-05-13T12:00:00Z";
const SECTION_DRAFT = "00000000-0000-0000-0000-000000000001";
const SCREEN_EDIT_MODAL = "00000000-0000-0000-0000-000000000002";

const STEPS = [
  {
    id: "step-review",
    parent_step_id: null,
    branch_label: null,
    position: 1,
    action_id: "act-view-draft",
    on_kind: "section" as const,
    on_id: SECTION_DRAFT,
    precondition_state_id: "state-draft-visible",
    postcondition_state_id: null,
    branch_condition: null,
    emits_signal: null,
    input_example: null,
    notes:
      "Entry node. Agent is looking at the AI-suggested draft in the Extension side-panel. Four actions are available below the draft.",
  },
  {
    id: "step-use",
    parent_step_id: "step-review",
    branch_label: null,
    position: 1,
    action_id: "act-use-as-is",
    on_kind: "component" as const,
    on_id: "btn-use-as-is",
    precondition_state_id: "state-draft-visible",
    postcondition_state_id: "state-draft-applied",
    branch_condition: null,
    emits_signal: null,
    input_example: null,
    notes:
      "Primary path. Draft is copied into the Freshdesk reply box and focus moves there. Terminal — acceptance is implicit, no learning signal.",
  },
  {
    id: "step-edit-open",
    parent_step_id: "step-review",
    branch_label: "edit",
    position: 2,
    action_id: "act-edit-draft",
    on_kind: "component" as const,
    on_id: "btn-edit",
    precondition_state_id: "state-draft-visible",
    postcondition_state_id: "state-edit-modal-open",
    branch_condition: null,
    emits_signal: null,
    input_example: null,
    notes: "Opens the Edit Draft Modal with a side-by-side diff view.",
  },
  {
    id: "step-edit-apply",
    parent_step_id: "step-edit-open",
    branch_label: null,
    position: 1,
    action_id: "act-apply-edit",
    on_kind: "screen" as const,
    on_id: SCREEN_EDIT_MODAL,
    precondition_state_id: "state-edit-modal-open",
    postcondition_state_id: "state-draft-applied",
    branch_condition: null,
    emits_signal: "signal_2" as const,
    input_example: { diff_summary: "Tone softened; added apology line." },
    notes:
      "Primary terminal of the edit branch. The agent's edits are captured as Signal 2 — the diff between AI draft and final reply.",
  },
  {
    id: "step-edit-cancel",
    parent_step_id: "step-edit-open",
    branch_label: "cancel",
    position: 2,
    action_id: "act-cancel-edit",
    on_kind: "screen" as const,
    on_id: SCREEN_EDIT_MODAL,
    precondition_state_id: "state-edit-modal-open",
    postcondition_state_id: "state-draft-visible",
    branch_condition: null,
    emits_signal: null,
    input_example: null,
    notes:
      "Cancel terminal of the edit branch. Modal closes, original draft remains visible.",
  },
  {
    id: "step-regenerate",
    parent_step_id: "step-review",
    branch_label: "regenerate",
    position: 3,
    action_id: "act-regenerate-draft",
    on_kind: "component" as const,
    on_id: "btn-regenerate",
    precondition_state_id: "state-draft-visible",
    postcondition_state_id: "state-draft-regenerating",
    branch_condition: null,
    emits_signal: null,
    input_example: null,
    notes:
      "Calls the draft generator again with fresh context, then cycles back to review_draft with a new draft. Documented loop — no literal cyclic pointer.",
  },
  {
    id: "step-discard",
    parent_step_id: "step-review",
    branch_label: "discard",
    position: 4,
    action_id: "act-discard-draft",
    on_kind: "component" as const,
    on_id: "btn-discard",
    precondition_state_id: "state-draft-visible",
    postcondition_state_id: "state-draft-hidden",
    branch_condition: null,
    emits_signal: null,
    input_example: null,
    notes:
      "Terminal. Suggestion is hidden; agent writes a manual reply in Freshdesk. No learning signal in this sequence.",
  },
];

export const DEMO_SEQUENCE: ActionSequenceWithSteps = {
  id: "demo-sequence",
  slug: "demo",
  name: "QA agent uses an AI-suggested reply draft",
  description:
    "Canonical journey: agent reviews an AI-generated draft reply in the Extension side-panel and either uses it as-is, edits it, regenerates it, or discards it. Captures Signal 2 on the Edit branch.",
  feature_area: "support",
  starts_on_kind: "section",
  starts_on_id: SECTION_DRAFT,
  ends_on_kind: "screen",
  ends_on_id: null,
  when_used:
    "Whenever the Extension side-panel shows a suggested reply draft for an open ticket with AI confidence ≥ 50%.",
  user_goal: "Send a reply to the customer, optionally improved from the AI draft.",
  preconditions:
    "Ticket open in source system; side-panel visible; AI draft generated with confidence ≥ 50%; agent has reply permissions.",
  expected_outcome:
    "Reply sent (manually, as-is, or edited). Signal 2 logged if the Edit branch was used. Sequence terminates on apply, cancel, or discard.",
  emits_signals: ["signal_2"],
  canonical_prototype_id: null,
  status: "draft",
  version: 1,
  created_by: "lens-4-demo-fixture",
  created_at: NOW,
  updated_at: NOW,
  steps: STEPS.map((s) => ({
    ...s,
    sequence_id: "demo-sequence",
    created_at: NOW,
  })),
};
