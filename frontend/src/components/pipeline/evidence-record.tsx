"use client";

import { createContext, useContext } from "react";

import type { ReactNode } from "react";
import {
  booleanLabel,
  evidenceState,
  payloadSummary,
  providerEvidenceURL,
  sameTarget,
  type EvidenceOptions,
  type EvidenceState,
} from "@/lib/pipeline";
import type { ObservationRecord } from "@/lib/pipeline-types";
import { cn } from "@/lib/utils";

export const EvidenceSourceNames = createContext<Record<string, string>>({});

export function StateBadge({
  state,
}: {
  state: EvidenceState["state"] | "unbound";
}) {
  return (
    <span
      className={cn(
        "inline-flex rounded-md border px-2 py-0.5 text-xs font-medium",
        state === "conflicting"
          ? "border-surface-error-border bg-surface-error text-surface-error-foreground"
          : state === "stale" || state === "insufficient"
            ? "border-surface-warning-border bg-surface-warning text-surface-warning-foreground"
            : state === "observed"
              ? "border-surface-info-border bg-surface-info text-surface-info-foreground"
              : "border-border bg-muted text-muted-foreground",
      )}
    >
      {state}
    </span>
  );
}
export function LedgerEmpty({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-dashed border-border p-6 text-center">
      <h3 className="font-serif text-lg text-foreground">{title}</h3>
      <p className="mx-auto mt-2 max-w-lg text-sm text-muted-foreground">
        {children}
      </p>
    </div>
  );
}
export function EvidenceTime({ value }: { value: string }) {
  const parsed = Date.parse(value);
  return (
    <time dateTime={value} className="break-words">
      {Number.isFinite(parsed)
        ? new Date(parsed).toISOString().replace("T", " ")
        : "Unknown time"}
    </time>
  );
}
function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 break-words text-sm text-foreground">{children}</dd>
    </div>
  );
}
function Commit({ value }: { value: string | null }) {
  return value ? (
    <code className="break-all text-xs">{value}</code>
  ) : (
    <>Unknown</>
  );
}

export function EvidenceRecord({
  row,
  records,
  options,
  onEvidence,
}: {
  row: ObservationRecord;
  records: ObservationRecord[];
  options: EvidenceOptions;
  onEvidence?: (id: string) => void;
}) {
  const sourceNames = useContext(EvidenceSourceNames);
  const payload = row.receipt.payload;
  const target = row.receipt.target;
  const related = records.filter(
    (r) =>
      r.project_id === row.project_id &&
      r.receipt.release_id === row.receipt.release_id &&
      sameTarget(r.receipt.target, target),
  );
  const assessment = evidenceState(
    [row, ...related.filter((r) => r.receipt.payload.kind !== payload.kind)],
    payload.kind,
    options,
  );
  const link = "url" in payload ? providerEvidenceURL(payload.url) : null;
  return (
    <details
      id={`evidence-${row.id}`}
      className="group scroll-mt-6 rounded-lg border border-border bg-card"
    >
      <summary className="feel-press flex cursor-pointer flex-wrap items-center gap-2 rounded-lg p-4 text-sm hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:bg-muted">
        <span className="min-w-0 flex-1">
          <span className="block font-medium">{payloadSummary(payload)}</span>
          <span className="mt-1 block break-words text-xs text-muted-foreground">
            {target
              ? `${target.environment} · ${target.service} · ${target.repository}`
              : "Unbound project observation"}
          </span>
        </span>
        <StateBadge
          state={
            target && row.receipt.release_id ? assessment.state : "unbound"
          }
        />
        <span className="text-xs text-muted-foreground">
          <EvidenceTime value={row.receipt.observed_at} />
        </span>
      </summary>
      <div className="space-y-4 border-t border-border p-4">
        <p className="text-xs text-muted-foreground">
          {target
            ? assessment.reason
            : "Operational observation only; not release evidence."}
        </p>
        <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {payload.kind === "deployment" && (
            <>
              <Field label="Railway deployment">{payload.deployment_id}</Field>
              <Field label="Reported deployment status">{payload.status}</Field>
              <Field label="Reported repository / ref">
                {payload.reported_repository ?? "Unknown"} /{" "}
                {payload.reported_ref ?? "Unknown"}
              </Field>
              <Field label="Provider created">
                <EvidenceTime value={payload.provider_created_at ?? ""} />
              </Field>
              <Field label="Provider updated">
                <EvidenceTime value={payload.provider_updated_at ?? ""} />
              </Field>
              <Field label="Provider status updated">
                <EvidenceTime
                  value={payload.provider_status_updated_at ?? ""}
                />
              </Field>
              <Field label="Provider-reported commit">
                <Commit value={payload.reported_commit_sha} />
              </Field>
            </>
          )}
          {payload.kind === "ci" && (
            <>
              <Field label="Workflow">{payload.workflow}</Field>
              <Field label="GitHub run / attempt">
                {payload.run_id} / {payload.attempt}
              </Field>
              <Field label="Status / conclusion">
                {payload.status} / {payload.conclusion}
              </Field>
              <Field label="Provider-reported commit">
                <Commit value={payload.reported_commit_sha} />
              </Field>
            </>
          )}
          {payload.kind === "runtime_version" && (
            <>
              <Field label="Runtime-observed commit">
                <Commit value={payload.observed_commit_sha} />
              </Field>
              <Field label="Readiness response">{payload.readiness}</Field>
              <Field label="Probe endpoint">{payload.endpoint}</Field>
              <Field label="HTTP / duration">
                {payload.http_status ?? "Unknown"} /{" "}
                {payload.duration_ms === null
                  ? "Unknown"
                  : `${payload.duration_ms} ms`}
              </Field>
            </>
          )}
          {payload.kind === "canary" && (
            <>
              <Field label="Read-only journey">
                Sign in → Feed/tickets → fixture read
              </Field>
              <Field label="Run">{payload.run_id}</Field>
              <Field label="Journey definition">
                {payload.definition_version ?? "Unversioned"}
              </Field>
              <Field label="Definition digest">
                {payload.definition_digest ?? "Unproven"}
              </Field>
              {(payload.runtime_versions ?? []).map((version) => (
                <Field
                  key={version.service}
                  label={`Authenticated runtime · ${version.service}`}
                >
                  {version.repository}{" "}
                  <Commit value={version.observed_commit_sha} />
                  Run {version.request_correlation}
                </Field>
              ))}
              <Field label="Identity reference">
                {payload.identity_reference}
              </Field>
              <Field label="Fixture reference">
                {payload.fixture_reference}
              </Field>
              {payload.steps.map((step) => (
                <Field key={step.step} label={step.step.replaceAll("_", " ")}>
                  {step.verdict}
                  {step.duration_ms !== null && ` · ${step.duration_ms} ms`}
                  {step.error_code &&
                    ` · ${step.error_code.replaceAll("_", " ")}`}
                </Field>
              ))}
            </>
          )}
          {payload.kind === "feature" && (
            <>
              <Field label="Feature">{payload.feature_key}</Field>
              <Field label="Observed enabled">
                {booleanLabel(payload.enabled)}
              </Field>
              <Field label="Expected enabled">
                {booleanLabel(payload.expected_enabled)}
              </Field>
            </>
          )}
          {payload.kind === "dependency" && (
            <>
              <Field label="Dependency">{payload.dependency_id}</Field>
              <Field label="Availability">{payload.availability}</Field>
              <Field label="Observed version">
                {payload.observed_version ?? "Unknown"}
              </Field>
              <Field label="Version provenance">
                {payload.version_source.replaceAll("_", " ")}
              </Field>
            </>
          )}
          {payload.kind === "approval" && (
            <>
              <Field label="Approval gate">{payload.gate_id}</Field>
              <Field label="Tenant">
                {payload.tenant_name ?? payload.tenant_id ?? "Unscoped"}
              </Field>
              <Field label="Runtime cohort">
                {payload.runtime_cohort_name ??
                  payload.runtime_cohort ??
                  "Unscoped"}
              </Field>
              <Field label="Observed runtime commit">
                <Commit value={payload.observed_commit_sha ?? null} />
              </Field>
              <Field label="Configured">
                {booleanLabel(payload.configured)}
              </Field>
              <Field label="Effective">{booleanLabel(payload.effective)}</Field>
              <Field label="Used">{booleanLabel(payload.used)}</Field>
              <Field label="Run">{payload.run_id ?? "Unknown"}</Field>
            </>
          )}
          {payload.kind === "provider_sync" && (
            <>
              <Field label="Provider">{payload.provider}</Field>
              <Field label="Collection outcome">{payload.outcome}</Field>
              <Field label="Records seen">{payload.records_seen}</Field>
              {payload.error_code && (
                <Field label="Error code">
                  {payload.error_code.replaceAll("_", " ")}
                </Field>
              )}
            </>
          )}
          {payload.kind === "shadow" && (
            <>
              <Field label="Policy">{payload.policy_id}</Field>
              <Field label="Policy version">
                {payload.policy_version ?? "Unversioned"}
              </Field>
              <Field label="Policy digest">
                {payload.policy_digest ?? "Unproven"}
              </Field>
              <Field label="Aggregate assessment">
                {payload.assessment_id ?? "Not linked"}
              </Field>
              <Field label="Input digest">
                {payload.input_digest ?? "Unproven"}
              </Field>
              <Field label="Advisory verdict">{payload.verdict}</Field>
            </>
          )}
        </dl>
        {payload.kind === "shadow" && (
          <ul className="space-y-3" aria-label="Shadow decision reasons">
            {payload.rules.map((rule) => (
              <li
                key={rule.rule_id}
                className="rounded-md bg-muted/50 p-3 text-sm"
              >
                <div className="font-medium">
                  {rule.rule_id} · {rule.verdict}
                </div>
                <p className="mt-1 text-muted-foreground">
                  {rule.reason_code.replaceAll("_", " ")}
                </p>
                <div className="mt-2 flex flex-wrap gap-3">
                  {rule.evidence_ids.map((id) =>
                    related.some((r) => r.id === id) ? (
                      <a
                        key={id}
                        href={`#evidence-${id}`}
                        onClick={(event) => {
                          if (onEvidence) {
                            event.preventDefault();
                            onEvidence(id);
                          }
                        }}
                        className="feel-press break-all text-xs text-interactive underline underline-offset-4 hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:opacity-70"
                      >
                        Evidence {id}
                      </a>
                    ) : (
                      <span
                        key={id}
                        className="break-all text-xs text-muted-foreground"
                      >
                        Evidence {id} · not loaded for this target
                      </span>
                    ),
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
        {payload.kind === "approval" && (
          <p className="text-xs text-muted-foreground">
            Configured does not prove effective; effective does not prove used.
            Each value belongs to this observation, not to another run or time.
            Unscoped receipts do not establish tenant/runtime cohort
            propagation.
          </p>
        )}
        {payload.kind === "canary" && (
          <p className="text-xs text-muted-foreground">
            Same-run runtime proof is shown only when present. This receipt is
            not aggregate production health.
          </p>
        )}
        {link && (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="feel-press inline-flex text-sm text-interactive underline underline-offset-4 hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:opacity-70"
          >
            Open {payload.kind === "ci" ? "GitHub" : "Railway"} evidence
            <span className="sr-only"> (opens a new tab)</span>
          </a>
        )}
        {"url" in payload && payload.url && !link && (
          <p className="text-xs text-muted-foreground">
            Provider link withheld: origin or URL is not allowlisted.
          </p>
        )}
        <dl className="grid gap-4 border-t border-border pt-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Observation ID">{row.id}</Field>
          <Field label="Source / event">
            {sourceNames[
              `${row.receipt.source_id}:${row.producer.producer_id}`
            ] && (
              <span className="block">
                {
                  sourceNames[
                    `${row.receipt.source_id}:${row.producer.producer_id}`
                  ]
                }
              </span>
            )}
            {row.receipt.source_id} / {row.receipt.source_event_id}
          </Field>
          <Field label="Producer / trust">
            {row.producer.producer_id} /{" "}
            {row.producer.trust.replaceAll("_", " ")}
          </Field>
          <Field label="Observed">
            <EvidenceTime value={row.receipt.observed_at} />
          </Field>
          <Field label="Ingested">
            <EvidenceTime value={row.ingested_at} />
          </Field>
          <Field label="Retention expires">
            <EvidenceTime value={row.expires_at} />
          </Field>
          {target && (
            <Field label="Exact release target commit">
              <Commit value={target.commit_sha} />
            </Field>
          )}
        </dl>
      </div>
    </details>
  );
}
