# Pepper hero flows — schema mapping (v2.3)

**Date authored:** 2026-05-13 (revised after first-pass feedback)
**Source:** *Pepper — hero flows (v1)*, Notion (Document Hub → Flows List)
**Schema reference:** `design_system_schema_v2.md` / `design_system_schema_v2.sql` (now at **v2.3** — see `migrations/003_drop_flow_surface_add_flow_flows.sql`)
**Interactive view:** `flows_schema_mapping_pepper.html` *(this markdown is a textual companion; the HTML is the primary deliverable)*

---

## v2.3 schema changes prompted by this mapping

The original v2.2 schema was Neura-flavoured (extension/workshop surface enum). Applying it to Pepper surfaced three structural mismatches; v2.3 fixes them.

1. **Dropped `flows.surface`.** Was `surface NOT NULL` with enum `(extension, workshop, both)`. Pepper has a single surface (web). Surfaces are properties of **blocks** (pages / screens / sections / components), not flows — a flow is a *journey across blocks*, not a place. Enum type also dropped (no other consumers).
2. **Added `flow_flows` junction.** `(parent_id, child_id, branch_label, position)` — many-to-many parent/child flow relation. A parent flow ("Agent handles an escalation") decomposes into N child flows (one per named branch + one per failure path). Each child has its own pages/screens/sections/sequences.
3. **Parent's canonical sequence is computed.** No `is_summary` flag on `action_sequences`, no `invokes_sequence_id` on `sequence_steps`. The parent's journey is **derived** by traversing `flow_flows` in `(branch_label NULLS FIRST, position)` order and concatenating each child's canonical sequence. `flow_full` materialized view now exposes a `child_flows` aggregation.

See `migrations/003_drop_flow_surface_add_flow_flows.sql` for the diff. Schema markdown updated at top with a v2.3 changelog + new §6.2 (flow_flows) + §6.3 (computed parent sequences).

---

## Modeling rules applied (vs the first pass)

1. **Exhaustive sections.** Every visually-distinct section on every screen is rendered. No editorial pruning to "illustrative" sections.
2. **Exhaustive child flows.** Every named branch (Flow 4: A–L, 12 branches) AND every failure path (Flow 4: 3 failures; Flow 1: 5 failures + 1 skip alt) is its own child flow row.
3. **Every column shown.** Every SQL column appears for every row. `NULL` is rendered explicitly when a field is unset (makes gaps visible).
4. **Nested HTML.** `parent flow → child flows → pages → screens → sections` — 5 levels with collapsable nodes at each.
5. **Sequence trees on every sequence.** No sequence is "noted in prose only." Every child flow has at least one full `sequence_steps` tree.
6. **Pepper is web-only.** No `surface` field on flows. Where surface concepts come up (e.g., a section on `sidebar_right`), they live on the block, not the flow.

---

## Counts

| Bucket | Flow 1 | Flow 4 | Total |
|---|---:|---:|---:|
| Parent flow | 1 | 1 | 2 |
| Child flows (via `flow_flows`) | 7 | 15 | 22 |
| Pages | 4 | 2 | 6 |
| Screens | 8 | 5 | 13 |
| Sections | 26 | 19 | 45 |
| Action sequences | 7 | 15 | 22 |

(Each child flow has at least one canonical `action_sequence` with a full `sequence_steps` tree.)

---

## Flow 1 — First-login onboarding (Admin)

**Parent flow:** `first_login_onboarding_admin`. Single-pass admin onboarding; wizard at `/onboarding`; verification gate at `/verify-email`; terminal `/dashboard`.

**Pages (4):** `signup` (`/signup`), `verify_email` (`/verify-email`), `onboarding` (`/onboarding`), `dashboard` (`/dashboard`).

**Screens (8):** signup_main; verify_email_main; onboarding_welcome / account / workspace / integrations / files (all `position_in_screen = main` on `/onboarding` — requires dropping the `(page_id, position_in_screen)` unique index for this page); dashboard_main.

**Sections (26):** every region — `signup_form`, `sso_options`, `verify_status_card`, `resend_section`, `welcome_hero`, `continue_cta`, `profile_form`, `avatar_uploader`, `wizard_nav_bar` (reused across steps), `workspace_form`, `subdomain_check_indicator`, `teammate_invite_chips`, `providers_list`, `provider_setup_rail` (with three child sections: `oauth_flow_block`, `creds_inline_form`, `post_connect_config`), `drag_drop_zone`, `url_paste_input`, `file_picker`, `raw_text_input`, `import_status_list`, `dashboard_nav_bar`, `dashboard_kpi_grid`, `dashboard_ticket_preview`, `dashboard_resume_banner`.

**Child flows (7):**

| # | branch_label | slug | what it is |
|---|---|---|---|
| 1 | `NULL` (primary) | `onboarding_happy_path` | Canonical spine — all 5 steps, no failures, OAuth + ingest succeed first try. |
| 2 | `skip` | `onboarding_skip_mid_wizard` | Admin skips ≥ Account; resume banner set on Dashboard. |
| 3 | `failure:oauth_popup_blocked` | `onboarding_failure_oauth_popup_blocked` | Recover inline; Try again. |
| 4 | `failure:oauth_user_cancels` | `onboarding_failure_oauth_user_cancels` | Recover inline; Try again. |
| 5 | `failure:oauth_provider_error` | `onboarding_failure_oauth_provider_error` | Show provider error verbatim; Try again. |
| 6 | `failure:subdomain_taken` | `onboarding_failure_subdomain_taken` | Inline error beside input; pick different subdomain. |
| 7 | `failure:verification_link_expired` | `onboarding_failure_verification_link_expired` | Resend link; new email sent. |

---

## Flow 4 — Agent handles an AI escalation end-to-end

**Parent flow:** `agent_handles_escalation`. Agent receives AI escalation, decides among 12 named branches, with 3 failure recovery paths.

**Pages (2):** `inbox` (`/inbox`), `ticket_detail` (`/tickets/:id`).

**Screens (5):** `inbox_main` (on /inbox, `main`); `inbox_sliver` (on /tickets/:id, `left_sidebar`); `ticket_conversation` (`main`, default); `ticket_rail` (`right_sidebar`); `ticket_composer` (`footer_bar`).

**Sections (19):** `inbox_filter_chips`, `inbox_toolbar`, `inbox_kanban_or_table`, `inbox_sliver_list`, `ticket_header`, `conversation_timeline` (with child `ai_action_inline_block`), `rail_tab_bar`, `rail_ticket_info_tab`, `rail_ai_tab` (with three child sub-tabs: `rail_ai_recommendations`, `rail_ai_chat`, `rail_ai_activity`), `composer_mode_tabs`, `composer_ai_draft_banner`, `composer_editor`, `composer_attachments`, `composer_send_controls`.

**Child flows (15):**

| # | branch_label | slug |
|---|---|---|
| 1 | `NULL` (primary) | `branch_a_send_ai_draft` |
| 2 | `edit` | `branch_b_edit_then_send` |
| 3 | `discard` | `branch_c_discard_and_write` |
| 4 | `mode_switch` | `branch_d_switch_to_note` |
| 5 | `action` | `branch_e_trigger_action` |
| 6 | `pause_ai` | `branch_f_pause_ai` |
| 7 | `return_to_ai` | `branch_g_return_to_ai` |
| 8 | `ai_chat` | `branch_h_use_ai_chat` |
| 9 | `approve_proposal` | `branch_i_approve_knowledge` |
| 10 | `edit_proposal` | `branch_j_approve_with_edits` |
| 11 | `reject_proposal` | `branch_k_reject_knowledge` |
| 12 | `regenerate_proposal` | `branch_l_regenerate_knowledge` |
| 13 | `failure:lost_connection` | `failure_lost_connection_mid_edit` |
| 14 | `failure:permission_check` | `failure_permission_check_fails` |
| 15 | `failure:send_fails` | `failure_send_fails` |

Every child flow has its own `action_sequence` row + a `sequence_steps` tree. See the HTML for full per-row contents (every column with NULL where empty).

---

## Mistakes from the first pass and how to prevent them

1. **Sections weren't exhaustive.** I self-trimmed to "illustrative." → **Rule:** if the schema offers a level, render every row at that level. No pruning without explicit user request.
2. **Some sequence trees were skipped.** I left them "in prose." → **Rule:** every `action_sequence` gets a real `sequence_steps` tree. Ship a smaller version of the full tree, not a verbal summary.
3. **Only a subset of fields shown.** I picked "business-meaningful." → **Rule:** every SQL column gets a slot. `NULL` is a valid render — it makes gaps visible.
4. **Applied `workshop` surface without questioning fit.** I read the schema doc and used the enum value. → **Rule:** schema gives the table shape; enum values may be product-specific. Before using a value, check it fits the current product. If not, that's a schema patch — stop and ask.
5. **Reinterpreted "child flows" as `action_sequences`.** The user said "child flows" twice; I rationalized it as sequences. → **Rule:** when a user term doesn't map cleanly to a schema concept, treat it as a signal the schema is incomplete. Ask: does the schema need a new table/column?

**Meta-rule:** when in doubt, render more, not less.

---

## Files in this revision

- `flows_schema_mapping_pepper.html` — interactive 5-level nested view (primary deliverable).
- `flows_schema_mapping_pepper.md` — this file.
- `design_system_schema_v2.md` — v2.3 changelog added at top + §6.2 + §6.3; surface field marked removed.
- `design_system_schema_v2.sql` — surface enum + column dropped; `flow_flows` added; `flow_full` view rebuilt.
- `migrations/003_drop_flow_surface_add_flow_flows.sql` — single-transaction migration applying the v2.3 changes.

---

## Column glossary

Every column used in the mapping, with a one-line description. The interactive HTML shows these inline next to every value; this list is the textual mirror so you don't have to leave the doc.

### `flows`

| column | type | meaning |
|---|---|---|
| `id` | UUID, PK | Row identifier. |
| `slug` | TEXT, unique | URL-safe identifier. |
| `name` | TEXT | Display name. |
| `description` | TEXT | Free-text description. |
| `user_persona` | TEXT | Who performs this flow. Drives copy, density, vocabulary for sub-components. |
| `success_criteria` | TEXT | What success looks like at the end of this flow. Drives terminal-state design. |
| `design_principles` | TEXT | Which UX patterns this flow MUST follow. |
| `anti_patterns` | TEXT | What to NEVER do in this flow. |
| `use_cases` | TEXT[] | Optional tag-array of use-case slugs. |
| `actions_summary` | JSONB | Denormalized rollup of actions; kept fresh by trigger. |
| `canonical_prototype_id` | UUID → prototypes | Pointer to canonical visual sample. |
| `embedding` | vector(1536) | Semantic vector for retrieval. |
| `status` | block_status | Lifecycle: draft \| proposed \| approved \| rejected \| deprecated. |
| `version` | INT | Bumps on breaking change. |
| `created_by`, `created_at`, `updated_at` | TEXT / TIMESTAMPTZ | Provenance. |

### `flow_pages` (junction)

| column | type | meaning |
|---|---|---|
| `id` | UUID, PK | Junction row id. |
| `flow_id` | UUID → flows | The parent flow. |
| `page_id` | UUID → pages | The page in the sequence. |
| `position` | INT | Order within the flow; unique per flow. |
| `is_entry` | BOOLEAN | Whether this page is an entry point of the flow. |
| `is_exit` | BOOLEAN | Whether this page is an exit point of the flow. |
| `transitions` | JSONB | Map of action-name → next page ID, e.g. `{"submit":"page-uuid"}`. |

### `flow_flows` (junction, new in v2.3)

| column | type | meaning |
|---|---|---|
| `id` | UUID, PK | Junction row id. |
| `parent_id` | UUID → flows | The parent (end-to-end) flow. |
| `child_id` | UUID → flows | The child (branch / failure) flow. |
| `branch_label` | TEXT | Branch name from parent's POV. NULL = primary; `edit`/`cancel`/`failure:<reason>`/etc. |
| `position` | INT | Sibling order under `(parent_id, branch_label)`. Unique within that grouping. |
| `created_at` | TIMESTAMPTZ | Insert timestamp. |

### `pages`

| column | type | meaning |
|---|---|---|
| `id` | UUID, PK | Row identifier. |
| `slug` | TEXT, unique | URL-safe identifier. |
| `name`, `description` | TEXT | Display name + free-text description. |
| `route_path` | TEXT, unique | URL pattern, e.g. `/tickets/:id`. |
| `purpose` | TEXT | One-line statement of what this page is for. |
| `when_used` | TEXT | Agent-facing prose: when this block is reached for. |
| `how_behaves` | TEXT | Agent-facing prose: what it does when present. |
| `interactions` | TEXT | Agent-facing prose: how the user interacts with it. |
| `information` | TEXT | Agent-facing prose: what data it accepts/displays. |
| `canonical_prototype_id` | UUID → prototypes | Visual sample. |
| `embedding` | vector(1536) | Semantic vector. |
| `status`, `version`, `created_by`, `created_at`, `updated_at` | — | Lifecycle + provenance. |

### `screens`

| column | type | meaning |
|---|---|---|
| `id`, `slug`, `name`, `description` | — | As above. |
| `page_id` | UUID → pages | Parent page. |
| `position_in_screen` | screen_position | Which layout region this screen fills: `main` \| `navbar` \| `left_sidebar` \| `right_sidebar` \| `header_bar` \| `footer_bar` \| `modal` \| `overlay` \| `drawer` \| `bottom_sheet`. |
| `is_default_screen` | BOOLEAN | Renders by default at the route. Exactly one default per page. |
| `when_used`, `how_behaves`, `interactions`, `information` | TEXT | Agent-facing prose. |
| `purpose`, `storybook_ref` | TEXT | Optional. |
| `canonical_prototype_id`, `embedding`, status fields | — | As above. |

### `screen_sections` (junction)

| column | type | meaning |
|---|---|---|
| `id` | UUID, PK | Junction row id. |
| `screen_id` | UUID → screens | The screen. |
| `section_id` | UUID → sections | The section slotted into it. |
| `position` | INT | Order within the screen; unique per screen. |
| `shell_area` | shell_area | Optional override of section's default shell_area. |
| `config_override` | JSONB | Per-instance override of section layout_config. |

### `sections`

| column | type | meaning |
|---|---|---|
| `id`, `slug`, `name` | — | As above. |
| `parent_section_id` | UUID → sections | Self-reference for nested sections. |
| `when_used`, `how_behaves`, `interactions`, `information` | TEXT | Agent-facing prose. |
| `shell_area` | shell_area | Semantic placement: `main` \| `sidebar_left` \| `sidebar_right` \| `header` \| `modal`. |
| `layout_config` | JSONB | Internal layout (grid, flex, etc.). |
| `storybook_ref`, `canonical_prototype_id`, `embedding`, status fields | — | As above. |

### `action_sequences`

| column | type | meaning |
|---|---|---|
| `id`, `slug`, `name`, `description` | — | As above. |
| `feature_area` | TEXT | Tag identifying which product area the sequence belongs to. **Documented allowed values are Neura-specific** (`support` \| `account-intel` \| `success` \| `doc-ai`). Flagged for v2.4 cleanup. |
| `starts_on_kind` | block_kind | Polymorphic FK kind for the entry anchor. Pairs with `starts_on_id`. Tells retrieval: "sequence enters on this block." |
| `starts_on_id` | UUID | UUID of the entry block. Type determined by `starts_on_kind`. Together they form the polymorphic FK. |
| `ends_on_kind` | block_kind | Polymorphic FK kind for the terminal anchor. |
| `ends_on_id` | UUID | UUID of the terminal block. |
| `when_used`, `user_goal` | TEXT, required | Agent-facing prose. |
| `preconditions`, `expected_outcome` | TEXT, optional | Agent-facing prose. |
| `emits_signals` | signal_kind[] | Array of learning signals the sequence is expected to emit; derived from `sequence_steps` via trigger. |
| `canonical_prototype_id`, `embedding`, status fields | — | As above. |

### `sequence_steps`

| column | type | meaning |
|---|---|---|
| `id` | UUID, PK | Row identifier. |
| `sequence_id` | UUID → action_sequences | Parent sequence. |
| `parent_step_id` | UUID → sequence_steps | Self-ref. Forms a tree. NULL on root. Cycles allowed for loops (e.g. Regenerate). |
| `branch_label` | TEXT | Which branch under the parent step: NULL=primary; `edit`/`cancel`/`regenerate`/etc. |
| `position` | INT | Sibling order under `(sequence_id, parent_step_id, branch_label)`. |
| `action_id` | UUID → actions | Which structured action is performed at this step. |
| `on_kind` | block_kind | Polymorphic FK kind for the block this step happens on. |
| `on_id` | UUID | UUID of the block this step happens on. |
| `precondition_state_id` | UUID → block_states | Expected block state before this step. |
| `postcondition_state_id` | UUID → block_states | Expected block state after this step. |
| `branch_condition` | JSONB | Optional gate, e.g. `{"field":"confidence","op":">=","value":0.75}`. |
| `emits_signal` | signal_kind | Learning signal emitted at this step (rolled up to the sequence by trigger). |
| `input_example` | JSONB | Example payload for this step (canonical only). |
| `notes` | TEXT | Free text. |
| `created_at` | TIMESTAMPTZ | Insert timestamp. |

---

## Sources

- *Pepper — hero flows (v1)* — Notion: <https://www.notion.so/35e3f85d35e58082bfbfdc55fb0ab04e>
- `design_system_schema_v2.md` / `.sql` (v2.3, repo root) — full plain-English schema reference
- `design_system_schema_v2_interactive.html` — clickable schema map
- `migrations/003_drop_flow_surface_add_flow_flows.sql`
