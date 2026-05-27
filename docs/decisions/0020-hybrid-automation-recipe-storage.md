---
doc_id: decisions.0020-hybrid-automation-recipe-storage
title: "0020. Hybrid Automation Recipe Storage"
section: decisions
type: adr
doc_kind: adr_madr
status: proposed
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-27'
last_updated: '2026-05-27'
last_reviewed_at: '2026-05-27'
review_due_at: '2026-08-25'
review_cadence: 90d
human_summary: Automation recipes are stored in two layers. The kind — the executable shape of the workflow (gather GitHub PRs, summarize Notion pages, fan out per meeting attendee) — lives in code as a versioned AutomationKind subclass under src/neura/automations/kinds/. The instance — the user-facing configuration of a recipe (which repos, which schedule, which model, which tool budget) — lives as a row in the automations table that binds a kind to inputs, schedule, model_config, tool_grants, and fan_out. Operators tweak schedule, model, and inputs from the frontend without a deploy; engineers add new recipe shapes with a typed PR. Alternatives — data-only prompts in DB or code-only one-class-per-automation — were rejected respectively because untyped prompts drift and are hard to test, and because every schedule change becoming a deploy is hostile to operations.
machine_summary: "ADR for project 014 (automations). Decision AutomationKind ABC in src/neura/automations/base.py declares name (str), version (int), inputs_schema (type[BaseModel]), block_types (list[type[BriefBlock]]), default_model_config, default_tool_grants, default_schedule_cron, default_schedule_tz, async run(ctx) -> Brief. Kinds register themselves in src/neura/automations/registry.py at import. Per-row table automations(kind, kind_version, inputs jsonb, model_config jsonb, tool_grants jsonb, schedule_cron, schedule_tz, fan_out jsonb, paused, owner_user_id, scope). Worker resolves (kind, kind_version) to class, validates inputs via inputs_schema, executes run(ctx). Breaking recipe changes bump version; historical rows pin kind_version. UI form for create/edit generated from inputs_schema JSON schema. Rejected (alternatives): data-only prompts in DB (untyped, untestable, prompt drift), code-only one-class-per-automation (every change is a deploy, no operator-facing config)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- automations
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.014-automations
  - decisions.0019-automation-run-is-a-chat
disclosure_group: decisions
source_paths:
  md: docs/decisions/0020-hybrid-automation-recipe-storage.md
  html: docs/decisions/0020-hybrid-automation-recipe-storage.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-27'
  author: plan-skill
  change_type: created
  summary: ADR authored as part of /plan for project 014 (automations primitive).
  content_changed: true
  reviewers: []
  related_pr: null
order: 200
summary: Architecture decision — automation recipes are hybrid (kinds in code, instances in DB). Operators tweak schedule/model/inputs from the UI; engineers add new kinds via typed PR.
---

# 0020. Hybrid Automation Recipe Storage

> **Companion HTML:** [0020-hybrid-automation-recipe-storage.html](0020-hybrid-automation-recipe-storage.html)

- Status: proposed
- Decision date: 2026-05-27
- Deciders: @abhirup
- Linear: [NEURA-611](https://linear.app/platform/issue/NEURA-611) (project 014 epic)
- Shipped surface: `src/neura/automations/base.py`, `src/neura/automations/registry.py`, `src/neura/automations/kinds/`, `automations` table

## Context

[Project 014](../projects/014-automations/spec.md) needs to answer a question for every Automation: **where does the recipe live, and who can change it?** "Recipe" here means the union of (a) what the agent does step-by-step, (b) which tools it has, (c) what model it uses, (d) when it runs, and (e) what arguments it takes.

Three forces pull in different directions:

- **Engineering correctness.** The recipe is logic. It should be typed, version-controlled, code-reviewed, testable, and refactorable like any other Python class. Untyped prompts in a database drift, can't be unit-tested, and resist refactoring (renaming a tool means find-and-replace across DB rows).
- **Operations.** Schedule changes, model swaps, paused/unpaused toggles, and input tweaks (which repos? which Notion DB ID?) should not require a deploy. Operators must be able to do these from a UI.
- **User-facing flexibility.** The eventual end state lets non-engineers add new automations. But "add a new recipe" and "tweak an existing recipe's schedule" are very different operations. The first is an engineering act; the second is a configuration act.

A pure-code approach (one Python class per automation, no DB rows) collapses (b) into engineering — every schedule change is a deploy, every new repo to scan is a deploy. Hostile to operations.

A pure-data approach (recipes stored as prompt+tool-list rows, no code) collapses (a) into config — no typing, no testing, no refactoring. Prompts drift, tools become stringly-typed names, and any non-trivial recipe (the per-employee meeting brief with fan-out) becomes either undeployable or unreviewable.

We need a split. The question is where to draw the line.

## Decision

**Recipes are hybrid.** The *kind* — the executable shape of the workflow — lives in code as a versioned `AutomationKind` subclass under `src/neura/automations/kinds/`. The *instance* — the user-facing configuration — lives as a row in the `automations` table that binds a kind to its inputs, schedule, model config, tool grants, and fan-out shape.

### §1 — `AutomationKind` ABC in code

```python
# src/neura/automations/base.py
class AutomationKind(ABC):
    name: ClassVar[str]                           # 'github_ship_brief'
    version: ClassVar[int]                        # bump on breaking change to inputs_schema or block_types
    inputs_schema: ClassVar[type[BaseModel]]
    block_types: ClassVar[list[type[BriefBlock]]]
    default_model_config: ClassVar[ModelConfig]
    default_tool_grants: ClassVar[ToolGrants]
    default_schedule_cron: ClassVar[str] = "0 9 * * *"
    default_schedule_tz: ClassVar[str] = "UTC"

    @abstractmethod
    async def run(self, ctx: RunContext) -> Brief: ...
```

Every kind is a Python class with full typing on inputs (`inputs_schema`) and output (`block_types`). Tests live next to the class. Refactors are mechanical.

### §2 — Registration is by import

```python
# src/neura/automations/registry.py
KIND_REGISTRY: dict[tuple[str, int], type[AutomationKind]] = {}

def register(kind: type[AutomationKind]) -> type[AutomationKind]:
    key = (kind.name, kind.version)
    if key in KIND_REGISTRY:
        raise ValueError(f"Duplicate kind registration: {key}")
    KIND_REGISTRY[key] = kind
    return kind

# src/neura/automations/kinds/github_ship_brief.py
@register
class GitHubShipBrief(AutomationKind):
    name = "github_ship_brief"
    version = 1
    ...
```

The worker resolves `(kind_name, kind_version)` to a class at run time. Old runs against `(github_ship_brief, 1)` keep working after `(github_ship_brief, 2)` ships because both classes coexist in the registry.

### §3 — Instances are DB rows

The `automations` table per [project 014 spec](../projects/014-automations/spec.md) §Data model holds (`kind`, `kind_version`, `inputs jsonb`, `model_config jsonb`, `tool_grants jsonb`, `schedule_cron`, `schedule_tz`, `fan_out jsonb`, `paused`, `owner_user_id`, `scope`, `name`, `description`). One kind can have many instances — e.g., two `github_ship_brief` automations with different repo lists or different schedules. Each instance pins `kind_version` at create-time.

### §4 — Operator-facing config from the UI

Editable from the frontend without a deploy:

- `schedule_cron`, `schedule_tz`, `paused` — direct form fields.
- `model_config` — model picker, reasoning-effort slider, max-tokens input.
- `inputs` — generated form from the kind's `inputs_schema` JSON-schema export (Pydantic's `model_json_schema()` → form fields). Required fields highlighted, types validated client-side, server validates again on `PATCH`.
- `tool_grants.dollar_cap` and per-server budgets — direct form fields.

Not editable from the UI:

- `kind` (would mean "make this a different automation entirely" — delete + create instead).
- `kind_version` (advances only when an engineer ships a new version + opts a row in via migration or admin tool).
- `fan_out.strategy` (structural; tied to the kind's expectations).

### §5 — Breaking changes bump `version`; historical rows are pinned

When a kind's `inputs_schema` or `block_types` changes incompatibly, the engineer ships `version: N+1` as a new class. Old runs keep their original `kind_version` and continue to render correctly (the frontend `BriefBlockRegistry` is keyed by `(kind, kind_version, type)` per [ADR-0019](0019-automation-run-is-a-chat.md) §3). To migrate a live instance to a new version, the admin updates the row's `kind_version` and provides compatible `inputs` — the system does not auto-migrate.

Non-breaking changes (prompt tweaks, additional optional inputs with defaults, cosmetic block field additions) do not require a version bump.

### §6 — Validation contract

On `POST /automations`: server validates `inputs` against `KIND_REGISTRY[(kind, kind_version)].inputs_schema`. On `PATCH`: same. On worker pickup: same — defense in depth, in case a row was written by a hand-crafted SQL admin path.

## Consequences

### Positive

- **Typed, testable, refactorable recipes.** Each kind is a Python class with mypy + pytest coverage. Refactors are mechanical (rename a tool? mypy catches the callsites).
- **Operator agility.** Schedule, model, inputs, tool budgets — all changeable from the UI without a deploy.
- **Versioned, deploy-skew-safe.** Old runs keep rendering correctly after a new version ships because the registry is keyed by `(kind, version)`.
- **One place to add a new automation.** Engineer drops a new file under `src/neura/automations/kinds/<name>.py`, registers it, ships the PR. The DB-instance creation flow handles the rest.
- **Inputs schema doubles as a UI form generator.** Pydantic JSON schema → autogenerated form fields. No second source of truth for what fields an automation takes.

### Negative

- **No no-code recipe builder.** Non-engineers cannot author entirely new kinds. This is intentional (untyped recipes drift) but it does mean the team has to triage new-automation requests through engineering. Acceptable for the foreseeable future; revisit if the request volume justifies a no-code path.
- **Two surfaces to keep in sync.** Engineers must remember that a breaking `inputs_schema` change requires a version bump. Lint rule + PR-template checkbox mitigate.
- **DB stores duplicated defaults.** If three rows of `github_ship_brief` exist, each has its own copy of `model_config` and `tool_grants` (initialized from kind defaults but mutable after). On purpose — per-instance overrides — but means a global "raise the cost cap for all instances" requires a SQL update or a small admin tool.

### Neutral

- The split mirrors how Linear models templates vs issues: a typed shape in code, a configurable instance in data. Mature pattern.

## Alternatives considered

1. **Data-only: prompt + tool list per row.** Every automation row stores a system prompt, tool allowlist, schedule, model. No code per automation. *Rejected* — untyped, untestable, hard to refactor; prompt drift across rows; tool references become stringly-typed; non-trivial recipes (fan-out, multi-phase agents) impossible to express. The recipe-shotgun risk is real: three slightly different versions of "the ship brief prompt" living in three rows is a maintenance nightmare.
2. **Code-only: one Python class per automation instance, no DB rows.** Every automation is a registered Python class. Schedule, model, inputs are all class attributes. *Rejected* — every schedule change becomes a deploy, every new Notion DB ID becomes a deploy, paused-toggle becomes a deploy. Hostile to operations. Also forfeits the natural N-instances-per-shape model (e.g., one ship brief per major repo).
3. **Workflow-engine generalization (Temporal, Airflow, Prefect).** Considered briefly. Solves scheduling + retries + observability with battle-tested tooling, but the operational overhead (worker pool + broker + scheduler + DAG framework) dwarfs the value at our scale. The hybrid approach reuses Neura's existing chat + Langfuse + Redis infrastructure with no new operational surface.

## Implementation outline

1. `src/neura/automations/base.py` — `AutomationKind` ABC, `RunContext`, `BriefBlock` ABC.
2. `src/neura/automations/registry.py` — `KIND_REGISTRY`, `register` decorator.
3. `src/neura/automations/kinds/__init__.py` — explicit imports of every kind module so registrations fire at app boot.
4. `src/neura/automations/kinds/github_ship_brief.py` — first kind.
5. `automations` table per [project 014 spec](../projects/014-automations/spec.md) §Data model.
6. `POST /automations` and `PATCH /automations/{id}` validate `inputs` against `KIND_REGISTRY[(kind, kind_version)].inputs_schema`.
7. Worker resolves `(kind, kind_version)` from the row, instantiates the class, builds `RunContext`, calls `await kind.run(ctx)`.
8. Frontend form generator at `frontend/src/components/automations/inputs-form.tsx` consumes JSON schema from `GET /automations/kinds/{kind}/{version}/inputs-schema`.
9. Lint rule (or PR-template checkbox): "If you changed an existing kind's `inputs_schema` or `block_types`, did you bump `version`?"

## Default model

The org-wide default for `default_model_config` (and the value the create-form prefills) is **DeepSeek** — the existing entry in Neura's chat model picker. Daily briefs are cost-sensitive and don't need top-tier reasoning; DeepSeek's price/performance fits the use case and the provider is already wired through the chat surface. Kinds that need stronger reasoning (e.g., a future PR-retro that proposes memory edits) override `default_model_config` to Sonnet or Opus at the class level. Per-instance `model_config` rows always win.

## Open questions

- **Who can promote an instance to a new kind version?** Default: admin via SQL or admin tool. If migration becomes routine, build a "Migrate to v2" button that validates the existing inputs against the new schema.
- **Should `model_config` default to "inherit from kind" rather than be copied at create-time?** Tradeoff: inheritance means upgrading the kind's default model lifts all instances, but instances lose autonomy. Default to copy-at-create for predictability; revisit if global model upgrades become frequent.
