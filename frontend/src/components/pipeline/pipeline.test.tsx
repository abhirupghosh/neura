import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import { DeploymentPipeline } from "./deployment-pipeline";
import { EvidenceRecord } from "./evidence-record";
import type {
  EvidenceTarget,
  ObservationPayload,
  ObservationRecord,
  PlaneSnapshot,
  ReleaseRecord,
} from "@/lib/pipeline-types";

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;
const sha = "a".repeat(40);
const target: EvidenceTarget = {
  repository: "acme/api",
  commit_sha: sha,
  environment: "production",
  service: "api",
};
const release: ReleaseRecord = {
  id: "release1",
  project_id: "p1",
  name: "release-alpha",
  manifest_hash: "manifest-digest",
  manifest: {
    schema_version: 1,
    repositories: [{ repository: "acme/api", commit_sha: sha }],
    services: [target],
  },
  created_by: "u1",
  created_at: "2026-10-07T19:00:00Z",
};
function receipt(payload: ObservationPayload, id = "o1"): ObservationRecord {
  return {
    id,
    project_id: "p1",
    receipt: {
      schema_version: 1,
      release_id: release.id,
      target,
      source_id: "test-source",
      source_event_id: id,
      observed_at: new Date().toISOString(),
      payload,
    },
    producer: {
      producer_id: "collector",
      trust: payload.kind === "shadow" ? "derived" : "provider_authenticated",
      actor_user_id: "u1",
    },
    idempotency_key: "key",
    content_hash: "hash",
    ingested_at: new Date().toISOString(),
    expires_at: "2099-01-01T00:00:00Z",
  };
}
const snapshot: PlaneSnapshot = {
  schema_version: 1,
  posture: "advisory",
  readiness: "unknown",
  dependency_coverage: "unknown",
  config: {
    id: null,
    project_id: "p1",
    created_by: null,
    ingested_at: null,
    config: {
      schema_version: 1,
      collection_enabled: false,
      services: [],
      dependencies: [],
      canary: {
        schedule_enabled: false,
        identity_reference: null,
        fixture_reference: null,
        cadence_seconds: null,
      },
      observation_retention_days: 90,
      freshness_seconds: 900,
      network_timeout_seconds: 10,
    },
  },
  releases: { items: [], next_before: null },
  observations: { items: [], next_before: null },
};
let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});
async function mount(element: React.ReactNode) {
  await act(async () => {
    root.render(element);
  });
}
async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}
function installAPI(
  releases: ReleaseRecord[] = [],
  rows: ObservationRecord[] = [],
  next: number | null = null,
) {
  const fetcher = vi.fn(async (url: string, options: RequestInit) => {
    expect(options.method).toBe("GET");
    const path = new URL(url, "https://neura.example.com").pathname;
    const data = path.endsWith("/snapshot")
      ? snapshot
      : path.endsWith("/releases")
        ? { items: releases, next_before: null }
        : path.endsWith("/assessments") || path.endsWith("/registrations")
          ? { items: [], next_before: null }
          : { items: rows, next_before: next };
    return new Response(JSON.stringify(data));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}
async function pipeline() {
  await mount(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <DeploymentPipeline projectId="p1" />
    </SWRConfig>,
  );
  await flush();
  await flush();
}

describe("deployment evidence UI", () => {
  it("shows explicit unbound/empty states without a fictional production environment", async () => {
    installAPI();
    await pipeline();
    expect(container.textContent).toContain("Project is unbound");
    expect(container.textContent).toContain("No environments recorded");
    expect(container.textContent).toContain("No release recorded");
    expect(
      container.querySelector('select[aria-label="Environment"]'),
    ).toBeNull();
    expect(container.textContent).not.toContain("healthy");
  });
  it("renders sanitized backend error and retry without showing backend JSON", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () => new Response('{"token":"do-not-render"}', { status: 503 }),
      ),
    );
    await pipeline();
    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      "could not be reached",
    );
    expect(container.textContent).not.toContain("do-not-render");
    expect(container.textContent).toContain("Retry evidence");
  });
  it("shows exact commit and provider success separately from runtime unknown; only GETs", async () => {
    const row = receipt({
      kind: "deployment",
      provider: "railway",
      deployment_id: "d1",
      status: "success",
      reported_commit_sha: sha,
      url: null,
      provider_project_id: null,
      provider_environment_id: null,
      provider_service_id: null,
    });
    const fetcher = installAPI([release], [row]);
    await pipeline();
    expect(container.textContent).toContain(sha);
    expect(container.textContent).toContain("Deployment success reported");
    expect(container.textContent).toContain("runtime version");
    expect(container.textContent).toContain("No retained observation");
    expect(fetcher.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(container.querySelectorAll('[role="tab"]').length).toBe(4);
    expect(container.querySelector('button[aria-label="Deploy"]')).toBeNull();
  });
  it("marks assessments insufficient until bounded continuation is loaded", async () => {
    installAPI(
      [release],
      [
        receipt({
          kind: "deployment",
          provider: "railway",
          deployment_id: "d1",
          status: "success",
          reported_commit_sha: sha,
          url: null,
          provider_project_id: null,
          provider_environment_id: null,
          provider_service_id: null,
        }),
      ],
      30,
    );
    await pipeline();
    expect(container.textContent).toContain("partial history");
    expect(container.textContent).toContain("Load older (50)");
    expect(container.textContent).toContain("insufficient");
  });
  it("loads an older keyset page without changing temporal boundaries", async () => {
    const row = receipt({
      kind: "approval",
      gate_id: "gate-a",
      configured: true,
      effective: null,
      used: null,
      run_id: null,
    });
    const urls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const parsed = new URL(url, "https://neura.example.com");
        urls.push(url);
        return new Response(
          JSON.stringify(
            parsed.pathname.endsWith("/snapshot")
              ? snapshot
              : parsed.pathname.endsWith("/releases")
                ? { items: [release], next_before: null }
                : {
                    items: [row],
                    next_before: parsed.searchParams.has("before") ? null : 42,
                  },
          ),
        );
      }),
    );
    await pipeline();
    const button = [...container.querySelectorAll("button")].find(
      (b) => b.textContent === "Load older (50)",
    );
    expect(button).toBeDefined();
    await act(async () => button!.click());
    await flush();
    const pages = urls
      .filter((url) => url.includes("/history"))
      .map((url) => new URL(url, "https://neura.example.com"));
    expect(pages).toHaveLength(2);
    expect(pages[1].searchParams.get("before")).toBe("42");
    expect(pages[1].searchParams.get("known_at")).toBe(
      pages[0].searchParams.get("known_at"),
    );
    expect(pages[1].searchParams.get("as_of")).toBe(
      pages[0].searchParams.get("as_of"),
    );
    expect(container.textContent).not.toContain("partial history");
  });
  it("switches to history and opens a linked shadow evidence receipt", async () => {
    const source = receipt({
      kind: "ci",
      provider: "github",
      run_id: "1",
      attempt: 1,
      workflow: "test",
      status: "completed",
      conclusion: "success",
      reported_commit_sha: sha,
      url: "https://github.com/acme/api/actions/runs/1",
    });
    const shadow = receipt(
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
            evidence_ids: [source.id],
          },
        ],
      },
      "shadow1",
    );
    installAPI([release], [source, shadow]);
    await pipeline();
    const link = container.querySelector<HTMLAnchorElement>(
      'a[href="#evidence-o1"]',
    );
    expect(link).not.toBeNull();
    await act(async () => link!.click());
    await flush();
    const detail = container.querySelector<HTMLDetailsElement>("#evidence-o1");
    expect(detail?.open).toBe(true);
    expect(document.activeElement).toBe(detail?.querySelector("summary"));
    expect(
      container.querySelector<HTMLAnchorElement>(
        'a[href="https://github.com/acme/api/actions/runs/1"]',
      )?.rel,
    ).toContain("noopener");
  });
  it("keeps gate configured/effective/used independent with original timestamps and trust", async () => {
    const row = receipt({
      kind: "approval",
      gate_id: "gate-a",
      configured: true,
      effective: null,
      used: false,
      run_id: "run1",
    });
    await mount(
      <EvidenceRecord
        row={row}
        records={[row]}
        options={{
          asOf: Date.now(),
          knownAt: Date.now(),
          now: Date.now(),
          freshnessSeconds: 900,
          complete: true,
        }}
      />,
    );
    expect(container.textContent).toContain("ConfiguredYes");
    expect(container.textContent).toContain("EffectiveUnknown");
    expect(container.textContent).toContain("UsedNo");
    expect(container.textContent).toContain("provider authenticated");
    expect(container.textContent).toContain("Ingested");
    expect(container.textContent).toContain(
      "Unscoped receipts do not establish tenant/runtime cohort propagation",
    );
  });
  it("renders shadow reasons and loaded evidence navigation without raw JSON", async () => {
    const source = receipt({
      kind: "feature",
      feature_key: "ticket-feed",
      enabled: true,
      expected_enabled: true,
    });
    const row = receipt(
      {
        kind: "shadow",
        policy_id: "read-safety",
        verdict: "pass",
        shadow_only: true,
        rules: [
          {
            rule_id: "feature",
            verdict: "pass",
            reason_code: "feature_expected",
            evidence_ids: [source.id],
          },
        ],
      },
      "shadow1",
    );
    await mount(
      <EvidenceRecord
        row={row}
        records={[source, row]}
        options={{
          asOf: Date.now(),
          knownAt: Date.now(),
          now: Date.now(),
          freshnessSeconds: 900,
          complete: true,
        }}
      />,
    );
    expect(container.textContent).toContain("feature expected");
    expect(container.querySelector('a[href="#evidence-o1"]')).not.toBeNull();
    expect(container.textContent).not.toContain('"reason_code"');
  });
  it("never renders unsafe provider links", async () => {
    const row = receipt({
      kind: "ci",
      provider: "github",
      workflow: "test",
      run_id: "1",
      attempt: 1,
      status: "completed",
      conclusion: "success",
      reported_commit_sha: sha,
      url: "javascript:alert(1)",
    });
    await mount(
      <EvidenceRecord
        row={row}
        records={[row]}
        options={{
          asOf: Date.now(),
          knownAt: Date.now(),
          now: Date.now(),
          freshnessSeconds: 900,
          complete: true,
        }}
      />,
    );
    expect(container.querySelector("a")).toBeNull();
    expect(container.textContent).toContain("link withheld");
    expect(container.textContent).not.toContain("javascript:");
  });
});
