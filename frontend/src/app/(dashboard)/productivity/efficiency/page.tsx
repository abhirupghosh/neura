"use client";

import { Suspense, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  submitCalibration,
  useCalibrationCandidates,
  useProductivityEfficiency,
  type EfficiencyGate,
  type EfficiencyPerson,
  type EfficiencyResponse,
} from "@/lib/api/productivity";

import { formatNumber, truncate } from "../_components/format";
import { Panel } from "../_components/panel";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";

export default function ProductivityEfficiencyPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell>{(ctx) => <Efficiency ctx={ctx} />}</ProductivityShell>
    </Suspense>
  );
}

function Efficiency({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, canViewOthers, ownUserId } = ctx;
  const [preview, setPreview] = useState(false);
  const eff = useProductivityEfficiency(
    filters.people,
    { to: win.to, preview: canViewOthers && preview },
    ready,
  );
  const data = eff.data;
  const self = data?.people.find((p) => p.user_id === ownUserId) ?? data?.people[0];
  const many = (data?.people.length ?? 0) > 1;

  return (
    <div className="flex flex-col gap-4">
      {data && !data.gate.passed ? <GateNotice gate={data.gate} preview={data.preview} /> : null}

      <Panel
        title={many ? "Efficiency scores" : "Your efficiency score"}
        description={
          <>
            Always the 30 days up to the end of the selected range. Useful work per unit of
            agent spend, with a small credit for volume. The team median scores about 55.
          </>
        }
        actions={
          canViewOthers ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              {/* Not a <label>: wrapping the switch re-dispatches the click to its hidden
                  input and toggles it straight back, and Base UI replaces the id that
                  htmlFor would need. The switch carries its own aria-label. */}
              <Switch
                checked={preview}
                onCheckedChange={(checked) => setPreview(checked)}
                aria-label="Preview scores"
              />
              <span aria-hidden className="cursor-pointer" onClick={() => setPreview((v) => !v)}>
                Preview before calibration
              </span>
            </div>
          ) : null
        }
        loading={eff.isLoading}
        error={eff.error}
        what="efficiency scores"
        onRetry={() => void eff.mutate()}
        empty={!eff.isLoading && !eff.error && (data?.people.length ?? 0) === 0}
        emptyTitle="No agent sessions in the last 30 days"
        skeletonClassName="h-40"
      >
        {data && many ? (
          <PeopleTable data={data} labelFor={labelFor} />
        ) : self && data ? (
          <ScoreCard person={self} data={data} />
        ) : null}
      </Panel>

      {data && self && !many ? <SupportingMetrics person={self} data={data} /> : null}
      {data && self && !many ? <ModelMix person={self} /> : null}
      {ready ? <CalibrationPanel /> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------

function GateNotice({ gate, preview }: { gate: EfficiencyGate; preview: boolean }) {
  return (
    <Alert variant="warning" data-testid="calibration-gate">
      <AlertTitle>{preview ? "Previewing uncalibrated scores" : "Scores are hidden for now"}</AlertTitle>
      <AlertDescription>
        Scores depend on estimates of how long the work would take without an agent. They stay
        hidden until enough engineers have checked those estimates: {gate.pairs} of 30
        self-reports from {gate.people} of 5 engineers so far. Add yours below.
      </AlertDescription>
    </Alert>
  );
}

const GRADE_COPY: Record<EfficiencyPerson["grade"], string> = {
  scored: "",
  unknown: "Not enough data to score yet",
  calibrating: "Waiting on calibration",
};

function ScoreCard({ person, data }: { person: EfficiencyPerson; data: EfficiencyResponse }) {
  const scored = person.grade === "scored" && person.score !== null;
  return (
    <div className="grid gap-4 sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)]">
      <div className="flex flex-col justify-center" data-testid="efficiency-score">
        {scored ? (
          <div className="text-5xl font-semibold" style={{ fontVariantNumeric: "tabular-nums" }}>
            {formatNumber(person.score, 0)}
          </div>
        ) : (
          <div className="text-lg font-semibold text-muted-foreground">
            {GRADE_COPY[person.grade]}
          </div>
        )}
        <div className="mt-1 text-xs text-muted-foreground">
          {person.useful_sessions >= data.min_useful_sessions
            ? `${person.useful_sessions} useful sessions`
            : `${person.useful_sessions} of ${data.min_useful_sessions} useful sessions needed`}
        </div>
      </div>
      <div className="flex flex-col gap-3">
        <Rating
          label="Efficiency"
          hint="Useful hours per compute unit, against the team median"
          value={person.efficiency}
          raw={person.useful_hours_per_cu}
          median={data.team.median_hours_per_cu}
          unit="h / CU"
        />
        <Rating
          label="Volume"
          hint="Useful hours per active day, against the team median"
          value={person.volume}
          raw={person.useful_hours_per_day}
          median={data.team.median_hours_per_day}
          unit="h / day"
        />
      </div>
    </div>
  );
}

function Rating(props: {
  label: string;
  hint: string;
  value: number | null;
  raw: number | null;
  median: number | null;
  unit: string;
}) {
  const pct = props.value === null ? null : Math.round(props.value * 100);
  return (
    <div className="min-w-0">
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium">{props.label}</span>
        <span className="text-muted-foreground" style={{ fontVariantNumeric: "tabular-nums" }}>
          {formatNumber(props.raw, 2)} {props.unit} · team median {formatNumber(props.median, 2)}
        </span>
      </div>
      <div
        className="mt-1 h-2 overflow-hidden rounded-full bg-muted"
        role="meter"
        aria-label={props.label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct ?? undefined}
        title={props.hint}
      >
        {pct !== null ? <div className="h-full rounded-full bg-chart-1" style={{ width: `${pct}%` }} /> : null}
      </div>
    </div>
  );
}

function SupportingMetrics({ person, data }: { person: EfficiencyPerson; data: EfficiencyResponse }) {
  const tiles: [string, string, string?][] = [
    ["Useful sessions", `${person.useful_sessions} of ${person.root_sessions}`],
    ["Useful hours (estimated)", formatNumber(person.useful_hours, 1)],
    ["Compute units", formatNumber(person.compute_units, 2), "USD at list price, not what we pay"],
    [
      "Merged PRs per day",
      data.github_available ? formatNumber(person.merged_prs_per_day, 2) : "–",
    ],
    ["CU per merged PR", data.github_available ? formatNumber(person.cu_per_merged_pr, 2) : "–"],
    [
      "Stuck-loop rate",
      person.stuck_loop_rate === null ? "–" : `${Math.round(person.stuck_loop_rate * 100)}%`,
      "Sessions that looped or hit dead ends",
    ],
  ];
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
      {tiles.map(([label, value, hint]) => (
        <div key={label} className="min-w-0 rounded-2xl border bg-card p-4" title={hint}>
          <div className="text-xs text-muted-foreground">{label}</div>
          <div className="mt-1 text-2xl font-semibold" style={{ fontVariantNumeric: "tabular-nums" }}>
            {value}
          </div>
        </div>
      ))}
      {person.unpriced_tokens > 0 ? (
        <p className="col-span-full text-xs text-muted-foreground">
          {formatNumber(person.unpriced_tokens)} tokens came from models with no list price yet
          (Grok or Devin), so they aren&apos;t counted in compute units.
        </p>
      ) : null}
    </div>
  );
}

function ModelMix({ person }: { person: EfficiencyPerson }) {
  const entries = Object.entries(person.model_mix).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((s, [, v]) => s + v, 0);
  return (
    <Panel title="Model mix" description="Share of compute units by model" empty={total === 0}>
      <ul className="flex flex-col gap-2 text-sm">
        {entries.map(([model, cu]) => (
          <li key={model} className="flex items-center gap-3">
            <span className="w-48 shrink-0 truncate font-mono text-xs">{model}</span>
            <span className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
              <span
                className="block h-full rounded-full bg-chart-2"
                style={{ width: `${(cu / total) * 100}%` }}
              />
            </span>
            <span className="w-12 text-right text-xs" style={{ fontVariantNumeric: "tabular-nums" }}>
              {Math.round((cu / total) * 100)}%
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function PeopleTable({
  data,
  labelFor,
}: {
  data: EfficiencyResponse;
  labelFor: (id: string) => string;
}) {
  const rows = [...data.people].sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
  return (
    <div className="flex flex-col gap-3">
      {data.team.distribution ? (
        <div className="flex flex-wrap gap-2 text-xs text-muted-foreground" data-testid="score-distribution">
          {Object.entries(data.team.distribution).map(([band, n]) => (
            <span key={band} className="rounded-full border px-2 py-0.5">
              {band}: {n}
            </span>
          ))}
        </div>
      ) : null}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted-foreground">
            <tr>
              <th className="py-2 pr-4 font-medium">Person</th>
              <th className="py-2 pr-4 text-right font-medium">Score</th>
              <th className="py-2 pr-4 text-right font-medium">Useful</th>
              <th className="py-2 pr-4 text-right font-medium">Hours</th>
              <th className="py-2 pr-4 text-right font-medium">CU</th>
              <th className="py-2 pr-4 text-right font-medium">CU / merged PR</th>
              <th className="py-2 text-right font-medium">Stuck</th>
            </tr>
          </thead>
          <tbody style={{ fontVariantNumeric: "tabular-nums" }}>
            {rows.map((p) => (
              <tr key={p.user_id} className="border-t">
                <td className="py-2 pr-4">{truncate(labelFor(p.user_id), 40)}</td>
                <td className="py-2 pr-4 text-right">
                  {p.score !== null ? formatNumber(p.score, 0) : (
                    <span className="text-xs text-muted-foreground">{GRADE_COPY[p.grade]}</span>
                  )}
                </td>
                <td className="py-2 pr-4 text-right">
                  {p.useful_sessions}/{p.root_sessions}
                </td>
                <td className="py-2 pr-4 text-right">{formatNumber(p.useful_hours, 1)}</td>
                <td className="py-2 pr-4 text-right">{formatNumber(p.compute_units, 2)}</td>
                <td className="py-2 pr-4 text-right">{formatNumber(p.cu_per_merged_pr, 2)}</td>
                <td className="py-2 text-right">
                  {p.stuck_loop_rate === null ? "–" : `${Math.round(p.stuck_loop_rate * 100)}%`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------

function CalibrationPanel() {
  const candidates = useCalibrationCandidates();
  const items = candidates.data ?? [];
  return (
    <Panel
      title="Check our estimates"
      description="How many hours would each of these have taken you without an agent? Your answers calibrate everyone's scores, and only you can answer for your own sessions."
      loading={candidates.isLoading}
      error={candidates.error}
      what="sessions to check"
      onRetry={() => void candidates.mutate()}
      empty={!candidates.isLoading && items.length === 0}
      emptyTitle="Nothing to check right now"
      emptyDescription="New sessions show up here after they're summarized."
      skeletonClassName="h-24"
    >
      <ul className="flex flex-col divide-y">
        {items.map((c) => (
          <CandidateRow
            key={c.root_session_id}
            id={c.root_session_id}
            title={c.title}
            meta={[c.tool, c.repo_name].filter(Boolean).join(" · ")}
            onDone={() => void candidates.mutate()}
          />
        ))}
      </ul>
    </Panel>
  );
}

function CandidateRow(props: { id: string; title: string; meta: string; onDone: () => void }) {
  const [hours, setHours] = useState("");
  const [state, setState] = useState<"idle" | "saving" | "error">("idle");
  const value = Number(hours);
  const valid = hours.trim() !== "" && Number.isFinite(value) && value >= 0 && value <= 400;
  async function save() {
    if (!valid) return;
    setState("saving");
    try {
      await submitCalibration(props.id, value);
      props.onDone();
      setState("idle");
    } catch {
      setState("error");
    }
  }
  return (
    <li className="flex flex-wrap items-center gap-3 py-3">
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium">{props.title}</div>
        <div className="text-xs text-muted-foreground">{props.meta}</div>
        {state === "error" ? (
          <div className="text-xs text-destructive">Couldn&apos;t save that. Try again.</div>
        ) : null}
      </div>
      <form
        className="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Input
          type="number"
          inputMode="decimal"
          min={0}
          max={400}
          step={0.25}
          value={hours}
          onChange={(e) => setHours(e.target.value)}
          aria-label={`Hours without an agent for ${props.title}`}
          placeholder="Hours"
          className="w-24"
        />
        <Button type="submit" size="sm" variant="outline" disabled={!valid || state === "saving"}>
          {state === "saving" ? "Saving…" : "Save"}
        </Button>
      </form>
    </li>
  );
}
