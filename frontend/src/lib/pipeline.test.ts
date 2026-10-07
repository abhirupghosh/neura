import { afterEach, describe, expect, it, vi } from "vitest";
import {
  evidenceState,
  exactEvidence,
  providerEvidenceURL,
  getPlaneSnapshot,
  getPlaneHistory,
  getPlaneReleases,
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
      vi
        .fn()
        .mockResolvedValue(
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
