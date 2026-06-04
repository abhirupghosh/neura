import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  createDatabaseAnnotationField,
  createPersonalDatabaseView,
  createProjectDatabaseView,
  getDatabaseRowEvidence,
  patchDatabaseView,
  queryDatabaseRows,
  upsertDatabaseAnnotationValue,
  upsertDatabaseViewOverride,
  type DatabaseRowsResponse,
} from "../database-views";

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

const ROWS: DatabaseRowsResponse = {
  rows: [],
  total: 0,
  groups: [],
  field_catalog: [],
  annotation_fields: [],
};

describe("database-view API client", () => {
  it("creates personal and project saved views through scoped routes", async () => {
    fetchSpy
      .mockResolvedValueOnce(jsonResponse({ id: "personal-view", name: "Mine" }))
      .mockResolvedValueOnce(jsonResponse({ id: "project-view", name: "Shared" }));

    await createPersonalDatabaseView({
      name: "Mine",
      resource_families: ["telemetry_session"],
      display: { visible_fields: ["tool"] },
    });
    await createProjectDatabaseView("p1", {
      name: "Shared",
      resource_families: ["code_session", "browser_run"],
    });

    expect(fetchSpy.mock.calls[0][0]).toBe("/api/proxy/database-views");
    expect(fetchSpy.mock.calls[0][1]?.method).toBe("POST");
    expect(JSON.parse(fetchSpy.mock.calls[0][1]?.body as string)).toEqual({
      name: "Mine",
      resource_families: ["telemetry_session"],
      display: { visible_fields: ["tool"] },
    });
    expect(fetchSpy.mock.calls[1][0]).toBe("/api/proxy/projects/p1/database-views");
  });

  it("PATCHes saved-view baselines", async () => {
    fetchSpy.mockResolvedValue(jsonResponse({ id: "view-1", name: "Renamed" }));

    await patchDatabaseView("view-1", {
      name: "Renamed",
      sorts: [{ field: "status", direction: "desc" }],
    });

    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/proxy/database-views/view-1");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(init?.body as string)).toEqual({
      name: "Renamed",
      sorts: [{ field: "status", direction: "desc" }],
    });
  });

  it("POSTs transient row queries through the server proxy", async () => {
    fetchSpy.mockResolvedValue(jsonResponse(ROWS));

    await queryDatabaseRows({
      resource_families: ["code_session", "browser_run"],
      filters: { field: "status", op: "eq", value: "failed" },
      sorts: [{ field: "started_or_created_at", direction: "desc" }],
      project_id: "p1",
      limit: 50,
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/proxy/database-rows/query");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(init?.body as string)).toEqual({
      resource_families: ["code_session", "browser_run"],
      filters: { field: "status", op: "eq", value: "failed" },
      sorts: [{ field: "started_or_created_at", direction: "desc" }],
      project_id: "p1",
      limit: 50,
    });
  });

  it("PUTs user overrides without mutating the shared view route", async () => {
    fetchSpy.mockResolvedValue(
      jsonResponse({
        override: {
          saved_view_id: "view-1",
          user_id: "u1",
          display_json: { visible_fields: ["status"] },
        },
      }),
    );

    await upsertDatabaseViewOverride("view-1", {
      display: { visible_fields: ["status"] },
    });

    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/proxy/database-views/view-1/override");
    expect(init?.method).toBe("PUT");
    expect(JSON.parse(init?.body as string)).toEqual({
      display: { visible_fields: ["status"] },
    });
  });

  it("loads row evidence lazily with optional project scoping", async () => {
    fetchSpy.mockResolvedValue(
      jsonResponse({
        resource_family: "code_session",
        resource_id: "cs1",
        row: {},
        events: [],
      }),
    );

    await getDatabaseRowEvidence(
      { resource_family: "code_session", resource_id: "cs1" },
      { projectId: "p1", limit: 25 },
    );

    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe(
      "/api/proxy/database-rows/code_session/cs1/evidence?project_id=p1&limit=25",
    );
    expect(init?.method).toBeUndefined();
  });

  it("writes annotation definitions and values without source-table routes", async () => {
    fetchSpy
      .mockResolvedValueOnce(jsonResponse({ id: "field-1", slug: "note" }, 201))
      .mockResolvedValueOnce(jsonResponse({ field_id: "field-1", value_json: "ship" }));

    await createDatabaseAnnotationField({
      scope: "project",
      project_id: "p1",
      resource_family: "code_session",
      slug: "note",
      label: "Note",
      value_type: "text",
    });
    await upsertDatabaseAnnotationValue({
      field_id: "field-1",
      resource_family: "code_session",
      resource_id: "cs1",
      value: "ship",
    });

    expect(fetchSpy.mock.calls[0][0]).toBe("/api/proxy/database-annotation-fields");
    expect(fetchSpy.mock.calls[0][1]?.method).toBe("POST");
    expect(fetchSpy.mock.calls[1][0]).toBe("/api/proxy/database-annotation-values/field-1");
    expect(fetchSpy.mock.calls[1][1]?.method).toBe("PUT");
    expect(JSON.parse(fetchSpy.mock.calls[1][1]?.body as string)).toEqual({
      resource_family: "code_session",
      resource_id: "cs1",
      value: "ship",
    });
  });
});
