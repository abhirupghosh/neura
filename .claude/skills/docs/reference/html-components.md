# HTML Component Library (Reference)

Every HTML doc page composes from a small set of reusable components. The CSS for all of them lives in `docs/_assets/style.css` — link to it via `<link rel="stylesheet" href="../_assets/style.css">` from `docs/pr/`, `<link rel="stylesheet" href="_assets/style.css">` from the root.

Don't invent new components. If you need something that isn't here, add it to the CSS and document it here.

## Page-level structure

Every page has the same shell:

```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>...</title>
  <link rel="stylesheet" href="../_assets/style.css">
</head>
<body>

<nav class="topbar">
  <div class="inner">
    <a href="../index.html" class="brand">Neura Docs</a>
    <span class="crumbs">
      <span class="sep">›</span><a href="../index.html">Home</a>
      <span class="sep">›</span><a href="index.html">PR Archive</a>
      <span class="sep">›</span> #N
    </span>
  </div>
</nav>

<header class="hero"> ... </header>

<div class="layout no-sidebar">
<main> ... </main>
</div>

<footer> ... </footer>

</body>
</html>
```

Use `<div class="layout">` (with sidebar) for long pages where a sticky table of contents helps navigation. Use `<div class="layout no-sidebar">` for short pages.

## Hero

The first screen. Must answer: *what is this, why does it matter, who owns it, is it current.*

```html
<header class="hero">
  <div class="inner">
    <div style="margin-bottom: 12px;">
      <span class="pill">EYEBROW</span>
      <span class="pill pill-blue">SUB-LABEL</span>
    </div>
    <h1>Page title</h1>
    <p class="subtitle">One-sentence summary of what this is and why it matters.</p>
    <div class="meta">
      <span>Owner: Payments Platform</span>
      <span class="sep">·</span>
      <span>Last reviewed 2026-05-10</span>
    </div>
  </div>
</header>
```

## Pills (badges)

Inline status / type / category labels.

```html
<span class="pill">DEFAULT</span>
<span class="pill pill-blue">BLUE</span>
<span class="pill pill-green">GREEN</span>
<span class="pill pill-amber">AMBER</span>
```

Use cases:
- Page type: `<span class="pill">FEATURE SPEC</span>`
- Status: `<span class="pill pill-blue">IN REVIEW</span>`
- Health: `<span class="pill pill-green">SHIPPED</span>` / `<span class="pill pill-amber">DEPRECATED</span>`

## Status badges (inline)

For verification tables and status columns. Same pill colors but shorter.

```html
<span class="check">PASS</span>
<span class="warn">PENDING</span>
```

## Cards

Containers for grouping related facts. Use one card per concept (one new module, one rewritten subsystem, one config change).

```html
<div class="card">
  <h3>Card title <span class="commit-ref">commit hash · file path</span></h3>
  <ul>
    <li>Fact 1</li>
    <li>Fact 2</li>
  </ul>
</div>
```

## Hub cards (for index pages)

Linkable cards that surface other docs from index pages.

```html
<div class="hub-grid">
  <a class="hub-card" href="path/to/doc.html">
    <span class="label">CATEGORY</span>
    <span class="title">Doc title</span>
    <span class="desc">One-sentence description of what this doc covers.</span>
  </a>
</div>
```

The grid auto-flows: `repeat(auto-fit, minmax(280px, 1fr))`.

## Tables

Standard styling for any table. Use for: PR stacks, verification matrices, comparison tables, file change lists.

```html
<table>
  <thead>
    <tr><th>Column 1</th><th>Column 2</th></tr>
  </thead>
  <tbody>
    <tr><td>...</td><td>...</td></tr>
  </tbody>
</table>
```

## ASCII architecture diagrams

For showing system relationships when a real diagram would be overkill.

```html
<div class="arch">
<pre>     A
     │
     ▼
┌────┴────┐
│ Router  │
└────┬────┘
     ▼
   B / C</pre>
</div>
```

For real diagrams (C4 context, container, sequence), embed an SVG or `<img>` of a Mermaid/PlantUML render. The Markdown export must include the source (Mermaid/PlantUML) so agents can read it as text.

## Callouts

For warnings, notes, and important asides.

```html
<div class="callout">
  <strong>Why this matters:</strong> One-sentence framing of the non-obvious thing.
</div>
```

Use sparingly. Two callouts per page is plenty; six is too many and starts losing signal.

## Stack-nav

Bottom-of-page navigation between related pages (previous in stack, next in stack, or back to index).

```html
<div class="stack-nav">
  <a href="prev.html">
    <span class="label">← PREVIOUS</span>
    <span>Previous page title</span>
  </a>
  <a href="next.html" class="next">
    <span class="label">NEXT →</span>
    <span>Next page title</span>
  </a>
</div>
```

If there's only one direction, omit the other `<a>`. Use `↩ BACK TO` for index links.

## Sidebar table of contents

For long pages (feature specs, reference docs). Sticky on the left.

```html
<div class="layout">
  <aside class="sidebar">
    <h3>Contents</h3>
    <ul>
      <li><a href="#summary">Summary</a></li>
      <li><a href="#decision">Decision required</a>
        <ul>
          <li><a href="#sub-decision">Sub-decision</a></li>
        </ul>
      </li>
    </ul>
  </aside>
  <main> ... </main>
</div>
```

The TOC supports two levels of nesting. Deeper than that, simplify the page.

## Progressive disclosure: `<details>`

For deep-dive content the average reader doesn't need.

```html
<details>
  <summary>Implementation details (click to expand)</summary>
  <p>Long technical content lives here.</p>
</details>
```

Use for:
- Code samples longer than 30 lines
- Failure mode walkthroughs in runbooks
- Appendices in feature specs
- Raw data dumps

Don't use for content that affects the decision being made — that belongs above the fold.

## Code blocks

Preformatted code. The CSS gives `<pre>` a dark background and monospace font.

```html
<pre><code>command --flag value</code></pre>
```

For inline code use `<code>` (light background, no padding-block).

## Reading-mode contract

Every long HTML page should have content for three modes (skim, review, deep dive). Implement by:

- Putting skim content above the fold (hero + summary + status)
- Putting review content in the next two screens (risks, alternatives, rollout)
- Wrapping deep-dive content in `<details>` blocks or appendix sections

If a reader who skims the first screen can't decide whether to read more, the hero failed.

## Accessibility

- Use semantic headings (`h1` once, then `h2`, `h3` in order — don't skip levels).
- Every `<section>` should have `aria-labelledby` pointing to its heading id.
- Every link's text should make sense out of context ("Read the cutover runbook" not "click here").
- Code samples that are critical to comprehension should also appear in prose. Visual-only facts violate the HTML/Markdown parity rule (see `agent-context-pack.md`).
