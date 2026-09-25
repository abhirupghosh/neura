import { describe, expect, it } from "vitest";

import {
  lensFor,
  parseInsight,
  serializeInsight,
  DEFAULT_TRENDS,
  SAVED_VIEWS_KEY,
  addSavedView,
  loadSavedViews,
  parseFilters,
  parseTrends,
  persistSavedViews,
  removeSavedView,
  resolveWindow,
  rollingMean,
  serializeFilters,
} from "./productivity-filters";

describe("parseFilters / serializeFilters", () => {
  it("defaults to self, 30d, day, UTC with a bare URL", () => {
    const f = parseFilters(new URLSearchParams());
    expect(f).toMatchObject({ people: { kind: "self" }, range: "30d", grain: "day", tz: "UTC" });
    expect(serializeFilters(f).toString()).toBe("");
  });

  it("round-trips every shared key", () => {
    const qs = new URLSearchParams(
      "u=a,b&range=custom&from=2026-09-01&to=2026-09-10&grain=week&tz=Asia/Kolkata&repo=neura&tool=codex",
    );
    const f = parseFilters(qs);
    expect(f.people).toEqual({ kind: "users", ids: ["a", "b"] });
    expect(parseFilters(serializeFilters(f))).toEqual(f);
  });

  it("clamps invalid values instead of forwarding them", () => {
    const f = parseFilters(
      new URLSearchParams("range=1y&grain=minute&tz=<script>&from=yesterday&u=ok,bad%20id"),
    );
    expect(f.range).toBe("30d");
    expect(f.grain).toBe("day");
    expect(f.tz).toBe("UTC");
    expect(f.from).toBeUndefined();
    expect(f.people).toEqual({ kind: "users", ids: ["ok"] });
  });

  it("ignores custom dates unless range=custom", () => {
    expect(parseFilters(new URLSearchParams("range=7d&from=2026-09-01")).from).toBeUndefined();
  });

  it("preserves unrelated keys and writes trends when given", () => {
    const base = new URLSearchParams("keep=1&u=x");
    const qs = serializeFilters(
      parseFilters(new URLSearchParams("u=all")),
      { metrics: ["prs_merged"], chart: "bar", rolling: 7, orgTotal: true },
      base,
    );
    expect(qs.get("keep")).toBe("1");
    expect(qs.get("u")).toBe("all");
    expect(qs.get("m")).toBe("prs_merged");
    expect(qs.get("chart")).toBe("bar");
    expect(qs.get("roll")).toBe("7");
    expect(qs.get("org")).toBe("1");
  });
});

describe("parseTrends", () => {
  it("defaults, clamps chart/roll, caps metrics at 6 and rejects bad keys", () => {
    expect(parseTrends(new URLSearchParams())).toEqual(DEFAULT_TRENDS);
    const t = parseTrends(new URLSearchParams("m=a,b,c,d,e,f,g,Bad-Key&chart=pie&roll=5"));
    expect(t.metrics).toEqual(["a", "b", "c", "d", "e", "f"]);
    expect(t.chart).toBe("line");
    expect(t.rolling).toBe(0);
  });
});

describe("resolveWindow", () => {
  const now = new Date("2026-09-24T10:37:12Z");

  it("presets floor to the hour and omit `to`", () => {
    const w = resolveWindow(parseFilters(new URLSearchParams("range=7d")), now);
    expect(w).toEqual({ from: "2026-09-17T10:00:00.000Z", tz: "UTC" });
  });

  it("is stable within the hour (stable SWR keys)", () => {
    const f = parseFilters(new URLSearchParams());
    expect(resolveWindow(f, now)).toEqual(resolveWindow(f, new Date("2026-09-24T10:59:59Z")));
  });

  it("custom: whole local days in the selected tz, inclusive end", () => {
    const w = resolveWindow(
      parseFilters(new URLSearchParams("range=custom&from=2026-09-01&to=2026-09-10&tz=Europe/London")),
      now,
    );
    // BST (UTC+1): local midnight is 23:00 UTC the previous day.
    expect(w).toEqual({
      from: "2026-08-31T23:00:00.000Z",
      to: "2026-09-10T23:00:00.000Z",
      tz: "Europe/London",
    });
  });

  it("custom: UTC and half-hour zones", () => {
    const utc = resolveWindow(
      parseFilters(new URLSearchParams("range=custom&from=2026-09-01&to=2026-09-10")),
      now,
    );
    expect(utc.from).toBe("2026-09-01T00:00:00.000Z");
    expect(utc.to).toBe("2026-09-11T00:00:00.000Z");
    const ist = resolveWindow(
      parseFilters(new URLSearchParams("range=custom&from=2026-09-01&to=2026-09-01&tz=Asia/Kolkata")),
      now,
    );
    expect(ist.from).toBe("2026-08-31T18:30:00.000Z");
    expect(ist.to).toBe("2026-09-01T18:30:00.000Z");
  });

  it("custom: DST-safe across a transition", () => {
    // Europe/London leaves BST on 2026-10-25: the 25th starts at 23:00Z on
    // the 24th (still BST), the 26th at 00:00Z (GMT).
    const w = resolveWindow(
      parseFilters(new URLSearchParams("range=custom&from=2026-10-25&to=2026-10-25&tz=Europe/London")),
      now,
    );
    expect(w.from).toBe("2026-10-24T23:00:00.000Z");
    expect(w.to).toBe("2026-10-26T00:00:00.000Z");
    // America/New_York enters DST on 2026-03-08.
    const ny = resolveWindow(
      parseFilters(new URLSearchParams("range=custom&from=2026-03-08&to=2026-03-08&tz=America/New_York")),
      now,
    );
    expect(ny.from).toBe("2026-03-08T05:00:00.000Z");
    expect(ny.to).toBe("2026-03-09T04:00:00.000Z");
  });
});

describe("saved views", () => {
  function store() {
    const m = new Map<string, string>();
    return {
      getItem: (k: string) => m.get(k) ?? null,
      setItem: (k: string, v: string) => void m.set(k, v),
      raw: m,
    };
  }

  it("add, persist, load and remove", () => {
    const s = store();
    let views = addSavedView([], "  Mine ", DEFAULT_TRENDS, "week", new Date("2026-09-24T00:00:00Z"));
    expect(views[0]).toMatchObject({ name: "Mine", grain: "week" });
    persistSavedViews(s, views);
    expect(loadSavedViews(s)).toEqual(views);
    views = removeSavedView(views, views[0].id);
    expect(views).toEqual([]);
  });

  it("same name replaces; blank name is a no-op", () => {
    const a = addSavedView([], "X", DEFAULT_TRENDS, "day", new Date(1));
    const b = addSavedView(a, "X", { ...DEFAULT_TRENDS, chart: "bar" }, "day", new Date(2));
    expect(b).toHaveLength(1);
    expect(b[0].trends.chart).toBe("bar");
    expect(addSavedView(b, "   ", DEFAULT_TRENDS, "day")).toBe(b);
  });

  it("load tolerates garbage and re-clamps hand-edited entries", () => {
    const s = store();
    s.setItem(SAVED_VIEWS_KEY, "{not json");
    expect(loadSavedViews(s)).toEqual([]);
    s.setItem(
      SAVED_VIEWS_KEY,
      JSON.stringify([
        { id: "1", name: "ok", grain: "month", trends: { metrics: ["prs_merged"], chart: "pie", rolling: 99 } },
        { id: 2, name: "bad" },
      ]),
    );
    const loaded = loadSavedViews(s);
    expect(loaded).toHaveLength(1);
    expect(loaded[0]).toMatchObject({ grain: "day", trends: { chart: "line", rolling: 0 } });
    expect(loadSavedViews(undefined)).toEqual([]);
  });
});

describe("rollingMean", () => {
  it("trailing mean over what exists", () => {
    expect(rollingMean([3, 6, 9, 12], 3)).toEqual([3, 4.5, 6, 9]);
    expect(rollingMean([1, 2], 0)).toEqual([1, 2]);
  });

  it("keeps missing points missing and excludes them from the window", () => {
    const out = rollingMean([100, Number.NaN, 100], 3);
    expect(out[0]).toBe(100);
    expect(Number.isNaN(out[1])).toBe(true);
    expect(out[2]).toBe(100);
    expect(rollingMean([Number.NaN, 4], 2)).toEqual([Number.NaN, 4]);
  });
});

describe("insight URL state", () => {
  it("parses a valid panel/lens/compare/key", () => {
    const st = parseInsight(new URLSearchParams("ip=review&il=themes&ic=team&ik=theme-1"));
    expect(st).toEqual({ panel: "review", lens: "themes", compare: "team", key: "theme-1" });
  });

  it("clamps unknown values: bad lens -> panel default, bad compare -> none, bad panel -> none", () => {
    expect(parseInsight(new URLSearchParams("ip=clarity&il=themes&ic=rank"))).toEqual({
      panel: "clarity",
      lens: "coverage",
      compare: "none",
      key: undefined,
    });
    expect(parseInsight(new URLSearchParams("ip=people&ik=x"))).toEqual({ compare: "none" });
    expect(parseInsight(new URLSearchParams("ip=clarity&ik=<script>")).key).toBeUndefined();
  });

  it("lensFor only honours the lens of the panel named in the URL", () => {
    const st = parseInsight(new URLSearchParams("ip=sessions&il=failure_modes"));
    expect(lensFor(st, "sessions")).toBe("failure_modes");
    expect(lensFor(st, "clarity")).toBe("coverage");
  });

  it("serialises without defaults and keeps other keys", () => {
    const base = new URLSearchParams("range=7d&ip=clarity&il=impact");
    expect(serializeInsight({ panel: "clarity", lens: "coverage", compare: "none" }, base).toString()).toBe("range=7d");
    const qs = serializeInsight({ panel: "clarity", lens: "impact", compare: "thirds", key: "says_how_to_verify" }, base);
    expect(qs.get("range")).toBe("7d");
    expect(qs.get("il")).toBe("impact");
    expect(qs.get("ic")).toBe("thirds");
    expect(qs.get("ik")).toBe("says_how_to_verify");
  });
});
