/**
 * Telemetry-agg URL builder + error class tests (NEURA-652).
 *
 * Exercising `buildAggUrl` deterministically without standing up
 * an MSW server — the URL contract is the surface the page
 * actually depends on (SWR cache keys, share-link round-trips).
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig, useSWRConfig } from "swr";

import {
  batchCacheKey,
  selectFromBatch,
  TelemetryAggApiError,
  buildAggUrl,
  scopeParam,
  useCanReadOrg,
  useOwnUserId,
  type BatchAggQuery,
  type BatchAggResponse,
} from "./telemetry-agg";

describe("buildAggUrl", () => {
  it("returns the bare endpoint when no params are passed", () => {
    expect(buildAggUrl("sessions", {})).toBe("/api/proxy/telemetry/agg/sessions");
  });

  it("emits keys in a deterministic order", () => {
    // The SWR cache uses the URL as a key — same input, same string.
    const url1 = buildAggUrl("tools", {
      bucket: "day",
      from: "2026-05-24T00:00:00Z",
      to: "2026-05-31T00:00:00Z",
      user_id: "u-1",
      repo_name: "neura",
      group_by: "tool",
      limit: 500,
    });
    const url2 = buildAggUrl("tools", {
      bucket: "day",
      from: "2026-05-24T00:00:00Z",
      to: "2026-05-31T00:00:00Z",
      user_id: "u-1",
      repo_name: "neura",
      group_by: "tool",
      limit: 500,
    });
    expect(url1).toBe(url2);
  });

  it("omits undefined params (no `key=undefined` in the URL)", () => {
    const url = buildAggUrl("sessions", { bucket: "day" });
    expect(url).not.toContain("user_id=");
    expect(url).not.toContain("repo_name=");
    expect(url).toContain("bucket=day");
  });

  it("URL-encodes user_id values", () => {
    const url = buildAggUrl("sessions", { user_id: "u+abc/def" });
    expect(url).toContain("user_id=u%2Babc%2Fdef");
  });
});

describe("TelemetryAggApiError", () => {
  it("preserves status + message", () => {
    const err = new TelemetryAggApiError(503, "service unavailable");
    expect(err.status).toBe(503);
    expect(err.message).toBe("service unavailable");
    expect(err.name).toBe("TelemetryAggApiError");
    expect(err instanceof Error).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Batch hook contract (NEURA-655)
// ---------------------------------------------------------------------------

describe("batchCacheKey", () => {
  it("emits the same key for two equivalent query lists", () => {
    const a: BatchAggQuery[] = [
      { primitive: "sessions", params: { bucket: "day", user_id: "u-1" } },
      { primitive: "tools", params: { bucket: "day", group_by: "tool" } },
    ];
    const b: BatchAggQuery[] = [
      { primitive: "sessions", params: { bucket: "day", user_id: "u-1" } },
      { primitive: "tools", params: { bucket: "day", group_by: "tool" } },
    ];
    expect(batchCacheKey(a)).toBe(batchCacheKey(b));
  });

  it("emits the same key regardless of params insertion order", () => {
    // The SWR cache must hit when a preset builds the same params
    // via different spread patterns. We sort the params keys
    // before stringifying — verify that contract here.
    const a: BatchAggQuery[] = [
      {
        primitive: "sessions",
        params: { bucket: "day", from: "2026-05-24T00:00:00Z", user_id: "u-1" },
      },
    ];
    const b: BatchAggQuery[] = [
      {
        primitive: "sessions",
        params: { user_id: "u-1", from: "2026-05-24T00:00:00Z", bucket: "day" },
      },
    ];
    expect(batchCacheKey(a)).toBe(batchCacheKey(b));
  });

  it("emits different keys when primitive order differs", () => {
    // Slot order is the API contract — flipping the queries flips
    // the response indices, so the cache MUST treat them as
    // distinct.
    const a: BatchAggQuery[] = [
      { primitive: "sessions", params: {} },
      { primitive: "tools", params: {} },
    ];
    const b: BatchAggQuery[] = [
      { primitive: "tools", params: {} },
      { primitive: "sessions", params: {} },
    ];
    expect(batchCacheKey(a)).not.toBe(batchCacheKey(b));
  });

  it("normalises undefined params away from the cache key", () => {
    // { foo: undefined } and {} are semantically identical at the
    // backend; the cache key must collapse them.
    const a: BatchAggQuery[] = [
      { primitive: "sessions", params: { bucket: "day", user_id: undefined } },
    ];
    const b: BatchAggQuery[] = [
      { primitive: "sessions", params: { bucket: "day" } },
    ];
    expect(batchCacheKey(a)).toBe(batchCacheKey(b));
  });

  it("varies the key when params values change", () => {
    const a: BatchAggQuery[] = [
      { primitive: "sessions", params: { bucket: "day" } },
    ];
    const b: BatchAggQuery[] = [
      { primitive: "sessions", params: { bucket: "hour" } },
    ];
    expect(batchCacheKey(a)).not.toBe(batchCacheKey(b));
  });
});

describe("selectFromBatch", () => {
  const fakeResponse: BatchAggResponse = {
    responses: [
      {
        primitive: "sessions",
        response: {
          rows: [{ bucket: "2026-05-29T00:00:00Z", dimensions: {}, metrics: { sessions: 4 } }],
          bucket: "day",
          from: "2026-05-22T00:00:00Z",
          to: "2026-05-29T00:00:00Z",
          total_buckets: 1,
          total_dimensions: 1,
        },
        error: null,
      },
      {
        primitive: "tools",
        response: null,
        error: { code: "invalid_params", message: "bad" },
      },
    ],
  };

  it("returns the response object on a successful slot", () => {
    interface S {
      total_buckets: number;
    }
    const data = selectFromBatch<S>(fakeResponse, 0);
    expect(data).not.toBeNull();
    expect(data?.total_buckets).toBe(1);
  });

  it("returns null on an errored slot", () => {
    expect(selectFromBatch(fakeResponse, 1)).toBeNull();
  });

  it("returns null when the response is undefined (pre-fetch)", () => {
    expect(selectFromBatch(undefined, 0)).toBeNull();
  });

  it("returns null when the index is out of range", () => {
    expect(selectFromBatch(fakeResponse, 99)).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Read-scope capability probe
// ---------------------------------------------------------------------------

function adminResponse(): Response {
  return new Response(
    JSON.stringify({
      user_id: "u-1",
      is_admin: true,
      can_read_org: true,
      default_scope: "self",
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );
}

describe("useCanReadOrg", () => {
  // Drives the real hook through real SWR against a stubbed `fetch`,
  // so the "closed by default" contract is exercised end to end
  // rather than asserted against a hand-built SWR response object.
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function renderProbe(): Promise<{
    values: boolean[];
    revalidate: () => Promise<void>;
    cleanup: () => Promise<void>;
  }> {
    const values: boolean[] = [];
    // `mutate` has to come from *inside* the provider — the module-level
    // export writes to SWR's default cache, not the scoped Map below.
    // Captured in an effect rather than during render — the
    // react-hooks lint rules treat an outer write in render as a side
    // effect, and they are right to.
    const swr: { mutate?: (key: string) => Promise<unknown> } = {};
    function Probe() {
      const { mutate } = useSWRConfig();
      useEffect(() => {
        swr.mutate = mutate as (key: string) => Promise<unknown>;
      }, [mutate]);
      values.push(useCanReadOrg());
      return null;
    }
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(
        // Fresh cache per test so one case can't observe another's data.
        createElement(
          SWRConfig,
          { value: { provider: () => new Map() } },
          createElement(Probe),
        ),
      );
    });
    return {
      values,
      // Force SWR to refetch the capability key, which is what a focus
      // event / interval tick does in the browser.
      revalidate: async () => {
        await act(async () => {
          await swr.mutate!("/api/proxy/telemetry/capabilities");
        });
      },
      cleanup: async () => {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      },
    };
  }

  it("is false on the first render, before the probe resolves", async () => {
    // A never-settling fetch pins the hook in its loading state.
    vi.stubGlobal("fetch", () => new Promise(() => {}));
    const { values, cleanup } = await renderProbe();
    expect(values[0]).toBe(false);
    expect(values.every((v) => v === false)).toBe(true);
    await cleanup();
  });

  it("is false when the endpoint 403s the caller", async () => {
    vi.stubGlobal("fetch", async () =>
      new Response("forbidden", { status: 403 }),
    );
    const { values, cleanup } = await renderProbe();
    expect(values.every((v) => v === false)).toBe(true);
    await cleanup();
  });

  it("is false when the endpoint is missing entirely (404)", async () => {
    // A deployment without the capability route degrades to
    // non-admin, never to an unearned org claim.
    vi.stubGlobal("fetch", async () => new Response("", { status: 404 }));
    const { values, cleanup } = await renderProbe();
    expect(values.every((v) => v === false)).toBe(true);
    await cleanup();
  });

  it("is false when the fetch itself rejects", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("network down");
    });
    const { values, cleanup } = await renderProbe();
    expect(values.every((v) => v === false)).toBe(true);
    await cleanup();
  });

  it("is true only when the server says can_read_org", async () => {
    vi.stubGlobal("fetch", async () => adminResponse());
    const { values, cleanup } = await renderProbe();
    expect(values.at(-1)).toBe(true);
    // Still closed on the very first paint.
    expect(values[0]).toBe(false);
    await cleanup();
  });

  it("goes false again when a revalidation fails after a success", async () => {
    // THE REGRESSION THIS TEST EXISTS TO CATCH. SWR keeps the last
    // successful `data` alongside a new `error`, so a hook that reads
    // only `data` fails *open* on the transition that matters: an
    // admin loads the page, the session expires, the next
    // revalidation 401s — and the stale payload keeps every panel
    // labelled "org P50" / "across the team" while the queries behind
    // them 403. Starting from an empty cache, as the cases above do,
    // cannot see this.
    let call = 0;
    vi.stubGlobal("fetch", async () => {
      call += 1;
      return call === 1 ? adminResponse() : new Response("", { status: 401 });
    });
    const { values, revalidate, cleanup } = await renderProbe();
    expect(values.at(-1)).toBe(true);
    await revalidate();
    expect(values.at(-1)).toBe(false);
    await cleanup();
  });
});

describe("useOwnUserId", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("goes undefined again when a revalidation fails after a success", async () => {
    // Same failure mode, and the consequence is the mirror image: the
    // page compares `?user_id=` against this id to decide whether a
    // filter names the caller. A stale id would let an expired
    // session keep applying a filter it can no longer read.
    let call = 0;
    vi.stubGlobal("fetch", async () => {
      call += 1;
      return call === 1 ? adminResponse() : new Response("", { status: 401 });
    });
    const values: (string | undefined)[] = [];
    const swr: { mutate?: (key: string) => Promise<unknown> } = {};
    function Probe() {
      const { mutate } = useSWRConfig();
      useEffect(() => {
        swr.mutate = mutate as (key: string) => Promise<unknown>;
      }, [mutate]);
      values.push(useOwnUserId());
      return null;
    }
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(
        createElement(
          SWRConfig,
          { value: { provider: () => new Map() } },
          createElement(Probe),
        ),
      );
    });
    expect(values.at(-1)).toBe("u-1");
    await act(async () => {
      await swr.mutate!("/api/proxy/telemetry/capabilities");
    });
    expect(values.at(-1)).toBeUndefined();
    await act(async () => {
      root.unmount();
    });
    container.remove();
  });
});

describe("scopeParam", () => {
  it("omits the server default so the wire shape predates the feature", () => {
    // `frontend` and `neura-api` are separate Railway services, so one
    // commit is two independent deploys — and a browser runs an
    // already-downloaded bundle straight through a backend rollout
    // either way. The batch dispatchers reject unknown parameter
    // names, so a bundle that sent `scope:"self"` to a backend that
    // predates it would error every slot of every preset.
    expect(scopeParam("self")).toEqual({});
  });

  it("sends the scopes an old backend could not have served anyway", () => {
    expect(scopeParam("org")).toEqual({ scope: "org" });
    expect(scopeParam("user")).toEqual({ scope: "user" });
  });
});
