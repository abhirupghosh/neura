# Agent Context Pack (Reference)

Every meaningful HTML page has an agent-readable counterpart. The HTML is for humans; the Markdown + JSON pair is for agents (and search). This document defines the shape of the agent surface.

## The three artifacts

For each page at `docs/path/page.html`, also produce:

```text
docs/path/page.md             # clean Markdown — linear, no progressive disclosure
docs/path/page.context.json   # structured metadata + retrieval hints
```

These are checked in alongside the HTML. They are not generated at build time (yet) — for now, write them by hand. A future build step will generate them from a single canonical source.

## Markdown export rules

The Markdown is a linear, deterministic representation. Agents retrieve it without scraping HTML.

**Required structure:**

```markdown
# <Title>

> <Two-sentence human summary that matches the HTML hero subtitle>

## Metadata

- doc_id: <id>
- type: <type>
- status: <status>
- owner: <owner>
- last_reviewed_at: <date>
- canonical_html: <relative URL to HTML>
- source_commit: <sha>

## Decision required

<For feature specs and ADRs only. Skip for runbooks and PR pages.>

## Related context

- Capability: capability.<id>
- System: system.<id>
- API: api.<id>
- ADR: adr.<id>
- Runbook: runbook.<id>

## <Body sections>

<One section per HTML <section>. Same headings.>
```

**HTML→Markdown parity**: every human-visible fact must export. The mapping:

| HTML component | Markdown equivalent |
|---|---|
| Status badge | `Status: In review` line in metadata |
| Owner card | `Owner: Payments Platform` line in metadata |
| Impact graph | List of typed relationships (one per line) |
| Architecture diagram | Mermaid/PlantUML source in a fenced ` ```mermaid ` block, plus a 1–2 sentence text summary |
| API panel | OpenAPI link plus endpoint signature in code block |
| Expandable appendix (`<details>`) | Normal `## Appendix: <name>` section |
| Timeline | Ordered list with dates |
| Risk matrix | Markdown table |
| Review questions | Markdown checklist (`- [ ]`) |
| Pills | Inline text in metadata block |
| Cards | `### <card title>` followed by the card's content |

**Rule:** if a fact only exists visually in the HTML, the page is invalid. Either move the fact to text or delete the visual.

## Context JSON shape

The JSON is for graph navigation, retrieval scoring, and agent context selection.

```json
{
  "doc_id": "feature.payment-link-expiration-v2",
  "type": "feature_spec",
  "status": "in_review",
  "title": "Payment Link Expiration V2",
  "canonical_url": "/docs/features/payment-link-expiration-v2.html",
  "markdown_url": "/docs/features/payment-link-expiration-v2.md",
  "source_commit": "abc1234",
  "owners": ["payments-platform"],
  "last_reviewed_at": "2026-05-10",
  "review_due_at": "2026-08-10",

  "human_summary": "Adds configurable expiration behavior to Payment Links...",
  "machine_summary": "Adds optional expires_at and expiration_policy to checkout link creation; affects renewal and invalid-link UX.",

  "related_docs": {
    "implements": ["capability.link-lifecycle-management"],
    "depends_on": ["api.checkout.create_link", "data_model.payment_link"],
    "governed_by": ["adr.0042.link-expiration-semantics"],
    "verified_by": ["testplan.payment-link-expiration-v2"],
    "operated_by": ["runbook.payment-link-debugging"]
  },

  "systems": ["payment-links", "checkout-api"],
  "capabilities": ["link-lifecycle-management"],
  "apis": ["api.checkout.create_link"],

  "retrieval_hints": [
    "payment link expiration",
    "checkout link invalid state",
    "link renewal flow"
  ],

  "sections": [
    {
      "id": "summary",
      "title": "Summary",
      "summary": "What the feature does in one sentence.",
      "tokens_estimate": 80
    },
    {
      "id": "api-changes",
      "title": "API and data model changes",
      "summary": "Adds optional expires_at and expiration_policy fields to /v1/payment_links.",
      "tokens_estimate": 420
    }
  ]
}
```

### Field contracts

- `doc_id` — must match the frontmatter; globally unique across the docs corpus.
- `type` — one of the values from the frontmatter schema.
- `status` — current status.
- `canonical_url`, `markdown_url` — relative paths the agent should resolve against the docs root.
- `source_commit` — the git SHA at which this snapshot was generated. Allows agents to detect staleness.
- `human_summary` — exactly the same string as the HTML hero subtitle. Two sentences max.
- `machine_summary` — written for retrieval. Use the entity names agents will search for. One sentence.
- `related_docs` — typed edges. Use the vocabulary in `frontmatter.md` ("relationship vocabulary").
- `retrieval_hints` — phrases that should resolve to this doc. Cover synonyms, common error names, and domain language.
- `sections` — one entry per `<h2>` in the body. `summary` is one sentence; `tokens_estimate` is approximate (counted from the section text, not exact).

## Chunk metadata (optional)

For docs likely to be retrieved by section (long feature specs, reference pages), also produce a JSONL file:

```text
docs/path/page.chunks.jsonl
```

Each line is one chunk:

```json
{
  "chunk_id": "feature.payment-link-expiration-v2#api-changes:001",
  "doc_id": "feature.payment-link-expiration-v2",
  "section_id": "api-changes",
  "section_title": "API and data model changes",
  "breadcrumb": ["Feature Spec", "Payment Link Expiration V2", "API changes"],
  "related_entities": ["api.checkout.create_link", "data_model.payment_link"],
  "context_preamble": "This chunk describes API changes for Payment Link Expiration V2.",
  "text": "<chunk body>"
}
```

Chunk size guidance (per Anthropic contextual retrieval and Pinecone chunking research):
- 200–800 tokens per chunk
- Always include the section heading and a one-sentence preamble in the chunk text
- Don't split sentences mid-thought; prefer paragraph boundaries

Skip the chunks file for: PR pages, ADRs, anything under ~1000 words. They retrieve fine as a single doc.

## /llms.txt

The site root has a single `/docs/llms.txt` (when set up — not yet implemented) that gives LLM-friendly background and links. When you add a meaningful new doc, add it to `llms.txt` so agents discover it.

```text
# Neura Documentation

> Engineering docs for the Neura multi-source agent platform.
> Every page exists in HTML (humans) and Markdown (.md suffix on the same URL — agents).

## Runbooks

- [Railway Postgres Cutover](/docs/railway-postgres-cutover.md): Operational steps for swapping production from MySQL to Postgres.
- [Agent E2E Testing](/docs/agent-e2e-testing.md): Frontend smoke harness for UI changes.

## Initiatives

- [Phase 0a Postgres Cutover](/docs/postgres-cutover-changelog.md): The four-PR stack that turned Neura into a dialect-aware MySQL-or-Postgres deployment.
```

## Why this exists

Without this discipline, agents end up scraping HTML or hallucinating. The Markdown surface lets them retrieve the right page deterministically; the JSON lets them navigate by relationship instead of keyword guessing. See `.context/attachments/pasted_text_2026-05-10_02-12-07.txt` (sections 10, 11, 12) for the full design rationale.
