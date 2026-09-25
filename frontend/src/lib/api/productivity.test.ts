/**
 * Productivity API client: scope clamping, URL builders (SWR keys), and
 * the fail-closed capability hooks.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig } from "swr";

import {
  buildInsightExamplesUrl,
  buildInsightsUrl,
  buildThemesUrl,
  buildBreakdownUrl,
  buildDrilldownUrl,
  buildSummaryUrl,
  buildTimeseriesUrl,
  proxyPath,
  resolveUserScope,
  useCanViewOthers,
  useProductivityOwnUserId,
  userIdsParam,
} from "./productivity";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("resolveUserScope", () => {
  const me = "me-1";

  it("self stays self", () => {
    expect(resolveUserScope({ kind: "self" }, false, me)).toEqual({ scope: { kind: "self" }, dropped: false });
  });

  it("admin keeps explicit ids and all", () => {
    expect(resolveUserScope({ kind: "users", ids: ["a", "b"] }, true, me).scope).toEqual({
      kind: "users",
      ids: ["a", "b"],
    });
    expect(resolveUserScope({ kind: "all" }, true, me).scope).toEqual({ kind: "all" });
  });

  it("non-admin: foreign ids collapse to self and report the drop", () => {
    expect(resolveUserScope({ kind: "users", ids: ["other"] }, false, me)).toEqual({
      scope: { kind: "self" },
      dropped: true,
    });
    expect(resolveUserScope({ kind: "all" }, false, me)).toEqual({ scope: { kind: "self" }, dropped: true });
  });

  it("non-admin naming only themselves is not a drop", () => {
    expect(resolveUserScope({ kind: "users", ids: [me] }, false, me)).toEqual({
      scope: { kind: "self" },
      dropped: false,
    });
  });

  it("unknown own id (probe loading/failed) treats every id as foreign", () => {
    expect(resolveUserScope({ kind: "users", ids: [me] }, false, undefined).dropped).toBe(true);
  });
});

describe("userIdsParam", () => {
  it("omits for self, `all` for all, sorted + de-duplicated ids otherwise", () => {
    expect(userIdsParam({ kind: "self" })).toBeUndefined();
    expect(userIdsParam({ kind: "all" })).toBe("all");
    expect(userIdsParam({ kind: "users", ids: ["b", "a", "b"] })).toBe("a,b");
    expect(userIdsParam({ kind: "users", ids: [] })).toBeUndefined();
  });
});

describe("URL builders", () => {
  const w = { from: "2026-09-01T00:00:00.000Z", tz: "UTC" };

  it("proxies under /api/proxy/productivity", () => {
    expect(proxyPath("/capabilities")).toBe("/api/proxy/productivity/capabilities");
  });

  it("summary: self omits user_ids and default tz", () => {
    expect(buildSummaryUrl({ kind: "self" }, w)).toBe(
      "/api/proxy/productivity/summary?from=2026-09-01T00%3A00%3A00.000Z",
    );
  });

  it("summary: equal scopes in different order share a key", () => {
    expect(buildSummaryUrl({ kind: "users", ids: ["b", "a"] }, w)).toBe(
      buildSummaryUrl({ kind: "users", ids: ["a", "b"] }, w),
    );
  });

  it("timeseries carries metrics, grain, non-UTC tz and group=all only when asked", () => {
    const url = buildTimeseriesUrl({ kind: "all" }, {
      ...w,
      tz: "Asia/Kolkata",
      metrics: ["human_prompts", "engaged_hours"],
      grain: "week",
      group: "all",
    });
    const qs = new URL(url, "http://x").searchParams;
    expect(qs.get("user_ids")).toBe("all");
    expect(qs.get("metrics")).toBe("human_prompts,engaged_hours");
    expect(qs.get("grain")).toBe("week");
    expect(qs.get("tz")).toBe("Asia/Kolkata");
    expect(qs.get("group")).toBe("all");
    const perUser = buildTimeseriesUrl({ kind: "self" }, { ...w, metrics: ["x"], grain: "day", group: "user" });
    expect(perUser).not.toContain("group=");
  });

  it("breakdown carries dim", () => {
    expect(buildBreakdownUrl({ kind: "self" }, { ...w, dim: "weekday_hour" })).toContain("dim=weekday_hour");
  });

  it("drill-down: filters sorted, empties dropped, limit clamped to 500, cursor last", () => {
    const url = buildDrilldownUrl(
      "prompts",
      { kind: "self" },
      w,
      { tool: "codex", repo: "neura", q: "", min_chars: 100 },
      { limit: 9999, cursor: "abc" },
    );
    expect(url).toBe(
      "/api/proxy/productivity/prompts?from=2026-09-01T00%3A00%3A00.000Z&min_chars=100&repo=neura&tool=codex&limit=500&cursor=abc",
    );
    const q = buildDrilldownUrl("questions", { kind: "self" }, {}, { answered: false });
    expect(q).toBe("/api/proxy/productivity/questions?answered=false");
  });
});

describe("capability hooks fail closed", () => {
  afterEach(() => vi.unstubAllGlobals());

  async function probe(response: () => Response) {
    vi.stubGlobal("fetch", vi.fn(async () => response()));
    const seen: { canView: boolean; own: string | undefined }[] = [];
    function Probe() {
      seen.push({ canView: useCanViewOthers(), own: useProductivityOwnUserId() });
      return null;
    }
    const el = document.createElement("div");
    const root = createRoot(el);
    await act(async () => {
      root.render(
        createElement(SWRConfig, { value: { provider: () => new Map() } }, createElement(Probe)),
      );
    });
    for (let i = 0; i < 5; i++) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 0));
      });
    }
    act(() => root.unmount());
    return seen;
  }

  it("false while loading, true once an admin answers", async () => {
    const seen = await probe(
      () => new Response(JSON.stringify({ user_id: "me", is_admin: true, can_view_others: true })),
    );
    expect(seen[0]).toEqual({ canView: false, own: undefined });
    expect(seen.at(-1)).toEqual({ canView: true, own: "me" });
  });

  it("false and no own id on error", async () => {
    const seen = await probe(() => new Response("nope", { status: 404 }));
    expect(seen.at(-1)).toEqual({ canView: false, own: undefined });
  });
});

describe("insight URL builders", () => {
  const win = { from: "2026-09-01T00:00:00Z", tz: "UTC" };

  it("self scope omits user_ids; params in a fixed order", () => {
    expect(buildInsightsUrl({ kind: "self" }, { panel: "clarity", lens: "coverage", compare: "none", ...win })).toBe(
      "/api/proxy/productivity/insights?panel=clarity&lens=coverage&compare=none&from=2026-09-01T00%3A00%3A00Z",
    );
  });

  it("admin scopes send sorted ids or all", () => {
    const url = buildInsightsUrl({ kind: "users", ids: ["b", "a"] }, { panel: "review", lens: "themes", compare: "team" });
    expect(url).toContain("user_ids=a%2Cb");
    expect(buildThemesUrl({ kind: "all" }, { repo: "r" })).toBe("/api/proxy/productivity/themes?user_ids=all&repo=r");
  });

  it("examples clamp limit to 50 and carry the cursor", () => {
    const url = buildInsightExamplesUrl(
      { kind: "self" },
      { panel: "clarity", lens: "coverage", key: "says_how_to_verify", limit: 500, cursor: "c2" },
    );
    const qs = new URL(url, "http://x").searchParams;
    expect(qs.get("limit")).toBe("50");
    expect(qs.get("cursor")).toBe("c2");
    expect(qs.get("key")).toBe("says_how_to_verify");
    expect(qs.has("user_ids")).toBe(false);
  });

  it("a non-admin's foreign scope collapses to self before any insight URL is built", () => {
    const { scope } = resolveUserScope({ kind: "users", ids: ["someone-else"] }, false, "me");
    expect(buildInsightsUrl(scope, { panel: "sessions", lens: "outcomes", compare: "team" })).not.toContain("user_ids");
  });
});
