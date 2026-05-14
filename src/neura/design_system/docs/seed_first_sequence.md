# Seed the first sequence

**Audience:** Another Claude session (or any LLM-driven agent) picking this up cold.
**Date authored:** 2026-05-13
**Reading time:** ~10 minutes.

---

## 1. Your mission

Generate a **structured seed** for one canonical action sequence — the journey *"QA agent uses an AI-suggested reply draft."*

The deliverable is a reviewable markdown file (with YAML blocks for each row) that another agent (or a human engineer) can later translate into SQL inserts against the Neura design-system database.

**Do not produce SQL.** The end user does not read SQL. All structured data should be in YAML or JSON blocks inside markdown.

When you're done, you should have:

1. One `action_sequences` row describing the journey at a high level.
2. A tree of `sequence_steps` rows that capture every node in the journey, including its branches.
3. A list of **dependency rows** that need to exist before the sequence can be inserted (screens, sections, components, actions, block_states). Mark anything that doesn't already exist with a placeholder UUID and a `# TODO: create` note.
4. A short validation checklist confirming the tree is well-formed.

---

## 2. Project context (one paragraph)

Neura is an AI co-pilot for customer-support QA agents. It plugs into Freshdesk/Salesforce/etc. as a Chrome extension side-panel (the "Extension" surface) and ships a standalone web app (the "Workshop" surface) for batch review, analytics, and learning. There's an internal AI agent that *composes UI* on demand — when product asks "give me the screen for X," the agent retrieves the right components/sections/screens from the design-system database and assembles an approved revision. This database is its source of truth.

---

## 3. Schema state (summary — files are the source of truth)

The schema is at **v2.1**, drafted 2026-05-12, extended 2026-05-13.

Two files in the project folder:

- `design_system_schema_v2.sql` — the canonical SQL.
- `design_system_schema_v2.md` — a plain-English 1:1 mirror, written for readers who don't speak SQL.

**Read the `.md` first.** It walks every table section-by-section.

### Tables this seed flow will touch

You'll create rows in:

- **`action_sequences`** *(new in v2.1)* — the journey metadata: slug, name, prose fields (when_used, user_goal, preconditions, expected_outcome), feature_area, optional entry/exit anchors, `emits_signals` array, lifecycle fields.
- **`sequence_steps`** *(new in v2.1)* — each step in the journey. Tree-shaped via `parent_step_id` + `branch_label`. Each step references an `action_id`, carries `on_kind`/`on_id` to identify which block it happens on, and may emit a learning signal.

You'll reference (but not author from scratch) rows in:

- **`actions`** — the structured event each step performs. For this seed you'll need actions named like `use_as_is`, `edit_draft`, `regenerate_draft`, `discard_draft`, `apply_edit`, `cancel_edit`. If they don't exist, list them in the dependency section with placeholder UUIDs.
- **`screens`** — where the steps happen. You'll need the Extension's *Ticket View* screen (containing the suggested-draft section) and the *Edit Modal* screen.
- **`sections`** — the *Suggested Reply Draft* section that lives inside the Ticket View screen.
- **`block_states`** *(polymorphic)* — preconditions/postconditions per step. You'll need at minimum `draft.visible`, `draft.regenerating`, `edit_modal.open`, `edit_modal.closed`.
- **`prototypes`** — optional canonical visual reference for the sequence (a video walkthrough). Skip if no asset exists.

### Polymorphic pattern (important)

Many satellite tables attach to *any* block via `(owner_kind, owner_id)`. The `owner_kind` is an enum:
`flow | page | screen | section | component | token | animation | sequence`.
For your purposes, when filling `on_kind`/`on_id` on a step, you pick the smallest block that the step truly happens on. *Reviewing the draft* happens on the section. *Clicking Use-as-is* happens on the button component (or the section if you don't want to be that granular). Be consistent across the sequence — use one level of granularity throughout, ideally section-level.

### Decisions baked into v2.1 (don't re-litigate)

- **No tenant scoping.** Single-tenant product.
- **Recorded traces live in a separate analytics store**, not in this DB. You do NOT produce trace data — only the canonical sequence.
- **`emits_signals` on `action_sequences` is derived** from per-step `emits_signal` via a trigger (trigger not yet built). You can populate the array on the sequence row as the *expected* output for now; the trigger will eventually overwrite it.
- **Loop semantics:** `parent_step_id` may point back to an earlier step to express a loop (Regenerate cycles back to "review draft"). That's the canonical representation; the analytics store handles loop expansion at runtime.

---

## 4. The journey to seed — source material

**Source doc:** *QA Agent — Flows and Screens* in Linear ([slug `88b105840a7d`](https://linear.app/platform/document/qa-agent-flows-and-screens-88b105840a7d)).

The section that matters is **§2.3 Suggested Reply Draft Block** and **§4 Extension: Draft Editing Modal**. Read both before generating the seed.

### High-level shape (in plain English)

The QA agent has a ticket open in Freshdesk. The Neura side-panel shows an AI-generated draft reply. Below the draft are four buttons. The agent picks one:

1. **Use as-is** — draft is copied to the Freshdesk reply box, focus moves there. Sequence ends successfully. No learning signal here (acceptance is implicit; the *outcome* later produces Signal 3, but that's outside this sequence).
2. **Edit** — opens a modal with side-by-side diff. Agent edits the draft. Two ways out of the modal:
   - **Apply** — edited draft is applied, the agent's edits are captured as **Signal 2 (edit diff)**. Sequence ends successfully.
   - **Cancel** — modal closes, original draft remains. Sequence ends without signal emission.
3. **Regenerate** — calls the draft generator again with fresh context, shows a spinner, returns to "draft visible" with a new draft. The journey loops back to the review step. No hard cap on iterations.
4. **Discard** — the suggestion is hidden; agent writes a manual reply. Sequence ends; the draft was rejected (no explicit signal in this sequence — could be tracked elsewhere).

**Important behavioral note from §2.3:** drafts do *not* auto-refresh if ticket data changes; Regenerate manually re-fetches context. **§5.1 confidence gating** also applies — but for *this* seed, scope to the medium/high-confidence path (the four-button case). Low-confidence ("Show suggestion" gate) is a sibling sequence to seed later.

---

## 5. Output specification

Produce one markdown file with these sections **in this order**.

### 5.1 `action_sequences` row

A YAML block with all the columns. Example shape:

```yaml
- slug: agent_uses_suggested_reply_draft
  name: "QA agent uses an AI-suggested reply draft"
  description: "Canonical journey: agent reviews an AI-generated draft reply
    in the Extension side-panel and either uses it as-is, edits it, regenerates
    it, or discards it. Captures Signal 2 on the Edit branch."

  feature_area: support
  starts_on_kind: section
  starts_on_id: <UUID of the suggested-reply-draft section>  # TODO: create
  ends_on_kind: screen
  ends_on_id: <UUID of the freshdesk reply box, external?>  # TODO: confirm modeling

  when_used: "Whenever the side-panel shows a suggested reply draft for an open ticket."
  user_goal: "Send a reply to the customer, optionally improved from the AI draft."
  preconditions: "Ticket open in source system; side-panel visible; AI draft generated with confidence ≥ 50%."
  expected_outcome: "Reply sent (manually, as-is, or edited). Signal 2 logged if Edit branch was used."

  emits_signals: ["signal_2"]

  canonical_prototype_id: null  # TODO: produce video walkthrough

  status: draft
  version: 1
  created_by: "seed-agent"
```

Use plain English in prose fields. The fields `when_used`, `user_goal`, `preconditions`, `expected_outcome` are read by another AI agent at retrieval time — write them as if explaining to a colleague.

### 5.2 `sequence_steps` tree

A tree, expressed as a flat list of YAML blocks. Each step has a `step_ref` (a short slug for use as `parent_step_id` references within this doc) and points at its parent.

**Tree shape you should produce** (use these step_refs):

```
review_draft (root, parent: null)
├── use_as_is               (branch: null/happy)        -> terminal
├── edit_open_modal         (branch: edit)
│   ├── apply_edit          (branch: null/apply)        -> terminal (emits signal_2)
│   └── cancel_edit         (branch: cancel)            -> terminal
├── regenerate              (branch: regenerate)        -> loops back to review_draft
└── discard                 (branch: cancel)            -> terminal
```

For each step, emit a YAML block like:

```yaml
- step_ref: review_draft
  parent_step_ref: null
  branch_label: null
  position: 1

  action_id: <UUID of action 'view_draft' on the suggested-reply-draft section>  # TODO: confirm or create

  on_kind: section
  on_id: <UUID of the suggested-reply-draft section>  # TODO: create

  precondition_state_id: <UUID of block_state 'draft.visible' on that section>  # TODO: create
  postcondition_state_id: null  # depends on child branch chosen

  branch_condition: null  # root has no gate beyond "draft visible"
  emits_signal: null
  input_example: null
  notes: "Entry node. Agent is looking at the draft."
```

Resolve `parent_step_ref` to the actual `step_ref` of the parent (the consumer will replace with UUIDs once IDs are minted). For the regenerate loop, set `parent_step_ref: review_draft` on the *post-regenerate* return — but model the regenerate action itself as a child of `review_draft` first, then add a note that on completion it cycles back.

**Concretely for the regenerate loop** — produce two rows: one for `regenerate` (action: click Regenerate, child of review_draft, branch_label `regenerate`), and document in `notes` that the postcondition is "back to `review_draft` with a freshly generated draft." Don't create a literal cyclic pointer in `sequence_steps`; the cycle is documented in prose. (The schema *allows* cycles but they're hard to reason about at retrieval — keep the loop as a documented intent for the seed.)

**Branch label conventions** (use these exact strings):

- `null` — primary path
- `edit`, `regenerate`, `cancel` — alternates at the review fan-out
- Inside the modal: `null` for Apply (primary), `cancel` for Cancel
- Use `discard` if you want a distinct label; or reuse `cancel` if that feels right — flag your choice in notes

### 5.3 Dependency rows

A bulleted list of *everything* the sequence references that doesn't already exist in the DB. For each, include:

- The table it belongs in.
- A descriptive name.
- A short reason it's needed.
- A placeholder UUID like `00000000-0000-0000-0000-000000000001` *(numbered sequentially)*.

Example entry:

```yaml
- table: sections
  slug: suggested_reply_draft
  name: "Suggested Reply Draft"
  placeholder_id: 00000000-0000-0000-0000-000000000001
  why: "Root block the journey starts on. Lives inside the Extension's Ticket View screen."
  prose_fields_suggested:
    when_used: "..."
    how_behaves: "..."
    interactions: "..."
    information: "..."
```

Cover at minimum:

- The *Suggested Reply Draft* section (lives in the Extension's Ticket View screen).
- The *Edit Draft Modal* screen (a separate screen on a separate page? Or a modal-state child of the Ticket View page? Flag this as an open modeling decision.)
- Actions: `view_draft`, `use_as_is`, `edit_draft`, `regenerate_draft`, `discard_draft`, `apply_edit`, `cancel_edit`.
- Block states: `draft.visible`, `draft.regenerating`, `edit_modal.open` (or `edit_modal.closed` as the default state on the modal screen).
- Optionally: the Ticket View screen and parent page, if those don't exist yet.

### 5.4 Validation checklist

Before signing off, confirm each of these and note any failures inline:

1. The sequence row has all `NOT NULL` columns filled per the schema (refer to `design_system_schema_v2.md` §15).
2. Every step has a non-null `on_kind` and `on_id`.
3. `parent_step_ref` references form a valid tree (no orphans, root has `parent_step_ref: null`).
4. Sibling uniqueness: under any given `parent_step_ref`, the combination of (`branch_label`, `position`) is unique.
5. Branch labels are consistent (`null` for primary, named strings for alternates).
6. Every referenced UUID either points at an existing row or appears in the Dependency Rows section with a `TODO`.
7. `emits_signal: signal_2` appears exactly once (on `apply_edit`); the sequence-level `emits_signals` lists `signal_2` and nothing else.
8. No raw SQL in the deliverable.

### 5.5 Open questions / assumptions

List any modeling questions you had to make a call on, with the reasoning. Examples that *might* come up:

- Is the Edit Modal a `screen` (child of the same page as Ticket View) or its own `page`? The schema technically supports both. Recommend treating it as a screen on the same page, since the route doesn't change.
- Should `view_draft` exist as an `action` at all? "Viewing" isn't really an event — but `sequence_steps.action_id` is non-null in our shape. Either create a synthetic `view_draft` action or relax the requirement and propose a schema tweak.
- Granularity: button-level (`component`) or section-level (`section`) for the four-button fan-out? Recommend section-level for the seed; we can split later.

---

## 6. Reference materials (read in this order)

1. **`design_system_schema_v2.md`** (in the project folder) — full plain-English schema. Read sections 15, 16, 11, 8 specifically (action_sequences, sequence_steps, actions, block_states).
2. **QA Agent — Flows and Screens** (Linear, slug `88b105840a7d`) — §2.3 Suggested Reply Draft Block, §4 Extension: Draft Editing Modal, §5 Key UX Principles.
3. **`action_sequences_explainer.md`** (in the project folder) — the original proposal that introduced sequences. Useful for "why" questions.
4. **`design_system_schema_v2.sql`** — only if you need exact column types or constraint details that the .md doesn't surface.

---

## 7. Style guide for the deliverable

- **No SQL.** All structured data in YAML or JSON inside markdown.
- **Prose fields written for a colleague**, not a compiler. Full sentences, plain English.
- **Every UUID is either real or labeled with `# TODO: create` (or `# TODO: confirm`)**. Never invent UUIDs without flagging.
- **Branch labels use the conventions in §5.2.**
- **One file, one journey.** Don't seed additional sequences as a bonus; the next sequence ("agent overrides classification") gets its own handoff.

---

## 8. What "done" looks like

A single markdown file containing:

1. An `action_sequences` YAML block.
2. 7-ish `sequence_steps` YAML blocks (review_draft, use_as_is, edit_open_modal, apply_edit, cancel_edit, regenerate, discard).
3. A dependency-rows list with ~10 placeholder UUIDs.
4. A validation checklist with each item explicitly confirmed or flagged.
5. An open-questions section with 2–4 calls you had to make.

Save the output to the same project folder. Suggested filename: `seed_flow_agent_uses_suggested_draft.md`.

---

## 9. Decisions already made — don't second-guess these

- The seed produces canonical sequence data only (not recorded traces — those go to analytics).
- The journey starts at "draft visible" and ends at "reply applied / written manually / draft regenerated again." The actual customer reply going out is downstream of this sequence.
- Signal 2 is the *only* learning signal emitted by this sequence. Signal 1 is for classification overrides (different sequence). Signal 3 is outcome confirmation (Workshop batch review).
- Cross-block sequences are supported — a step on the section, a child step on the modal screen, etc.
- Sequences are **standalone** (not owned by a single block); the seed should NOT try to attach the sequence as a child of a screen or page.

---

## 10. Sources

- [QA Agent — Flows and Screens (Linear, slug 88b105840a7d)](https://linear.app/platform/document/qa-agent-flows-and-screens-88b105840a7d)
- `design_system_schema_v2.sql`, `design_system_schema_v2.md` (in the project folder)
- `action_sequences_explainer.md` (in the project folder)
- `MEMORY.md` and `project_design_system_schema_v2.md` from auto-memory — additional internal context if available

End of handoff.
