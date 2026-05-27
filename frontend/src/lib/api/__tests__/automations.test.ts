/**
 * Unit coverage for the automations API client mutations (NEURA-614).
 *
 * The mutation helpers (``createAutomation``, ``patchAutomation``,
 * ``runNowAutomation``) wrap ``fetch`` against the proxy URL. We mock
 * ``fetch`` to assert the request shape — method, body, JSON-content-
 * type — and the parsing of the response.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  createAutomation,
  patchAutomation,
  runNowAutomation,
} from "../automations";
import type {
  Automation,
  AutomationCreatePayload,
  RunNowResponse,
} from "@/types/automations";

const SAMPLE: Automation = {
  id: "auto-1",
  kind: "github_ship_brief",
  kind_version: 1,
  scope: "org",
  owner_user_id: "user-1",
  name: "Sample",
  description: null,
  schedule_cron: "0 9 * * *",
  schedule_tz: "UTC",
  next_run_at: "2026-05-28T09:00:00Z",
  paused: false,
  inputs: {},
  model_config: {},
  tool_grants: {},
  fan_out: null,
  created_at: null,
  updated_at: null,
};

let fetchSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  fetchSpy = vi.spyOn(globalThis, "fetch");
});

afterEach(() => {
  fetchSpy.mockRestore();
});

function jsonResponse<T>(body: T, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("createAutomation", () => {
  it("POSTs JSON to /api/proxy/automations", async () => {
    fetchSpy.mockResolvedValue(jsonResponse(SAMPLE, 201));
    const payload: AutomationCreatePayload = {
      kind: "github_ship_brief",
      kind_version: 1,
      scope: "org",
      name: "New",
      inputs: { repos: ["a/b"] },
    };
    const result = await createAutomation(payload);
    expect(result.id).toBe("auto-1");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/proxy/automations");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(init?.body as string)).toEqual(payload);
  });

  it("surfaces error responses by throwing", async () => {
    fetchSpy.mockResolvedValue(
      new Response("forbidden", { status: 403 }),
    );
    await expect(
      createAutomation({
        kind: "github_ship_brief",
        scope: "org",
        name: "x",
        inputs: {},
      }),
    ).rejects.toThrow(/forbidden|403/);
  });
});

describe("patchAutomation", () => {
  it("PATCHes JSON to /api/proxy/automations/{id}", async () => {
    fetchSpy.mockResolvedValue(jsonResponse({ ...SAMPLE, paused: true }));
    const result = await patchAutomation("auto-1", { paused: true });
    expect(result.paused).toBe(true);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/proxy/automations/auto-1");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(init?.body as string)).toEqual({ paused: true });
  });
});

describe("runNowAutomation", () => {
  it("POSTs to /api/proxy/automations/{id}/run and parses the response", async () => {
    const body: RunNowResponse = { run_id: "run-1", enqueued: true };
    fetchSpy.mockResolvedValue(jsonResponse(body, 202));
    const result = await runNowAutomation("auto-1");
    expect(result).toEqual(body);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/proxy/automations/auto-1/run");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeUndefined();
  });
});
