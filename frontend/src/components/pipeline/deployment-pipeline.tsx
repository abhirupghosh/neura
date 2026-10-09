"use client";

import { useEffect, useState } from "react";
import useSWR from "swr";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  exactEvidence,
  getPlaneHistory,
  getPlaneReleases,
  getPlaneSnapshot,
  getPlaneAssessments,
  getPlaneSourceNames,
  projectEnvironments,
  releaseRuntimeAssessment,
  PLANE_PAGE_SIZE,
  type EvidenceOptions,
  type PlaneQuery,
} from "@/lib/pipeline";
import type { ObservationRecord, PlaneEnvironment } from "@/lib/pipeline-types";
import {
  EvidenceRecord,
  EvidenceSourceNames,
  EvidenceTime,
  LedgerEmpty,
  StateBadge,
} from "./evidence-record";
import { ServiceEvidence } from "./service-evidence";
import { useLedger } from "./use-ledger";

const inputClass =
  "feel-press min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground hover:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";
function LedgerError({ error, retry }: { error: Error; retry: () => unknown }) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-surface-error-border bg-surface-error p-4 text-sm text-surface-error-foreground"
    >
      <p>{error.message}</p>
      <Button
        variant="outline"
        size="sm"
        onClick={() => void retry()}
        className="mt-3"
      >
        Retry evidence
      </Button>
    </div>
  );
}
function Loading() {
  return (
    <p
      role="status"
      className="animate-pulse p-4 text-sm text-muted-foreground"
    >
      Loading evidence ledger…
    </p>
  );
}
function PageControls({
  ledger,
}: {
  ledger: {
    rows: { id: string }[];
    hasMore: boolean;
    loading: boolean;
    capped: boolean;
    complete: boolean;
    loadMore: () => unknown;
  };
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-muted-foreground">
      <p role="status">
        {ledger.rows.length} records loaded
        {ledger.capped
          ? " · session limit reached; narrow the observation time"
          : ledger.complete
            ? " · retained history loaded"
            : " · partial history"}
      </p>
      {ledger.hasMore && (
        <Button
          variant="outline"
          size="sm"
          disabled={ledger.loading}
          onClick={() => void ledger.loadMore()}
        >
          {ledger.loading ? "Loading…" : `Load older (${PLANE_PAGE_SIZE})`}
        </Button>
      )}
    </div>
  );
}

export function DeploymentPipeline({ projectId }: { projectId: string }) {
  const [capturedAt, setCapturedAt] = useState(() => new Date().toISOString());
  const [clock, setClock] = useState(() => Date.now());
  const [historicalAt, setHistoricalAt] = useState<string | null>(null);
  const [timeInput, setTimeInput] = useState("");
  const [timeError, setTimeError] = useState("");
  const [requestedEnvironment, setRequestedEnvironment] =
    useState<PlaneEnvironment | null>(null);
  const [requestedRelease, setRequestedRelease] = useState("");
  const [tab, setTab] = useState("releases");
  const [historyScope, setHistoryScope] = useState("release");
  const [focusedEvidence, setFocusedEvidence] = useState<string | null>(null);
  useEffect(() => {
    const timer = setInterval(() => setClock(Date.now()), 30000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!focusedEvidence || tab !== "history") return;
    const timer = setTimeout(() => {
      const details = document.getElementById(
        `evidence-${focusedEvidence}`,
      ) as HTMLDetailsElement | null;
      if (!details) return;
      details.open = true;
      details.querySelector("summary")?.focus();
      details.scrollIntoView?.({ block: "nearest" });
    }, 0);
    return () => clearTimeout(timer);
  }, [focusedEvidence, tab, historyScope]);
  const query: PlaneQuery = {
    known_at: capturedAt,
    as_of: historicalAt ?? capturedAt,
  };
  const snapshot = useSWR(
    ["deployment-plane", projectId, query.known_at, query.as_of],
    () => getPlaneSnapshot(projectId, query),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  const releases = useLedger(
    snapshot.data ? `${projectId}:releases` : null,
    query,
    (q) => getPlaneReleases(projectId, q),
  );
  const config = snapshot.data?.config.config;
  const environments = projectEnvironments(
    config?.services ?? [],
    releases.rows,
  );
  const environment =
    requestedEnvironment && environments.includes(requestedEnvironment)
      ? requestedEnvironment
      : environments[0];
  const availableReleases = releases.rows.filter((release) =>
    release.manifest.services.some(
      (target) => target.environment === environment,
    ),
  );
  const release =
    availableReleases.find((r) => r.id === requestedRelease) ??
    availableReleases[0];
  const history = useLedger(
    release ? `${projectId}:release:${release.id}` : null,
    query,
    (q) => getPlaneHistory(projectId, release?.id ?? null, q),
  );
  const operational = useLedger(
    tab === "history" && historyScope === "project"
      ? `${projectId}:observations`
      : null,
    query,
    (q) => getPlaneHistory(projectId, null, q),
  );
  const assessments = useLedger(
    release && tab === "releases"
      ? `${projectId}:assessments:${release.id}`
      : null,
    query,
    (q) => getPlaneAssessments(projectId, release!, q),
  );
  const sources = useLedger(
    release ? `${projectId}:source-names` : null,
    query,
    (q) => getPlaneSourceNames(projectId, q),
  );
  const sourceNames: Record<string, string> = {};
  for (const row of sources.rows) {
    if (row.registration.kind === "source") {
      const key = `${row.registration.definition.source_id}:${row.registration.definition.producer_id}`;
      sourceNames[key] ??= row.registration.name;
    }
  }
  const options: EvidenceOptions = {
    asOf: historicalAt ? Date.parse(historicalAt) : clock,
    knownAt: Date.parse(capturedAt),
    now: clock,
    freshnessSeconds: config?.freshness_seconds ?? 900,
    complete: history.complete,
    assessments: assessments.rows,
  };
  const targets =
    release?.manifest.services.filter(
      (target) => target.environment === environment,
    ) ?? [];
  const runtime = releaseRuntimeAssessment(
    release,
    environment,
    history.rows,
    options,
  );
  const records = release
    ? targets.flatMap((target) =>
        exactEvidence(history.rows, release, target, options),
      )
    : [];
  const filtered = (kind: ObservationRecord["receipt"]["payload"]["kind"]) =>
    records.filter((row) => row.receipt.payload.kind === kind);
  const refresh = () => {
    const now = Date.now();
    setClock(now);
    setCapturedAt(new Date(now).toISOString());
  };
  const openEvidence = (id: string) => {
    setFocusedEvidence(id);
    setHistoryScope("release");
    setTab("history");
  };
  const recordList = (
    rows: ObservationRecord[],
    title: string,
    empty: string,
  ) => (
    <>
      {rows.length ? (
        <div className="space-y-3">
          {rows.map((row) => (
            <EvidenceRecord
              key={row.id}
              row={row}
              records={history.rows}
              options={options}
              onEvidence={openEvidence}
            />
          ))}
        </div>
      ) : history.loading ? (
        <Loading />
      ) : (
        <LedgerEmpty title={title}>{empty}</LedgerEmpty>
      )}
    </>
  );

  return (
    <EvidenceSourceNames.Provider value={sourceNames}>
      <main className="mx-auto w-full max-w-7xl space-y-6 p-4 font-sans text-foreground sm:p-6 lg:p-8">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="font-serif text-3xl">Pipeline</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Observed releases, not inferred health.
            </p>
          </div>
          <Button variant="outline" onClick={refresh}>
            <RefreshCw className="size-4" aria-hidden="true" />
            Refresh ledger
          </Button>
        </header>
        <div className="rounded-lg border border-surface-info-border bg-surface-info p-4 text-sm text-surface-info-foreground">
          <span className="font-medium">Advisory only.</span> Deployment success
          is not runtime acceptance. No deploy, rollback, or feature changes are
          available here.
        </div>
        <details className="rounded-lg border border-border bg-card p-4">
          <summary className="feel-press cursor-pointer text-sm font-medium hover:text-interactive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:opacity-80">
            Observation window
          </summary>
          <div className="mt-4 space-y-3">
            <p className="text-xs text-muted-foreground">
              Known at <EvidenceTime value={capturedAt} />. Pages share this
              ingestion boundary.{" "}
              {historicalAt ? (
                <>
                  Observed by <EvidenceTime value={historicalAt} />.
                </>
              ) : (
                "Freshness assessed now; refresh to see new receipts."
              )}{" "}
              Retention expiry still applies to historical reads.
            </p>
            <form
              className="flex flex-wrap items-end gap-3"
              onSubmit={(event) => {
                event.preventDefault();
                const parsed = Date.parse(timeInput);
                if (!Number.isFinite(parsed) || parsed > Date.now()) {
                  setTimeError("Choose a valid time no later than now.");
                  return;
                }
                setTimeError("");
                setHistoricalAt(new Date(parsed).toISOString());
              }}
            >
              <label className="min-w-0 flex-1 text-xs text-muted-foreground">
                Evidence observed by (local time)
                <input
                  type="datetime-local"
                  value={timeInput}
                  onChange={(event) => setTimeInput(event.target.value)}
                  className={`mt-1 ${inputClass}`}
                />
              </label>
              <Button type="submit" variant="outline">
                View time
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setHistoricalAt(null);
                  setTimeInput("");
                  setTimeError("");
                  refresh();
                }}
              >
                Return to now
              </Button>
            </form>
            {timeError && (
              <p role="alert" className="text-sm text-surface-error-foreground">
                {timeError}
              </p>
            )}
          </div>
        </details>
        {snapshot.isLoading && <Loading />}
        {snapshot.error && (
          <LedgerError error={snapshot.error} retry={() => snapshot.mutate()} />
        )}
        {snapshot.data && (
          <>
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-border bg-card p-4">
                <p className="text-xs text-muted-foreground">
                  Collection setting
                </p>
                <p className="mt-1 text-sm font-medium">
                  {config?.collection_enabled
                    ? "Project enabled"
                    : "Project disabled"}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  Process opt-in and successful collection are separate
                  evidence.
                </p>
              </div>
              <div className="rounded-lg border border-border bg-card p-4">
                <p className="text-xs text-muted-foreground">
                  Runtime acceptance · {environment ?? "unbound"}
                </p>
                <p className="mt-1 text-sm font-medium">{runtime.label}</p>
                <div className="mt-2">
                  <StateBadge state={runtime.state} />
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {runtime.reason}
                </p>
              </div>
              <div className="rounded-lg border border-border bg-card p-4">
                <p className="text-xs text-muted-foreground">
                  Dependency coverage
                </p>
                <p className="mt-1 text-sm font-medium">Unknown</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {config?.dependencies.length ?? 0} explicitly inventoried; not
                  proof of complete coverage.
                </p>
              </div>
            </div>
            {snapshot.data.config.id === null && (
              <LedgerEmpty title="Project is unbound">
                No deployment-plane configuration has been recorded. Release
                receipts, if any, remain independently inspectable; topology and
                collection are unknown.
              </LedgerEmpty>
            )}
            {releases.error && (
              <LedgerError error={releases.error} retry={releases.retry} />
            )}
            {releases.loading && !releases.rows.length && <Loading />}
            {environments.length ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="text-xs text-muted-foreground">
                  Environment
                  <select
                    value={environment}
                    onChange={(event) =>
                      setRequestedEnvironment(
                        event.target.value as PlaneEnvironment,
                      )
                    }
                    className={`mt-1 ${inputClass}`}
                  >
                    {environments.map((env) => (
                      <option key={env} value={env}>
                        {env}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="text-xs text-muted-foreground">
                  Immutable release
                  <select
                    value={release?.id ?? ""}
                    onChange={(event) =>
                      setRequestedRelease(event.target.value)
                    }
                    disabled={!availableReleases.length}
                    className={`mt-1 ${inputClass}`}
                  >
                    {!availableReleases.length && (
                      <option value="">No release recorded</option>
                    )}
                    {availableReleases.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name} · {r.id}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            ) : (
              !releases.loading && (
                <LedgerEmpty title="No environments recorded">
                  Environments come only from this project&apos;s service
                  bindings and release manifests.
                </LedgerEmpty>
              )
            )}
            <PageControls ledger={releases} />
            <Tabs
              value={tab}
              onValueChange={(value) => setTab(String(value))}
              className="gap-4"
            >
              <div className="overflow-x-auto">
                <TabsList aria-label="Deployment evidence views">
                  {["releases", "canaries", "features", "history"].map(
                    (value) => (
                      <TabsTrigger
                        key={value}
                        value={value}
                        className="capitalize"
                      >
                        {value}
                      </TabsTrigger>
                    ),
                  )}
                </TabsList>
              </div>
              <TabsContent value="releases" className="space-y-5">
                {!release ? (
                  <LedgerEmpty title="No release recorded">
                    No immutable manifest is available in this environment.
                    Repository counts and PR counts cannot establish readiness.
                  </LedgerEmpty>
                ) : (
                  <>
                    <section className="space-y-3 rounded-lg border border-border bg-card p-4">
                      <h2 className="font-serif text-2xl">{release.name}</h2>
                      <dl className="grid gap-3 text-xs text-muted-foreground sm:grid-cols-2">
                        <div>
                          <dt>Release ID</dt>
                          <dd className="mt-1 break-all font-mono text-foreground">
                            {release.id}
                          </dd>
                        </div>
                        <div>
                          <dt>Recorded</dt>
                          <dd className="mt-1">
                            <EvidenceTime value={release.created_at} />
                          </dd>
                        </div>
                        <div className="sm:col-span-2">
                          <dt>Immutable manifest digest</dt>
                          <dd className="mt-1 break-all font-mono text-foreground">
                            {release.manifest_hash}
                          </dd>
                        </div>
                      </dl>
                      <details>
                        <summary className="feel-press cursor-pointer text-sm text-interactive hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:opacity-70">
                          All repository commits (
                          {release.manifest.repositories.length})
                        </summary>
                        <ul className="mt-3 space-y-2">
                          {release.manifest.repositories.map((repository) => (
                            <li key={repository.repository} className="text-sm">
                              <span className="block">
                                {repository.repository}
                              </span>
                              <code className="block break-all text-xs text-muted-foreground">
                                {repository.commit_sha}
                              </code>
                            </li>
                          ))}
                        </ul>
                      </details>
                    </section>
                    {history.loading && !history.rows.length && <Loading />}
                    <section
                      className="space-y-3 rounded-lg border border-border bg-card p-4"
                      aria-label="Aggregate policy assessments"
                    >
                      <h3 className="font-serif text-xl">Shadow policy</h3>
                      <p className="text-xs text-muted-foreground">
                        Historical advisory assessments, not readiness or
                        permission to deploy.
                      </p>
                      {assessments.loading && <Loading />}
                      {assessments.error && (
                        <LedgerError
                          error={assessments.error}
                          retry={assessments.retry}
                        />
                      )}
                      {!assessments.rows.length &&
                        !assessments.loading &&
                        !assessments.error && (
                          <LedgerEmpty title="No policy assessment">
                            Coverage is unknown.
                          </LedgerEmpty>
                        )}
                      {assessments.rows.map((row) => (
                        <details
                          key={row.id}
                          className="rounded-md border border-border p-3 text-sm"
                        >
                          <summary className="feel-press cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                            {row.assessment.policy.policy_id} ·{" "}
                            {row.assessment.policy.version} ·{" "}
                            {row.assessment.decision.replaceAll("_", " ")}
                          </summary>
                          <dl className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
                            <div>
                              <dt>Evaluated</dt>
                              <dd>
                                <EvidenceTime
                                  value={row.assessment.evaluated_at}
                                />
                              </dd>
                            </div>
                            <div>
                              <dt>Known by</dt>
                              <dd>
                                <EvidenceTime value={row.assessment.known_at} />
                              </dd>
                            </div>
                            <div>
                              <dt>Policy source</dt>
                              <dd>{row.assessment.policy.source_reference}</dd>
                            </div>
                            <div>
                              <dt>Input receipts</dt>
                              <dd>
                                {row.assessment.input_evidence_ids.length}
                              </dd>
                            </div>
                            <div className="sm:col-span-2">
                              <dt>Policy / input digests</dt>
                              <dd className="break-all font-mono">
                                {row.assessment.policy.digest}
                                <br />
                                {row.assessment.input_digest}
                              </dd>
                            </div>
                          </dl>
                          <ul className="mt-3 space-y-2">
                            {row.assessment.services.map((service) => (
                              <li
                                key={`${service.target.repository}:${service.target.environment}:${service.target.service}`}
                              >
                                {service.target.environment} ·{" "}
                                {service.target.service} ·{" "}
                                {service.decision.replaceAll("_", " ")}
                              </li>
                            ))}
                          </ul>
                        </details>
                      ))}
                      {assessments.rows.length > 0 && (
                        <PageControls ledger={assessments} />
                      )}
                    </section>
                    <section
                      aria-label="Per-service evidence"
                      className="grid gap-4 lg:grid-cols-2"
                    >
                      {targets.map((target) => (
                        <ServiceEvidence
                          key={target.service}
                          release={release}
                          target={target}
                          records={history.rows}
                          options={options}
                        />
                      ))}
                    </section>
                    <section className="space-y-3">
                      <h2 className="font-serif text-xl">Approval gates</h2>
                      <p className="text-xs text-muted-foreground">
                        Configured, effective and used are independent
                        observations, never a combined approval badge.
                      </p>
                      {recordList(
                        filtered("approval"),
                        "Gate state unknown",
                        "No approval receipt is available for this exact release and environment.",
                      )}
                    </section>
                    <section className="space-y-3">
                      <h2 className="font-serif text-xl">Shadow decisions</h2>
                      {recordList(
                        filtered("shadow"),
                        "No shadow assessment",
                        "No retained policy assessment for this target. No promotion is authorized.",
                      )}
                    </section>
                    <details className="rounded-lg border border-border p-4">
                      <summary className="feel-press cursor-pointer text-sm font-medium hover:text-interactive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:opacity-80">
                        Explicit dependency inventory (
                        {config?.dependencies.length ?? 0})
                      </summary>
                      <div className="mt-4 space-y-3">
                        {config?.dependencies.length ? (
                          <ul className="space-y-2">
                            {config.dependencies.map((dep) => (
                              <li key={dep.dependency_id} className="text-sm">
                                {dep.dependency_id} · {dep.category} ·{" "}
                                {dep.required ? "required" : "optional"}
                                <span className="block text-xs text-muted-foreground">
                                  Expected version:{" "}
                                  {dep.expected_version ?? "Unknown"}
                                </span>
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <p className="text-sm text-muted-foreground">
                            Inventory absent; completeness unknown.
                          </p>
                        )}
                        {recordList(
                          filtered("dependency"),
                          "Dependency evidence unknown",
                          "No observed dependency receipt for this release target. SaaS versions are not inferred.",
                        )}
                      </div>
                    </details>
                  </>
                )}
              </TabsContent>
              <TabsContent value="canaries" className="space-y-4">
                <div>
                  <h2 className="font-serif text-2xl">Canaries</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Read-only sign-in → Feed/tickets → isolated fixture read. No
                    business writes.
                  </p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    Configured schedule:{" "}
                    {config?.canary.schedule_enabled ? "enabled" : "disabled"}.
                    This screen does not start runs.
                  </p>
                </div>
                {recordList(
                  filtered("canary"),
                  "Canary evidence unknown",
                  "No retained journey run for this exact release and environment. Missing evidence is not idle or healthy.",
                )}
              </TabsContent>
              <TabsContent value="features" className="space-y-4">
                <div>
                  <h2 className="font-serif text-2xl">Features</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Observed and expected state by exact target. No feature
                    toggles.
                  </p>
                </div>
                {recordList(
                  filtered("feature"),
                  "Feature state unknown",
                  "No feature observation is available for this release target.",
                )}
              </TabsContent>
              <TabsContent value="history" className="space-y-4">
                <label className="block max-w-sm text-xs text-muted-foreground">
                  History scope
                  <select
                    value={historyScope}
                    onChange={(event) => setHistoryScope(event.target.value)}
                    className={`mt-1 ${inputClass}`}
                  >
                    <option value="release">
                      Selected release · {environment ?? "no environment"}
                    </option>
                    <option value="project">
                      Project observations · all environments
                    </option>
                  </select>
                </label>
                {historyScope === "release" ? (
                  recordList(
                    records,
                    "No release history",
                    "No retained exact-target observation at this time boundary.",
                  )
                ) : (
                  <>
                    {operational.error && (
                      <LedgerError
                        error={operational.error}
                        retry={operational.retry}
                      />
                    )}
                    {operational.loading && !operational.rows.length ? (
                      <Loading />
                    ) : operational.rows.length ? (
                      <div className="space-y-3">
                        {operational.rows.map((row) => (
                          <EvidenceRecord
                            key={row.id}
                            row={row}
                            records={operational.rows}
                            options={{
                              ...options,
                              complete: operational.complete,
                            }}
                          />
                        ))}
                      </div>
                    ) : (
                      <LedgerEmpty title="No project observations">
                        Unbound observations would appear here as operational
                        facts, never release acceptance.
                      </LedgerEmpty>
                    )}
                    <PageControls ledger={operational} />
                  </>
                )}
              </TabsContent>
            </Tabs>
            {release && (
              <div className="space-y-3">
                {history.error && (
                  <LedgerError error={history.error} retry={history.retry} />
                )}
                <PageControls ledger={history} />
                {!history.complete && (
                  <p className="text-xs text-muted-foreground">
                    <StateBadge state="insufficient" /> Assessments stay
                    insufficient while history is partial or unavailable.
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </main>
    </EvidenceSourceNames.Provider>
  );
}
