#!/usr/bin/env python3
"""Phase 1.3-1.5 — emit all empty doc stubs for the documentation overhaul.

Generates ~150 stub pairs across api, encyclopedia, reference, architecture,
decisions, runbooks, projects, plus per-directory CLAUDE.md routers.

This driver re-writes .docs-pairs.yaml from scratch each run. It is
idempotent — re-running produces the same output.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from gen_stubs import Stub, main as gen_main  # noqa: E402


# ===== CLAUDE.md router bodies =====


def router_body(section: str, title: str, files: list[tuple[str, str, str]],
                filing_rules: list[str], related: list[tuple[str, str]]) -> str:
    """Render a CLAUDE.md router body.

    files: list of (relative-md-path, read-when-line, status).
    filing_rules: bullet list strings.
    related: list of (label, path) pairs.
    """
    rows = "\n".join(
        f"| [{p}]({p}) | {when} | {status} |"
        for p, when, status in sorted(files)
    )
    rules_md = "\n".join(f"- {r}" for r in filing_rules)
    rel_md = "\n".join(f"- [{label}]({path})" for label, path in related)
    return f"""\
# {title}

> **Read when:** an agent or engineer needs to navigate or file work under `docs/{section}/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
{rows}

## Filing rules

{rules_md}

## Related

{rel_md}
"""


# ===== STUBS — by category =====


API_STUBS: list[Stub] = [
    Stub(md_path=f"docs/api/{slug}.md", section="api",
         doc_id=f"api.{slug}", title=title, type="api-route",
         doc_kind="api_reference", disclosure_group="reference",
         human_summary=summary, machine_summary=summary,
         systems=["api"] + extra_systems, order=order,
         expected_sections=[
             "Mount (prefix, source file, auth posture, audience)",
             "Routes table (method, path, auth, source link)",
             "Request/response Pydantic schemas",
             "curl examples",
             "Failure modes",
             "Governing ADRs",
         ])
    for order, (slug, title, summary, extra_systems) in enumerate([
        ("chats", "Chats Router — /api/chats",
         "Reference for the /api/chats router — chat CRUD, message append, streaming SSE, feedback.",
         ["chat", "agents"]),
        ("artifacts", "Artifacts Router — /api/artifacts",
         "Reference for the /api/artifacts router — agent-produced file/image artifacts attached to chats.",
         ["artifacts"]),
        ("browser-tests", "Browser Tests Router — /api/browser-tests",
         "Reference for the /api/browser-tests router — record/replay browser tests with credential handling.",
         ["browser-testing"]),
        ("projects", "Projects Router — /api/projects",
         "Reference for the /api/projects router — project CRUD, integrations, scoping.",
         ["projects"]),
        ("project-members", "Project Members Router — /api/projects/{id}/members",
         "Reference for the project-members sub-router — adding, removing, role assignment for project membership.",
         ["projects", "auth"]),
        ("me", "Me Router — /api/me",
         "Reference for the /api/me router — current-user profile, token operations, settings.",
         ["auth"]),
        ("linear", "Linear Router — /api/linear",
         "Reference for the /api/linear router — Linear OAuth callbacks, ticket linkage, workflow state writes.",
         ["linear-integration"]),
        ("slack-oauth", "Slack OAuth Router — /api/slack",
         "Reference for the Slack OAuth router — install/uninstall, token storage, workspace lifecycle.",
         ["slack-integration"]),
        ("codex-oauth", "Codex OAuth Router — /api/codex",
         "Reference for the Codex OAuth router — ChatGPT/Codex token vending for the Codex agent backend.",
         ["agents", "codex"]),
        ("devin", "Devin Router — /api/devin",
         "Reference for the /api/devin router — Devin agent session creation and status polling.",
         ["devin"]),
        ("github-app", "GitHub App Router — /api/github-app",
         "Reference for the /api/github-app router — installation events, repository scoping, app-level webhooks.",
         ["github-integration"]),
        ("entities", "Entities Router — /entities",
         "Reference for the /entities router — org-brain entity CRUD, identity resolution, audit log.",
         ["org-brain"]),
        ("admin-purge", "Admin Purge Router — /admin/purge",
         "Reference for the /admin/purge router — tenant data purge endpoints for compliance and dev cleanup.",
         ["admin", "compliance"]),
        ("cli-sessions", "CLI Sessions Router — /v1/cli-sessions",
         "Reference for the /v1/cli-sessions router — token-vended sessions for the agent CLI surface.",
         ["agents", "cli"]),
        ("design-system", "Design System Router — /design-system (HTTP)",
         "Reference for the HTTP /design-system router — read/write surface for canonical UI primitives. Not the MCP server.",
         ["design-system"]),
        ("auth", "Auth Router — Better Auth surface",
         "Reference for the Better Auth router — sign-in, sign-up, session, password reset.",
         ["auth"]),
        ("admin-orchestration", "Admin Orchestration Router",
         "Reference for the admin orchestration router — PRD-to-PR pipeline controls and admin observability.",
         ["orchestrator"]),
        ("webhook-github", "GitHub Webhook — /webhook/github",
         "Reference for the GitHub webhook — HMAC-verified payloads, flow dispatch.",
         ["github-integration", "webhooks"]),
        ("webhook-linear", "Linear Webhook — /webhook/linear",
         "Reference for the Linear webhook — HMAC-verified payloads, ticket-event dispatch.",
         ["linear-integration", "webhooks"]),
    ], start=1)
]


# ===== Encyclopedia =====

ENCY_STUBS: list[Stub] = [
    Stub(md_path=f"docs/encyclopedia/{slug}.md", section="encyclopedia",
         doc_id=f"encyclopedia.{slug}", title=title, type="concept",
         doc_kind="encyclopedia_concept", disclosure_group="reference",
         human_summary=summary, machine_summary=summary,
         systems=systems, order=order,
         expected_sections=[
             "TL;DR — what lives in this area, where the code is, governing ADR",
             "One H2 per concept (definition-list style)",
             "Failure modes",
             "References (architecture overview, decisions)",
         ])
    for order, (slug, title, summary, systems) in enumerate([
        ("auth", "Auth — Glossary",
         "Glossary for the auth surface — Better Auth, per-user tokens, session cookies, OAuth flows for Slack/Linear/GitHub/Codex/Devin.",
         ["auth"]),
        ("agents", "Agents — Glossary",
         "Glossary for the agent surface — Claude SDK backend, Claude CLI backend, Codex backend, OpenRouter proxy, session manager, registry.",
         ["agents"]),
        ("flows", "Flows — Glossary",
         "Glossary for event-driven workflows — coding task, CLI coding task, PR comment reviewer, Slack mention/thread reply, review response, merge cleanup, project construct.",
         ["flows"]),
        ("mcp", "MCP — Glossary",
         "Glossary for the MCP surface — hosted servers (design-system, pr-evidence, agent-memory), consumed servers (linear, greptile, sentry, github, notion, codex, slack), transport, auth gate.",
         ["mcp"]),
        ("observability", "Observability — Glossary",
         "Glossary for observability — Langfuse tracing, chat feedback, structured logs, Sentry SDK posture, metric surfaces.",
         ["observability"]),
        ("memory", "Memory — Glossary",
         "Glossary for memory stores — chat memory, repo memory, user memory, summarization heuristics, retention windows.",
         ["memory"]),
        ("tools-and-skills", "Tools & Skills — Glossary",
         "Glossary for the tool registry, executor, budget tracking, and skill discovery/loading/execution.",
         ["tools", "skills"]),
        ("webhooks", "Webhooks — Glossary",
         "Glossary for webhook adapters — GitHub HMAC, Linear HMAC, Slack signing, dispatch fan-out, idempotency.",
         ["webhooks"]),
        ("org-brain", "Org Brain — Glossary",
         "Glossary for the org-brain subsystem — autolink, brainstorm, entities, identity, ingest, retrieval, crons, queue, meetings, notion, outlook, teams, figma.",
         ["org-brain"]),
        ("db/index", "Database — Index",
         "Master index for per-table reference docs under docs/encyclopedia/db/. Lists every Alembic-created table and its governing area.",
         ["database"]),
    ], start=1)
]


# Generate db model stubs from the unique table names extracted via the migrations grep.
DB_TABLES = [
    "agent_actions", "agent_sessions", "ambiguous_reference", "artifacts",
    "browser_test_credentials", "browser_test_runs", "browser_tests",
    "conversation_message_feedback", "conversation_messages", "conversations",
    "edges", "edges_personal", "enrich_queue", "entities", "entities_personal",
    "entity_audit_log", "fact_schema", "github_app_config",
    "github_app_installations", "github_oauth_config", "ingest_events",
    "linear_issues", "linear_oauth_config", "linear_teams",
    "linear_workflow_states", "llm_usage_events", "meeting_brief_deliveries",
    "meeting_user_preferences", "memories", "person_identifier",
    "project_integrations", "projection_dependency", "project_members",
    "projects", "redactions", "repositories", "retrieval_audit_log", "skills",
    "slack_oauth_config", "source_acl_state", "tasks", "tool_definitions",
    "typed_facts", "user_chatgpt_tokens", "user_devin_tokens",
    "user_github_installations", "user_github_tokens", "user_linear_tokens",
    "users", "user_slack_tokens",
]


def _table_summary(table: str) -> str:
    return (
        f"Reference for the `{table}` table — columns, indexes, RLS posture, "
        "owning migration, and consuming repositories."
    )


DB_STUBS: list[Stub] = [
    Stub(md_path=f"docs/encyclopedia/db/{table.replace('_','-')}.md",
         section="encyclopedia",
         doc_id=f"encyclopedia.db.{table.replace('_','-')}",
         title=f"`{table}` Table",
         type="schema-table",
         doc_kind="encyclopedia_concept",
         disclosure_group="reference",
         human_summary=_table_summary(table),
         machine_summary=_table_summary(table),
         systems=["database", "schema"],
         order=order,
         expected_sections=[
             "Purpose (what the table stores, owning subsystem)",
             "Schema (columns, types, nullability, defaults, comments)",
             "Indexes and constraints",
             "RLS posture (tenant_id column, policy names)",
             "Owning migration (alembic file + revision id)",
             "Consuming repositories and services",
             "Governing ADR(s)",
         ])
    for order, table in enumerate(DB_TABLES, start=100)
]


# ===== Reference (flows, mcp, agents, tools, skills, memory, webhooks, config, scripts) =====

REF_STUBS: list[Stub] = []

REF_FLOWS = [
    ("coding-task", "Coding Task Flow",
     "Reference for the coding-task flow — agent-led code changes triggered by Linear, GitHub, or chat."),
    ("cli-coding-task", "CLI Coding Task Flow",
     "Reference for the CLI coding-task flow — terminal-initiated agent coding sessions over the /v1/cli-sessions surface."),
    ("pr-comment-reviewer", "PR Comment Reviewer Flow",
     "Reference for the pr-comment-reviewer flow — handles inbound PR comments (Greptile, Devin, human) and dispatches reviews/fixes."),
    ("slack-mention", "Slack Mention Flow",
     "Reference for the slack-mention flow — entry point for top-level @mentions of the Neura Slack bot."),
    ("slack-thread-reply", "Slack Thread Reply Flow",
     "Reference for the slack-thread-reply flow — handles follow-up messages inside an existing Neura-bot thread."),
    ("review-response", "Review Response Flow",
     "Reference for the review-response flow — wraps Greptile/Devin/human PR review feedback into actionable agent tasks."),
    ("merge-cleanup", "Merge Cleanup Flow",
     "Reference for the merge-cleanup flow — post-merge housekeeping: worktree cleanup, branch deletion, Linear state advance."),
    ("project-construct", "Project Construct Flow",
     "Reference for the project-construct flow — builds Linear project + initial board state from a PRD or scoping conversation."),
]
for o, (slug, title, summary) in enumerate(REF_FLOWS, start=1):
    REF_STUBS.append(Stub(
        md_path=f"docs/reference/flows/{slug}.md", section="reference",
        doc_id=f"reference.flows.{slug}", title=title, type="module",
        doc_kind="api_reference", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=["flows"], order=o,
        expected_sections=[
            "Trigger (webhook event / API route / Slack event)",
            "Entry point (source path)",
            "State machine (steps, transitions, idempotency keys)",
            "Side effects (DB writes, external API calls, notifications)",
            "Failure modes and retries",
            "Governing ADR(s)",
        ],
    ))

REF_MCP_HOSTED = [
    ("hosted-design-system", "Hosted MCP — Design System",
     "Reference for the hosted /mcp/design-system MCP server — 62 tools spanning reads, writes, deletes, prototype promotion."),
    ("hosted-pr-evidence", "Hosted MCP — PR Evidence",
     "Reference for the hosted /mcp/pr-evidence MCP server — link PR-to-ticket, upload screenshots/videos/logs to R2."),
    ("hosted-agent-memory", "Hosted MCP — Agent Memory",
     "Reference for the hosted /mcp/agent-memory MCP server — structured learnings tied to (repo, pr_number, agent_id)."),
]
for o, (slug, title, summary) in enumerate(REF_MCP_HOSTED, start=1):
    REF_STUBS.append(Stub(
        md_path=f"docs/reference/mcp/{slug}.md", section="reference",
        doc_id=f"reference.mcp.{slug}", title=title, type="module",
        doc_kind="api_reference", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=["mcp"], order=o,
        expected_sections=[
            "Mount (URL, transport, auth posture)",
            "Tools list (name, kind, auth required)",
            "Resources",
            "Setup URL and client wiring snippet",
            "Failure modes",
            "Governing ADR(s)",
        ],
    ))

REF_MCP_CONSUMED = [
    ("linear", "Consumed MCP — Linear"),
    ("greptile", "Consumed MCP — Greptile"),
    ("sentry", "Consumed MCP — Sentry"),
    ("github", "Consumed MCP — GitHub"),
    ("notion", "Consumed MCP — Notion"),
    ("codex", "Consumed MCP — Codex"),
    ("slack", "Consumed MCP — Slack"),
    ("agent-memory", "Consumed MCP — Agent Memory (workbench)"),
    ("pr-evidence", "Consumed MCP — PR Evidence (workbench)"),
    ("design-system", "Consumed MCP — Design System"),
]
for o, (slug, title) in enumerate(REF_MCP_CONSUMED, start=10):
    summary = f"Reference for the consumed `{slug}` MCP server — configured in mcp_servers/{slug}.yaml, available to all agents via the project MCP scope."
    REF_STUBS.append(Stub(
        md_path=f"docs/reference/mcp/consumed-{slug}.md", section="reference",
        doc_id=f"reference.mcp.consumed-{slug}", title=title, type="module",
        doc_kind="api_reference", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=["mcp"], order=o,
        expected_sections=[
            "YAML config (path, key variables)",
            "Tool surface (high-level — defer to vendor docs)",
            "Auth (token env var, scope)",
            "Health-check posture",
            "Where it's used in this codebase",
        ],
    ))

REF_AGENTS = [
    ("claude-sdk", "Claude SDK Agent Backend",
     "Reference for the Claude SDK agent backend — async streaming, tool calls, MCP integration."),
    ("claude-cli", "Claude CLI Agent Backend",
     "Reference for the Claude CLI agent backend — subprocess invocation with stream-json output."),
    ("codex", "Codex Agent Backend",
     "Reference for the Codex agent backend — OpenAI Codex CLI via subprocess."),
    ("openrouter-proxy", "OpenRouter Proxy",
     "Reference for the OpenRouter proxy — model routing, key fan-in, cost accounting."),
    ("registry", "Agent Registry",
     "Reference for the agent registry — discovers `.claude/agents/*.md` definitions and exposes them to flows."),
    ("session-manager", "Agent Session Manager",
     "Reference for the agent session manager — lifecycle, state persistence, worktree allocation."),
]
for o, (slug, title, summary) in enumerate(REF_AGENTS, start=1):
    REF_STUBS.append(Stub(
        md_path=f"docs/reference/agents/{slug}.md", section="reference",
        doc_id=f"reference.agents.{slug}", title=title, type="module",
        doc_kind="api_reference", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=["agents"], order=o,
        expected_sections=[
            "Entry point (source path)",
            "Capabilities (streaming, tools, MCP, file editing)",
            "Configuration (env vars, settings)",
            "Lifecycle and concurrency model",
            "Failure modes",
            "Governing ADR(s)",
        ],
    ))

REF_SINGLETONS = [
    ("tools.md", "reference.tools", "Tool Registry & Executor",
     "Reference for the tool registry — declaration, dispatch, budget tracking, executor.", ["tools"]),
    ("skills.md", "reference.skills", "Skill Discovery & Execution",
     "Reference for skill discovery — local skill loading, agent-skills sync, execution path.", ["skills"]),
    ("memory.md", "reference.memory", "Memory Stores",
     "Reference for memory stores — chat memory, repo memory, user memory, retention.", ["memory"]),
    ("webhooks.md", "reference.webhooks", "Webhook Adapters",
     "Reference for webhook adapters — HMAC verification, dispatch fan-out, idempotency.", ["webhooks"]),
    ("config.md", "reference.config", "Configuration & Secrets",
     "Reference for every Pydantic Setting in neura/config.py and the corresponding Infisical key.", ["config", "secrets"]),
    ("scripts.md", "reference.scripts", "Scripts Directory",
     "Reference for every operator/dev script under scripts/ — purpose, inputs, side effects.", ["ops"]),
]
for o, (path, doc_id, title, summary, systems) in enumerate(REF_SINGLETONS, start=1):
    REF_STUBS.append(Stub(
        md_path=f"docs/reference/{path}", section="reference",
        doc_id=doc_id, title=title, type="module",
        doc_kind="api_reference", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=systems, order=o,
        expected_sections=[
            "Overview",
            "Per-item table (name, source, purpose)",
            "Configuration",
            "Failure modes",
        ],
    ))


# ===== Architecture =====

ARCH_STUBS = [
    ("overview", "Neura — Architecture Overview",
     "Top-level system overview — FastAPI app, agent backends, flows, MCP transport, db, observability."),
    ("request-lifecycle", "Request Lifecycle",
     "How an inbound request flows from FastAPI middleware through dependencies, route, repository, response."),
    ("agent-backends", "Agent Backends — Architecture",
     "Architecture of the agent-backend abstraction — Claude SDK, Claude CLI, Codex, OpenRouter proxy."),
    ("flow-runner", "Flow Runner",
     "Architecture of the event-driven flow runner — dispatch, state, retries, observability."),
    ("mcp-transport", "MCP Transport",
     "Architecture of Streamable HTTP MCP — FastMCP mounted in FastAPI, auth gate, session model."),
    ("observability", "Observability Architecture",
     "Architecture of tracing (Langfuse), structured logs, chat feedback, Sentry posture."),
    ("memory-architecture", "Memory Architecture",
     "Architecture of chat/repo/user memory stores — read/write paths, summarization, retention."),
    ("tool-budget", "Tool Budget Architecture",
     "Architecture of the per-session/per-flow tool budget — accounting, enforcement, escalation."),
    ("webhook-fanout", "Webhook Fan-out",
     "Architecture of the webhook fan-out layer — HMAC, dispatch, idempotency, dead-letter."),
    ("deployment", "Deployment Architecture",
     "Architecture of the Railway deployment — services, env vars, preview envs, healthchecks."),
    ("security", "Security Architecture",
     "Architecture of auth and tenancy — Better Auth, per-user tokens, RLS, secret rotation."),
]
ARCH_STUBS_LIST: list[Stub] = []
for o, (slug, title, summary) in enumerate(ARCH_STUBS, start=1):
    ARCH_STUBS_LIST.append(Stub(
        md_path=f"docs/architecture/{slug}.md", section="architecture",
        doc_id=f"architecture.{slug}", title=title, type="system",
        doc_kind="architecture_overview", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=["architecture"], order=o,
        expected_sections=[
            "TL;DR",
            "Components table (name, source, purpose)",
            "Data flow (Mermaid or ASCII)",
            "Lifecycle",
            "Failure modes",
            "Configuration",
            "Governing decisions",
        ],
    ))


# ===== ADRs (0002..0016) =====

ADR_TITLES = [
    ("0002-agent-backend-choice", "0002. Agent Backend Choice (Claude SDK / Claude CLI / Codex / OpenRouter proxy)"),
    ("0003-mcp-transport-streamable-http", "0003. MCP Transport — Streamable HTTP via FastMCP"),
    ("0004-better-auth-and-per-user-tokens", "0004. Better Auth + Per-User Tokens"),
    ("0005-postgres-with-rls-for-multitenancy", "0005. Postgres + RLS for Multi-Tenancy"),
    ("0006-paired-md-html-docs", "0006. Paired MD/HTML Docs + .docs-pairs.yaml Manifest"),
    ("0007-langfuse-observability-and-chat-feedback", "0007. Langfuse Observability + Chat Feedback"),
    ("0008-cloudflare-r2-for-agent-evidence", "0008. Cloudflare R2 Evidence Storage (agent_workbench)"),
    ("0009-fastmcp-mounted-inside-fastapi", "0009. FastMCP Mounts Inside FastAPI"),
    ("0010-design-system-nested-sections", "0010. Design-System Schema v2 — Nested Sections"),
    ("0011-prd-to-pr-orchestrator-subprocess", "0011. PRD-to-PR Orchestrator — Subprocess Pipeline"),
    ("0012-three-layer-docs-schema-rule", "0012. Three-Layer Docs Schema Rule"),
    ("0013-postgres-cutover-from-mysql", "0013. Postgres Cutover (from MySQL)"),
    ("0014-infisical-secrets-management", "0014. Infisical Secrets Management"),
    ("0015-slack-socket-mode-opt-in", "0015. Slack Socket Mode (opt-in via SLACK_APP_TOKEN)"),
    ("0016-github-app-auth-model", "0016. GitHub App Auth Model (vs PAT)"),
]
ADR_STUBS: list[Stub] = []
for o, (slug, title) in enumerate(ADR_TITLES, start=2):
    short = title.split(".", 1)[1].strip() if "." in title else title
    summary = f"Architecture decision record — {short}."
    ADR_STUBS.append(Stub(
        md_path=f"docs/decisions/{slug}.md", section="decisions",
        doc_id=f"decisions.{slug}", title=title, type="adr",
        doc_kind="adr_madr", disclosure_group="overview",
        human_summary=summary, machine_summary=summary,
        systems=["docs-governance"], audiences=["engineer", "agent", "reviewer"],
        order=o,
        expected_sections=[
            "Context — what forced the decision (cite commit/Linear)",
            "Decision — one sentence + sub-rules",
            "Consequences (positive, negative, neutral)",
            "Alternatives considered (at least 2)",
            "Implementation outline (source paths, migration order, rollback)",
            "Open questions",
        ],
    ))


# ===== Runbook stubs (the ones not already migrated from existing files) =====

# Already migrated: agent-e2e-testing, railway-postgres-cutover,
# agent-workbench-r2-setup, docs-cli-agent-index, infisical-railway-sync,
# railway-preview-envs, railway-preview-postgres-seeding.
# These DON'T need new scaffold (they have content already), but the manifest
# refresh handles them. We need to add their frontmatter — handled in a
# follow-up pass via post_migrate_fixup.py.

RUNBOOK_NEW = [
    ("production-deploy", "Production Deploy",
     "Runbook for releasing neura-api/neura-frontend/neura-worker to Railway production."),
    ("production-rollback", "Production Rollback",
     "Runbook for rolling back a failed production deploy — Railway revert, db sanity, smoke."),
    ("secret-rotation", "Secret Rotation",
     "Runbook for rotating Infisical secrets and propagating to Railway + reseeding agents."),
    ("rls-verification", "RLS Verification",
     "Runbook for verifying row-level security policies are active across all tenant-scoped tables."),
    ("mobile-e2e-execution", "Mobile E2E Execution",
     "Runbook for executing the Playwright mobile suite locally and against HTTPS prod-pointed harness."),
    ("greptile-review-loop", "Greptile Review Loop",
     "Runbook for the /check-pr-loop workflow — polling Greptile reviews, fixing comments, re-requesting."),
    ("langfuse-debugging", "Langfuse Debugging",
     "Runbook for debugging agent runs via Langfuse traces — searching, slicing, score interpretation."),
    ("smoke-mcp-tools", "Smoke MCP Tools",
     "Runbook for the scripts/smoke-mcp-tools.py harness — confirming hosted MCP tools answer correctly."),
    ("seed-preview-postgres", "Seed Preview Postgres",
     "Runbook for seeding a preview-env Postgres from production via scripts/seed-preview-postgres-from-production.sh."),
    ("migration-rollback", "Migration Rollback",
     "Runbook for rolling back an Alembic migration — when safe, when not, escalation when not."),
]
RUNBOOK_STUBS: list[Stub] = []
for o, (slug, title, summary) in enumerate(RUNBOOK_NEW, start=1):
    RUNBOOK_STUBS.append(Stub(
        md_path=f"docs/runbooks/{slug}.md", section="runbooks",
        doc_id=f"runbooks.{slug}", title=f"Runbook — {title}", type="runbook",
        doc_kind="runbook", disclosure_group="procedure",
        human_summary=summary, machine_summary=summary,
        systems=["ops"], audiences=["engineer", "agent", "operator"], order=o,
        expected_sections=[
            "Scope",
            "Alert / signal",
            "Severity",
            "Cause (per flavor)",
            "Recovery (numbered steps, each verifiable)",
            "Verification",
            "Escalation",
            "Changelog (prose)",
        ],
    ))


# ===== Projects =====

PROJECT_NEW = [
    ("001-postgres-cutover", "001. Postgres Cutover (from MySQL)",
     "Project spec for the Postgres cutover initiative — schema migration, RLS enablement, repository rewiring."),
    ("002-agent-workbench", "002. Agent Workbench (PR Evidence + Agent Memory)",
     "Project spec for NEURA-535 — PR-scoped evidence (R2) + per-PR agent learnings (Postgres FTS) via hosted MCP."),
    ("004-mobile-first", "004. Mobile-First Frontend",
     "Project spec for the mobile-first initiative — NEURA-501 epic, Phases 0-7, five-device Playwright matrix."),
    ("005-observability", "005. Observability",
     "Project spec for observability rollout — Langfuse tracing, chat feedback, structured logs."),
    ("009-langfuse-integration", "009. Langfuse Integration",
     "Project spec for the Langfuse integration — tracing setup, prompt registry, evaluation harness."),
    ("010-design-system-nested-sections", "010. Design System Nested Sections",
     "Project spec for the design-system schema v2 — nested sections, batch composition, set_children dupe-fix."),
    ("011-prd-orchestration", "011. PRD-to-PR Orchestration",
     "Project spec for the autonomous PRD-to-PR pipeline — worktree, agent subprocess, stream-json tracking."),
]
PROJECT_STUBS: list[Stub] = []
for o, (slug, title, summary) in enumerate(PROJECT_NEW, start=1):
    PROJECT_STUBS.append(Stub(
        md_path=f"docs/projects/{slug}/spec.md", section="projects",
        doc_id=f"projects.{slug}", title=title, type="spec",
        doc_kind="project_spec", disclosure_group="overview",
        human_summary=summary, machine_summary=summary,
        systems=["projects"], order=o,
        expected_sections=[
            "Problem",
            "Goal",
            "Non-goals",
            "Scope (per-layer table)",
            "Constitution-equivalent checklist",
            "Tests / verification",
            "Exit criteria",
            "Open questions",
            "References",
        ],
    ))


# ===== Per-directory CLAUDE.md routers =====

ROUTER_STUBS: list[Stub] = []


def add_router(path: str, doc_id: str, section: str, title: str,
               summary: str, body: str) -> None:
    ROUTER_STUBS.append(Stub(
        md_path=path, section=section, doc_id=doc_id, title=title, type="index",
        doc_kind="encyclopedia_index", disclosure_group="reference",
        human_summary=summary, machine_summary=summary,
        systems=["docs-governance"], order=999,
        body_override=body,
    ))


# Note: doc_ids must match regex [a-z0-9][a-z0-9_.-]*. We use ".claude" suffix
# pattern from pepper. CLAUDE.md is the agent-router file.

# Each router will be regenerated once we have the full stub list — see below
# at end of file.


# ===== docs/index.md and docs/CLAUDE.md  =====

INDEX_BODY = """\
# Neura — Documentation Index

> **Companion HTML:** [index.html](index.html)
>
> Diátaxis landing page for human and agent readers. The agent-facing entry
> point for navigating this tree is [CLAUDE.md](CLAUDE.md).

## Quadrants

| Quadrant | Where | What |
|---|---|---|
| **Reference** | [`api/`](api/), [`encyclopedia/`](encyclopedia/), [`reference/`](reference/) | Look up a fact — route shapes, schema tables, flow definitions, MCP tools |
| **How-to** | [`runbooks/`](runbooks/) | Accomplish a task — deploy, rollback, rotate secrets, run E2E |
| **Explanation** | [`architecture/`](architecture/) | Understand the system — request lifecycle, agent backends, MCP transport |
| **Decisions** | [`decisions/`](decisions/) | Why the system is the way it is — ADRs in MADR format |

## Other surfaces

- [`projects/`](projects/) — per-initiative specs and changelogs (postgres cutover, agent workbench, design system, mobile-first, observability, orchestrator, streaming, compliance)
- [`integrations/`](integrations/) — drop-in snippets for consumed MCP servers
- [`pr/`](pr/) — pull request retrospectives

## Project 012 — Documentation Overhaul

This entire tree was reshaped under [project 012](projects/012-documentation-overhaul/spec.md). PR1 (the present commit history) scaffolded the structure; PR2-PR6 fill bodies; PR7 polishes and rebuilds the agent index.

## For agents

Read [CLAUDE.md](CLAUDE.md) for filing rules and navigation. Use the docs CLI to retrieve docs by id:

```bash
uv run neura docs plan "<task>" --format json
uv run neura docs explain <doc_id> --format json
uv run neura docs read <doc_id> --format json
```
"""

DOCS_CLAUDE_BODY = """\
# Neura — Docs Agent Router

> **Companion HTML:** [CLAUDE.html](CLAUDE.html)
>
> Read this file before creating, updating, or moving any doc artifact.

## Directory layout

```
docs/
  api/              # API reference (one file per router)
  encyclopedia/     # Domain glossary; encyclopedia/db/ has one file per table
  reference/        # Reference docs for flows, mcp, agents, tools, skills, memory, webhooks
  architecture/     # Explanation — system design, lifecycle, observability
  decisions/        # ADRs (MADR format, sequential 0000-template)
  runbooks/         # How-to procedures (deploy, rollback, secret rotation, …)
  projects/         # Per-initiative specs under NNN-<slug>/
  integrations/     # Drop-in snippets for consumed MCP servers
  pr/               # PR retrospectives
  _agent/           # Generated index (index.v1.json, graph.v1.json, …) — do not hand-edit
  _assets/          # Shared CSS / images for HTML pairs
```

## When to read deeper

| Path | Read when… |
|---|---|
| [api/CLAUDE.md](api/CLAUDE.md) | Looking up an HTTP route shape, auth posture, or schema |
| [encyclopedia/CLAUDE.md](encyclopedia/CLAUDE.md) | Looking up any domain term (auth, agents, flows, mcp, …) |
| [reference/CLAUDE.md](reference/CLAUDE.md) | Looking up a flow, MCP server, agent backend, tool, skill, or script |
| [architecture/CLAUDE.md](architecture/CLAUDE.md) | Understanding system design or data flow |
| [decisions/CLAUDE.md](decisions/CLAUDE.md) | Making or reviewing an architectural decision |
| [runbooks/CLAUDE.md](runbooks/CLAUDE.md) | Diagnosing or recovering an operational incident |
| [projects/CLAUDE.md](projects/CLAUDE.md) | Starting work on a project or updating an existing spec |

## Filing rules (Diátaxis decision tree)

1. **Learn by doing?** → Tutorial. Rare; first-contribution doc only.
2. **Accomplish a specific task?** → `runbooks/<slug>.md` (or `runbooks/<area>/<slug>.md`).
3. **Look up a fact?** → `api/`, `encyclopedia/`, `reference/`, or `architecture/schema/`.
4. **Understand the system?** → `architecture/<concern>.md`.
5. **Record a decision?** → `decisions/NNNN-<slug>.md` (MADR).
6. **Plan an initiative?** → `projects/NNN-<slug>/spec.md` via `/plan`.

## Required metadata

Every `.md` in `.docs-pairs.yaml` carries the frontmatter contract defined in
`~/.claude/skills/md-doc-author/SKILL.md` §3 and validated by
`src/neura/docs_cli.py::DocMetadata`. Logical metadata is byte-equal on the
paired `.html` (modulo `source_paths`).

## Workflow gates

```bash
uv run neura docs check --format json    # validate pair parity + metadata
uv run neura docs index build             # regenerate docs/_agent/
```

`neura docs check` must pass before any PR touching this tree lands.

## Project 012

The current tree shape is governed by [project 012 — documentation overhaul](projects/012-documentation-overhaul/spec.md).
Phase 1 (the scaffolding present today) reshaped folders, wrote per-directory
routers, and emitted empty stubs with valid frontmatter. Phase 2 fills
bodies; Phase 3 polishes and rebuilds the agent index with embeddings.
"""


# ===== Now build the per-directory routers based on the generated stub list =====

ALL_STUBS_PRE_ROUTERS = (
    API_STUBS + ENCY_STUBS + DB_STUBS + REF_STUBS + ARCH_STUBS_LIST
    + ADR_STUBS + RUNBOOK_STUBS + PROJECT_STUBS
)


def _router_files_for(prefix: str) -> list[tuple[str, str, str]]:
    """Return (relative-md-path, read-when, status) for stubs under prefix.

    Relative paths are computed relative to the router's directory.
    """
    rows: list[tuple[str, str, str]] = []
    for stub in ALL_STUBS_PRE_ROUTERS:
        if stub.md_path.startswith(prefix):
            rel = stub.md_path[len(prefix):]
            # Skip nested dirs deeper than one level — they get their own router.
            if "/" in rel:
                continue
            rows.append((rel, stub.human_summary[:80], stub.status))
    return rows


# Router definitions (path, doc_id, section, title, human_summary, body_renderer)

API_ROUTER_BODY = router_body(
    section="api",
    title="API — Router Reference",
    files=_router_files_for("docs/api/"),
    filing_rules=[
        "One `.md` per FastAPI router under `src/neura/server/api_*.py`.",
        "Webhook receivers (HMAC-verified) live here too — see `webhook-github.md`, `webhook-linear.md`.",
        "The MCP-hosted surfaces (`/mcp/design-system`, `/mcp/pr-evidence`, `/mcp/agent-memory`) live under `reference/mcp/` because they are not HTTP-CRUD routes.",
    ],
    related=[
        ("Architecture overview", "../architecture/overview.md"),
        ("Reference root", "../reference/CLAUDE.md"),
        ("Project 012 spec", "../projects/012-documentation-overhaul/spec.md"),
    ],
)
add_router("docs/api/CLAUDE.md", "api.router", "api",
           "API — Router Reference",
           "Agent router for docs/api/. Indexes per-router reference docs and filing rules.",
           API_ROUTER_BODY)

ENCY_ROUTER_BODY = router_body(
    section="encyclopedia",
    title="Encyclopedia — Domain Glossary",
    files=_router_files_for("docs/encyclopedia/"),
    filing_rules=[
        "One `.md` per major subsystem (auth, agents, flows, mcp, observability, memory, …).",
        "Per-table reference lives in `db/<table>.md` — see `db/CLAUDE.md`.",
        "Definition-list style: one H2 per concept.",
    ],
    related=[
        ("Architecture overview", "../architecture/overview.md"),
        ("DB index", "db/index.md"),
        ("Project 012 spec", "../projects/012-documentation-overhaul/spec.md"),
    ],
)
add_router("docs/encyclopedia/CLAUDE.md", "encyclopedia.router", "encyclopedia",
           "Encyclopedia — Domain Glossary",
           "Agent router for docs/encyclopedia/. Indexes domain glossary files and per-table db references.",
           ENCY_ROUTER_BODY)

DB_ROUTER_FILES = sorted([
    (Path(s.md_path).name, s.human_summary[:80], s.status)
    for s in DB_STUBS
])
DB_ROUTER_BODY = router_body(
    section="encyclopedia",
    title="Encyclopedia — Database Tables",
    files=DB_ROUTER_FILES,
    filing_rules=[
        "One `.md` per table created by an Alembic migration under `src/neura/db/migrations/versions/`.",
        "Per-table file documents columns, indexes, RLS posture, owning migration, consuming repositories.",
        "Aggregate index in [index.md](index.md) groups tables by area.",
    ],
    related=[
        ("Encyclopedia root", "../CLAUDE.md"),
        ("Architecture overview", "../../architecture/overview.md"),
        ("Project 012 spec", "../../projects/012-documentation-overhaul/spec.md"),
    ],
)
add_router("docs/encyclopedia/db/CLAUDE.md", "encyclopedia.db.router", "encyclopedia",
           "Encyclopedia — Database Tables",
           "Agent router for docs/encyclopedia/db/. Indexes per-table reference docs.",
           DB_ROUTER_BODY)

ARCH_ROUTER_BODY = router_body(
    section="architecture",
    title="Architecture — System Design",
    files=_router_files_for("docs/architecture/"),
    filing_rules=[
        "One `.md` per system or cross-cutting concern. Component-table + data-flow + lifecycle + failure modes is the canonical shape.",
        "Per-feature designs usually fit inside an existing concern doc — only add a new file if the topic is genuinely new.",
        "Every doc cites implementing source paths in reference-link form and governing ADR(s) via `related_docs.governed_by`.",
    ],
    related=[
        ("Reference root", "../reference/CLAUDE.md"),
        ("Encyclopedia root", "../encyclopedia/CLAUDE.md"),
        ("Decisions root", "../decisions/CLAUDE.md"),
    ],
)
add_router("docs/architecture/CLAUDE.md", "architecture.router", "architecture",
           "Architecture — System Design",
           "Agent router for docs/architecture/. Indexes system-design docs.",
           ARCH_ROUTER_BODY)

DECISIONS_ROUTER_BODY = router_body(
    section="decisions",
    title="Decisions — ADRs (MADR format)",
    files=_router_files_for("docs/decisions/"),
    filing_rules=[
        "Numbered NNNN-<slug>.md. Sequential, never reused.",
        "MADR sections required: Context, Decision, Consequences. Add Alternatives if ≥ 2 considered.",
        "Body immutable once `status: accepted`. Supersede via new ADR with `supersedes:` set; original gets `superseded_by:`.",
        "Every accepted ADR must be cited from at least one architecture/encyclopedia doc via `related_docs.governed_by`.",
    ],
    related=[
        ("Architecture root", "../architecture/CLAUDE.md"),
        ("Encyclopedia root", "../encyclopedia/CLAUDE.md"),
        ("Project 012 spec", "../projects/012-documentation-overhaul/spec.md"),
    ],
)
add_router("docs/decisions/CLAUDE.md", "decisions.router", "decisions",
           "Decisions — ADRs",
           "Agent router for docs/decisions/. Indexes ADRs in MADR format.",
           DECISIONS_ROUTER_BODY)

RUNBOOKS_ROUTER_BODY = router_body(
    section="runbooks",
    title="Runbooks — How-To Procedures",
    files=_router_files_for("docs/runbooks/"),
    filing_rules=[
        "Numbered steps that are individually verifiable. Each step states the expected observation.",
        "Section order: Scope, Alert/Signal, Severity, Cause (per flavor), Recovery, Verification, Escalation, Changelog.",
        "Group by area if the same surface has multiple runbooks (e.g., `runbooks/salesforce/`).",
    ],
    related=[
        ("Architecture root", "../architecture/CLAUDE.md"),
        ("Reference root", "../reference/CLAUDE.md"),
        ("Project 012 spec", "../projects/012-documentation-overhaul/spec.md"),
    ],
)
add_router("docs/runbooks/CLAUDE.md", "runbooks.router", "runbooks",
           "Runbooks — How-To Procedures",
           "Agent router for docs/runbooks/. Indexes operational procedures.",
           RUNBOOKS_ROUTER_BODY)

# Projects router — manually list (we have nested dirs).
PROJECTS_FILES = [
    ("000-template/spec.md", "Project spec template — copy when starting a new project.", "draft"),
    ("001-postgres-cutover/spec.md", "Postgres cutover initiative (from MySQL) — see also changelog.md.", "draft"),
    ("001-postgres-cutover/changelog.md", "Postgres cutover landing changelog — phase-by-phase notes.", "current"),
    ("002-agent-workbench/spec.md", "Agent workbench (PR evidence + agent memory) hosted MCP.", "draft"),
    ("003-design-system/spec.md", "Design system schema, MCP surface, and shotgun pipeline.", "draft"),
    ("004-mobile-first/spec.md", "Mobile-first frontend — five-device Playwright matrix.", "draft"),
    ("005-observability/spec.md", "Observability rollout — Langfuse, structured logs.", "draft"),
    ("006-orchestrator/spec.md", "PRD-to-PR orchestrator — worktree subprocess pipeline.", "draft"),
    ("007-streaming/spec.md", "Claude Code and Codex streaming plan.", "draft"),
    ("008-compliance-audit/spec.md", "Compliance audit findings and remediation plan.", "draft"),
    ("009-langfuse-integration/spec.md", "Langfuse integration spec.", "draft"),
    ("010-design-system-nested-sections/spec.md", "Design-system schema v2 — nested sections.", "draft"),
    ("011-prd-orchestration/spec.md", "PRD-to-PR orchestration follow-up project.", "draft"),
    ("012-documentation-overhaul/spec.md", "Documentation overhaul — the project that produced this scaffold.", "in-progress"),
]
PROJECTS_ROUTER_BODY = router_body(
    section="projects",
    title="Projects — Per-Initiative Specs",
    files=PROJECTS_FILES,
    filing_rules=[
        "Numbered NNN-<slug>/. Sequential, never renumbered.",
        "Each directory has `spec.md` (required) + optional `phase-N-<slug>.md` + optional `changelog.md`.",
        "Specs are scaffolded via `/plan`. Updates happen here.",
        "Lifecycle: draft → in-progress → shipped → archived (move archived to `docs/projects/archive/`).",
    ],
    related=[
        ("Architecture root", "../architecture/CLAUDE.md"),
        ("Decisions root", "../decisions/CLAUDE.md"),
        ("Project 012 spec", "012-documentation-overhaul/spec.md"),
    ],
)
add_router("docs/projects/CLAUDE.md", "projects.router", "projects",
           "Projects — Per-Initiative Specs",
           "Agent router for docs/projects/. Indexes per-initiative specs and lifecycle rules.",
           PROJECTS_ROUTER_BODY)

REF_ROUTER_BODY = router_body(
    section="reference",
    title="Reference — Flows, MCP, Agents, Tools, Skills, Memory, Webhooks",
    files=[
        ("flows/CLAUDE.md", "Index of flow definitions (coding task, PR comment, Slack, …).", "draft"),
        ("mcp/CLAUDE.md", "Index of hosted and consumed MCP servers.", "draft"),
        ("agents/CLAUDE.md", "Index of agent backends and registry.", "draft"),
        ("tools.md", "Tool registry, executor, budget tracking.", "draft"),
        ("skills.md", "Skill discovery and execution.", "draft"),
        ("memory.md", "Memory stores (chat, repo, user).", "draft"),
        ("webhooks.md", "Webhook adapters (GitHub, Linear, Slack).", "draft"),
        ("config.md", "Pydantic Settings + Infisical keys.", "draft"),
        ("scripts.md", "scripts/ directory reference.", "draft"),
    ],
    filing_rules=[
        "Reference docs document how the code is structured today — not how it should be.",
        "Each `.md` cites source paths in reference-link form.",
        "MCP servers split into `hosted-*` (this repo serves them) and `consumed-*` (external MCP we call).",
    ],
    related=[
        ("API root", "../api/CLAUDE.md"),
        ("Architecture root", "../architecture/CLAUDE.md"),
        ("Encyclopedia root", "../encyclopedia/CLAUDE.md"),
    ],
)
add_router("docs/reference/CLAUDE.md", "reference.router", "reference",
           "Reference Root",
           "Agent router for docs/reference/. Indexes flows, MCP, agents, tools, skills, memory, webhooks reference.",
           REF_ROUTER_BODY)

REF_FLOWS_ROUTER_BODY = router_body(
    section="reference",
    title="Reference — Flows",
    files=[
        (Path(s.md_path).name, s.human_summary[:80], s.status)
        for s in REF_STUBS if s.md_path.startswith("docs/reference/flows/")
    ],
    filing_rules=[
        "One `.md` per flow in `src/neura/flows/`.",
        "Each doc names the trigger, entry source path, state transitions, side effects, failure modes.",
    ],
    related=[
        ("Reference root", "../CLAUDE.md"),
        ("Architecture flow-runner", "../../architecture/flow-runner.md"),
    ],
)
add_router("docs/reference/flows/CLAUDE.md", "reference.flows.router", "reference",
           "Reference — Flows",
           "Agent router for docs/reference/flows/. Indexes per-flow reference docs.",
           REF_FLOWS_ROUTER_BODY)

REF_MCP_ROUTER_BODY = router_body(
    section="reference",
    title="Reference — MCP Servers (hosted + consumed)",
    files=[
        (Path(s.md_path).name, s.human_summary[:80], s.status)
        for s in REF_STUBS if s.md_path.startswith("docs/reference/mcp/")
    ],
    filing_rules=[
        "`hosted-*` files document MCP servers this repo serves at `/mcp/<name>`.",
        "`consumed-*` files document MCP servers configured in `mcp_servers/<name>.yaml` and consumed by agents.",
    ],
    related=[
        ("Reference root", "../CLAUDE.md"),
        ("Architecture mcp-transport", "../../architecture/mcp-transport.md"),
    ],
)
add_router("docs/reference/mcp/CLAUDE.md", "reference.mcp.router", "reference",
           "Reference — MCP",
           "Agent router for docs/reference/mcp/. Indexes hosted and consumed MCP servers.",
           REF_MCP_ROUTER_BODY)

REF_AGENTS_ROUTER_BODY = router_body(
    section="reference",
    title="Reference — Agent Backends",
    files=[
        (Path(s.md_path).name, s.human_summary[:80], s.status)
        for s in REF_STUBS if s.md_path.startswith("docs/reference/agents/")
    ],
    filing_rules=[
        "One `.md` per agent backend in `src/neura/agents/`.",
        "Documents capabilities, configuration, lifecycle, concurrency model, failure modes.",
    ],
    related=[
        ("Reference root", "../CLAUDE.md"),
        ("Architecture agent-backends", "../../architecture/agent-backends.md"),
    ],
)
add_router("docs/reference/agents/CLAUDE.md", "reference.agents.router", "reference",
           "Reference — Agents",
           "Agent router for docs/reference/agents/. Indexes per-backend reference docs.",
           REF_AGENTS_ROUTER_BODY)


# ===== docs-level index + CLAUDE.md =====

INDEX_AND_CLAUDE: list[Stub] = [
    Stub(md_path="docs/index.md", section="docs",
         doc_id="docs.index", title="Neura — Documentation Index",
         type="index", doc_kind="encyclopedia_index", disclosure_group="reference",
         human_summary="Diátaxis landing page — human-facing entry router for the Neura docs tree.",
         machine_summary="Diátaxis landing page — human-facing entry router for the Neura docs tree.",
         systems=["docs-governance"], order=1,
         body_override=INDEX_BODY),
    Stub(md_path="docs/CLAUDE.md", section="docs",
         doc_id="docs.claude", title="Neura — Docs Agent Router",
         type="index", doc_kind="encyclopedia_index", disclosure_group="reference",
         human_summary="Agent-facing entry router for the Neura docs tree — filing rules and navigation table.",
         machine_summary="Agent-facing entry router for the Neura docs tree — filing rules and navigation table.",
         systems=["docs-governance"], order=2,
         body_override=DOCS_CLAUDE_BODY),
]


# ===== Aggregate + run =====

ALL_STUBS = (
    INDEX_AND_CLAUDE
    + ROUTER_STUBS
    + API_STUBS + ENCY_STUBS + DB_STUBS + REF_STUBS
    + ARCH_STUBS_LIST + ADR_STUBS + RUNBOOK_STUBS + PROJECT_STUBS
)

# Extra pairs — for files that already have content but need to be listed in
# the manifest. These were either renamed via git mv in Phase 1.1 or were
# pre-existing. Their frontmatter is fixed up in the follow-up script.
EXTRA_PAIRS = [
    # Migrated runbooks (already had content + HTML pairs):
    {"md_path": "docs/runbooks/agent-e2e-testing.md",
     "html_path": "docs/runbooks/agent-e2e-testing.html",
     "section": "runbooks", "title": "Runbook — Agent E2E Frontend Testing",
     "order": 100,
     "summary": "Migrated runbook for agent-led browser validation of Neura frontend changes."},
    {"md_path": "docs/runbooks/railway-postgres-cutover.md",
     "html_path": "docs/runbooks/railway-postgres-cutover.html",
     "section": "runbooks", "title": "Runbook — Railway Postgres Cutover",
     "order": 101,
     "summary": "Migrated runbook for the Railway Postgres cutover initiative."},
    {"md_path": "docs/runbooks/agent-workbench-r2-setup.md",
     "html_path": "docs/runbooks/agent-workbench-r2-setup.html",
     "section": "runbooks", "title": "Runbook — Agent Workbench R2 Setup",
     "order": 102,
     "summary": "Migrated runbook for setting up Cloudflare R2 for the agent workbench MCP."},
    {"md_path": "docs/runbooks/docs-cli-agent-index.md",
     "html_path": "docs/runbooks/docs-cli-agent-index.html",
     "section": "runbooks", "title": "Runbook — Docs CLI Agent Index",
     "order": 103,
     "summary": "Migrated runbook for the neura docs CLI agent index generation."},
    {"md_path": "docs/runbooks/infisical-railway-sync.md",
     "html_path": "docs/runbooks/infisical-railway-sync.html",
     "section": "runbooks", "title": "Runbook — Infisical / Railway Sync",
     "order": 104,
     "summary": "Migrated runbook for syncing Infisical secrets to Railway."},
    {"md_path": "docs/runbooks/railway-preview-envs.md",
     "html_path": "docs/runbooks/railway-preview-envs.html",
     "section": "runbooks", "title": "Runbook — Railway Preview Envs",
     "order": 105,
     "summary": "Migrated runbook for Railway PR preview environments."},
    {"md_path": "docs/runbooks/railway-preview-postgres-seeding.md",
     "html_path": "docs/runbooks/railway-preview-postgres-seeding.html",
     "section": "runbooks", "title": "Runbook — Railway Preview Postgres Seeding",
     "order": 106,
     "summary": "Migrated runbook for seeding Railway preview-env Postgres from production."},
    # Migrated architecture docs:
    {"md_path": "docs/architecture/connector-readiness.md",
     "html_path": "docs/architecture/connector-readiness.html",
     "section": "architecture", "title": "Connector Readiness — Architecture",
     "order": 50,
     "summary": "Migrated design doc — connector-readiness criteria for new integrations."},
    {"md_path": "docs/architecture/org-brain.md",
     "html_path": "docs/architecture/org-brain.html",
     "section": "architecture", "title": "Org Brain — Architecture",
     "order": 51,
     "summary": "Migrated design doc — org-brain subsystem architecture (ingest, entities, retrieval)."},
    {"md_path": "docs/architecture/postgres-cutover.md",
     "html_path": "docs/architecture/postgres-cutover.html",
     "section": "architecture", "title": "Postgres Cutover — Architecture",
     "order": 52,
     "summary": "Migrated design doc — Postgres cutover architecture (from MySQL)."},
    {"md_path": "docs/architecture/tenant-context-propagation.md",
     "html_path": "docs/architecture/tenant-context-propagation.html",
     "section": "architecture", "title": "Tenant Context Propagation — Architecture",
     "order": 53,
     "summary": "Migrated design doc — tenant context propagation through async boundaries."},
    # Migrated project specs absorbed from root planning docs (already moved):
    {"md_path": "docs/projects/001-postgres-cutover/changelog.md",
     "html_path": "docs/projects/001-postgres-cutover/changelog.html",
     "section": "projects", "title": "001 — Postgres Cutover — Changelog",
     "order": 11,
     "summary": "Phase-by-phase landing changelog for the Postgres cutover initiative."},
    {"md_path": "docs/projects/003-design-system/spec.md",
     "html_path": "docs/projects/003-design-system/spec.html",
     "section": "projects", "title": "003 — Design System",
     "order": 33,
     "summary": "Design system project spec — absorbed from /DESIGN.md (root planning doc)."},
    {"md_path": "docs/projects/006-orchestrator/spec.md",
     "html_path": "docs/projects/006-orchestrator/spec.html",
     "section": "projects", "title": "006 — Orchestrator",
     "order": 66,
     "summary": "PRD-to-PR orchestrator project spec — absorbed from /ORCHESTRATION_PLAN.md."},
    {"md_path": "docs/projects/007-streaming/spec.md",
     "html_path": "docs/projects/007-streaming/spec.html",
     "section": "projects", "title": "007 — Streaming",
     "order": 77,
     "summary": "Claude Code and Codex streaming project spec — absorbed from root planning doc."},
    {"md_path": "docs/projects/008-compliance-audit/spec.md",
     "html_path": "docs/projects/008-compliance-audit/spec.html",
     "section": "projects", "title": "008 — Compliance Audit",
     "order": 88,
     "summary": "Compliance audit project spec — absorbed from /NEURA_COMPLIANCE_REPORT.md."},
    # Project 012 (already exists with full content + frontmatter):
    {"md_path": "docs/projects/012-documentation-overhaul/spec.md",
     "html_path": "docs/projects/012-documentation-overhaul/spec.html",
     "section": "projects", "title": "012. Documentation Overhaul",
     "order": 12,
     "summary": "Project spec for the entire documentation overhaul — north star for the scaffolder, content-filler, and polish agents."},
    # Existing decisions/integrations/pr/templates we keep:
    {"md_path": "docs/decisions/0001-agent-workbench-mcp.md",
     "html_path": "docs/decisions/0001-agent-workbench-mcp.html",
     "section": "decisions", "title": "0001. Agent Workbench MCP",
     "order": 1,
     "summary": "Existing ADR for the agent workbench MCP — kept as-is."},
    {"md_path": "docs/integrations/neura-mcp-claude-md-snippet.md",
     "html_path": "docs/integrations/neura-mcp-claude-md-snippet.html",
     "section": "integrations", "title": "Neura MCP — CLAUDE.md Snippet",
     "order": 1,
     "summary": "Drop-in CLAUDE.md snippet for other Neura repos wiring up Neura's hosted MCP servers."},
    {"md_path": "docs/pr/index.md",
     "html_path": "docs/pr/index.html",
     "section": "reviews", "title": "PR Retrospectives — Index",
     "order": 1, "summary": "Index of PR retrospectives."},
    {"md_path": "docs/pr/66-driver-config.md",
     "html_path": "docs/pr/66-driver-config.html",
     "section": "reviews", "title": "PR #66 — Driver Config",
     "order": 66, "summary": "Retrospective for PR #66."},
    {"md_path": "docs/pr/67-migrations-and-repos.md",
     "html_path": "docs/pr/67-migrations-and-repos.html",
     "section": "reviews", "title": "PR #67 — Migrations + Repos",
     "order": 67, "summary": "Retrospective for PR #67."},
    {"md_path": "docs/pr/68-rls-ci-perf-auth.md",
     "html_path": "docs/pr/68-rls-ci-perf-auth.html",
     "section": "reviews", "title": "PR #68 — RLS CI Perf Auth",
     "order": 68, "summary": "Retrospective for PR #68."},
    {"md_path": "docs/pr/69-railway-ssl.md",
     "html_path": "docs/pr/69-railway-ssl.html",
     "section": "reviews", "title": "PR #69 — Railway SSL",
     "order": 69, "summary": "Retrospective for PR #69."},
    # Templates added in Phase 1.2:
    {"md_path": "docs/decisions/0000-template.md",
     "html_path": "docs/decisions/0000-template.html",
     "section": "decisions", "title": "0000. ADR Template",
     "order": 0, "summary": "MADR template for ADRs."},
    {"md_path": "docs/projects/000-template/spec.md",
     "html_path": "docs/projects/000-template/spec.html",
     "section": "projects", "title": "000 — Project Spec Template",
     "order": 0, "summary": "Template for project specs."},
    {"md_path": "docs/runbooks/_template.md",
     "html_path": "docs/runbooks/_template.html",
     "section": "runbooks", "title": "Runbook Template",
     "order": 0, "summary": "Template for runbooks."},
    {"md_path": "docs/architecture/_template.md",
     "html_path": "docs/architecture/_template.html",
     "section": "architecture", "title": "Architecture Doc Template",
     "order": 0, "summary": "Template for architecture docs."},
    {"md_path": "docs/encyclopedia/_template.md",
     "html_path": "docs/encyclopedia/_template.html",
     "section": "encyclopedia", "title": "Encyclopedia Doc Template",
     "order": 0, "summary": "Template for encyclopedia entries."},
    {"md_path": "docs/api/_template.md",
     "html_path": "docs/api/_template.html",
     "section": "api", "title": "API Reference Doc Template",
     "order": 0, "summary": "Template for API reference docs."},
]


def main_run() -> None:
    gen_main(ALL_STUBS, extra_pairs=EXTRA_PAIRS)
    print(f"\nTotal: {len(ALL_STUBS)} scaffolded stubs + {len(EXTRA_PAIRS)} extra pairs")


if __name__ == "__main__":
    main_run()
