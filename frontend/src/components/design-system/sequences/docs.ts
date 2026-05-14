/**
 * Verbatim excerpts from the design-system-schema docs that motivate this
 * lens. We embed them as TS string constants instead of fetching them so the
 * page is fully static and the Playwright assertions can match against
 * deterministic content.
 *
 * Sources:
 *   - /home/abhirup/code/design-system-schema/action_sequences_explainer.md
 *   - /home/abhirup/code/design-system-schema/seed_flow_handoff.md
 *
 * We do NOT duplicate the full files; we pull the sections that explain
 * what a sequence IS and what seeding ONE concretely looks like. The
 * designer reading the dialog gets enough context to either approve the
 * direction or hand the brief to an LLM verbatim.
 */

export const ACTION_SEQUENCES_EXPLAINER = `# Action Sequences — Plain-English Proposal

**Context:** The current design-system schema tracks individual *actions* (atomic events like "click submit") and *state transitions* (single hops like "idle → loading"). It does **not** track the full *sequence* of actions a user performs to accomplish a goal — e.g., the multi-step journey of "agent uses the AI-suggested draft, edits it, sends the reply." This document explains what to add and why.

---

## 1. The gap today

Imagine you want to ask the system: *"What's the canonical journey for an agent handling a low-confidence ticket?"* Today there's no place to store that answer. The schema knows the screens exist and that buttons like *Use as-is* / *Edit* / *Regenerate* / *Discard* exist as actions, but it doesn't know they form an ordered choice on the same screen, doesn't know what state the agent should be in before clicking *Edit*, and doesn't know that an *Edit* generates a Signal 2 learning event while *Use as-is* doesn't.

So we need a way to capture:

- **The intended journey** (designed/canonical) — "here's how this is supposed to flow"
- **The actual journey** (recorded at runtime) — "here's what the user really did"
- **Branches** at decision points (happy / cancel / error / loop)
- **Block context** for each step — which screen or component the action happened on
- **The state** the block should be in before and after each step
- **Learning signals** emitted at each step

---

## 2. What's being added

Two new tables, plus one small enum tweak.

### 2.1 \`action_sequences\` — the canonical (designed) journey

Think of this as the design-time blueprint. It's the answer to "how is this *supposed* to go?" Each row is one named journey: a slug, name, description, where it starts and ends, prose fields explaining when it's used, the user's goal, preconditions, and expected outcome, plus which learning signals it's expected to emit (Signal 1 / 2 / 3).

It's **standalone**, not owned by a single block. A journey can cross from the extension's side panel → Freshdesk's reply box → the workshop. That cross-block reality is why steps carry their own block context instead of inheriting it from the sequence.

### 2.2 \`sequence_steps\` — the shape of one step inside a journey

Each row is one step. Tree-shaped via \`parent_step_id\` and \`branch_label\`. The primary path uses no label; alternates use one (\`edit\`, \`regenerate\`, \`cancel\`, \`high_conf\`, \`low_conf\`, …).

Each step carries:

- **The action** being performed (reference to the \`actions\` table — no duplication)
- **The block context** (\`on_kind\` + \`on_id\`) — *which* screen or component this step happens on
- **State context** — the expected \`precondition_state\` and \`postcondition_state\`
- **A branch condition** — JSON gate for confidence-style fan-outs
- **An emitted signal** — \`signal_1\` / \`signal_2\` / \`signal_3\`, or none

---

## 3. How this handles the QA agent flows

### Pattern A — fan-out at a decision point

When the agent is looking at a suggested reply draft, four siblings are available: *Use as-is*, *Edit*, *Regenerate*, *Discard*. Each leads somewhere different. This becomes one parent step ("agent reviews suggested draft") with four child steps, each tagged with a branch label.

### Pattern B — confidence gates

The same Assessment screen renders differently depending on confidence:

- ≥ 75% — show one-click Override
- 50–75% — show Override + Edit
- < 50% — hide suggestion behind a "Show suggestion" button

This is three sibling steps under "agent views assessment," each with a \`branch_condition\`.

### Pattern C — learning signals

- Override → Signal 1
- Edit → Signal 2
- Outcome confirmation in batch review → Signal 3

Each of those is a step with \`emits_signal\` filled in. When you query "what does this journey produce?" you can roll up the signals.

---

## 4. Why we built this lens

This designer's IDE is the day-zero surface for sequences:

- **Read the schema** here, no SQL needed.
- **Hand a seed brief** to an LLM to generate the first canonical journey.
- **Review the resulting tree** as a graph, not a table.

The empty state you're looking at right now is the first thing the lens shows until a sequence row exists.`;

export const SEED_FLOW_HANDOFF = `# Seed Flow Generation — Handoff Brief

**Audience:** Another Claude session (or any LLM-driven agent) picking this up cold.
**Reading time:** ~10 minutes.

---

## 1. Your mission

Generate a **structured seed** for one canonical action sequence — the journey *"QA agent uses an AI-suggested reply draft."*

The deliverable is a reviewable markdown file (with YAML blocks for each row) that another agent (or a human engineer) can later translate into SQL inserts against the Neura design-system database.

**Do not produce SQL.** All structured data should be in YAML or JSON blocks inside markdown.

When you're done, you should have:

1. One \`action_sequences\` row describing the journey at a high level.
2. A tree of \`sequence_steps\` rows that capture every node in the journey, including its branches.
3. A list of **dependency rows** that need to exist before the sequence can be inserted (screens, sections, components, actions, block_states). Mark anything that doesn't already exist with a placeholder UUID and a \`# TODO: create\` note.
4. A short validation checklist confirming the tree is well-formed.

---

## 2. The journey to seed

The QA agent has a ticket open in Freshdesk. The Neura side-panel shows an AI-generated draft reply. Below the draft are four buttons. The agent picks one:

1. **Use as-is** — draft is copied to the Freshdesk reply box, focus moves there. Sequence ends successfully. No learning signal (acceptance is implicit).
2. **Edit** — opens a modal with side-by-side diff. Two ways out:
   - **Apply** — edited draft is applied, the agent's edits are captured as **Signal 2 (edit diff)**. Sequence ends successfully.
   - **Cancel** — modal closes, original draft remains. Sequence ends without signal emission.
3. **Regenerate** — calls the draft generator again with fresh context, shows a spinner, returns to "draft visible" with a new draft. The journey loops back to the review step.
4. **Discard** — the suggestion is hidden; agent writes a manual reply. Sequence ends.

---

## 3. Tree shape you should produce

\`\`\`
review_draft (root, parent: null)
├── use_as_is               (branch: null/happy)        -> terminal
├── edit_open_modal         (branch: edit)
│   ├── apply_edit          (branch: null/apply)        -> terminal (emits signal_2)
│   └── cancel_edit         (branch: cancel)            -> terminal
├── regenerate              (branch: regenerate)        -> loops back to review_draft
└── discard                 (branch: cancel)            -> terminal
\`\`\`

For each step, emit a YAML block like:

\`\`\`yaml
- step_ref: review_draft
  parent_step_ref: null
  branch_label: null
  position: 1

  action_id: <UUID of action 'view_draft'>  # TODO: confirm or create
  on_kind: section
  on_id: <UUID of suggested-reply-draft section>  # TODO: create

  precondition_state_id: <UUID of block_state 'draft.visible'>  # TODO: create
  postcondition_state_id: null  # depends on child branch chosen

  branch_condition: null
  emits_signal: null
  input_example: null
  notes: "Entry node. Agent is looking at the draft."
\`\`\`

---

## 4. Dependency rows

Cover at minimum:

- The *Suggested Reply Draft* section (lives in the Extension's Ticket View screen).
- The *Edit Draft Modal* screen.
- Actions: \`view_draft\`, \`use_as_is\`, \`edit_draft\`, \`regenerate_draft\`, \`discard_draft\`, \`apply_edit\`, \`cancel_edit\`.
- Block states: \`draft.visible\`, \`draft.regenerating\`, \`edit_modal.open\`, \`edit_modal.closed\`.
- Optionally: the Ticket View screen and parent page, if those don't exist yet.

---

## 5. Validation checklist

1. The sequence row has all NOT NULL columns filled.
2. Every step has a non-null \`on_kind\` and \`on_id\`.
3. \`parent_step_ref\` references form a valid tree (no orphans, root has \`parent_step_ref: null\`).
4. Sibling uniqueness: under any given \`parent_step_ref\`, the combination of (\`branch_label\`, \`position\`) is unique.
5. Branch labels are consistent (\`null\` for primary, named strings for alternates).
6. Every referenced UUID either points at an existing row or appears in the Dependency Rows section with a TODO.
7. \`emits_signal: signal_2\` appears exactly once (on \`apply_edit\`); the sequence-level \`emits_signals\` lists \`signal_2\` and nothing else.
8. No raw SQL in the deliverable.

---

## 6. Style guide

- **No SQL.** All structured data in YAML or JSON inside markdown.
- **Prose fields written for a colleague**, not a compiler. Full sentences, plain English.
- **Every UUID is either real or labeled with \`# TODO: create\`**.
- **One file, one journey.**

---

End of handoff.`;
