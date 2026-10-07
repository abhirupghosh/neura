"use client";

import {
  evidenceState,
  exactEvidence,
  type EvidenceOptions,
} from "@/lib/pipeline";
import type {
  EvidenceTarget,
  ObservationRecord,
  ReleaseRecord,
} from "@/lib/pipeline-types";
import { StateBadge } from "./evidence-record";

export function ServiceEvidence({
  release,
  target,
  records,
  options,
}: {
  release: ReleaseRecord;
  target: EvidenceTarget;
  records: ObservationRecord[];
  options: EvidenceOptions;
}) {
  const rows = exactEvidence(records, release, target, options);
  const signals = (
    ["deployment", "runtime_version", "canary", "shadow"] as const
  ).map((kind) => ({ kind, result: evidenceState(rows, kind, options) }));
  const ciWorkflows = [
    ...new Set(
      rows.flatMap((row) =>
        row.receipt.payload.kind === "ci" ? [row.receipt.payload.workflow] : [],
      ),
    ),
  ];
  return (
    <article className="rounded-lg border border-border bg-card p-4">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-serif text-xl">{target.service}</h3>
        <span className="text-xs text-muted-foreground">
          {target.repository}
        </span>
      </header>
      <p className="mt-2 break-all font-mono text-xs text-muted-foreground">
        {target.commit_sha}
      </p>
      <dl className="mt-4 grid gap-4 sm:grid-cols-2">
        {signals.map(({ kind, result }) => (
          <div key={kind}>
            <dt className="text-xs font-medium capitalize text-muted-foreground">
              {kind.replaceAll("_", " ")}
            </dt>
            <dd className="mt-1 space-y-1">
              <StateBadge state={result.state} />
              <p className="text-sm">{result.label}</p>
              <p className="text-xs text-muted-foreground">{result.reason}</p>
            </dd>
          </div>
        ))}
        {ciWorkflows.length === 0 ? (
          <div>
            <dt className="text-xs text-muted-foreground">GitHub CI</dt>
            <dd className="mt-1">
              <StateBadge state="unknown" />
              <p className="mt-1 text-xs text-muted-foreground">
                No exact-target CI observation.
              </p>
            </dd>
          </div>
        ) : (
          ciWorkflows.map((workflow) => {
            const result = evidenceState(
              rows.filter(
                (row) =>
                  row.receipt.payload.kind === "ci" &&
                  row.receipt.payload.workflow === workflow,
              ),
              "ci",
              options,
            );
            return (
              <div key={workflow}>
                <dt className="text-xs text-muted-foreground">
                  CI · {workflow}
                </dt>
                <dd className="mt-1">
                  <StateBadge state={result.state} />
                  <p className="mt-1 text-sm">{result.label}</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {result.reason}
                  </p>
                </dd>
              </div>
            );
          })
        )}
      </dl>
    </article>
  );
}
