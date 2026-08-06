# Connector brand marks

Brand logos rendered in the connector-card logo slot (`ConnectorList`).

## Source & licensing

These SVGs are the official brand marks from [simple-icons](https://github.com/simple-icons/simple-icons),
downloaded from the jsDelivr static CDN:

```
https://cdn.jsdelivr.net/npm/simple-icons@latest/icons/<slug>.svg
```

The simple-icons icon files are released under **CC0-1.0** (public domain
dedication). Each underlying brand/trademark remains the property of its
respective owner; the marks are used here only to identify the corresponding
integration.

## Files

| File | simple-icons slug | Connector `iconSlug` | Source |
|---|---|---|---|
| `zendesk.svg` | `zendesk` | `zendesk` | simple-icons (CC0) |
| `salesforce.svg` | `salesforce` | `salesforce` | simple-icons (CC0) |
| `confluence.svg` | `confluence` | `confluence` | simple-icons (CC0) |
| `google-drive.svg` | `googledrive` | `google-drive` | simple-icons (CC0) |
| `freshdesk.svg` | — | `freshdesk` | **interim placeholder** |
| `chargebee.svg` | — | `chargebee` | **interim placeholder** |
| `gmail.svg` | — | `gmail` | generic email envelope (Material Symbols, Apache-2.0) — **NOT** the Gmail trademark |

Each mark is a single solid-black path. It is rendered via `<img>` (never
inlined as `<svg>`, per the repo's img-only SVG rule) and muted with opacity +
a dark-mode invert so it sits in the achromatic chrome language.

## Interim placeholders (Freshdesk, Chargebee)

**Freshdesk** and **Chargebee** have no simple-icons mark (404 across every
published version). Rather than leave their cards logo-less — inconsistent with
the other four — `freshdesk.svg` / `chargebee.svg` are **interim placeholders**:
original geometric-monogram glyphs (the initial **F** / **C** drawn as solid-black
SVG path geometry — rects for the F, concentric arcs for the C; no `<text>`
element, since fonts are banned and text glyphs don't render consistently). They
keep the same 24×24 single-path convention and are sized so their optical weight
sits in the same band as the four real marks at the ~20px render size (bbox
≈ 64–69% of the viewBox, ink coverage ≈ 38–46% vs the real marks' 43–58%), so
none of the six reads heavier.

**When a licensed brand SVG becomes available**, drop it in as `freshdesk.svg` /
`chargebee.svg` (same 24×24 single-path convention) — no code change is needed,
as both slugs are already wired into `LOGO_SLUGS` in `connector-list.tsx`.

## Gmail

Google's Gmail wordmark/envelope is a trademarked, multi-colour mark, so it is
deliberately **not** shipped here. `gmail.svg` is the generic Material Symbols
"email" envelope (Apache-2.0, single solid path, 24×24) — it identifies the
mail connector without reproducing the Gmail brand mark, and sits in the same
achromatic chrome language as the other marks (opacity + dark-mode invert).
`gmail` is wired into `LOGO_SLUGS`; swap in a licensed brand SVG later with no
code change.
