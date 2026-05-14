# Action Sequences — Plain-English Proposal

**Context:** The current schema (`design_system_schema_v2.sql`) tracks individual *actions* (atomic events like "click submit") and *state transitions* (a single hop like "go from idle → loading"). It does **not** track the full *sequence* of actions a user performs to accomplish a goal — e.g., the multi-step journey of "agent uses the AI-suggested draft, edits it, sends the reply." This document explains what to add and why.

It's grounded in the [QA Agent — Flows and Screens](https://linear.app/platform/document/qa-agent-flows-and-screens-88b105840a7d) doc, which describes those journeys.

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

Three new things, plus one small enum tweak.

### 2.1 `action_sequences` — the canonical (designed) journey

Think of this as the design-time blueprint. It's the answer to "how is this *supposed* to go?" Each row is one named journey:

- A slug, name, description
- Where it starts and ends (anchor blocks — e.g., "starts on the *Ticket View* screen, ends on the *Reply Sent* state")
- Prose fields explaining when it's used, the user's goal, preconditions, and expected outcome (same prose pattern as every other block in the schema)
- Which learning signals it's expected to emit (Signal 1 / 2 / 3)
- A canonical visual reference (a prototype — could be a video walkthrough)
- A vector embedding so the AI agent can retrieve sequences semantically ("find a journey about overriding a classification")

It's **standalone**, not owned by a single block. A journey can cross from the extension's side panel → Freshdesk's reply box → the workshop. That cross-block reality is why steps carry their own block context (see 2.3) instead of inheriting it from the sequence.

### 2.2 `recorded_traces` — the actual (observed) journey

Think of this as the runtime recording. When a real agent walks through the product, the system can save what they actually did as a trace:

- Optionally linked to a canonical sequence (with a "how well did it match" score)
- Who did it (user, session, surface — extension/workshop/mobile)
- When it started and ended
- How it ended — completed / abandoned / errored
- Misc metadata

This is the "analytics" side. It lets you compare what users *actually* do against what the designed journey *expected* them to do.

### 2.3 `sequence_steps` — the shared step shape

Both canonical journeys and recorded traces are made of steps. Rather than two separate step tables, there's **one** step table; each row belongs to either a `sequence_id` (canonical) or a `trace_id` (recorded) but not both. This means a canonical step and its recorded counterpart have the same shape — easy to compare.

Each step carries:

- **Tree position** — a `parent_step_id` and a `branch_label`. This is how branching works. A step can have multiple children, each labeled (`happy`, `cancel`, `error`, `regenerate`, `high_conf`, `low_conf`, etc.). The primary path uses no label; alternates use one.
- **The action** being performed (a reference to the existing `actions` table — no duplication of event definitions)
- **The block context** (`on_kind` + `on_id`) — *which* screen or component this step happens on. Required because sequences can span multiple blocks.
- **State context** — the expected `precondition_state` (what state the block should be in before) and `postcondition_state` (what state it should land in after)
- **A branch condition** — for confidence gates and similar: `{"field":"assessment.confidence","op":">=","value":0.75}`. This is how the schema knows "this branch only fires when confidence is ≥ 75%."
- **An emitted signal** — `signal_1` / `signal_2` / `signal_3`, or none
- **Input/output payloads** — canonical sequences store an *example* input; recorded traces store the *actual* input and observed output
- **Timing** (recorded only) — when the step occurred and how long it took

### 2.4 Tiny enum tweak

The `block_kind` enum (which lists every "thing" in the system that can have prototypes/states/revisions attached) gains `'sequence'`. This means a sequence itself can have a canonical prototype (e.g., a video walkthrough), a revision history (proposed/approved), and so on — just like screens and components do today.

---

## 3. How this handles the QA agent flows

Walking through three patterns from the flows doc to show the model holds up.

### Pattern A — fan-out at a decision point

When the agent is looking at a suggested reply draft, four siblings are available: *Use as-is*, *Edit*, *Regenerate*, *Discard*. Each leads somewhere different.

This becomes one parent step ("agent reviews suggested draft") with four child steps, each tagged with a branch label:

- *Use as-is* — branch label `happy`. Points to the next step "draft applied to Freshdesk."
- *Edit* — branch label `edit`. Points to the *Edit Modal* screen.
- *Regenerate* — branch label `regenerate`. Points back to itself (a loop).
- *Discard* — branch label `cancel`. Points to "agent writes manual reply."

The AI agent reading this knows exactly which next steps are available and what each leads to.

### Pattern B — confidence gates

The same Assessment screen renders differently depending on confidence:

- ≥ 75% — show one-click Override
- 50–75% — show Override + Edit
- < 50% — hide suggestion behind a "Show suggestion" button

This is three sibling steps under "agent views assessment," each with a `branch_condition`:

- `branch_label: 'high_conf'`, condition `confidence >= 0.75`
- `branch_label: 'med_conf'`, condition `confidence >= 0.5 AND confidence < 0.75`
- `branch_label: 'low_conf'`, condition `confidence < 0.5`

### Pattern C — learning signals

The flows doc says:

- Override → Signal 1
- Edit → Signal 2
- Outcome confirmation in batch review → Signal 3

Each of those is a step with `emits_signal` filled in. So when you query "what does this journey produce?" you can roll up the signals.

---

## 4. Trade-offs and open questions

A few things worth confirming before this lands:

1. **Shared step shape vs. two tables.** The proposal puts canonical and recorded steps in one table with a discriminator (one of `sequence_id` or `trace_id` is set, not both). Upside: the shape is identical, making comparison trivial. Downside: a recorded trace that exactly matches a canonical sequence has to write its own step rows — there's no row-level reuse. Acceptable? Or do you want two separate step tables?

2. **`emits_signals` on the sequence — derived or hand-authored?** Each step has its own `emits_signal`. The sequence itself also has an `emits_signals` array. Should that array be auto-derived from the step rows (via a trigger), or do you want to author it independently as a contract ("this sequence is *expected* to emit these signals")?

3. **Recorded-trace scale.** If we record every user session, traces will dwarf canonical sequences in volume. Do we want recorded traces in the same Postgres DB, or should that go to a separate analytics store and only the canonical side lives here?

4. **Version & status fields.** Canonical sequences have `status` (draft/proposed/approved/etc.) and `version`. Recorded traces don't — they're immutable observations. That feels right but worth confirming.

5. **Loops via `parent_step_id` cycles.** *Regenerate* points back to an earlier step. The schema allows it (no DAG enforcement), but semantically it means the tree can have cycles. Fine for canonical sequences ("this is a loop in the design"), but for recorded traces it means a single "Regenerate" press creates a new step row rather than reusing the original. Want me to spell that semantics out in the schema comments?

---

## 5. Next decisions for you

1. Apply this to `design_system_schema_v2.sql`? If yes, do we bump the file to v3 or v2.1?
2. Should I also update the memory entry for the schema (`project_design_system_schema_v2.md`) to reflect the new sections?
3. Anything you want renamed (`action_sequences` → `journeys`? `sequence_steps` → `journey_steps`?) before it lands?

---

Sources: [QA Agent — Flows and Screens](https://linear.app/platform/document/qa-agent-flows-and-screens-88b105840a7d), `design_system_schema_v2.sql`
