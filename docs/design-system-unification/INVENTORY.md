# Design unification inventory

Pulled into this tree from **neura-frontend** and **neura-website** for the Neura UI refactor (pipelines shell + shared org design language).

**Generated:** 2026-08-06  
**Sources:**

| Repo | Path on machine |
|------|-----------------|
| neura-frontend | `/home/abhirup/repos/abhirupghosh/neura-frontend` |
| neura-website | `/home/abhirup/repos/abhirupghosh/neura-website` |
| neura (this) | `frontend/` |

Workflow script (inventory fan-out): `.grok/workflows/design-unification-inventory.rhai`  
*(Project workflow folder may need Grok “folder trust” before `/workflow` runs it; inventory below was produced via parallel explore agents + direct copy.)*

---

## What’s stored here

```
docs/design-system-unification/
├── INVENTORY.md                 ← this file
├── from-frontend/
│   ├── DESIGN.md                ← platform design canon
│   ├── docs-design/MOTION.md
│   ├── neura-tokens.css
│   ├── globals.css
│   ├── components.json          ← shadcn base-nova / base-ui
│   ├── ui-components.txt        ← list of ui/*.tsx paths
│   ├── components-dirs.txt
│   └── blocks.txt
├── from-website/
│   ├── tokens.css               ← moodboard triad
│   ├── design_system_reference-tokens.css
│   ├── neuron-grammar.md
│   ├── gallery.css / styles/
│   └── …
└── assets/
    ├── frontend/fonts/ronzino/  ← OFL display face
    ├── frontend/logos/          ← connector marks (not brand mark)
    └── website/
        ├── wordmark/            ← lattice letter glyphs
        ├── symbols/             ← grain, engine, product triad, customers
        ├── assets/              ← frieze strips
        └── pixelboard/          ← 1×1 grid DNA
```

---

## Three design languages (decide deliberately)

| System | Look | Where | Stack |
|--------|------|--------|--------|
| **A. Neura platform (frontend)** | Achromatic greys, one red for danger, indigo **agent-accent** for chat only, dark CTA greys | `docs/design/DESIGN.md`, tokens + `ui/` | Next 16.2, React 19, TW4, **@base-ui**, shadcn **base-nova** |
| **B. Neura product (today)** | Warm clay/ivory, teal secondary, Newsreader + Inter + Geist Mono | `frontend/DESIGN.md`, `globals.css` | Next 16.1, React 19, TW4, **radix-ui**, shadcn **new-york** |
| **C. Marketing site (website)** | Live: paper + **orchid**; lattice/synapse DNA; Ronzino/Geist/Plex | `app/v2.css`, wordmarks, neuron grammar | Bun static site, not app primitives |

Unifying “across the org” means choosing **A vs B for product chrome**, and taking **C only as brand flourishes** (glyphs, grain, wordmark)—not marketing page layout.

---

## Design docs to treat as input

| Doc | Recommendation |
|-----|----------------|
| `from-frontend/DESIGN.md` | **Primary product canon candidate** if Neura adopts platform language |
| `from-frontend/docs-design/MOTION.md` | Motion budgets; adopt with reduced-motion rules |
| `frontend/DESIGN.md` (Neura) | Current Neura locked foundation — keep until explicit rebrand |
| `from-website/neuron-grammar.md` | Brand geometry for empty states / loaders |
| Website `DESIGN_SPEC.md` (still only in website repo under mockup) | Legacy dark+lime — **not** live site; do not treat as product SOT |

---

## Fun assets copied

| Asset | Use in Neura pipelines app |
|-------|----------------------------|
| Ronzino woff2 | Optional display headings if we align type with frontend/site |
| Wordmark lattice letters | Splash / empty / about |
| Synapse-adjacent frieze / engine-union | Decorative only, rare |
| `grain.png` | Optional texture on empty pipeline panel |
| Pixelboard 1×1 | Grid DNA for loaders / stage markers |
| Connector logos | Only if Work shows external systems; not chrome |

**Do not** put customer logos or full marketing engines (neuron canvas, quatrefoil wave) into dashboard chrome.

---

## Component candidates (from frontend)

### P0 — restyle or port for pipelines shell

| Component | Path (frontend) | Notes |
|-----------|-----------------|-------|
| Button, Input, Textarea | `src/components/ui/*` | Forms + toolbar |
| Tabs | `ui/tabs.tsx` | Project chrome tabs |
| Table | `ui/table.tsx` | Work / Errors lists |
| Badge | `ui/badge.tsx` | Stage + severity chips |
| Card | `ui/card.tsx` | Stage detail / control |
| Dialog / Sheet | `ui/*` | Settings, mobile |
| Select / Dropdown | `ui/*` | Filters |
| ScrollArea, Separator, Avatar | `ui/*` | Shell |
| Empty | `ui/empty.tsx` | Empty pipeline / errors |
| Toast (Sonner) | `ui/sonner.tsx` | Missing in Neura |
| Tooltip | `ui/tooltip.tsx` | Dense pipeline |
| popup-surface-class + Icon registry | `ui/` | Recipes |
| Tokens + globals | `neura-tokens.css`, `globals.css` | Foundation if adopting A |

**Risk:** Frontend atoms are **@base-ui** + base-nova; Neura is **radix** + new-york. Drop-in copy will not compile. Prefer **restyle Neura atoms** to match recipes, or commit to base-ui migration.

### P1 — ops density

HeaderBarTabs, PanelHeader, SearchField, Combobox, Skeleton/Spinner, Progress, Alert, DataLoadError, chrome sidebars, dense list-row language (not full tickets block).

### P2 — do not first-wave

Full `blocks/neura-*` (chat ITSM, tickets, connectors, org-admin), WorkOS auth atoms, marketing site HTML.

### Chat

- **Keep Neura** `ChatWorkspace` / stream / storage — already good and durable.  
- Optionally align **visual** patterns only (agent accent, density) from frontend chat block.  
- Do **not** replace Neura chat stack with frontend ITSM chat block.

---

## Neura keep-list

| Keep | Why |
|------|-----|
| Chat stack | Works, stores, SSE |
| PR Companion | Deep PR unit |
| Project multi-repo model | Pipelines attach here |
| shadcn ui/* (restyle) | Already present |
| EmptyState, StatusBadge, SourcePill | Domain-useful |
| Database views patterns | Dense tables later |
| ThemeToggle / providers | App shell |

---

## Stack versions

| | Frontend | Neura |
|--|----------|-------|
| Next | ^16.2.6 | 16.1.6 |
| React | ^19.2.4 | 19.2.3 |
| Tailwind | 4 | 4 |
| Primitives | **@base-ui/react** | **radix-ui** |
| shadcn style | base-nova | new-york |
| Icons | lucide | lucide |
| PM | bun | bun |

---

## Recommended import order (implementation)

1. **Decide brand axis** (platform greyscale vs Neura clay vs hybrid).  
2. **Tokens + type + motion recipes** (without swapping primitive runtime).  
3. **Restyle P0 atoms** in Neura `ui/` to match chosen canon.  
4. **Tabbed project shell** (Pipeline / Work / Errors / Chat) using restyled Tabs.  
5. **Pipeline stage strip** (new component; Amazon-style).  
6. Optional: logo/wordmark/grain for empty states.  
7. Later: base-ui migration only if org standardizes on frontend stack.

---

## Open decisions for human

See questions in the agent response (also listed at end of conversation). Key forks: brand, primitive runtime, fonts, scope of asset shipping into `frontend/public` vs docs-only staging.
