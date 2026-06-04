import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { DatabaseViewSurface } from "./DatabaseViewSurface";
import type {
  DatabaseFieldDefinition,
  DatabaseRowsResponse,
  DatabaseSavedView,
} from "@/lib/api/database-views";

const api = vi.hoisted(() => ({
  createDatabaseAnnotationField: vi.fn(),
  createPersonalDatabaseView: vi.fn(),
  createProjectDatabaseView: vi.fn(),
  getDatabaseRowEvidence: vi.fn(),
  getSavedDatabaseViewRows: vi.fn(),
  queryDatabaseRows: vi.fn(),
  upsertDatabaseAnnotationValue: vi.fn(),
  upsertDatabaseViewOverride: vi.fn(),
  useDatabaseFieldCatalog: vi.fn(),
  usePersonalDatabaseViews: vi.fn(),
  useProjectDatabaseViews: vi.fn(),
}));

vi.mock("@/lib/api/database-views", () => api);

let container: HTMLDivElement;
let root: Root;
let catalogMutate: ReturnType<typeof vi.fn>;
let personalMutate: ReturnType<typeof vi.fn>;
let projectMutate: ReturnType<typeof vi.fn>;

const FIELDS: DatabaseFieldDefinition[] = [
  {
    slug: "resource",
    label: "Resource",
    resource_family: "common",
    value_type: "enum",
    source_path: "normalized.resource",
    filter_ops: ["eq"],
    sort_allowed: true,
    group_allowed: true,
    display_default: true,
    edit_policy: "readonly",
  },
  {
    slug: "name_or_id",
    label: "Name",
    resource_family: "common",
    value_type: "text",
    source_path: "normalized.name_or_id",
    filter_ops: ["eq", "contains"],
    sort_allowed: true,
    group_allowed: false,
    display_default: true,
    edit_policy: "readonly",
  },
  {
    slug: "status",
    label: "Status",
    resource_family: "common",
    value_type: "enum",
    source_path: "normalized.status",
    filter_ops: ["eq"],
    sort_allowed: true,
    group_allowed: true,
    display_default: true,
    edit_policy: "readonly",
  },
  {
    slug: "cost_usd",
    label: "Cost",
    resource_family: "common",
    value_type: "currency",
    source_path: "normalized.cost_usd",
    filter_ops: ["gt"],
    sort_allowed: true,
    group_allowed: false,
    display_default: false,
    edit_policy: "readonly",
  },
];

const PROJECT_VIEW: DatabaseSavedView = {
  id: "project-view",
  scope: "project",
  project_id: "p1",
  owner_user_id: null,
  name: "Failed runs",
  description: "",
  resource_families: ["code_session", "browser_run"],
  filters: { field: "status", op: "eq", value: "failed" },
  sorts: [{ field: "started_or_created_at", direction: "desc" }],
  grouping: {},
  display: { visible_fields: ["resource", "name_or_id", "status"] },
  layout: "table",
};

const ROWS: DatabaseRowsResponse = {
  rows: [
    {
      id: "code_session:cs1",
      resource_family: "code_session",
      resource_id: "cs1",
      project_id: "p1",
      values: {
        resource: "Code Session",
        name_or_id: "cs1",
        status: "running",
        cost_usd: 1.25,
      },
    },
  ],
  total: 1,
  groups: [],
  field_catalog: FIELDS,
  annotation_fields: [],
};

const OVERRIDE_ROWS: DatabaseRowsResponse = {
  ...ROWS,
  view: {
    ...PROJECT_VIEW,
    filters: { field: "status", op: "eq", value: "running" },
    display: { visible_fields: ["resource", "name_or_id", "cost_usd"] },
  },
};

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  catalogMutate = vi.fn().mockResolvedValue(undefined);
  personalMutate = vi.fn().mockResolvedValue(undefined);
  projectMutate = vi.fn().mockResolvedValue(undefined);
  api.useDatabaseFieldCatalog.mockReturnValue({
    data: { fields: FIELDS, annotation_fields: [], resource_families: ["code_session"] },
    isLoading: false,
    mutate: catalogMutate,
  });
  api.usePersonalDatabaseViews.mockReturnValue({
    data: { views: [] },
    isLoading: false,
    mutate: personalMutate,
  });
  api.useProjectDatabaseViews.mockReturnValue({
    data: { views: [] },
    isLoading: false,
    mutate: projectMutate,
  });
  api.queryDatabaseRows.mockResolvedValue(ROWS);
  api.getSavedDatabaseViewRows.mockResolvedValue(ROWS);
  api.upsertDatabaseAnnotationValue.mockResolvedValue({});
  api.upsertDatabaseViewOverride.mockResolvedValue({ override: {} });
  api.createDatabaseAnnotationField.mockResolvedValue({
    id: "field-new",
    scope: "personal",
    owner_user_id: "u1",
    project_id: null,
    resource_family: "code_session",
    slug: "qa_note",
    label: "QA Note",
    value_type: "text",
    validation_json: {},
  });
  api.createPersonalDatabaseView.mockResolvedValue({ ...PROJECT_VIEW, id: "personal-created" });
  api.createProjectDatabaseView.mockResolvedValue({ ...PROJECT_VIEW, id: "project-created" });
  api.getDatabaseRowEvidence.mockResolvedValue({
    resource_family: "code_session",
    resource_id: "cs1",
    row: { status: "running" },
    events: [{ seq: 0, type: "started" }],
  });
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.clearAllMocks();
});

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
  await flush();
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

function clickButton(label: string): void {
  const button = Array.from(document.body.querySelectorAll("button")).find(
    (item) => item.getAttribute("aria-label") === label || item.textContent?.includes(label),
  );
  if (!button) throw new Error(`button not found: ${label}`);
  act(() => {
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function changeInput(label: string, value: string): void {
  const input = Array.from(document.body.querySelectorAll("input")).find(
    (item) => item.getAttribute("aria-label") === label,
  ) as HTMLInputElement | undefined;
  if (!input) throw new Error(`input not found: ${label}`);
  const valueSetter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )?.set;
  act(() => {
    valueSetter?.call(input, value);
    input.dispatchEvent(new InputEvent("input", { bubbles: true }));
    input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
  });
}

describe("DatabaseViewSurface", () => {
  it("queries transient rows with inferred defaults when no saved view exists", async () => {
    await mount(
      <DatabaseViewSurface
        resourceFamilies={["code_session", "browser_run"]}
        projectId="p1"
        defaultViewName="Harness runs"
      />,
    );

    expect(api.queryDatabaseRows).toHaveBeenCalledWith({
      resource_families: ["code_session", "browser_run"],
      project_id: "p1",
      filters: {},
      sorts: [{ field: "started_or_created_at", direction: "desc" }],
      grouping: {},
      display: {},
      limit: 100,
    });
    expect(container.textContent).toContain("Harness runs");
    expect(container.textContent).toContain("Code Session");
  });

  it("threads server facets from the API response into the filter value picker", async () => {
    api.queryDatabaseRows.mockResolvedValue({
      ...ROWS,
      facets: {
        status: [
          { value: "queued", label: "queued", count: 12 },
          { value: "failed", label: "failed", count: 4 },
        ],
      },
    });

    await mount(
      <DatabaseViewSurface
        resourceFamilies={["code_session", "browser_run"]}
        projectId="p1"
        defaultViewName="Harness runs"
      />,
    );

    clickButton("Filters");
    clickButton("Add filter Status");
    clickButton("Filter value");

    // The loaded row only carries status "running"; "queued"/"failed" can only
    // come from the server facets being threaded through to the table.
    expect(document.body.textContent).toContain("queued");
    expect(document.body.textContent).toContain("failed");
  });

  it("executes the preferred project saved view when one exists", async () => {
    api.useProjectDatabaseViews.mockReturnValue({
      data: { views: [PROJECT_VIEW] },
      isLoading: false,
      mutate: projectMutate,
    });

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );

    expect(api.getSavedDatabaseViewRows).toHaveBeenCalledWith("project-view", 100);
    expect(api.queryDatabaseRows).not.toHaveBeenCalled();
    expect(container.textContent).toContain("Failed runs");
  });

  it("uses the effective saved-view config returned with rows", async () => {
    api.useProjectDatabaseViews.mockReturnValue({
      data: { views: [PROJECT_VIEW] },
      isLoading: false,
      mutate: projectMutate,
    });
    api.getSavedDatabaseViewRows.mockResolvedValue(OVERRIDE_ROWS);

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );

    const headers = Array.from(container.querySelectorAll("th")).map((header) =>
      header.textContent?.trim(),
    );
    expect(headers).toContain("Cost");
    expect(headers).not.toContain("Status");
  });

  it("persists config changes as user overrides for saved views", async () => {
    api.useProjectDatabaseViews.mockReturnValue({
      data: { views: [PROJECT_VIEW] },
      isLoading: false,
      mutate: projectMutate,
    });

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );

    clickButton("Properties");
    const costCheckbox = Array.from(document.body.querySelectorAll("label")).find((label) =>
      label.textContent?.includes("Cost"),
    )!.querySelector("input")!;
    await act(async () => {
      costCheckbox.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await Promise.resolve();
    });

    expect(api.upsertDatabaseViewOverride).toHaveBeenCalledWith(
      "project-view",
      expect.objectContaining({
        display: expect.objectContaining({
          visible_fields: expect.arrayContaining(["cost_usd"]),
        }),
      }),
    );
  });

  it("creates project-scoped views from the current transient config", async () => {
    await mount(
      <DatabaseViewSurface
        resourceFamilies={["code_session", "browser_run"]}
        projectId="p1"
        defaultViewName="Harness runs"
      />,
    );

    clickButton("Save view");
    clickButton("Project shared view");
    await flush();

    expect(api.createProjectDatabaseView).toHaveBeenCalledWith(
      "p1",
      expect.objectContaining({
        name: "Harness runs shared",
        resource_families: ["code_session", "browser_run"],
      }),
    );
    expect(projectMutate).toHaveBeenCalled();
  });

  it("loads detail evidence lazily when a row opens", async () => {
    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    clickButton("Open row detail");
    await flush();

    expect(api.getDatabaseRowEvidence).toHaveBeenCalledWith(
      expect.objectContaining({ resource_family: "code_session", resource_id: "cs1" }),
      { projectId: "p1", limit: 50 },
    );
    expect(container.textContent).toContain("started");
  });

  it("persists annotation value edits from the row drawer", async () => {
    const rowsWithAnnotation: DatabaseRowsResponse = {
      ...ROWS,
      field_catalog: [
        ...FIELDS,
        {
          slug: "annotation:field-text",
          label: "Review Note",
          resource_family: "code_session",
          value_type: "text",
          source_path: "database_annotation_values.field-text",
          filter_ops: ["eq", "contains"],
          sort_allowed: true,
          group_allowed: true,
          display_default: true,
          edit_policy: "annotation",
        },
      ],
      rows: [
        {
          ...ROWS.rows[0],
          values: {
            ...ROWS.rows[0].values,
            "annotation:field-text": "Needs review",
          },
          annotations: { "field-text": "Needs review" },
        },
      ],
    };
    api.queryDatabaseRows.mockResolvedValue(rowsWithAnnotation);

    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    clickButton("Open row detail");
    changeInput("Edit Review Note", "Ready to ship");
    await flush();

    expect(api.upsertDatabaseAnnotationValue).toHaveBeenCalledWith({
      field_id: "field-text",
      resource_family: "code_session",
      resource_id: "cs1",
      value: "Ready to ship",
    });
    expect(container.textContent).toContain("Ready to ship");
  });

  it("creates annotation fields and makes the new column visible", async () => {
    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    clickButton("Properties");
    changeInput("Annotation field label", "QA Note");
    clickButton("Add annotation field");
    await flush();

    expect(api.createDatabaseAnnotationField).toHaveBeenCalledWith({
      scope: "personal",
      project_id: null,
      resource_family: "code_session",
      slug: "qa_note",
      label: "QA Note",
      value_type: "text",
      validation: {},
    });
    expect(api.queryDatabaseRows).toHaveBeenLastCalledWith(
      expect.objectContaining({
        display: expect.objectContaining({
          visible_fields: expect.arrayContaining(["annotation:field-new"]),
          field_order: expect.arrayContaining(["annotation:field-new"]),
        }),
      }),
    );
  });
});
