# Seed — `onboarding_happy_path` (vertical-slice, v2.3 schema)

**Date authored:** 2026-05-14
**Source flow:** Pepper Flow 1 — *First-login onboarding (Admin)*, primary branch (no skip, no failures).
**Parent mapping doc:** `flows_schema_mapping_pepper.md` (v2.3).
**Why this exists:** The parent mapping doc enumerates flow → page → screen → section, but stops there. This file extends one child flow (the happy path) two levels further — down to `components` and `design_tokens` — so we have a worked end-to-end example before scaling to the other 21 child flows.

## Scope of this file

| Bucket | Count | Notes |
|---|---:|---|
| Parent flow | 1 | `first_login_onboarding_admin` |
| Child flow | 1 | `onboarding_happy_path` |
| `flow_flows` wiring | 1 | parent → child, `branch_label=NULL` (primary) |
| Pages | 4 | signup, verify_email, onboarding, dashboard |
| Screens | 8 | one main per page, plus 4 wizard sub-screens on `/onboarding` |
| Sections | 26 | identical to Flow 1 in the parent mapping doc |
| Components | 31 | mix of shadcn primitives + Pepper composites |
| Design tokens | 32 | color / spacing / typography / radius / shadow / motion / z_index |
| `action_sequence` | 1 | `onboarding_happy_path_sequence` |
| `sequence_steps` | 11 | linear primary path; no branches |
| `actions` (TODO) | ~12 | listed in §11 dependencies |
| `block_states` (TODO) | ~14 | listed in §11 dependencies |
| `prototypes` | 0 | deferred to capture phase (DB-rows-first) |

## v2.3 schema-fit notes

- **Pepper is web-only.** Flow has no `surface` column (dropped in v2.3).
- **`flow_flows`** (junction added in v2.3) is required to wire parent → child. **No MCP writer exists for this junction today** — execute that single row via SQL or a small one-off script. See §12 for the SQL.
- **Wizard sub-screens on `/onboarding`** all carry `position_in_screen='main'`. v2.3 still ships a unique index on `(page_id, position_in_screen)` — drop it for `p-onboarding` only (or convert it to a partial index `WHERE position_in_screen <> 'main'`). Tracked in §13 open questions.
- **Parent flow's canonical sequence is derived**, not stored. The `action_sequences` row in §10 belongs to the **child** flow; the parent has no sequence row.
- **Every block stamps `status='draft'`.** MCP writers enforce this; the seeder cannot mark anything `approved`. Human approval is out of scope for this doc.

---

## 1. `flows` — parent

```yaml
- step_ref: flow_parent
  slug: first_login_onboarding_admin
  name: "First-login onboarding (Admin)"
  description: "Single-pass admin onboarding. Begins on /signup, gates through /verify-email,
    runs a 5-step wizard on /onboarding, and terminates on /dashboard. Decomposes into one
    primary (happy) child flow plus 1 skip alt and 5 failure-recovery alts (out of scope here)."
  user_persona: "Admin signing up for a new Pepper workspace. Likely first-time user of Pepper;
    has dealt with onboarding wizards before; expects clarity, brevity, and resume support."
  success_criteria: "Workspace exists; admin's profile is filled; at least one integration is connected;
    at least one knowledge source is ingested; admin lands on /dashboard."
  design_principles: "Progressive disclosure. Wizard nav is always reachable. Each step is independently
    skippable; the resume banner brings them back. No modal prompts. Inline validation."
  anti_patterns: "Never block on a slow OAuth popup — render the rest of the page. Never silently
    swallow a verification email; always show resend with a visible cooldown. Never lose the workspace
    draft if the user reloads the page."
  use_cases: ["admin_onboarding", "free_signup", "trial_activation"]
  status: draft
  version: 1
  created_by: seed-agent
```

## 2. `flows` — child (happy path)

```yaml
- step_ref: flow_happy
  slug: onboarding_happy_path
  name: "Onboarding — happy path"
  description: "Canonical primary spine of first-login onboarding. Admin signs up with email+password,
    verifies their email, completes all 5 wizard steps in order, connects one OAuth provider on first
    try, ingests one file or URL on first try, lands on /dashboard with setup complete (no resume
    banner)."
  user_persona: "Same persona as parent. This is the optimistic spine — no failures, no skipping."
  success_criteria: "Same as parent; achieved without any error states or resume re-entry."
  design_principles: "Each step's primary CTA is visually dominant. Continue is the only path
    forward; Back is muted; Skip is tertiary."
  anti_patterns: "Same as parent. Additionally: never auto-advance the wizard; the admin clicks
    Continue at every step."
  use_cases: ["admin_onboarding"]
  status: draft
  version: 1
  created_by: seed-agent
```

## 3. `flow_flows` — parent → child wiring

```yaml
- parent_flow_slug: first_login_onboarding_admin
  child_flow_slug: onboarding_happy_path
  branch_label: null            # NULL = primary spine
  position: 1
  # TODO: no MCP writer; run as SQL after both flow rows exist
```

## 4. `pages` (4)

```yaml
- slug: signup
  name: "Sign-up"
  description: "Public sign-up form (email+password or SSO)."
  route_path: /signup
  purpose: "Capture sign-up intent and create a pending account."
  when_used: "Unauthenticated visitor lands here from marketing or invite link."
  how_behaves: "Renders signup form + SSO buttons; submits create a pending user and redirects to /verify-email."
  interactions: "Type email/password; click SSO provider; submit form."
  information: "Auth credentials draft; SSO provider catalogue."
  status: draft
  version: 1
  created_by: seed-agent

- slug: verify_email
  name: "Verify email"
  description: "Email-verification gate page."
  route_path: /verify-email
  purpose: "Block progress until ownership of email is proven."
  when_used: "Right after signup, until the user clicks the magic link in their inbox."
  how_behaves: "Polls for verification state; auto-advances to /onboarding when confirmed."
  interactions: "Click Resend (with cooldown); copy email address."
  information: "Pending email address; cooldown timer; verification status."
  status: draft
  version: 1
  created_by: seed-agent

- slug: onboarding
  name: "Onboarding wizard"
  description: "5-step wizard page, governed by action_sequence."
  route_path: /onboarding
  purpose: "Bring a new workspace from zero to one integration + one data source."
  when_used: "Authenticated admin with no completed workspace yet."
  how_behaves: "Hosts 5 child screens (Welcome / Account / Workspace / Integrations / Files); persists draft state per step."
  interactions: "Click Continue / Back / Skip; fill forms; complete OAuth."
  information: "Workspace draft, profile draft, integration auth state, ingest job state."
  status: draft
  version: 1
  created_by: seed-agent

- slug: dashboard
  name: "Dashboard"
  description: "Post-setup landing surface."
  route_path: /dashboard
  purpose: "Primary landing surface for an authenticated admin."
  when_used: "Anytime an authenticated admin opens Pepper after onboarding."
  how_behaves: "Renders KPIs + recent tickets; shows a Resume banner only if setup is incomplete."
  interactions: "Click KPI tile; click ticket; click banner."
  information: "Ticket counts (open / resolved / waiting); recent tickets; setup-complete flag."
  status: draft
  version: 1
  created_by: seed-agent
```

## 5. `screens` (8)

```yaml
- slug: signup_main
  name: "Sign-up main"
  description: "Signup form + SSO buttons."
  page_slug: signup
  position_in_screen: main
  is_default_screen: true
  when_used: "Default render at /signup."
  how_behaves: "Shows the form; on submit, navigates to /verify-email (email path) or /onboarding (SSO path)."
  interactions: "Form submit; SSO click."
  information: "Auth credentials draft; SSO providers."
  status: draft

- slug: verify_email_main
  name: "Verify email main"
  description: "Check-your-email state."
  page_slug: verify_email
  position_in_screen: main
  is_default_screen: true
  when_used: "Default render at /verify-email."
  how_behaves: "Polls; shows resend control with cooldown."
  interactions: "Click Resend."
  information: "Pending email; cooldown remaining."
  status: draft

- slug: onboarding_welcome
  name: "Welcome"
  description: "Wizard step 1: intro."
  page_slug: onboarding
  position_in_screen: main
  is_default_screen: true
  when_used: "First entry to /onboarding."
  how_behaves: "Static marketing-ish hero; one Continue CTA."
  interactions: "Click Continue."
  information: "Product overview copy."
  status: draft

- slug: onboarding_account
  name: "Account"
  description: "Wizard step 2: profile."
  page_slug: onboarding
  position_in_screen: main      # same region as welcome; see §13 open Q on unique index
  is_default_screen: false
  when_used: "Second wizard step."
  how_behaves: "Profile form + avatar uploader."
  interactions: "Type name/role; upload avatar; Continue / Back."
  information: "User profile draft."
  status: draft

- slug: onboarding_workspace
  name: "Workspace"
  description: "Wizard step 3: workspace identity."
  page_slug: onboarding
  position_in_screen: main
  is_default_screen: false
  when_used: "Third wizard step."
  how_behaves: "Workspace name + subdomain (live check) + optional teammate invites."
  interactions: "Type, validate, Continue / Back."
  information: "Workspace draft, invitee list."
  status: draft

- slug: onboarding_integrations
  name: "Integrations"
  description: "Wizard step 4: connect providers (split-pane)."
  page_slug: onboarding
  position_in_screen: main
  is_default_screen: false
  when_used: "Fourth wizard step."
  how_behaves: "Left: providers list. Right: setup rail for selected provider."
  interactions: "Select provider; complete OAuth or fill creds; configure post-connect."
  information: "Per-provider auth state, config state."
  status: draft

- slug: onboarding_files
  name: "Files"
  description: "Wizard step 5: knowledge-source ingest."
  page_slug: onboarding
  position_in_screen: main
  is_default_screen: false
  when_used: "Fifth wizard step (terminal step before /dashboard)."
  how_behaves: "Multi-source ingest UI; live status list."
  interactions: "Drag/drop, paste URL, pick file, paste text; Finish."
  information: "Source list; per-source ingest status."
  status: draft

- slug: dashboard_main
  name: "Dashboard main"
  description: "Default dashboard render with optional resume banner."
  page_slug: dashboard
  position_in_screen: main
  is_default_screen: true
  when_used: "Default render at /dashboard."
  how_behaves: "Renders nav, KPIs, ticket previews. Banner appears only if setup_complete=false."
  interactions: "Click KPI tile, ticket card, or banner."
  information: "Ticket counts; recent tickets; setup_complete flag."
  status: draft
```

## 6. `sections` (26)

All prose mirrors `flows_schema_mapping_pepper.html` row data. Status `draft`, version `1`, created_by `seed-agent`, omitted for brevity.

```yaml
# Signup
- slug: signup_form
  name: "Signup form"
  when_used: "Email+password signup path."
  how_behaves: "Form with validation."
  interactions: "Type, submit."
  information: "Email/password."
  shell_area: main

- slug: sso_options
  name: "SSO options"
  when_used: "SSO signup path."
  how_behaves: "Vertical button list per provider."
  interactions: "Click → OAuth popup."
  information: "Provider list (Google, Microsoft, etc.)."
  shell_area: main

# Verify email
- slug: verify_status_card
  name: "Verification status card"
  when_used: "Pending email verification."
  how_behaves: "Static info card + countdown."
  interactions: "None primary."
  information: "Pending email; resend cooldown."
  shell_area: main

- slug: resend_section
  name: "Resend control"
  when_used: "User wants a new verification email."
  how_behaves: "Button disabled during cooldown."
  interactions: "Click resend."
  information: "Cooldown timer."
  shell_area: main

# Onboarding · welcome
- slug: welcome_hero
  name: "Welcome hero"
  when_used: "First impression at wizard start."
  how_behaves: "Static marketing-y content."
  interactions: "None primary."
  information: "Product overview."
  shell_area: main

- slug: continue_cta
  name: "Continue CTA"
  when_used: "End of every wizard step."
  how_behaves: "Primary button."
  interactions: "Click → advance."
  information: "None."
  shell_area: main

# Onboarding · account
- slug: profile_form
  name: "Profile form"
  when_used: "Capture name + role."
  how_behaves: "Form with validation."
  interactions: "Type, validate."
  information: "User profile draft."
  shell_area: main

- slug: avatar_uploader
  name: "Avatar uploader"
  when_used: "Optional avatar."
  how_behaves: "Drag/drop or click to upload."
  interactions: "Drag, click, crop."
  information: "Selected image; upload progress."
  shell_area: main

- slug: wizard_nav_bar
  name: "Wizard nav bar"
  when_used: "Every step after Welcome."
  how_behaves: "Continue / Back / Skip buttons."
  interactions: "Click to navigate."
  information: "Step number and completion state."
  shell_area: main
  # Note: reused on 4 screens (account, workspace, integrations, files)

# Onboarding · workspace
- slug: workspace_form
  name: "Workspace form"
  when_used: "Workspace identity capture."
  how_behaves: "Form with live subdomain validation."
  interactions: "Type name; type subdomain (debounced check)."
  information: "Workspace draft."
  shell_area: main

- slug: subdomain_check_indicator
  name: "Subdomain check indicator"
  when_used: "Inline beside subdomain input."
  how_behaves: "Live availability pill."
  interactions: "None; updates as user types."
  information: "Available / Taken / Checking."
  shell_area: main

- slug: teammate_invite_chips
  name: "Teammate invite chips"
  when_used: "Optional teammate invite step."
  how_behaves: "Email chip input with batch parse."
  interactions: "Type, paste, comma-separate, remove."
  information: "Invitee draft list."
  shell_area: main

# Onboarding · integrations
- slug: providers_list
  name: "Providers list"
  when_used: "Left side of Integrations split-pane."
  how_behaves: "Vertical list with health pills."
  interactions: "Click to select; keyboard nav."
  information: "Provider name, icon, connection status."
  shell_area: sidebar_left

- slug: provider_setup_rail
  name: "Provider setup rail"
  when_used: "Right side of Integrations split-pane."
  how_behaves: "Shows setup for selected provider."
  interactions: "Fill creds, click Connect, complete OAuth."
  information: "Per-provider auth + config state."
  shell_area: sidebar_right

- slug: oauth_flow_block
  parent_section_slug: provider_setup_rail
  name: "OAuth flow block"
  when_used: "Inside rail when provider is OAuth."
  how_behaves: "Connect button → opens popup → success or error state."
  interactions: "Click Connect; complete in popup."
  information: "OAuth state (idle/pending/connected/error)."
  shell_area: sidebar_right

- slug: creds_inline_form
  parent_section_slug: provider_setup_rail
  name: "Creds inline form"
  when_used: "Inside rail when provider is non-OAuth (IMAP, etc.)."
  how_behaves: "Inline credentials form."
  interactions: "Fill, click Connect."
  information: "Credentials draft."
  shell_area: sidebar_right

- slug: post_connect_config
  parent_section_slug: provider_setup_rail
  name: "Post-connect config"
  when_used: "After successful connect."
  how_behaves: "Sync preferences, scope mapping."
  interactions: "Configure options; save."
  information: "Per-integration config."
  shell_area: sidebar_right

# Onboarding · files
- slug: drag_drop_zone
  name: "Drag-drop zone"
  when_used: "File ingest by drag-drop."
  how_behaves: "Drop area with hover state."
  interactions: "Drag files in."
  information: "Drop hint copy."
  shell_area: main

- slug: url_paste_input
  name: "URL paste input"
  when_used: "Ingest by URL."
  how_behaves: "Text input with URL validation."
  interactions: "Paste/type URLs."
  information: "URL list draft."
  shell_area: main

- slug: file_picker
  name: "File picker"
  when_used: "Ingest via file dialog."
  how_behaves: "Button opens native file picker."
  interactions: "Click → select files."
  information: "Selected file list."
  shell_area: main

- slug: raw_text_input
  name: "Raw text input"
  when_used: "Paste raw text snippets."
  how_behaves: "Textarea with optional title."
  interactions: "Paste/type, name the snippet."
  information: "Text snippet draft."
  shell_area: main

- slug: import_status_list
  name: "Import status list"
  when_used: "After any ingest started."
  how_behaves: "Live status per source."
  interactions: "Click row for details."
  information: "Per-source state (pending, in-progress, ready, error)."
  shell_area: main

# Dashboard
- slug: dashboard_nav_bar
  name: "Dashboard nav bar"
  when_used: "Top of dashboard."
  how_behaves: "Primary nav (Inbox / Accounts / Data Sources / Settings)."
  interactions: "Click to navigate."
  information: "Active route highlight."
  shell_area: header

- slug: dashboard_kpi_grid
  name: "Dashboard KPI grid"
  when_used: "Dashboard top region."
  how_behaves: "Tile grid of key metrics."
  interactions: "Click tile to drill in."
  information: "Open / resolved / waiting counts."
  shell_area: main

- slug: dashboard_ticket_preview
  name: "Dashboard ticket preview"
  when_used: "Below KPIs."
  how_behaves: "Recent / hot ticket cards."
  interactions: "Click card → ticket detail."
  information: "Ticket subject, customer, status."
  shell_area: main

- slug: dashboard_resume_banner
  name: "Dashboard resume banner"
  when_used: "Only when setup is incomplete."
  how_behaves: "Persistent banner; 'Finish setting up Pepper'."
  interactions: "Click → opens Settings to remaining step."
  information: "Which step is incomplete."
  shell_area: header
```

## 7. `screen_sections` (26 link rows)

Position is dense within each screen.

```yaml
# signup_main
- screen_slug: signup_main, section_slug: signup_form,                 position: 1, shell_area: main
- screen_slug: signup_main, section_slug: sso_options,                 position: 2, shell_area: main

# verify_email_main
- screen_slug: verify_email_main, section_slug: verify_status_card,    position: 1, shell_area: main
- screen_slug: verify_email_main, section_slug: resend_section,        position: 2, shell_area: main

# onboarding_welcome
- screen_slug: onboarding_welcome, section_slug: welcome_hero,         position: 1, shell_area: main
- screen_slug: onboarding_welcome, section_slug: continue_cta,         position: 2, shell_area: main

# onboarding_account
- screen_slug: onboarding_account, section_slug: profile_form,         position: 1, shell_area: main
- screen_slug: onboarding_account, section_slug: avatar_uploader,      position: 2, shell_area: main
- screen_slug: onboarding_account, section_slug: wizard_nav_bar,       position: 3, shell_area: main

# onboarding_workspace
- screen_slug: onboarding_workspace, section_slug: workspace_form,          position: 1, shell_area: main
- screen_slug: onboarding_workspace, section_slug: subdomain_check_indicator, position: 2, shell_area: main
- screen_slug: onboarding_workspace, section_slug: teammate_invite_chips,   position: 3, shell_area: main
- screen_slug: onboarding_workspace, section_slug: wizard_nav_bar,          position: 4, shell_area: main

# onboarding_integrations
- screen_slug: onboarding_integrations, section_slug: providers_list,       position: 1, shell_area: sidebar_left
- screen_slug: onboarding_integrations, section_slug: provider_setup_rail,  position: 2, shell_area: sidebar_right
- screen_slug: onboarding_integrations, section_slug: wizard_nav_bar,       position: 3, shell_area: main

# onboarding_files
- screen_slug: onboarding_files, section_slug: drag_drop_zone,         position: 1, shell_area: main
- screen_slug: onboarding_files, section_slug: url_paste_input,        position: 2, shell_area: main
- screen_slug: onboarding_files, section_slug: file_picker,            position: 3, shell_area: main
- screen_slug: onboarding_files, section_slug: raw_text_input,         position: 4, shell_area: main
- screen_slug: onboarding_files, section_slug: import_status_list,     position: 5, shell_area: main
- screen_slug: onboarding_files, section_slug: wizard_nav_bar,         position: 6, shell_area: main

# dashboard_main
- screen_slug: dashboard_main, section_slug: dashboard_nav_bar,        position: 1, shell_area: header
- screen_slug: dashboard_main, section_slug: dashboard_resume_banner,  position: 2, shell_area: header
- screen_slug: dashboard_main, section_slug: dashboard_kpi_grid,       position: 3, shell_area: main
- screen_slug: dashboard_main, section_slug: dashboard_ticket_preview, position: 4, shell_area: main
```

## 8. `components` (31)

Two tiers — atomic primitives (mostly already in `frontend/src/components/ui/`) and Pepper composites (mostly new code). Status `draft` on all; component_path TBD until React side exists.

### 8a. Atomic primitives (already shipped in shadcn folder)

```yaml
- slug: button
  name: "Button"
  category: action
  when_used: "Any user-triggered action."
  how_behaves: "Solid / outline / ghost / destructive variants; sizes xs..xl."
  interactions: "Click; Enter/Space activates; focus ring on tab."
  information: "Label, optional leading/trailing icon, optional loading spinner."
  component_path: frontend/src/components/ui/button.tsx
  tags: [shadcn, primitive]

- slug: input
  name: "Input"
  category: form
  when_used: "Single-line text capture."
  how_behaves: "Text input with focus ring; supports prefix/suffix slots."
  interactions: "Type; tab focus; clear via clear-button slot."
  information: "Value, placeholder, optional error message."
  component_path: frontend/src/components/ui/input.tsx
  tags: [shadcn, primitive]

- slug: textarea
  name: "Textarea"
  category: form
  when_used: "Multi-line text capture."
  how_behaves: "Resizable textarea with autosize option."
  interactions: "Type; resize handle."
  information: "Value, placeholder, character counter (optional)."
  component_path: frontend/src/components/ui/textarea.tsx
  tags: [shadcn, primitive]

- slug: card
  name: "Card"
  category: layout
  when_used: "Bounded content container with elevation."
  how_behaves: "Background, border, radius, shadow; supports header/body/footer slots."
  interactions: "Click-through when wrapped in a link."
  information: "Whatever children supply."
  component_path: frontend/src/components/ui/card.tsx
  tags: [shadcn, primitive]

- slug: badge
  name: "Badge"
  category: feedback
  when_used: "Compact status / count indicator."
  how_behaves: "Pill-shaped; semantic color variants (success/warning/danger/info/neutral)."
  interactions: "None primary; sometimes acts as a button."
  information: "Short label or count."
  component_path: frontend/src/components/ui/badge.tsx
  tags: [shadcn, primitive]

- slug: avatar
  name: "Avatar"
  category: data_display
  when_used: "Represent a user or workspace."
  how_behaves: "Square or circle; falls back to initials on image error."
  interactions: "None primary."
  information: "Image URL, fallback initials, size."
  component_path: frontend/src/components/ui/avatar.tsx
  tags: [shadcn, primitive]

- slug: checkbox
  name: "Checkbox"
  category: form
  when_used: "Boolean opt-in."
  how_behaves: "Three states: unchecked / checked / indeterminate."
  interactions: "Click; Space toggles."
  information: "Checked state, optional label."
  component_path: frontend/src/components/ui/checkbox.tsx
  tags: [shadcn, primitive]

- slug: tooltip
  name: "Tooltip"
  category: overlay
  when_used: "Reveal extra info on hover/focus."
  how_behaves: "Portal-positioned; supports placements; delayed open."
  interactions: "Hover or focus on trigger."
  information: "Short text payload."
  component_path: frontend/src/components/ui/tooltip.tsx
  tags: [shadcn, primitive]

- slug: separator
  name: "Separator"
  category: layout
  when_used: "Visual divider between regions or items."
  how_behaves: "Horizontal or vertical line."
  interactions: "None."
  information: "None."
  component_path: frontend/src/components/ui/separator.tsx
  tags: [shadcn, primitive]
```

### 8b. New atomic primitives (need to be authored)

```yaml
- slug: progress_bar
  name: "Progress bar"
  category: feedback
  when_used: "Determinate progress (upload, import)."
  how_behaves: "Horizontal bar fills 0–100%; semantic color variants for success/error."
  interactions: "None primary."
  information: "Current value, max, optional label."
  component_path: frontend/src/components/ui/progress.tsx
  tags: [primitive, new]

- slug: spinner
  name: "Spinner"
  category: feedback
  when_used: "Indeterminate loading inline or full-region."
  how_behaves: "Rotating ring; sized xs..xl."
  interactions: "None."
  information: "Optional aria-label."
  component_path: frontend/src/components/ui/spinner.tsx
  tags: [primitive, new]

- slug: link
  name: "Link"
  category: navigation
  when_used: "Inline navigation or external href."
  how_behaves: "Underline-on-hover; visited/active variants; external icon when href is offsite."
  interactions: "Click; Enter activates."
  information: "Href, label, optional external flag."
  component_path: frontend/src/components/ui/link.tsx
  tags: [primitive, new]

- slug: chip_input
  name: "Chip input"
  category: form
  when_used: "Multi-value text entry where each value renders as a removable chip."
  how_behaves: "Comma/Enter splits chips; backspace removes last chip; paste batch-parses."
  interactions: "Type, paste, comma-separate, click ✕ to remove."
  information: "Array of validated values + draft text."
  component_path: frontend/src/components/ui/chip-input.tsx
  tags: [primitive, new]
```

### 8c. Pepper composites (all new; will reference primitives above)

```yaml
- slug: signup_credentials_form
  name: "Signup credentials form"
  category: form
  when_used: "Top of /signup main."
  how_behaves: "Email + password fields with inline validation; submit button at bottom."
  interactions: "Tab through fields; submit on Enter or button click."
  information: "Email, password, validation errors."
  tags: [pepper, composite]
  # composed of: input (email), input (password), button (submit)

- slug: sso_button_group
  name: "SSO button group"
  category: navigation
  when_used: "Below the credentials form on /signup."
  how_behaves: "Vertical stack of provider buttons (Google, Microsoft, GitHub, …)."
  interactions: "Click a provider → OAuth popup."
  information: "Provider list (label + icon)."
  tags: [pepper, composite]
  # composed of: button × N

- slug: verification_status_card
  name: "Verification status card"
  category: feedback
  when_used: "Center of /verify-email."
  how_behaves: "Static card showing 'Check your inbox' + pending email + cooldown timer."
  interactions: "None primary."
  information: "Pending email, cooldown remaining."
  tags: [pepper, composite]
  # composed of: card, badge

- slug: resend_button
  name: "Resend button"
  category: action
  when_used: "Below the verification card."
  how_behaves: "Button disabled until cooldown expires; shows remaining seconds."
  interactions: "Click to resend; disabled state shows tooltip with cooldown reason."
  information: "Cooldown remaining."
  tags: [pepper, composite]
  # composed of: button, tooltip

- slug: welcome_hero_block
  name: "Welcome hero block"
  category: typography
  when_used: "Center of onboarding_welcome."
  how_behaves: "Illustration + heading + subtext."
  interactions: "None primary."
  information: "Product overview copy + brand illustration."
  tags: [pepper, composite]
  # composed of: heading + body text + image

- slug: profile_form_block
  name: "Profile form block"
  category: form
  when_used: "Top of onboarding_account."
  how_behaves: "Name, role, optional bio."
  interactions: "Type, validate, blur saves draft."
  information: "User profile draft."
  tags: [pepper, composite]
  # composed of: input × 3

- slug: avatar_uploader_block
  name: "Avatar uploader block"
  category: form
  when_used: "Beside profile form."
  how_behaves: "Drag/drop or click; shows progress; supports crop dialog."
  interactions: "Drag, click, crop."
  information: "Selected image, upload progress."
  tags: [pepper, composite]
  # composed of: avatar, button, progress_bar, dialog (crop)

- slug: wizard_footer_bar
  name: "Wizard footer bar"
  category: navigation
  when_used: "Bottom of every wizard step after Welcome."
  how_behaves: "Continue (primary), Back (secondary), Skip (tertiary)."
  interactions: "Click to navigate."
  information: "Current step, total steps."
  tags: [pepper, composite]
  # composed of: button × 3, badge (step counter)

- slug: workspace_form_block
  name: "Workspace form block"
  category: form
  when_used: "Top of onboarding_workspace."
  how_behaves: "Workspace name + subdomain field with embedded check pill."
  interactions: "Type, watch the check pill update."
  information: "Workspace draft."
  tags: [pepper, composite]
  # composed of: input × 2

- slug: subdomain_check_pill
  name: "Subdomain availability pill"
  category: feedback
  when_used: "Inline beside subdomain input."
  how_behaves: "Three states: checking (spinner), available (success badge), taken (danger badge)."
  interactions: "None; reacts to debounced input."
  information: "Availability state."
  tags: [pepper, composite]
  # composed of: badge, spinner

- slug: teammate_invites_block
  name: "Teammate invite chips"
  category: form
  when_used: "Below workspace form."
  how_behaves: "Email chip input with batch parse."
  interactions: "Type, paste, comma-separate, remove."
  information: "Invitee draft list."
  tags: [pepper, composite]
  # composed of: chip_input

- slug: providers_list_block
  name: "Providers list"
  category: data_display
  when_used: "Left rail of onboarding_integrations."
  how_behaves: "Vertical list with provider icon + name + health pill."
  interactions: "Click to select; arrow keys to navigate."
  information: "Provider catalogue + connection state."
  tags: [pepper, composite]
  # composed of: card (item), badge (health), avatar (provider icon)

- slug: provider_setup_rail_block
  name: "Provider setup rail"
  category: layout
  when_used: "Right rail of onboarding_integrations."
  how_behaves: "Renders one of three child sections depending on provider type."
  interactions: "Depends on child."
  information: "Provider type discriminator, auth state, config state."
  tags: [pepper, composite]
  # composed of: oauth_connect_block | creds_form_block | post_connect_config_block

- slug: oauth_connect_block
  name: "OAuth connect block"
  category: action
  when_used: "Inside the rail when provider type is OAuth."
  how_behaves: "Connect button → opens popup → resolves to success or error state."
  interactions: "Click Connect; complete in popup."
  information: "OAuth state (idle/pending/connected/error)."
  tags: [pepper, composite]
  # composed of: button, spinner, badge

- slug: creds_form_block
  name: "Credentials inline form"
  category: form
  when_used: "Inside the rail when provider type is non-OAuth (IMAP, SMTP, etc.)."
  how_behaves: "Field-per-credential, plus Connect button at the bottom."
  interactions: "Fill, click Connect."
  information: "Credentials draft."
  tags: [pepper, composite]
  # composed of: input × N, button

- slug: post_connect_config_block
  name: "Post-connect config"
  category: form
  when_used: "Inside the rail after the connect step succeeds."
  how_behaves: "Sync prefs, scope mapping checkboxes, save button."
  interactions: "Configure, save."
  information: "Per-integration config draft."
  tags: [pepper, composite]
  # composed of: checkbox × N, button

- slug: drag_drop_zone_block
  name: "Drag-drop zone"
  category: form
  when_used: "Top of onboarding_files."
  how_behaves: "Bordered drop area; highlights on drag-over."
  interactions: "Drag files in; click to open picker."
  information: "Drop hint copy."
  tags: [pepper, composite]
  # composed of: card (custom border-dashed), button (fallback)

- slug: url_paste_block
  name: "URL paste list"
  category: form
  when_used: "Middle of onboarding_files."
  how_behaves: "Textarea-style input that batches URLs on Enter."
  interactions: "Paste/type URLs; remove via chip ✕."
  information: "URL list draft."
  tags: [pepper, composite]
  # composed of: chip_input

- slug: file_picker_button
  name: "File picker button"
  category: action
  when_used: "Beside the drag-drop zone for keyboard-driven users."
  how_behaves: "Opens native file picker; shows count of selected files."
  interactions: "Click to open picker."
  information: "Selected file count."
  tags: [pepper, composite]
  # composed of: button, badge

- slug: raw_text_snippet_block
  name: "Raw text snippet block"
  category: form
  when_used: "Bottom of onboarding_files."
  how_behaves: "Optional title + textarea; saves as a snippet on blur."
  interactions: "Paste/type, name the snippet."
  information: "Text snippet draft."
  tags: [pepper, composite]
  # composed of: input (title), textarea

- slug: import_status_row
  name: "Import status row"
  category: data_display
  when_used: "Inside import_status_list — one per source."
  how_behaves: "Source name + state badge + progress bar (when in-progress)."
  interactions: "Click row → details popover."
  information: "Source name, state, progress %."
  tags: [pepper, composite]
  # composed of: card, badge, progress_bar, popover

- slug: dashboard_primary_nav
  name: "Dashboard primary nav"
  category: navigation
  when_used: "Top of dashboard_main."
  how_behaves: "Horizontal nav (Inbox / Accounts / Data Sources / Settings)."
  interactions: "Click to navigate."
  information: "Active route highlight."
  tags: [pepper, composite]
  # composed of: link × 4, separator

- slug: kpi_tile
  name: "KPI tile"
  category: data_display
  when_used: "Inside dashboard_kpi_grid."
  how_behaves: "Card with label + big number + trend indicator."
  interactions: "Click to drill in."
  information: "Metric label, value, trend."
  tags: [pepper, composite]
  # composed of: card, badge (trend)

- slug: ticket_preview_card
  name: "Ticket preview card"
  category: data_display
  when_used: "Inside dashboard_ticket_preview."
  how_behaves: "Card with subject, customer, status badge."
  interactions: "Click → /tickets/:id."
  information: "Subject, customer, status."
  tags: [pepper, composite]
  # composed of: card, badge, avatar

- slug: resume_banner_block
  name: "Resume banner"
  category: feedback
  when_used: "Top of dashboard_main when setup_complete=false."
  how_behaves: "Persistent banner with CTA → Settings."
  interactions: "Click CTA, or dismiss × (banner re-appears on next reload)."
  information: "Remaining step, dismiss state."
  tags: [pepper, composite]
  # composed of: card, button, link
```

## 9. `section_components` (component-in-section wiring, terse)

Position is dense within each parent section. Listing only non-obvious ones; the full per-section composition is documented inline in §8c's comment lines (`# composed of: …`). The seed runner will materialize one row per `composed of:` entry, in declaration order.

```yaml
# Worked example for one section:
- section_slug: signup_form
  component_slug: signup_credentials_form
  position: 1
  slot_name: main
# (Note: in this seed every section that maps to a single composite has exactly one
#  section_components row. Sections that map to multiple components — wizard footer,
#  KPI grid — get one row per child; positions are 1..N.)
```

> **TODO for the seeding script:** expand the `# composed of:` comments in §8c into explicit `add_section_component` calls during the actual seed run.

## 10. `action_sequences` + `sequence_steps` — happy path

Belongs to the **child** flow `onboarding_happy_path`, not the parent. The parent flow's journey is derived (v2.3 rule).

### 10a. `action_sequences`

```yaml
- slug: onboarding_happy_path_sequence
  name: "Onboarding — happy path sequence"
  description: "Canonical 11-step spine: signup → verify → wizard × 5 → dashboard."
  starts_on_kind: section
  starts_on_slug: signup_form
  ends_on_kind: section
  ends_on_slug: dashboard_kpi_grid
  user_goal: "Bring a new admin from /signup to a fully-set-up /dashboard with at least one integration and one knowledge source."
  when_used: "Once per admin's first session. Re-triggered by the Resume banner only if a previous attempt was abandoned."
  preconditions: "Unauthenticated; no existing workspace."
  expected_outcome: "Workspace created, profile filled, one integration connected, one source ingested, admin lands on /dashboard."
  emits_signals: []          # no learning signals on the happy path; signals fire in the failure-path child flows
  feature_area: support      # legacy; flagged for v2.4 cleanup per schema_v2.md open items
  status: draft
  version: 1
  created_by: seed-agent
```

### 10b. `sequence_steps` (11 steps, linear primary branch)

Tree shape: flat (no `parent_step_id` fan-outs; this is the happy path). Every step has `branch_label=NULL` (primary).

```yaml
- step_ref: s_signup_submit
  position: 1
  action_slug: submit_signup           # TODO: create action
  on_kind: section
  on_slug: signup_form
  precondition_state: signup_form.default
  postcondition_state: signup_form.submitted
  notes: "Admin submits email+password. App creates a pending user, redirects to /verify-email."

- step_ref: s_verify_open
  position: 2
  action_slug: open_verification_link  # TODO: create action
  on_kind: section
  on_slug: verify_status_card
  precondition_state: verify_status_card.pending
  postcondition_state: verify_status_card.verified
  notes: "Admin clicks the magic link in their inbox. Page auto-advances to /onboarding."

- step_ref: s_welcome_continue
  position: 3
  action_slug: click_continue
  on_kind: section
  on_slug: continue_cta
  precondition_state: continue_cta.default
  postcondition_state: continue_cta.activated
  notes: "Admin clicks Continue on the Welcome screen."

- step_ref: s_account_continue
  position: 4
  action_slug: click_continue
  on_kind: section
  on_slug: wizard_nav_bar
  precondition_state: wizard_nav_bar.step2_filled
  postcondition_state: wizard_nav_bar.step3
  notes: "Admin fills profile (name, role, optional avatar) and clicks Continue."

- step_ref: s_workspace_continue
  position: 5
  action_slug: click_continue
  on_kind: section
  on_slug: wizard_nav_bar
  precondition_state: wizard_nav_bar.step3_filled
  postcondition_state: wizard_nav_bar.step4
  notes: "Admin sets workspace name + subdomain (passing availability check)."

- step_ref: s_select_provider
  position: 6
  action_slug: select_provider          # TODO: create action
  on_kind: section
  on_slug: providers_list
  precondition_state: providers_list.default
  postcondition_state: providers_list.provider_selected
  notes: "Admin selects an OAuth provider (e.g. Gmail) from the providers list."

- step_ref: s_oauth_complete
  position: 7
  action_slug: complete_oauth           # TODO: create action
  on_kind: section
  on_slug: oauth_flow_block
  precondition_state: oauth_flow_block.idle
  postcondition_state: oauth_flow_block.connected
  notes: "Admin clicks Connect, completes OAuth popup, rail switches to post_connect_config."

- step_ref: s_post_connect_save
  position: 8
  action_slug: save_provider_config     # TODO: create action
  on_kind: section
  on_slug: post_connect_config
  precondition_state: post_connect_config.default
  postcondition_state: post_connect_config.saved
  notes: "Admin accepts default sync settings and clicks Save."

- step_ref: s_integrations_continue
  position: 9
  action_slug: click_continue
  on_kind: section
  on_slug: wizard_nav_bar
  precondition_state: wizard_nav_bar.step4_filled
  postcondition_state: wizard_nav_bar.step5
  notes: "Wizard advances to Files."

- step_ref: s_ingest_one_source
  position: 10
  action_slug: ingest_source            # TODO: create action
  on_kind: section
  on_slug: drag_drop_zone
  precondition_state: drag_drop_zone.default
  postcondition_state: import_status_list.first_source_ready
  notes: "Admin drops one PDF (or pastes one URL, or pastes one text snippet). Import shows ready."

- step_ref: s_finish
  position: 11
  action_slug: click_finish             # TODO: create action
  on_kind: section
  on_slug: wizard_nav_bar
  precondition_state: wizard_nav_bar.step5_filled
  postcondition_state: dashboard_main.loaded
  notes: "Admin clicks Finish. Wizard tears down, /dashboard loads, no resume banner (setup_complete=true)."
```

## 11. Dependencies that the seeder must satisfy before insert

### 11a. `actions` (12; none exist yet)

| slug | kind | event_name | notes |
|---|---|---|---|
| `submit_signup` | submit | `signup.submitted` | Carries `{email, password_hash}` |
| `open_verification_link` | navigate | `email.verified` | Carries `{token}` |
| `click_continue` | click | `wizard.advanced` | Reused on every wizard step |
| `click_back` | click | `wizard.reversed` | Not used in happy path but action must exist for reuse |
| `click_skip` | click | `wizard.skipped` | Not used in happy path |
| `select_provider` | click | `integration.provider_selected` | Carries `{provider_slug}` |
| `complete_oauth` | click | `integration.oauth_succeeded` | Carries `{provider_slug, scopes}` |
| `save_provider_config` | submit | `integration.config_saved` | Carries `{provider_slug, config}` |
| `ingest_source` | submit | `ingest.source_added` | Carries `{source_kind, source_uri}` |
| `click_finish` | click | `onboarding.finished` | Terminal step |
| `click_resend` | click | `email.resend_requested` | Used by failure-path child flows |
| `submit_sso` | submit | `signup.sso_started` | Reserved for SSO branch |

All 12 need `owner_kind` + `owner_id` set to the parent block. For this seed, every action's owner is the **section** it lives on (consistent granularity).

> **MCP gap:** there is no `create_action` MCP writer. These must be inserted via SQL or a small script. See §13 open Q.

### 11b. `block_states` (14; none exist yet)

```yaml
- owner_kind: section, owner_slug: signup_form,        name: default, is_default: true
- owner_kind: section, owner_slug: signup_form,        name: submitted
- owner_kind: section, owner_slug: verify_status_card, name: pending, is_default: true
- owner_kind: section, owner_slug: verify_status_card, name: verified
- owner_kind: section, owner_slug: continue_cta,       name: default, is_default: true
- owner_kind: section, owner_slug: continue_cta,       name: activated
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step2_filled
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step3
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step3_filled
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step4
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step4_filled
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step5
- owner_kind: section, owner_slug: wizard_nav_bar,     name: step5_filled
- owner_kind: section, owner_slug: providers_list,     name: default, is_default: true
- owner_kind: section, owner_slug: providers_list,     name: provider_selected
- owner_kind: section, owner_slug: oauth_flow_block,   name: idle, is_default: true
- owner_kind: section, owner_slug: oauth_flow_block,   name: connected
- owner_kind: section, owner_slug: post_connect_config, name: default, is_default: true
- owner_kind: section, owner_slug: post_connect_config, name: saved
- owner_kind: section, owner_slug: drag_drop_zone,     name: default, is_default: true
- owner_kind: section, owner_slug: import_status_list, name: first_source_ready
- owner_kind: screen,  owner_slug: dashboard_main,     name: loaded, is_default: true
```

> **MCP gap:** there is no `create_block_state` MCP writer. Same handling as actions.

### 11c. Prototypes — **none in this pass.** All `canonical_prototype_id` columns stay `NULL`. Capture pipeline will backfill once React components are built and screenshotted.

## 12. `design_tokens` (32)

Color values are placeholders (Tailwind defaults). Pepper's actual brand palette should override these; this seed just gets the names in.

```yaml
# color (12)
- family: color, name: primary,        value: { hex: "#4F46E5" }, usage_notes: "Primary CTA, focus rings, active nav. Indigo-600."
- family: color, name: primary-hover,  value: { hex: "#4338CA" }, usage_notes: "Hover state of primary."
- family: color, name: primary-fg,     value: { hex: "#FFFFFF" }, usage_notes: "Foreground on primary backgrounds."
- family: color, name: secondary,      value: { hex: "#E0E7FF" }, usage_notes: "Secondary buttons / chips."
- family: color, name: success,        value: { hex: "#16A34A" }, usage_notes: "Success badges, healthy integrations."
- family: color, name: warning,        value: { hex: "#F59E0B" }, usage_notes: "Caution badges, cooldown timers."
- family: color, name: danger,         value: { hex: "#DC2626" }, usage_notes: "Error states, destructive actions."
- family: color, name: info,           value: { hex: "#0284C7" }, usage_notes: "Informational banners, neutral hints."
- family: color, name: neutral-50,     value: { hex: "#F9FAFB" }, usage_notes: "Page background light theme."
- family: color, name: neutral-200,    value: { hex: "#E5E7EB" }, usage_notes: "Borders, dividers."
- family: color, name: neutral-700,    value: { hex: "#374151" }, usage_notes: "Body text light theme."
- family: color, name: neutral-900,    value: { hex: "#111827" }, usage_notes: "Headings light theme."

# typography (6)
- family: typography, name: heading-xl, value: { family: "Inter", weight: 700, size_px: 32, line_height: 1.2 },  usage_notes: "Hero on welcome screen only."
- family: typography, name: heading-lg, value: { family: "Inter", weight: 700, size_px: 24, line_height: 1.25 }, usage_notes: "Page titles, modal titles."
- family: typography, name: heading-md, value: { family: "Inter", weight: 600, size_px: 20, line_height: 1.3 },  usage_notes: "Card titles, section titles."
- family: typography, name: body-md,    value: { family: "Inter", weight: 400, size_px: 14, line_height: 1.5 },  usage_notes: "Default body."
- family: typography, name: body-sm,    value: { family: "Inter", weight: 400, size_px: 12, line_height: 1.5 },  usage_notes: "Helper text, captions."
- family: typography, name: code-md,    value: { family: "JetBrains Mono", weight: 400, size_px: 13, line_height: 1.5 }, usage_notes: "Inline code, subdomain preview."

# spacing (6)
- family: spacing, name: space-1,  value: { px: 4,  rem: 0.25 }, usage_notes: "Tight gap between adjacent inline elements."
- family: spacing, name: space-2,  value: { px: 8,  rem: 0.5  }, usage_notes: "Default gap inside dense rows."
- family: spacing, name: space-3,  value: { px: 12, rem: 0.75 }, usage_notes: "Form-field internal padding y-axis."
- family: spacing, name: space-4,  value: { px: 16, rem: 1.0  }, usage_notes: "Default gap between sibling sections."
- family: spacing, name: space-6,  value: { px: 24, rem: 1.5  }, usage_notes: "Section padding."
- family: spacing, name: space-8,  value: { px: 32, rem: 2.0  }, usage_notes: "Page padding and large vertical rhythm."

# radius (4)
- family: radius, name: sm,   value: { px: 4 },  usage_notes: "Badges, chips."
- family: radius, name: md,   value: { px: 8 },  usage_notes: "Inputs, buttons."
- family: radius, name: lg,   value: { px: 12 }, usage_notes: "Cards, KPI tiles."
- family: radius, name: full, value: { px: 9999 }, usage_notes: "Avatars, pills."

# shadow (2)
- family: shadow, name: sm, value: { x: 0, y: 1, blur: 2,  spread: 0, color: "#0000001A", inset: false }, usage_notes: "Cards at rest."
- family: shadow, name: md, value: { x: 0, y: 4, blur: 12, spread: 0, color: "#00000026", inset: false }, usage_notes: "Popovers, dropdowns, hovered cards."

# motion (2)
- family: motion, name: fast, value: { duration_ms: 150, easing: "ease-out" },                 usage_notes: "Hover/focus transitions."
- family: motion, name: base, value: { duration_ms: 200, easing: "cubic-bezier(0.4,0,0.2,1)" }, usage_notes: "Default for everything else."
```

## 13. Open questions / modeling decisions

1. **`(page_id, position_in_screen)` unique index on `/onboarding`.** All 5 wizard sub-screens fill `main`. We need to either drop the index globally, convert it to a partial index `WHERE position_in_screen <> 'main'`, or model wizard steps as **states of one screen** instead of 5 screens. The parent mapping doc accepts the 5-screen model; this seed follows it. **Recommend:** convert to partial index, allowing multiple `main` screens on `/onboarding` only when governed by `action_sequences`. *(Schema patch — needs a new migration.)*

2. **MCP write gaps.** Of the rows in this seed, MCP can author flows / pages / screens / sections / components / tokens / sequences / sequence_steps and the four link tables. **It cannot author** `flow_flows`, `actions`, `block_states`, `prototypes`. For this seed campaign, write a one-off SQL script that runs after the MCP writes to fill those four tables. Once the campaign is finished, propose adding MCP writers for at least `flow_flows` and `block_states` (the two that block scaling to the other 21 child flows).

3. **`add_sequence_step` accepts UUIDs, not slugs, for `on_id`.** The seeder must do MCP creates in this order: (a) create all sections, (b) read back their UUIDs from `get_section(slug)`, (c) then call `add_sequence_step` with the resolved UUIDs. Same goes for `action_id`.

4. **Component granularity for `on_kind`.** This seed uses **section-level** granularity for every step. The agent_guide.md leaves it open ("button-level or section-level — recommend section-level"). Consistent here. Revisit if a future child flow needs button-level resolution (e.g. distinguishing Edit vs. Discard clicks on a 4-button fan-out — Flow 4 will need this).

5. **`feature_area` on `action_sequences`.** Still required; schema flagged it for removal in v2.4. Used `support` here, mirroring the parent mapping doc.

6. **Token brand values are placeholders.** Pepper hasn't shipped a brand palette in this repo yet. Once it does, update the value JSON. The token *names* are the contract; the *values* are wallpaper.

## 14. Validation checklist

Before running the seed, confirm each:

- [ ] All `NOT NULL` columns on each table are filled in §1–§12 (cross-checked against schema_v2.md).
- [ ] Every sequence step has non-null `on_kind` + `on_slug`/`on_id`.
- [ ] Tree shape: only one root sequence step (position 1, no parent); other 10 are siblings with `parent_step_id = null` (linear primary path).
- [ ] Branch labels: all 11 steps use `null` (primary) since this is the happy path.
- [ ] Every referenced UUID either resolves at MCP-call time (via `get_*(slug)` lookup) or is flagged TODO in §11.
- [ ] `emits_signals: []` on the sequence row matches the absence of any per-step `emits_signal`.
- [ ] No `status: approved` anywhere. Everything stays `draft`.
- [ ] `flow_flows` row in §3 is flagged as needing SQL execution (no MCP writer).

## 15. Files touched / referenced

- `flows_schema_mapping_pepper.md` (v2.3) — parent doc; this file extends one child of its parent flow.
- `schema_v2.md` (v2.3) — schema reference; §6 (flows), §15 (action_sequences), §16 (sequence_steps), §14 (token families).
- `MCP_CLIENT_SETUP.md` — write tool surface; §"Creating blocks".
- `agent_guide.md` — retrieval conventions; "Polymorphic satellites" + "Status workflow".
- `migrations/003_drop_flow_surface_add_flow_flows.sql` — adds the `flow_flows` junction (no MCP writer yet).

## 16. Next slices to author after this one

If this slice is accepted, the natural follow-ups (in order of value):

1. **Flow 4 happy path** — `branch_a_send_ai_draft`. Same depth as this file. Will surface ticket-detail composites (KanbanCard, TicketComposer, AIRecommendationsPanel) that don't exist yet.
2. **Skip / failure child flows for Flow 1** — 6 more child flows (skip + 5 failures). These reuse most of the components in this slice but introduce error-state `block_states` and `state_transitions`.
3. **Flow 4 alternate branches** — 11 more child flows (B–L) and 3 failure paths. Many introduce new sections (rail tabs, AI activity, knowledge proposals).
4. **`flow_flows` MCP writer** — small Python addition once it's clear we need it for scale.
