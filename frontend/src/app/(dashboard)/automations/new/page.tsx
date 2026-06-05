"use client";

/**
 * ``/automations/new`` create form (project 014, Phase 3 / NEURA-614).
 *
 * Flow:
 *
 *   1. Fetch ``GET /automations/_kinds`` and render a picker.
 *   2. Once a kind is selected, fetch
 *      ``GET /automations/_defaults/{kind}/{version}`` and feed it
 *      into ``<InputsForm>`` for the auto-generated inputs UI.
 *   3. Schedule + model fields are exposed as plain inputs alongside
 *      the inputs form so the user can override the kind's defaults.
 *   4. POST to ``/api/automations`` and redirect to the detail page.
 *
 * Admin-only per spec (org-scope creates are gated server-side too).
 * Non-admins see a polite redirect prompt — we deliberately avoid the
 * cheeky 403 page since the link may be bookmarked.
 */

import { useMemo, useReducer, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { useSession } from "@/lib/auth/client";
import {
  createAutomation,
  useKindDefaults,
  useKinds,
} from "@/lib/api/automations";
import { InputsForm } from "@/components/automations/InputsForm";
import { defaultInputsFromSchema } from "@/components/automations/schema-defaults";
import { Button } from "@/components/ui/button";
import type {
  AutomationCreatePayload,
  AutomationKindSummary,
} from "@/types/automations";

// ---------------------------------------------------------------------------
// Override state (schedule / model fields, null = mirror the kind's default)
// ---------------------------------------------------------------------------

interface OverrideState {
  schedule_cron: string | null;
  schedule_tz: string | null;
  model_id: string | null;
  dollar_cap: number | null;
  mcp_servers: string | null;
}

const EMPTY_OVERRIDES: OverrideState = {
  schedule_cron: null,
  schedule_tz: null,
  model_id: null,
  dollar_cap: null,
  mcp_servers: null,
};

// ---------------------------------------------------------------------------
// Submission state machine (useReducer)
// ---------------------------------------------------------------------------

interface SubmitState {
  submitting: boolean;
  submitError: string | null;
}

type SubmitAction =
  | { type: "start" }
  | { type: "error"; message: string }
  | { type: "reset" };

function submitReducer(_state: SubmitState, action: SubmitAction): SubmitState {
  switch (action.type) {
    case "start":
      return { submitting: true, submitError: null };
    case "error":
      return { submitting: false, submitError: action.message };
    case "reset":
      return { submitting: false, submitError: null };
  }
}

const SUBMIT_IDLE: SubmitState = { submitting: false, submitError: null };

// ---------------------------------------------------------------------------
// Extracted sub-components
// ---------------------------------------------------------------------------

function NonAdminNotice({ onBack }: { onBack: () => void }) {
  return (
    <div className="space-y-3">
      <Button variant="ghost" size="sm" onClick={onBack} className="-ml-2">
        <ArrowLeft className="mr-1 size-4" />
        Back to automations
      </Button>
      <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
        Only admins can create new automations. Ask an admin to set one up for you.
      </div>
    </div>
  );
}

function KindPickerField({
  activeKind,
  kinds,
  kindsLoading,
  onKindChange,
}: {
  activeKind: AutomationKindSummary | null;
  kinds: AutomationKindSummary[];
  kindsLoading: boolean;
  onKindChange: (kind: AutomationKindSummary) => void;
}) {
  return (
    <div className="space-y-1">
      <label htmlFor="kind" className="text-sm font-medium">
        Kind
      </label>
      {kindsLoading ? (
        <div className="h-10 animate-pulse rounded-md border bg-muted/40" />
      ) : (
        <select
          id="kind"
          data-testid="kind-picker"
          required
          value={activeKind ? `${activeKind.name}@${activeKind.version}` : ""}
          onChange={(e) => {
            const [n, v] = e.target.value.split("@");
            onKindChange({ name: n, version: parseInt(v, 10) });
          }}
          className="w-full rounded-md border bg-background px-3 py-2 text-sm"
        >
          {kinds.length === 0 ? (
            <option value="">No kinds registered</option>
          ) : null}
          {kinds.map((k) => (
            <option key={`${k.name}@${k.version}`} value={`${k.name}@${k.version}`}>
              {k.name} (v{k.version})
            </option>
          ))}
        </select>
      )}
      <p className="text-xs text-muted-foreground">
        New kinds are added by engineers and surface here automatically.
      </p>
    </div>
  );
}

function IdentityFields({
  name,
  description,
  scope,
  onNameChange,
  onDescriptionChange,
  onScopeChange,
}: {
  name: string;
  description: string;
  scope: "org" | "user";
  onNameChange: (v: string) => void;
  onDescriptionChange: (v: string) => void;
  onScopeChange: (v: "org" | "user") => void;
}) {
  return (
    <>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="space-y-1">
          <label htmlFor="name" className="text-sm font-medium">
            Name <span className="text-destructive">*</span>
          </label>
          <input
            id="name"
            data-testid="name-input"
            required
            value={name}
            onChange={(e) => onNameChange(e.target.value)}
            placeholder="Daily GitHub ship brief"
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
          />
        </div>
        <div className="space-y-1">
          <label htmlFor="scope" className="text-sm font-medium">
            Scope
          </label>
          <select
            id="scope"
            data-testid="scope-select"
            value={scope}
            onChange={(e) => onScopeChange(e.target.value as "org" | "user")}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
          >
            <option value="org">Org-wide (everyone sees the brief)</option>
            <option value="user">Just me</option>
          </select>
        </div>
      </div>
      <div className="space-y-1">
        <label htmlFor="description" className="text-sm font-medium">
          Description
        </label>
        <input
          id="description"
          value={description}
          onChange={(e) => onDescriptionChange(e.target.value)}
          placeholder="Optional context for teammates browsing the list."
          className="w-full rounded-md border bg-background px-3 py-2 text-sm"
        />
      </div>
    </>
  );
}

function ScheduleFields({
  scheduleCron,
  scheduleTz,
  onCronChange,
  onTzChange,
}: {
  scheduleCron: string;
  scheduleTz: string;
  onCronChange: (v: string) => void;
  onTzChange: (v: string) => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div className="space-y-1">
        <label htmlFor="cron" className="text-sm font-medium">
          Schedule (crontab)
        </label>
        <input
          id="cron"
          data-testid="cron-input"
          value={scheduleCron}
          onChange={(e) => onCronChange(e.target.value)}
          placeholder="0 9 * * *"
          className="w-full rounded-md border bg-background px-3 py-2 font-mono text-sm"
        />
      </div>
      <div className="space-y-1">
        <label htmlFor="tz" className="text-sm font-medium">
          Timezone (IANA)
        </label>
        <input
          id="tz"
          data-testid="tz-input"
          value={scheduleTz}
          onChange={(e) => onTzChange(e.target.value)}
          placeholder="UTC"
          className="w-full rounded-md border bg-background px-3 py-2 text-sm"
        />
      </div>
    </div>
  );
}

function ModelGrantsFields({
  modelId,
  dollarCap,
  mcpServersText,
  onModelIdChange,
  onDollarCapChange,
  onMcpServersChange,
}: {
  modelId: string;
  dollarCap: number;
  mcpServersText: string;
  onModelIdChange: (v: string) => void;
  onDollarCapChange: (v: number) => void;
  onMcpServersChange: (v: string) => void;
}) {
  return (
    <>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="space-y-1 md:col-span-2">
          <label htmlFor="model" className="text-sm font-medium">
            Model
          </label>
          <input
            id="model"
            data-testid="model-input"
            value={modelId}
            onChange={(e) => onModelIdChange(e.target.value)}
            placeholder="deepseek/deepseek-v4-pro"
            className="w-full rounded-md border bg-background px-3 py-2 font-mono text-sm"
          />
        </div>
        <div className="space-y-1">
          <label htmlFor="cap" className="text-sm font-medium">
            Dollar cap
          </label>
          <input
            id="cap"
            data-testid="cap-input"
            type="number"
            min={0}
            step="0.1"
            value={dollarCap}
            onChange={(e) => onDollarCapChange(parseFloat(e.target.value) || 0)}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
          />
        </div>
      </div>

      <div className="space-y-1">
        <label htmlFor="mcp" className="text-sm font-medium">
          MCP servers
        </label>
        <textarea
          id="mcp"
          data-testid="mcp-input"
          rows={3}
          value={mcpServersText}
          onChange={(e) => onMcpServersChange(e.target.value)}
          placeholder="github"
          className="w-full rounded-md border bg-background px-3 py-2 font-mono text-xs"
        />
        <p className="text-[10px] text-muted-foreground">One server name per line.</p>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function NewAutomationPage() {
  const router = useRouter();
  const { data: session } = useSession();
  const role = (session?.user as { role?: string } | undefined)?.role;
  const isAdmin = role === "admin";

  const { data: kindsData, isLoading: kindsLoading } = useKinds();
  const kinds = kindsData?.kinds ?? [];

  const [selectedKind, setSelectedKind] = useState<AutomationKindSummary | null>(null);
  // Derived "current kind" — prefers explicit selection, falls through
  // to the first registered entry once the list resolves. Avoids
  // setState-in-effect (the eslint config in this repo errors on it).
  const activeKind: AutomationKindSummary | null = selectedKind ?? kinds[0] ?? null;

  const { data: defaults, isLoading: defaultsLoading } = useKindDefaults(
    activeKind?.name,
    activeKind?.version,
  );

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [scope, setScope] = useState<"org" | "user">("org");
  // Each override field is null while we want to mirror the kind's
  // default. The user "overrides" by typing in the field — once non-
  // null, the override sticks even if the kind changes (so an admin
  // tweaking the cron doesn't lose their work when they swap kinds).
  const [overrides, setOverrides] = useState<OverrideState>(EMPTY_OVERRIDES);
  const [inputs, setInputs] = useState<Record<string, unknown>>({});

  const scheduleCron =
    overrides.schedule_cron ?? defaults?.default_schedule_cron ?? "";
  const scheduleTz =
    overrides.schedule_tz ?? defaults?.default_schedule_tz ?? "";
  const modelId =
    overrides.model_id ?? defaults?.default_model_config.model_id ?? "";
  const dollarCap =
    overrides.dollar_cap ?? defaults?.default_tool_grants.dollar_cap ?? 1;
  const mcpServersText =
    overrides.mcp_servers ??
    (defaults?.default_tool_grants.mcp_servers ?? []).join("\n");
  const inputsWithDefaults = useMemo(
    () => (defaults ? { ...defaultInputsFromSchema(defaults.inputs_schema), ...inputs } : inputs),
    [defaults, inputs],
  );

  const [{ submitting, submitError }, dispatchSubmit] = useReducer(
    submitReducer,
    SUBMIT_IDLE,
  );

  const canSubmit = useMemo(() => {
    return Boolean(activeKind && name.trim().length > 0 && !submitting);
  }, [activeKind, name, submitting]);

  if (session && !isAdmin) {
    return <NonAdminNotice onBack={() => router.push("/automations")} />;
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!activeKind) return;
    dispatchSubmit({ type: "start" });
    try {
      const mcpServers = mcpServersText
        .split("\n")
        .map((s) => s.trim())
        .filter((s) => s.length > 0);
      const payload: AutomationCreatePayload = {
        kind: activeKind.name,
        kind_version: activeKind.version,
        scope,
        name: name.trim(),
        description: description.trim() || undefined,
        schedule_cron: scheduleCron || undefined,
        schedule_tz: scheduleTz || undefined,
        inputs: inputsWithDefaults,
        model_config: modelId
          ? {
              ...(defaults?.default_model_config ?? {}),
              model_id: modelId,
            }
          : undefined,
        tool_grants: {
          ...(defaults?.default_tool_grants ?? {}),
          dollar_cap: dollarCap,
          mcp_servers: mcpServers,
        },
      };
      const created = await createAutomation(payload);
      router.push(`/automations/${created.id}`);
    } catch (err) {
      dispatchSubmit({
        type: "error",
        message: (err as Error).message || "Failed to create automation",
      });
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => router.push("/automations")}
          className="-ml-2"
        >
          <ArrowLeft className="mr-1 size-4" />
          All automations
        </Button>
        <h1 className="mt-2 text-2xl font-bold">New automation</h1>
        <p className="text-sm text-muted-foreground">
          Pick a kind, configure inputs and schedule, and the worker takes it from there.
        </p>
      </div>

      <form onSubmit={onSubmit} className="space-y-6" data-testid="new-automation-form">
        <KindPickerField
          activeKind={activeKind}
          kinds={kinds}
          kindsLoading={kindsLoading}
          onKindChange={(kind) => {
            setSelectedKind(kind);
            setInputs({});
          }}
        />

        <IdentityFields
          name={name}
          description={description}
          scope={scope}
          onNameChange={setName}
          onDescriptionChange={setDescription}
          onScopeChange={setScope}
        />

        {/* Inputs form (auto-generated) */}
        <div className="space-y-2 rounded-lg border bg-muted/20 p-4">
          <h2 className="text-sm font-semibold">Inputs</h2>
          {defaultsLoading || !defaults ? (
            <div className="h-20 animate-pulse rounded-md bg-muted/40" />
          ) : (
            <InputsForm
              key={`${defaults.kind}@${defaults.version}`}
              schema={defaults.inputs_schema}
              value={inputsWithDefaults}
              onChange={setInputs}
            />
          )}
        </div>

        <ScheduleFields
          scheduleCron={scheduleCron}
          scheduleTz={scheduleTz}
          onCronChange={(v) => setOverrides((prev) => ({ ...prev, schedule_cron: v }))}
          onTzChange={(v) => setOverrides((prev) => ({ ...prev, schedule_tz: v }))}
        />

        <ModelGrantsFields
          modelId={modelId}
          dollarCap={dollarCap}
          mcpServersText={mcpServersText}
          onModelIdChange={(v) => setOverrides((prev) => ({ ...prev, model_id: v }))}
          onDollarCapChange={(v) => setOverrides((prev) => ({ ...prev, dollar_cap: v }))}
          onMcpServersChange={(v) => setOverrides((prev) => ({ ...prev, mcp_servers: v }))}
        />

        {submitError ? (
          <div
            data-testid="submit-error"
            className="rounded-md border border-surface-error-border bg-surface-error p-3 text-xs text-surface-error-foreground"
          >
            {submitError}
          </div>
        ) : null}

        <div className="flex justify-end gap-2">
          <Button variant="outline" asChild>
            <Link href="/automations">Cancel</Link>
          </Button>
          <Button type="submit" disabled={!canSubmit} data-testid="submit-button">
            {submitting ? "Creating…" : "Create automation"}
          </Button>
        </div>
      </form>
    </div>
  );
}
