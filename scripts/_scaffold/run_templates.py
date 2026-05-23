#!/usr/bin/env python3
"""Phase 1.2 — emit doc templates (per quadrant). These are real templates that
Phase 2 filler agents copy and adapt, not empty stubs."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from gen_stubs import Stub, write_pair  # noqa: E402

ADR_TEMPLATE_BODY = """\
# {{ADR-Number}}. {{Title}}

> **Companion HTML:** [0000-template.html](0000-template.html)
>
> Copy this file to `docs/decisions/NNNN-<slug>.md` (where NNNN is the next
> sequential four-digit number) and replace every placeholder. ADR bodies are
> immutable once `status: accepted` — fix typos only, supersede via a new ADR.

## Context

What forced the decision? Cite the commit / Linear ticket / PR that triggered
it. Name the constraint that ruled out the obvious answer.

## Decision

The decision in one sentence at the top, followed by the structural detail.

- §Decision 1 — first sub-rule
- §Decision 2 — second sub-rule

## Consequences

What changes because of this decision — for the codebase, for ops, for future
ADRs.

- Positive: …
- Negative: …
- Neutral: …

## Alternatives considered

At least two, with why they lost:

1. **Option A** — rejected because …
2. **Option B** — rejected because …

## Implementation outline

- Source paths that change: [`path/to/file.py`][1]
- Migration order if any
- Rollback procedure (or "none — forward fix only")

## Open questions

Unresolved items the ADR explicitly defers to a follow-up.

[1]: ../../path/to/file.py
"""

PROJECT_TEMPLATE_BODY = """\
# 000 — Project Spec Template

> **Companion HTML:** [spec.html](spec.html)
>
> Copy this directory to `docs/projects/NNN-<slug>/` (where NNN is the next
> sequential three-digit number) and replace every placeholder. Numbers do not
> get renumbered once assigned.

## Problem

What hurts today, who feels the pain, what the cost of inaction is.

## Goal

One sentence describing the state of the world after this project ships.

## Non-goals

What is explicitly out of scope.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| API | … | … |
| Backend | … | … |
| Frontend | … | … |
| Data | … | … |
| Ops | … | … |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | … |
| Tenant isolation | … |
| Observability | … |
| Reversibility | … |

## Tests / verification

| Gate | How |
|---|---|
| Unit | `uv run pytest tests/…` |
| Integration | … |
| E2E | … |

## Exit criteria

A bulleted list of conditions that mean "shipped".

- [ ] …
- [ ] …

## Open questions

Things this spec defers to in-flight decision-making.

## References

- ADRs: [decisions/NNNN](../../decisions/NNNN-…)
- Architecture: [architecture/…](../../architecture/…)
"""

RUNBOOK_TEMPLATE_BODY = """\
# Runbook — {{Title}}

> **Companion HTML:** [_template.html](_template.html)
>
> Copy this to `docs/runbooks/<slug>.md` (or `docs/runbooks/<area>/<slug>.md`)
> and replace every placeholder. Steps must be numbered and individually
> verifiable. Every step states the expected observation.

## Scope

Which surface this runbook covers and when an operator should reach for it.

## Alert / signal

The signal that triggers running this runbook — alert name, on-call page,
log query, dashboard URL.

## Severity

`P0 | P1 | P2 | P3` and what each level means in this context.

## Cause (per flavor)

If the same symptom has multiple distinct root causes, classify them up front
and route to the relevant recovery branch. Otherwise this is one prose
paragraph.

## Recovery

Numbered steps. Each step states (a) the command, (b) what to expect, (c)
what to do if the observation differs.

1. **Step name.** `uv run …` — expect `…`. If `…`, jump to step N.
2. …

## Verification

How to confirm the system is back to nominal after recovery.

## Escalation

Who to page, when to escalate, what context they need.

## Changelog

Append entries here whenever the runbook is touched. Pure prose, separate
from the frontmatter `changelog` array.

- YYYY-MM-DD — author — change
"""

ARCH_TEMPLATE_BODY = """\
# Architecture — {{Title}}

> **Companion HTML:** [_template.html](_template.html)
>
> Copy this to `docs/architecture/<slug>.md` and fill each section. Architecture
> docs cite implementing source paths in reference-link form and name the
> governing ADR(s).

## TL;DR

One paragraph. The decision in plain prose, the entry source path, the failure
modes that drove the design.

## Components

| Component | Source | Purpose |
|---|---|---|
| `Name` | [`path/to/file.py`][1] | … |
| `Name` | [`path/to/file.py`][2] | … |

## Data flow

```
client -> [component A] -> [component B] -> db
```

Replace with a Mermaid diagram or ASCII flow that mirrors the actual code path.

## Lifecycle

How the system starts, scales, and shuts down. Cite the FastAPI lifespan / DI
container / connection-pool init paths.

## Failure modes

- **Failure 1.** When … happens, the system … . Detected via … . Mitigated by …
- **Failure 2.** …

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `NEURA_…` | `Settings` | … | … |

## Governing decisions

- [ADR-NNNN — Title](../decisions/NNNN-…)

## References

- Source: [`src/neura/…`][3]
- Runbook: [`runbooks/…`](../runbooks/…)

[1]: ../../src/neura/…
[2]: ../../src/neura/…
[3]: ../../src/neura/…
"""

ENCY_TEMPLATE_BODY = """\
# {{Area}} — Glossary

> **Companion HTML:** [_template.html](_template.html)
>
> Encyclopedia files are reference, not narrative. One H2 per concept.
> Definition-list style. Every entry links to implementing source paths.

## TL;DR

The shape of this area in one paragraph. Where the code lives, what governs
its design, the canonical entry point.

## Concept A

What it is. Where it lives ([`src/neura/…/foo.py`][1]). Governing ADR
(per [ADR-NNNN](../decisions/NNNN-…)). Common confusions / aliases.

## Concept B

…

## Failure modes

Common ways code in this area breaks at runtime. One bullet per failure.

## References

- [Architecture overview](../architecture/…)
- [Decisions](../decisions/…)

[1]: ../../src/neura/…
"""

API_TEMPLATE_BODY = """\
# {{Router}} — API Reference

> **Companion HTML:** [_template.html](_template.html)
>
> API reference docs document one router or one cluster of related routes.
> Each route gets method + path + auth posture + source link, followed by
> request/response schemas and a short example.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/…` |
| Source | [`src/neura/server/api_…py`][1] |
| Auth | bearer / session / webhook-hmac |
| Audience | engineer / agent / public |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/…` | bearer | [`function_name`][2] |
| `POST` | `/api/…` | bearer | … |

## Schemas

```python
class FooIn(BaseModel):
    name: str
```

```python
class FooOut(BaseModel):
    id: UUID
    name: str
```

## Example

```bash
curl -X POST https://api.neura.abhirupghosh.com/api/… \\
  -H 'authorization: Bearer …' \\
  -d '{"name": "test"}'
```

## Failure modes

- `401` — bearer missing or invalid
- `403` — bearer present but lacks scope
- `422` — request body fails validation

## Governing decisions

- [ADR-NNNN](../decisions/NNNN-…)

[1]: ../../src/neura/server/api_…py
[2]: ../../src/neura/server/api_…py#L…
"""


TEMPLATES: list[Stub] = [
    Stub(
        md_path="docs/decisions/0000-template.md",
        section="decisions",
        doc_id="decisions.0000-template",
        title="0000. ADR Template (MADR)",
        type="adr",
        doc_kind="adr_madr",
        disclosure_group="overview",
        human_summary="MADR template for architectural decisions in neura. Copy to NNNN-<slug>.md and replace placeholders.",
        machine_summary="MADR-format ADR template defining the required structure: context, decision, consequences, alternatives, implementation outline, open questions.",
        systems=["docs-governance"],
        audiences=["engineer", "agent", "reviewer"],
        order=0,
        body_override=ADR_TEMPLATE_BODY,
    ),
    Stub(
        md_path="docs/projects/000-template/spec.md",
        section="projects",
        doc_id="projects.000-template",
        title="000 — Project Spec Template",
        type="spec",
        doc_kind="project_spec",
        disclosure_group="overview",
        human_summary="Project spec template — required structure for neura project specifications under docs/projects/NNN-<slug>/.",
        machine_summary="Template defining project-spec sections: problem, goal, non-goals, scope, constitution checklist, tests, exit criteria, open questions.",
        systems=["docs-governance"],
        order=0,
        body_override=PROJECT_TEMPLATE_BODY,
    ),
    Stub(
        md_path="docs/runbooks/_template.md",
        section="runbooks",
        doc_id="runbooks.template",
        title="Runbook Template",
        type="runbook",
        doc_kind="runbook",
        disclosure_group="overview",
        human_summary="Runbook template enforcing the scope / signal / severity / cause / recovery / verification / escalation structure used across docs/runbooks/.",
        machine_summary="Runbook template with sections: scope, alert signal, severity, cause-per-flavor, recovery steps, verification, escalation, changelog.",
        systems=["docs-governance"],
        audiences=["engineer", "agent", "operator"],
        order=0,
        body_override=RUNBOOK_TEMPLATE_BODY,
    ),
    Stub(
        md_path="docs/architecture/_template.md",
        section="architecture",
        doc_id="architecture.template",
        title="Architecture Doc Template",
        type="system",
        doc_kind="architecture_overview",
        disclosure_group="overview",
        human_summary="Architecture-doc template — TL;DR, components table, data-flow diagram, lifecycle, failure modes, configuration, governing decisions.",
        machine_summary="Architecture template defining sections for system-design docs: components table with source links, data flow, lifecycle, failure modes, governing ADRs.",
        systems=["docs-governance"],
        order=0,
        body_override=ARCH_TEMPLATE_BODY,
    ),
    Stub(
        md_path="docs/encyclopedia/_template.md",
        section="encyclopedia",
        doc_id="encyclopedia.template",
        title="Encyclopedia Doc Template",
        type="concept",
        doc_kind="encyclopedia_concept",
        disclosure_group="overview",
        human_summary="Encyclopedia template — definition-list style with one H2 per concept, source-path citations, governing ADR refs.",
        machine_summary="Encyclopedia template enforcing one H2 per concept, source links in reference form, governing ADR citations, failure modes section.",
        systems=["docs-governance"],
        order=0,
        body_override=ENCY_TEMPLATE_BODY,
    ),
    Stub(
        md_path="docs/api/_template.md",
        section="api",
        doc_id="api.template",
        title="API Reference Doc Template",
        type="api-route",
        doc_kind="api_reference",
        disclosure_group="overview",
        human_summary="API-reference template — mount table, routes table (method/path/auth/source), schemas, example, failure modes, governing ADRs.",
        machine_summary="API reference template with sections: mount table, routes table with auth posture, Pydantic schemas, curl example, failure modes.",
        systems=["docs-governance", "api"],
        order=0,
        body_override=API_TEMPLATE_BODY,
    ),
]


def main() -> None:
    for stub in TEMPLATES:
        write_pair(stub)
        print(f"  template {stub.md_path}")
    print(f"wrote {len(TEMPLATES)} templates")


if __name__ == "__main__":
    main()
