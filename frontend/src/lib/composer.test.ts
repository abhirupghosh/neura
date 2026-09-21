/**
 * Composer URL serialization + window resolution tests (NEURA-652).
 *
 * The composer's shareable-link contract demands that
 * `deserializeFromUrl(serializeToUrl(state, preset))` recover the
 * exact same `(state, preset)` for every legal value. The tests
 * walk the cross-product of the four presets x non-trivial filter
 * combinations and assert round-trip equality.
 */

import { describe, expect, it } from "vitest";

import {
  DEFAULT_PRESET,
  PRESETS_WITH_FIXED_DIMENSION,
  PRESET_LABELS,
  VALID_DIMENSIONS,
  deserializeFromUrl,
  dimensionToGroupBy,
  presetLabel,
  presetTemplates,
  resolveWindow,
  serializeToUrl,
  type ComposerState,
  type PresetKey,
} from "./composer";

describe("preset templates", () => {
  it("defines all four presets", () => {
    expect(Object.keys(presetTemplates).sort()).toEqual(
      [
        "failure-mining",
        "per-engineer-coaching",
        "team-productivity",
        "tool-skill-roadmap",
      ].sort(),
    );
  });

  it("has a label for every preset", () => {
    for (const key of Object.keys(presetTemplates) as PresetKey[]) {
      expect(PRESET_LABELS[key]).toBeTruthy();
    }
  });

  it("renames only the one preset whose name claims a scope", () => {
    // "Team productivity" over `scope=self` rows is one engineer's
    // activity under a team heading. Every other name describes the
    // metric, which is true at either scope.
    expect(presetLabel("team-productivity", false)).toBe("My activity");
    expect(presetLabel("team-productivity", true)).toBe("Team productivity");
    for (const key of Object.keys(presetTemplates) as PresetKey[]) {
      if (key === "team-productivity") continue;
      expect(presetLabel(key, false)).toBe(PRESET_LABELS[key]);
      expect(presetLabel(key, true)).toBe(PRESET_LABELS[key]);
    }
  });

  it("never returns a name claiming team scope to a non-admin", () => {
    for (const key of Object.keys(presetTemplates) as PresetKey[]) {
      expect(presetLabel(key, false)).not.toMatch(/team/i);
    }
  });

  it("defaults to team productivity per Phase 5.5 sign-off", () => {
    expect(DEFAULT_PRESET).toBe("team-productivity");
    expect(presetTemplates[DEFAULT_PRESET].window).toBe("7d");
  });

  it("uses 24h window for failure mining", () => {
    expect(presetTemplates["failure-mining"].window).toBe("24h");
    expect(presetTemplates["failure-mining"].filters.error).toBe(true);
  });
});

describe("serializeToUrl / deserializeFromUrl round-trip", () => {
  const presetKeys = Object.keys(presetTemplates) as PresetKey[];

  for (const key of presetKeys) {
    it(`round-trips bare preset ${key}`, () => {
      const before = presetTemplates[key];
      const params = serializeToUrl(before, key);
      const { state, presetKey } = deserializeFromUrl(params);
      expect(presetKey).toBe(key);
      expect(state.primitive).toBe(before.primitive);
      expect(state.dimension).toBe(before.dimension);
      expect(state.window).toBe(before.window);
      expect(state.bucket).toBe(before.bucket);
      expect(state.filters.error).toBe(before.filters.error);
    });
  }

  it("round-trips a preset with all filters set", () => {
    const before: ComposerState = {
      ...presetTemplates["failure-mining"],
      filters: { repo: "neura", user: "u-abc-1234", error: true },
    };
    const params = serializeToUrl(before, "failure-mining");
    const { state } = deserializeFromUrl(params);
    expect(state.filters.repo).toBe("neura");
    expect(state.filters.user).toBe("u-abc-1234");
    expect(state.filters.error).toBe(true);
  });

  it("falls back to the default preset on a missing URL", () => {
    const { state, presetKey } = deserializeFromUrl(new URLSearchParams(""));
    expect(presetKey).toBeUndefined();
    expect(state.primitive).toBe(presetTemplates[DEFAULT_PRESET].primitive);
    expect(state.window).toBe(presetTemplates[DEFAULT_PRESET].window);
  });

  it("decodes a half-typed URL without throwing", () => {
    const params = new URLSearchParams("preset=team-productivity&bucket=hour");
    const { state, presetKey } = deserializeFromUrl(params);
    expect(presetKey).toBe("team-productivity");
    // The bucket override wins over the preset default.
    expect(state.bucket).toBe("hour");
    // Window falls back to the preset's default since it's missing.
    expect(state.window).toBe(presetTemplates["team-productivity"].window);
  });

  it("never emits the retired viz / dim2 keys", () => {
    // `viz` and `dim2` shipped in NEURA-652 and were read by nothing:
    // no preset and no chart component consumed them, so the Viz
    // dropdown mutated the URL and re-rendered an identical chart.
    // They are gone from the contract; serialization must not
    // resurrect them.
    for (const key of Object.keys(presetTemplates) as PresetKey[]) {
      const params = serializeToUrl(presetTemplates[key], key);
      expect(params.has("viz")).toBe(false);
      expect(params.has("dim2")).toBe(false);
    }
  });

  it("ignores a legacy URL carrying viz / dim2 without throwing", () => {
    // Links shared before the keys were retired are still in Slack
    // scrollback. They must open, not explode, and must not smuggle
    // the dead keys back into the decoded state.
    const params = new URLSearchParams(
      "preset=failure-mining&viz=table&dim2=user&bucket=hour",
    );
    const { state, presetKey } = deserializeFromUrl(params);
    expect(presetKey).toBe("failure-mining");
    expect(state).not.toHaveProperty("viz");
    expect(state).not.toHaveProperty("secondary_dimension");
    // The live keys alongside them still decode normally.
    expect(state.bucket).toBe("hour");
    expect(state.primitive).toBe(presetTemplates["failure-mining"].primitive);

    // And re-serializing the decoded state drops them for good.
    const round = serializeToUrl(state, presetKey);
    expect(round.has("viz")).toBe(false);
    expect(round.has("dim2")).toBe(false);
  });

  it("preserves the err flag only when truthy", () => {
    const baseline: ComposerState = {
      ...presetTemplates["team-productivity"],
      filters: { error: undefined },
    };
    const params = serializeToUrl(baseline);
    expect(params.has("err")).toBe(false);

    const withErr: ComposerState = {
      ...baseline,
      filters: { error: true },
    };
    const params2 = serializeToUrl(withErr);
    expect(params2.get("err")).toBe("1");
  });
});

describe("resolveWindow", () => {
  it("yields a window of the requested duration", () => {
    const now = new Date("2026-05-31T12:00:00Z");
    const { from, to } = resolveWindow("7d", now);
    expect(to).toBe("2026-05-31T12:00:00.000Z");
    expect(from).toBe("2026-05-24T12:00:00.000Z");
  });

  it("handles 24h windows", () => {
    const now = new Date("2026-05-31T12:00:00Z");
    const { from, to } = resolveWindow("24h", now);
    const fromDate = new Date(from);
    const toDate = new Date(to);
    expect(toDate.getTime() - fromDate.getTime()).toBe(24 * 60 * 60 * 1000);
  });

  it("rounds `now` down to the nearest minute (NEURA-656)", () => {
    // Sub-minute drift in `now()` per render was causing fresh SWR
    // cache keys per render → batch endpoint hammering. Anchoring to
    // the minute floor keeps the cache key stable for 60s of renders.
    const a = resolveWindow("7d", new Date("2026-05-31T12:34:01.123Z"));
    const b = resolveWindow("7d", new Date("2026-05-31T12:34:59.999Z"));
    expect(a.to).toBe("2026-05-31T12:34:00.000Z");
    expect(b.to).toBe("2026-05-31T12:34:00.000Z");
    expect(a.from).toBe(b.from);

    // Crossing a minute boundary moves the anchor forward, as expected.
    const c = resolveWindow("7d", new Date("2026-05-31T12:35:00.000Z"));
    expect(c.to).toBe("2026-05-31T12:35:00.000Z");
    expect(c.to).not.toBe(a.to);
  });
});

describe("dimensionToGroupBy", () => {
  it("maps composer dimensions to backend group_by literals", () => {
    expect(dimensionToGroupBy("user")).toBe("user");
    expect(dimensionToGroupBy("repo")).toBe("repo");
    expect(dimensionToGroupBy("tool_canonical")).toBe("tool");
    expect(dimensionToGroupBy("skill_name")).toBe("skill");
    expect(dimensionToGroupBy("model")).toBe("model");
    expect(dimensionToGroupBy("none")).toBe("none");
  });

  it("returns undefined for time and error_kind", () => {
    // `time` is the implicit per-bucket grouping; the backend would
    // double-group on a `group_by=time`.
    expect(dimensionToGroupBy("time")).toBeUndefined();
    // `error_kind` is a metric column on the failures CAGG, not a
    // pivot column server-side.
    expect(dimensionToGroupBy("error_kind")).toBeUndefined();
  });
});

describe("deserializeFromUrl derives what the URL cannot be trusted for", () => {
  it("ignores a ?primitive= that contradicts the named preset", () => {
    // THE REGRESSION THIS TEST EXISTS TO CATCH. `preset` chooses the
    // component and the component chooses the aggregate, but
    // `primitive` was read independently — so this URL rendered the
    // failures preset while the composer advertised "Tokens" and
    // offered token dimensions, with no control on screen able to
    // repair the mismatch.
    const { state, presetKey } = deserializeFromUrl(
      new URLSearchParams("preset=failure-mining&primitive=tokens&dim=model"),
    );
    expect(presetKey).toBe("failure-mining");
    expect(state.primitive).toBe("failures");
  });

  it("clamps a dimension the preset's primitive cannot group by", () => {
    // `model` is a tokens dimension; asking the failures CAGG to group
    // by it is a 422 the user could not clear from the UI.
    const { state } = deserializeFromUrl(
      new URLSearchParams("preset=failure-mining&dim=model"),
    );
    expect(VALID_DIMENSIONS[state.primitive]).not.toContain("model");
    expect(state.dimension).toBe(presetTemplates["failure-mining"].dimension);
  });

  it("keeps a dimension the preset's primitive does support", () => {
    const { state } = deserializeFromUrl(
      new URLSearchParams("preset=failure-mining&dim=repo"),
    );
    expect(state.dimension).toBe("repo");
  });

  it("still honours ?primitive= for a saved view with no preset key", () => {
    // A saved view serialises without a `preset`, so the URL is the
    // only source of truth there — clamping it to a default would
    // break every saved view.
    const { state, presetKey } = deserializeFromUrl(
      new URLSearchParams("primitive=tokens&dim=model"),
    );
    expect(presetKey).toBeUndefined();
    expect(state.primitive).toBe("tokens");
    expect(state.dimension).toBe("model");
  });

  it("falls back to the default preset for an unknown preset key", () => {
    const { state } = deserializeFromUrl(new URLSearchParams("preset=nope"));
    expect(state.primitive).toBe(presetTemplates[DEFAULT_PRESET].primitive);
  });
});

describe("PRESETS_WITH_FIXED_DIMENSION", () => {
  it("names the preset whose group_by is hardcoded in the component", () => {
    // Per-engineer coaching pins `group_by: "user"` / `"tool"`, so a
    // live Dimension dropdown there rewrote the URL and issued
    // byte-identical queries — the dead-control class the viz/dim2
    // removal was about.
    expect(PRESETS_WITH_FIXED_DIMENSION.has("per-engineer-coaching")).toBe(true);
    expect(PRESETS_WITH_FIXED_DIMENSION.has("team-productivity")).toBe(false);
  });
});
