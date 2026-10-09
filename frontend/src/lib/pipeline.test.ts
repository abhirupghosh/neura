import { afterEach, describe, expect, it, vi } from "vitest";
import {
  evidenceState,
  exactEvidence,
  providerEvidenceURL,
  getPlaneSnapshot,
  getPlaneHistory,
  getPlaneReleases,
  getPlaneAssessments,
  getPlaneSourceNames,
  projectEnvironments,
  releaseRuntimeAssessment,
} from "./pipeline";
import type {
  EvidenceTarget,
  ObservationPayload,
  ObservationRecord,
  ReleaseRecord,
} from "./pipeline-types";

const now = Date.parse("2026-10-07T20:00:00Z");
const target: EvidenceTarget = {
  repository: "acme/api",
  commit_sha: "a".repeat(40),
  environment: "production",
  service: "api",
};
const release: ReleaseRecord = {
  id: "release-1",
  project_id: "p1",
  name: "r1",
  manifest_hash: "digest",
  created_by: "u1",
  created_at: "2026-10-07T19:00:00Z",
  manifest: {
    schema_version: 1,
    repositories: [
      { repository: target.repository, commit_sha: target.commit_sha },
    ],
    services: [target],
  },
};
const deployment: ObservationPayload = {
  kind: "deployment",
  provider: "railway",
  deployment_id: "d1",
  provider_project_id: null,
  provider_environment_id: null,
  provider_service_id: null,
  status: "success",
  reported_commit_sha: target.commit_sha,
  url: null,
};
function observation(
  payload: ObservationPayload = deployment,
  changes: Partial<ObservationRecord> = {},
): ObservationRecord {
  return {
    id: "o1",
    project_id: "p1",
    receipt: {
      schema_version: 1,
      release_id: release.id,
      target,
      source_id: "railway",
      source_event_id: "event1",
      observed_at: "2026-10-07T19:59:00Z",
      payload,
    },
    producer: {
      producer_id: "collector",
      trust: "provider_authenticated",
      actor_user_id: "u1",
    },
    idempotency_key: "key",
    content_hash: "hash",
    ingested_at: "2026-10-07T19:59:01Z",
    expires_at: "2027-01-01T00:00:00Z",
    ...changes,
  };
}
const options = {
  asOf: now,
  knownAt: now,
  now,
  freshnessSeconds: 900,
  complete: true,
};

function runtimeObservation(
  endpoint = "https://api.example.com/version",
  sha: string | null = target.commit_sha,
  status: number | null = 200,
  secondsAgo = 1,
): ObservationRecord {
  const time = new Date(now - secondsAgo * 1000).toISOString();
  const row = observation(
    {
      kind: "runtime_version",
      endpoint,
      readiness: "ready",
      observed_commit_sha: sha,
      http_status: status,
      duration_ms: 10,
    },
    {
      id: `${endpoint}-${secondsAgo}`,
      ingested_at: time,
      producer: {
        producer_id: "probe",
        trust: "runtime_probe",
        actor_user_id: "u1",
      },
    },
  );
  return {
    ...row,
    receipt: { ...row.receipt, source_id: "runtime", observed_at: time },
  };
}

describe("runtime failure and endpoint partition regressions", () => {
  afterEach(() => vi.unstubAllGlobals());
  it.each(["503", "mismatch", "disagreement", "matching", "non-http"])(
    "keeps %s semantics after strict ledger parsing",
    async (scenario) => {
      const rows =
        scenario === "disagreement"
          ? [
              runtimeObservation(),
              runtimeObservation(
                "https://worker.example.com/version",
                "b".repeat(40),
                200,
                2,
              ),
            ]
          : [
              runtimeObservation(
                undefined,
                scenario === "mismatch" ? "b".repeat(40) : target.commit_sha,
                scenario === "503" ? 503 : scenario === "non-http" ? null : 200,
              ),
            ];
      vi.stubGlobal(
        "fetch",
        vi.fn(
          async () =>
            new Response(JSON.stringify({ items: rows, next_before: null })),
        ),
      );
      const parsed = (await getPlaneHistory("p1", release.id, {})).items;
      expect(parsed).toHaveLength(rows.length);
      const summary = releaseRuntimeAssessment(
        release,
        "production",
        parsed,
        options,
      );
      if (scenario === "503")
        expect(summary.label).toBe("Not-ready runtime response observed");
      else if (scenario === "mismatch" || scenario === "disagreement")
        expect(summary.state).toBe("conflicting");
      else
        expect(summary.label).toBe("Ready responses · exact commits observed");
    },
  );
  it.each([100, 199, 300, 401, 503, 599])(
    "never projects HTTP %i as ready",
    (status) => {
      const row = runtimeObservation(undefined, target.commit_sha, status);
      const summary = releaseRuntimeAssessment(
        release,
        "production",
        [row],
        options,
      );
      expect(summary.label).toBe("Not-ready runtime response observed");
      expect(evidenceState([row], "runtime_version", options).reason).toContain(
        "HTTP",
      );
    },
  );
  it.each([200, 204, 299, null])(
    "preserves supported HTTP/non-HTTP readiness %s",
    (status) => {
      const row = runtimeObservation(undefined, target.commit_sha, status);
      expect(
        releaseRuntimeAssessment(release, "production", [row], options).label,
      ).toBe("Ready responses · exact commits observed");
    },
  );
  it("retains fresh unequal-timestamp endpoint disagreements in either input order", () => {
    const rows = [
      runtimeObservation(),
      runtimeObservation(
        "https://worker.example.com/version",
        "b".repeat(40),
        200,
        2,
      ),
    ];
    for (const ordered of [rows, [...rows].reverse()]) {
      expect(evidenceState(ordered, "runtime_version", options)).toMatchObject({
        state: "conflicting",
        records: expect.arrayContaining(rows),
      });
      expect(
        releaseRuntimeAssessment(release, "production", ordered, options).state,
      ).toBe("conflicting");
    }
  });
  it("does not treat different matching endpoints as same-time conflicting facts", () => {
    const rows = [
      runtimeObservation(),
      runtimeObservation("https://worker.example.com/version"),
    ];
    expect(evidenceState(rows, "runtime_version", options)).toMatchObject({
      state: "observed",
      records: expect.arrayContaining(rows),
    });
  });
  it("does not supersede another source at the same endpoint", () => {
    const older = runtimeObservation(undefined, "b".repeat(40), 200, 2);
    older.receipt.source_id = "runtime-other";
    expect(
      evidenceState([runtimeObservation(), older], "runtime_version", options)
        .state,
    ).toBe("conflicting");
  });
  it("supersedes older facts only within the same endpoint/source partition", () => {
    const older = runtimeObservation(undefined, "b".repeat(40), 200, 2);
    expect(
      evidenceState([older, runtimeObservation()], "runtime_version", options)
        .state,
    ).toBe("observed");
  });
  it.each(["stale", "future", "late", "expired", "untrusted"])(
    "excludes %s rows from active conflicts",
    (kind) => {
      const other = runtimeObservation(
        "https://worker.example.com/version",
        "b".repeat(40),
        200,
        kind === "stale" ? 1000 : 2,
      );
      if (kind === "future")
        other.receipt.observed_at = new Date(now + 1000).toISOString();
      if (kind === "late")
        other.ingested_at = new Date(now + 1000).toISOString();
      if (kind === "expired") other.expires_at = new Date(now).toISOString();
      if (kind === "untrusted") other.producer.trust = "operator_reported";
      expect(
        releaseRuntimeAssessment(
          release,
          "production",
          [runtimeObservation(), other],
          options,
        ).label,
      ).toBe("Ready responses · exact commits observed");
    },
  );
  it("uses historical visibility before same-endpoint supersession", () => {
    const older = runtimeObservation(undefined, "b".repeat(40), 200, 2);
    const newer = runtimeObservation();
    expect(
      evidenceState([older, newer], "runtime_version", {
        ...options,
        asOf: now - 1500,
      }).state,
    ).toBe("conflicting");
  });
  it("retains an explicit HTTP failure at a fresh different endpoint", () => {
    const older = runtimeObservation(
      "https://worker.example.com/version",
      target.commit_sha,
      503,
      2,
    );
    expect(
      releaseRuntimeAssessment(
        release,
        "production",
        [runtimeObservation(), older],
        options,
      ).label,
    ).toBe("Not-ready runtime response observed");
    expect(
      evidenceState([runtimeObservation(), older], "runtime_version", options)
        .label,
    ).toBe("Runtime HTTP failure");
  });
  it("never manufactures ready acceptance from an entirely stale or untrusted set", () => {
    expect(
      evidenceState(
        [runtimeObservation(undefined, "b".repeat(40), 200, 1000)],
        "runtime_version",
        options,
      ).state,
    ).toBe("stale");
    const row = runtimeObservation();
    row.producer.trust = "operator_reported";
    expect(evidenceState([row], "runtime_version", options).state).toBe(
      "insufficient",
    );
  });
});

describe("durable aggregate and same-run contracts", () => {
  const stored = {
    id: "assessment-1",
    project_id: "p1",
    release_id: release.id,
    registration_id: "registration-1",
    ingested_at: "2026-10-07T19:59:01Z",
    assessment: {
      posture: "advisory",
      release_id: release.id,
      project_id: "p1",
      manifest_hash: release.manifest_hash,
      environment: "production",
      evaluated_at: "2026-10-07T19:59:00Z",
      known_at: "2026-10-07T19:59:00Z",
      decision: "would_allow",
      input_digest: "b".repeat(64),
      input_evidence_ids: ["receipt-1"],
      policy: {
        policy_id: "safety",
        version: "v1",
        digest: "a".repeat(64),
        source_reference: "approved-config",
      },
      services: [{ target, decision: "would_allow" }],
    },
  };
  it("preserves parent insufficiency instead of allowing a passing target shadow", async () => {
    const parent = {
      ...stored,
      assessment: { ...stored.assessment, decision: "insufficient_evidence" },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              items: [parent],
              next_before: null,
            }),
          ),
      ),
    );
    const assessments = (await getPlaneAssessments("p1", release, {})).items;
    const row = observation(
      {
        kind: "shadow",
        policy_id: "safety",
        policy_version: "v1",
        policy_digest: stored.assessment.policy.digest,
        policy_registration_id: stored.registration_id,
        assessment_id: stored.id,
        input_digest: stored.assessment.input_digest,
        evaluated_at: stored.assessment.evaluated_at,
        known_at: stored.assessment.known_at,
        verdict: "pass",
        shadow_only: true,
        rules: [
          {
            rule_id: "ci",
            verdict: "pass",
            reason_code: "ci_passed",
            evidence_ids: ["o1"],
          },
        ],
      },
      {
        id: "shadow1",
        producer: {
          producer_id: "policy",
          trust: "derived",
          actor_user_id: "u1",
        },
      },
    );
    expect(
      evidenceState([row, observation()], "shadow", { ...options, assessments })
        .state,
    ).toBe("insufficient");
    expect(evidenceState([row, observation()], "shadow", options).state).toBe(
      "insufficient",
    );
    assessments[0].assessment.decision = "would_allow";
    expect(
      evidenceState([row, observation()], "shadow", { ...options, assessments })
        .state,
    ).toBe("observed");
    for (const invalid of [
      { ...assessments[0], project_id: "other" },
      { ...assessments[0], registration_id: "other" },
      { ...assessments[0], ingested_at: "2030-01-01T00:00:00Z" },
      {
        ...assessments[0],
        assessment: {
          ...assessments[0].assessment,
          input_digest: "c".repeat(64),
        },
      },
      {
        ...assessments[0],
        assessment: {
          ...assessments[0].assessment,
          services: [{ target, decision: "insufficient_evidence" }],
        },
      },
    ]) {
      expect(
        evidenceState([row, observation()], "shadow", {
          ...options,
          assessments: [invalid],
        }).state,
      ).toBe("insufficient");
    }
  });
  it("reads bounded project/release/temporal assessment pages and preserves cursor", async () => {
    const fetcher = vi.fn(async (path: string, options: RequestInit) => {
      const url = new URL(path, "https://neura.example");
      expect(options.method).toBe("GET");
      expect(url.searchParams.get("release_id")).toBe(release.id);
      expect(url.searchParams.get("before")).toBe("100");
      expect(url.searchParams.get("limit")).toBe("50");
      expect(url.searchParams.get("known_at")).toBe(
        new Date(now).toISOString(),
      );
      return new Response(JSON.stringify({ items: [stored], next_before: 50 }));
    });
    vi.stubGlobal("fetch", fetcher);
    expect(
      (
        await getPlaneAssessments("p1", release, {
          before: 100,
          known_at: new Date(now).toISOString(),
        })
      ).items[0].assessment.decision,
    ).toBe("would_allow");
  });
  it("rejects out-of-target, future and wrong-project aggregates", async () => {
    for (const value of [
      { ...stored, project_id: "other" },
      {
        ...stored,
        assessment: { ...stored.assessment, manifest_hash: "other" },
      },
      {
        ...stored,
        assessment: {
          ...stored.assessment,
          services: [
            {
              target: { ...target, commit_sha: "b".repeat(40) },
              decision: "would_allow",
            },
          ],
        },
      },
      {
        ...stored,
        assessment: {
          ...stored.assessment,
          evaluated_at: "2027-01-01T00:00:00Z",
        },
      },
    ]) {
      vi.stubGlobal(
        "fetch",
        vi.fn(
          async () =>
            new Response(JSON.stringify({ items: [value], next_before: null })),
        ),
      );
      await expect(
        getPlaneAssessments("p1", release, {
          as_of: new Date(now).toISOString(),
        }),
      ).rejects.toThrow("Invalid ledger");
    }
  });
  it("loads actual project-bound source labels without accepting another project", async () => {
    const row = {
      id: "source-1",
      project_id: "p1",
      registration: {
        kind: "source",
        name: "GitHub CI",
        definition: { source_id: "github", producer_id: "github-app" },
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ items: [row], next_before: null })),
      ),
    );
    expect(
      (await getPlaneSourceNames("p1", {})).items[0].registration.name,
    ).toBe("GitHub CI");
    await expect(getPlaneSourceNames("other", {})).rejects.toThrow(
      "Invalid ledger",
    );
  });
  it("keeps passing journeys insufficient without exact same-run target proof", () => {
    const payload: Extract<ObservationPayload, { kind: "canary" }> = {
      kind: "canary",
      journey: "sign_in_feed_fixture_read",
      run_id: "run-1",
      verdict: "pass",
      read_only: true,
      identity_reference: "isolated",
      fixture_reference: "fixture",
      steps: ["sign_in", "feed_tickets", "fixture_ticket"].map((step) => ({
        step: step as "sign_in" | "feed_tickets" | "fixture_ticket",
        verdict: "pass",
        duration_ms: null,
        error_code: null,
      })),
      definition_version: "v1",
      definition_digest: "d".repeat(64),
    };
    const row = observation(payload, {
      producer: {
        producer_id: "canary",
        trust: "runtime_probe",
        actor_user_id: "u1",
      },
    });
    expect(evidenceState([row], "canary", options).state).toBe("insufficient");
    payload.runtime_versions = [
      {
        repository: target.repository,
        service: target.service,
        observed_commit_sha: target.commit_sha,
        request_correlation: "another-run",
      },
    ];
    expect(evidenceState([row], "canary", options).state).toBe("insufficient");
    payload.runtime_versions[0].request_correlation = payload.run_id;
    expect(evidenceState([row], "canary", options).state).toBe("observed");
  });
});

describe("exact immutable evidence", () => {
  it("never joins by latest branch, short SHA, other project/release/environment/service/repository", () => {
    const valid = observation();
    const wrongTargets = [
      { ...target, commit_sha: "aaaaaaa" },
      { ...target, environment: "preprod" as const },
      { ...target, service: "worker" },
      { ...target, repository: "acme/other" },
    ];
    const wrong = wrongTargets.map((t) =>
      observation(deployment, { receipt: { ...valid.receipt, target: t } }),
    );
    wrong.push(
      observation(deployment, { project_id: "p2" }),
      observation(deployment, {
        receipt: { ...valid.receipt, release_id: "r2" },
      }),
      observation(deployment, {
        receipt: { ...valid.receipt, release_id: null, target: null },
      }),
    );
    expect(exactEvidence([valid, ...wrong], release, target, options)).toEqual([
      valid,
    ]);
  });
  it("respects original and known time plus expiry", () => {
    expect(
      exactEvidence([observation()], release, target, {
        ...options,
        asOf: now - 120000,
      }),
    ).toEqual([]);
    expect(
      exactEvidence([observation()], release, target, {
        ...options,
        knownAt: now - 120000,
      }),
    ).toEqual([]);
    expect(
      exactEvidence(
        [observation(deployment, { expires_at: "2026-10-07T19:59:59Z" })],
        release,
        target,
        options,
      ),
    ).toEqual([]);
  });
  it("does not equate provider SUCCESS with readiness or runtime acceptance", () => {
    expect(evidenceState([observation()], "deployment", options)).toMatchObject(
      { state: "observed", label: "Deployment success reported" },
    );
    expect(
      evidenceState([observation()], "runtime_version", options).state,
    ).toBe("unknown");
  });
  it("keeps missing, stale, operator-reported and partial evidence non-passing", () => {
    expect(evidenceState([], "canary", options).state).toBe("unknown");
    expect(
      evidenceState([observation()], "deployment", {
        ...options,
        asOf: now + 1000000,
      }).state,
    ).toBe("stale");
    expect(
      evidenceState(
        [
          observation(deployment, {
            producer: {
              producer_id: "operator",
              trust: "operator_reported",
              actor_user_id: "u1",
            },
          }),
        ],
        "deployment",
        options,
      ).state,
    ).toBe("insufficient");
    expect(
      evidenceState([observation()], "deployment", {
        ...options,
        complete: false,
      }).state,
    ).toBe("insufficient");
  });
  it("detects same-time conflicts without choosing whichever was ingested last", () => {
    expect(
      evidenceState(
        [
          observation(),
          observation(
            { ...deployment, status: "failed" },
            { id: "o2", ingested_at: "2026-10-07T19:59:02Z" },
          ),
        ],
        "deployment",
        options,
      ).state,
    ).toBe("conflicting");
  });
  it("retains runtime mismatch as conflicting rather than accepting a provider SHA", () => {
    const row = observation(
      {
        kind: "runtime_version",
        endpoint: "https://api.example.com/version",
        readiness: "ready",
        observed_commit_sha: "b".repeat(40),
        http_status: 200,
        duration_ms: 10,
      },
      {
        producer: {
          producer_id: "probe",
          trust: "runtime_probe",
          actor_user_id: "u1",
        },
      },
    );
    expect(evidenceState([row], "runtime_version", options).state).toBe(
      "conflicting",
    );
  });
  it("derives runtime acceptance only from trusted exact-target ready/version observations", () => {
    const runtime = observation(
      {
        kind: "runtime_version",
        endpoint: "https://api.example.com/version",
        readiness: "ready",
        observed_commit_sha: target.commit_sha,
        http_status: 200,
        duration_ms: 10,
      },
      {
        producer: {
          producer_id: "probe",
          trust: "runtime_probe",
          actor_user_id: "u1",
        },
      },
    );
    expect(
      releaseRuntimeAssessment(release, "production", [observation()], options)
        .state,
    ).toBe("unknown");
    expect(
      releaseRuntimeAssessment(release, "production", [runtime], options),
    ).toMatchObject({
      state: "observed",
      label: "Ready responses · exact commits observed",
    });
    expect(
      releaseRuntimeAssessment(release, "production", [runtime], {
        ...options,
        complete: false,
      }).state,
    ).toBe("insufficient");
    expect(
      releaseRuntimeAssessment(release, "preprod", [runtime], options).state,
    ).toBe("unknown");
  });
  it("does not call an unknown runtime readiness response observed acceptance", () => {
    const row = observation(
      {
        kind: "runtime_version",
        endpoint: "https://api.example.com/version",
        readiness: "unknown",
        observed_commit_sha: target.commit_sha,
        http_status: 200,
        duration_ms: 10,
      },
      {
        producer: {
          producer_id: "probe",
          trust: "runtime_probe",
          actor_user_id: "u1",
        },
      },
    );
    expect(evidenceState([row], "runtime_version", options).state).toBe(
      "unknown",
    );
  });
  it("requires loaded authoritative same-target shadow references", () => {
    const row = observation(
      {
        kind: "shadow",
        policy_id: "read-safety",
        verdict: "pass",
        shadow_only: true,
        rules: [
          {
            rule_id: "ci",
            verdict: "pass",
            reason_code: "ci_passed",
            evidence_ids: ["o1"],
          },
        ],
      },
      {
        id: "shadow1",
        producer: {
          producer_id: "policy",
          trust: "derived",
          actor_user_id: "u1",
        },
      },
    );
    expect(evidenceState([row], "shadow", options).state).toBe("insufficient");
    expect(evidenceState([row, observation()], "shadow", options).state).toBe(
      "observed",
    );
    expect(
      evidenceState(
        [row, observation(deployment, { project_id: "p2" })],
        "shadow",
        options,
      ).state,
    ).toBe("insufficient");
  });
});

describe("safe evidence navigation", () => {
  it.each([
    "javascript:alert(1)",
    "data:text/html,hi",
    "http://github.com/a/b",
    "https://github.com.evil.test/a",
    "https://user@github.com/a",
    "https://github.com/a?token=secret",
    "https://github.com:444/a",
    "https://evil.test/a",
    "https://api.example.com/version",
  ])("rejects %s", (value) => expect(providerEvidenceURL(value)).toBeNull());
  it("allows only known HTTPS provider origins without query/auth", () => {
    expect(
      providerEvidenceURL("https://github.com/acme/api/actions/runs/1"),
    ).toBe("https://github.com/acme/api/actions/runs/1");
    expect(providerEvidenceURL("https://railway.com/project/p/service/s")).toBe(
      "https://railway.com/project/p/service/s",
    );
  });
  it("derives environments from project bindings and manifests, never defaults", () => {
    expect(projectEnvironments([], [])).toEqual([]);
    expect(projectEnvironments([], [release])).toEqual(["production"]);
  });
});

describe("GET-only scoped ledger client", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("bounds history pagination and preserves fixed temporal boundaries", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ items: [], next_before: null })),
      );
    vi.stubGlobal("fetch", fetcher);
    await getPlaneHistory("p1", release.id, {
      known_at: new Date(now).toISOString(),
      as_of: new Date(now).toISOString(),
      before: 42,
    });
    expect(fetcher.mock.calls[0][0]).toContain(
      "/api/proxy/projects/p1/deployment-plane/releases/release-1/history?",
    );
    expect(fetcher.mock.calls[0][0]).toContain("limit=50");
    expect(fetcher.mock.calls[0][0]).toContain("before=42");
    expect(fetcher.mock.calls[0][1]).toMatchObject({ method: "GET" });
    await expect(
      getPlaneHistory("p1", release.id, { before: -1 }),
    ).rejects.toThrow();
  });
  it("does not expose raw backend errors or credential-bearing bodies", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response("secret provider response", { status: 401 }),
        ),
    );
    await expect(getPlaneSnapshot("p1", {})).rejects.toThrow("Sign in");
    await expect(getPlaneSnapshot("p1", {})).rejects.not.toThrow("secret");
  });
  it("rejects cross-project release rows instead of rendering them", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            items: [{ ...release, project_id: "p2" }],
            next_before: null,
          }),
        ),
      ),
    );
    await expect(getPlaneReleases("p1", {})).rejects.toThrow("Invalid ledger");
  });
  it("rejects malformed union payloads and non-progressing cursors", async () => {
    const row = observation();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            items: [
              {
                ...row,
                receipt: {
                  ...row.receipt,
                  payload: {
                    kind: "shadow",
                    policy_id: "p",
                    verdict: "pass",
                    rules: [null],
                  },
                },
              },
            ],
            next_before: null,
          }),
        ),
      ),
    );
    await expect(getPlaneHistory("p1", release.id, {})).rejects.toThrow(
      "Invalid ledger",
    );
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(JSON.stringify({ items: [row], next_before: 42 })),
        ),
    );
    await expect(
      getPlaneHistory("p1", release.id, { before: 42 }),
    ).rejects.toThrow("Invalid ledger");
  });
});
