/**
 * Tool-class taxonomy parity (Project 031, item C2).
 *
 * `tests/fixtures/tool_class_taxonomy.json` at the repo root is the single
 * source of truth for the tool name -> tool class mapping. This suite and
 * `tests/test_telemetry_helpers.py::TestToolClassTaxonomyParity` both read
 * it, so a fixture edit that only one classifier follows turns one of the
 * two red.
 */

import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import type { TelemetryToolClass } from "@/lib/api/telemetry";

import { classifyEventToolClassKey, classifyToolClassKey } from "./tool-class";

interface Taxonomy {
  classes: TelemetryToolClass[];
  exact: Record<string, string[]>;
  event_types: Record<string, TelemetryToolClass>;
  /** `type` defaults to `tool_call`; `name` is null for a type-classified event. */
  cases: { name: string | null; type?: string; class: TelemetryToolClass }[];
}

// src/app/(dashboard)/transcripts/[id]/ -> frontend/ -> repo root (6 up).
const FIXTURE_PATH = path.resolve(
  import.meta.dirname,
  "../../../../../../tests/fixtures/tool_class_taxonomy.json",
);

const taxonomy = JSON.parse(readFileSync(FIXTURE_PATH, "utf8")) as Taxonomy;

/**
 * Spelled out rather than derived so widening the `TelemetryToolClass`
 * union without widening the fixture fails here.
 */
const UNION_MEMBERS: TelemetryToolClass[] = [
  "shell",
  "file_read",
  "file_edit",
  "file_write",
  "search",
  "subagent",
  "plan",
  "mcp",
  "browser",
  "network",
  "other",
];

describe("tool-class taxonomy fixture", () => {
  it("lists exactly the TelemetryToolClass union members", () => {
    expect(taxonomy.classes).toEqual(UNION_MEMBERS);
  });

  it("covers every class at least once in its cases", () => {
    const covered = new Set(taxonomy.cases.map((entry) => entry.class));
    expect([...covered].sort()).toEqual([...UNION_MEMBERS].sort());
  });
});

describe("classifyEventToolClassKey", () => {
  it.each(taxonomy.cases)(
    "classifies $name (type $type) as $class",
    ({ name, type, class: expected }) => {
      expect(classifyEventToolClassKey(type ?? "tool_call", name)).toBe(expected);
    },
  );

  it("classifies every fixture event type on its type alone", () => {
    for (const [eventType, expected] of Object.entries(taxonomy.event_types)) {
      expect(classifyEventToolClassKey(eventType, null)).toBe(expected);
    }
  });

  it("does not bucket a subagent_spawn under other", () => {
    // The chip count is computed here while the chip's filter runs on the
    // server, whose `tool_class=other` clause explicitly negates
    // `type = 'subagent_spawn'`. Counting it as "Other" made the two
    // disagree: the count promised a row the list never returned.
    expect(classifyEventToolClassKey("subagent_spawn", null)).toBe("subagent");
    expect(classifyEventToolClassKey("plan_update", null)).toBe("plan");
    expect(classifyEventToolClassKey("assistant_message", null)).toBe("other");
  });
});

describe("classifyToolClassKey", () => {
  it.each(taxonomy.cases.filter((entry) => entry.type === undefined))(
    "classifies $name as $class",
    ({ name, class: expected }) => {
      expect(classifyToolClassKey(name)).toBe(expected);
    },
  );

  it("classifies every exact name under its fixture class", () => {
    for (const [toolClass, names] of Object.entries(taxonomy.exact)) {
      for (const name of names) {
        expect(classifyToolClassKey(name)).toBe(toolClass);
      }
    }
  });

  it("gives mcp precedence over browser and over the agent substring", () => {
    expect(classifyToolClassKey("mcp__exa__agent_run")).toBe("mcp");
    expect(classifyToolClassKey("mcp__playwright__browser_click")).toBe("mcp");
    expect(classifyToolClassKey("browser_agent_step")).toBe("browser");
    expect(classifyToolClassKey("agent_run")).toBe("subagent");
  });

  it("falls back to other for an empty name", () => {
    expect(classifyToolClassKey(null)).toBe("other");
    expect(classifyToolClassKey("")).toBe("other");
  });
});
