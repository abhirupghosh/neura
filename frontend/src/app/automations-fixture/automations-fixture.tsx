"use client";

/**
 * Dev-only fixture for the ``/automations`` Phase 3 surface. Renders
 * the list + detail page mock-ups against in-memory data so a
 * Playwright screenshot run doesn't need a live backend.
 *
 * The fixture intentionally re-uses the production card component so
 * any visual regression on the card surfaces in the e2e screenshot.
 */

import { useState } from "react";

import { AutomationCard } from "@/components/automations/AutomationCard";
import { InputsForm } from "@/components/automations/InputsForm";
import { defaultInputsFromSchema } from "@/components/automations/schema-defaults";
import { Button } from "@/components/ui/button";
import type { Automation, AutomationRun, JSONSchema } from "@/types/automations";

const NOW = new Date();
function hoursAgo(h: number): string {
  return new Date(NOW.getTime() - h * 60 * 60 * 1000).toISOString();
}
function hoursAhead(h: number): string {
  return new Date(NOW.getTime() + h * 60 * 60 * 1000).toISOString();
}

const FIXTURE_AUTOMATIONS: Automation[] = [
  {
    id: "auto-1",
    kind: "github_ship_brief",
    kind_version: 1,
    scope: "org",
    owner_user_id: "user-1",
    name: "Daily GitHub ship brief",
    description: "Yesterday's merged PRs across the platform repos",
    schedule_cron: "0 9 * * *",
    schedule_tz: "UTC",
    next_run_at: hoursAhead(14),
    paused: false,
    inputs: { repos: ["abhirupghosh/neura"], lookback_hours: 24 },
    model_config: { provider: "deepseek", model_id: "deepseek/deepseek-v4-pro" },
    tool_grants: { mcp_servers: ["github"], dollar_cap: 1, per_server_budget: {} },
    fan_out: null,
    created_at: hoursAgo(168),
    updated_at: hoursAgo(24),
  },
  {
    id: "auto-2",
    kind: "github_ship_brief",
    kind_version: 1,
    scope: "user",
    owner_user_id: "user-1",
    name: "My personal repo brief",
    description: null,
    schedule_cron: "0 18 * * 1-5",
    schedule_tz: "America/New_York",
    next_run_at: hoursAhead(6),
    paused: true,
    inputs: { repos: ["myself/work-notes"], lookback_hours: 12 },
    model_config: { provider: "deepseek", model_id: "deepseek/deepseek-v4-pro" },
    tool_grants: { mcp_servers: ["github"], dollar_cap: 0.25, per_server_budget: {} },
    fan_out: null,
    created_at: hoursAgo(72),
    updated_at: hoursAgo(2),
  },
];

const FIXTURE_RUNS: Record<string, AutomationRun[]> = {
  "auto-1": [
    {
      id: "run-1",
      automation_id: "auto-1",
      scheduled_for: hoursAgo(2),
      started_at: hoursAgo(2),
      finished_at: hoursAgo(1.9),
      status: "succeeded",
      chat_id: 101,
      langfuse_trace_id: "trace-101",
      cost_usd: 0.0123,
      tokens_in: 4200,
      tokens_out: 1800,
      error: null,
      model: "deepseek/deepseek-v4-pro",
    },
    {
      id: "run-2",
      automation_id: "auto-1",
      scheduled_for: hoursAgo(26),
      started_at: hoursAgo(26),
      finished_at: hoursAgo(25.9),
      status: "succeeded",
      chat_id: 100,
      langfuse_trace_id: null,
      cost_usd: 0.011,
      tokens_in: 4100,
      tokens_out: 1700,
      error: null,
      model: "deepseek/deepseek-v4-pro",
    },
    {
      id: "run-3",
      automation_id: "auto-1",
      scheduled_for: hoursAgo(50),
      started_at: hoursAgo(50),
      finished_at: hoursAgo(49.9),
      status: "failed",
      chat_id: 99,
      langfuse_trace_id: null,
      cost_usd: 0,
      tokens_in: 0,
      tokens_out: 0,
      error: { message: "rate-limited by GitHub" },
      model: "deepseek/deepseek-v4-pro",
    },
    {
      id: "run-4",
      automation_id: "auto-1",
      scheduled_for: hoursAgo(74),
      started_at: hoursAgo(74),
      finished_at: hoursAgo(73.9),
      status: "succeeded",
      chat_id: 98,
      langfuse_trace_id: null,
      cost_usd: 0.012,
      tokens_in: 4200,
      tokens_out: 1750,
      error: null,
      model: "deepseek/deepseek-v4-pro",
    },
  ],
  "auto-2": [],
};

const SHIP_BRIEF_SCHEMA: JSONSchema = {
  type: "object",
  title: "ShipBriefInputs",
  properties: {
    repos: {
      type: "array",
      title: "Repos",
      description: "List of `owner/repo` strings to inspect.",
      items: { type: "string" },
    },
    lookback_hours: {
      type: "integer",
      title: "Lookback Hours",
      description: "Window of merged-PR activity to summarize.",
      default: 24,
      minimum: 1,
      maximum: 168,
    },
  },
  required: ["repos"],
};

export function AutomationsFixture() {
  const [inputs, setInputs] = useState<Record<string, unknown>>(() =>
    defaultInputsFromSchema(SHIP_BRIEF_SCHEMA),
  );

  return (
    <div className="mx-auto max-w-4xl space-y-8 px-6 py-10">
      <div>
        <h1 className="text-2xl font-bold">Automations</h1>
        <p className="text-sm text-muted-foreground">
          Dev-only fixture for project 014 / NEURA-614. Lists two automations
          (one org-wide running, one user-scope paused), then renders the
          auto-generated inputs form against the canonical
          <code className="mx-1">github_ship_brief</code> schema.
        </p>
      </div>

      <div className="space-y-2" data-testid="automations-list">
        {FIXTURE_AUTOMATIONS.map((automation) => (
          <AutomationCard
            key={automation.id}
            automation={automation}
            recentRuns={FIXTURE_RUNS[automation.id]}
          />
        ))}
      </div>

      <div className="space-y-2 rounded-lg border bg-card p-4">
        <h2 className="text-lg font-semibold">Create form (auto-generated)</h2>
        <p className="text-xs text-muted-foreground">
          Rendered from <code>ShipBriefInputs.model_json_schema()</code>.
        </p>
        <InputsForm schema={SHIP_BRIEF_SCHEMA} value={inputs} onChange={setInputs} />
        <pre
          data-testid="inputs-preview"
          className="mt-3 overflow-x-auto rounded-md bg-muted/50 p-3 font-mono text-xs"
        >
          {JSON.stringify(inputs, null, 2)}
        </pre>
        <Button disabled>Create (disabled in fixture)</Button>
      </div>
    </div>
  );
}
