import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { DatabaseViewSurface } from "./DatabaseViewSurface";

// React 19 only flushes updates synchronously inside `act()` when this flag is
// set. `vitest.config.ts` declares no `setupFiles`, so without it every `act()`
// call below is a no-op wrapper: state set inside it (e.g. the Base UI
// `Menu` open flag) never commits and the menu content is never
// portalled into `document.body`. Scoped to this file on purpose — flipping it
// globally would turn silent act warnings into failures across the rest of the
// suite.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import type {
  DatabaseFieldDefinition,
  DatabaseRowsResponse,
  DatabaseSavedView,
} from "@/lib/api/database-views";

const api = vi.hoisted(() => ({
  createDatabaseAnnotationField: vi.fn(),
  createPersonalDatabaseView: vi.fn(),
  createProjectDatabaseView: vi.fn(),
  deleteDatabaseView: vi.fn(),
  deleteDatabaseViewOverride: vi.fn(),
  getDatabaseRowEvidence: vi.fn(),
  getSavedDatabaseViewRows: vi.fn(),
  patchDatabaseView: vi.fn(),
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

const PERSONAL_VIEW: DatabaseSavedView = {
  id: "personal-view",
  scope: "personal",
  project_id: null,
  owner_user_id: "u1",
  name: "Mine",
  description: "",
  resource_families: ["code_session"],
  filters: {},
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
  api.patchDatabaseView.mockImplementation((id, payload) =>
    Promise.resolve({ ...PROJECT_VIEW, id, ...payload }),
  );
  api.deleteDatabaseView.mockResolvedValue(undefined);
  api.deleteDatabaseViewOverride.mockResolvedValue(undefined);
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

function clickTestId(testId: string): void {
  const node = document.body.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;
  if (!node) throw new Error(`element not found: ${testId}`);
  act(() => {
    node.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function openViewMenu(): void {
  const trigger = document.body.querySelector(
    '[data-testid="database-view-menu-trigger"]',
  ) as HTMLButtonElement | null;
  if (!trigger) throw new Error("view menu trigger not found");
  act(() => {
    trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0 }));
    trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0 }));
    trigger.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function selectMenuItem(testId: string): void {
  const item = document.body.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;
  if (!item) throw new Error(`menu item not found: ${testId}`);
  act(() => {
    item.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0 }));
    item.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0 }));
    item.dispatchEvent(new MouseEvent("click", { bubbles: true }));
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

  it("renames a saved view from the tab menu and persists via PATCH", async () => {
    api.usePersonalDatabaseViews.mockReturnValue({
      data: { views: [PERSONAL_VIEW] },
      isLoading: false,
      mutate: personalMutate,
    });

    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    openViewMenu();
    selectMenuItem("database-view-rename");
    changeInput("View name", "Renamed mine");
    clickTestId("database-view-rename-save");
    await flush();

    expect(api.patchDatabaseView).toHaveBeenCalledWith("personal-view", { name: "Renamed mine" });
    expect(personalMutate).toHaveBeenCalled();
  });

  it("duplicates a personal view into a new personal view and selects it", async () => {
    api.usePersonalDatabaseViews.mockReturnValue({
      data: { views: [PERSONAL_VIEW] },
      isLoading: false,
      mutate: personalMutate,
    });
    api.createPersonalDatabaseView.mockResolvedValue({
      ...PERSONAL_VIEW,
      id: "personal-copy",
      name: "Mine copy",
    });

    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    openViewMenu();
    selectMenuItem("database-view-duplicate");
    await flush();

    expect(api.createPersonalDatabaseView).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Mine copy" }),
    );
    expect(personalMutate).toHaveBeenCalled();
  });

  it("deletes a saved view from the tab menu after confirmation", async () => {
    api.usePersonalDatabaseViews.mockReturnValue({
      data: { views: [PERSONAL_VIEW] },
      isLoading: false,
      mutate: personalMutate,
    });

    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    openViewMenu();
    selectMenuItem("database-view-delete");
    expect(api.deleteDatabaseView).not.toHaveBeenCalled();
    clickTestId("database-view-delete-confirm");
    await flush();

    expect(api.deleteDatabaseView).toHaveBeenCalledWith("personal-view");
    expect(personalMutate).toHaveBeenCalled();
  });

  it("resets a project-view override to the shared default", async () => {
    api.useProjectDatabaseViews.mockReturnValue({
      data: {
        views: [{ ...PROJECT_VIEW, override: { saved_view_id: "project-view", user_id: "u1" } }],
      },
      isLoading: false,
      mutate: projectMutate,
    });

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );

    openViewMenu();
    selectMenuItem("database-view-reset-override");
    await flush();

    expect(api.deleteDatabaseViewOverride).toHaveBeenCalledWith("project-view");
    // Baseline rows are reloaded after the override is dropped.
    expect(api.getSavedDatabaseViewRows).toHaveBeenLastCalledWith("project-view", 100);
  });

  it("surfaces the Edited indicator and saves personal edits via PATCH", async () => {
    api.usePersonalDatabaseViews.mockReturnValue({
      data: { views: [PERSONAL_VIEW] },
      isLoading: false,
      mutate: personalMutate,
    });

    await mount(<DatabaseViewSurface resourceFamilies={["code_session"]} projectId="p1" />);

    // Toggle a column to dirty the working config relative to the saved baseline.
    clickButton("Properties");
    const costCheckbox = Array.from(document.body.querySelectorAll("label")).find((label) =>
      label.textContent?.includes("Cost"),
    )!.querySelector("input")!;
    await act(async () => {
      costCheckbox.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await Promise.resolve();
    });
    await flush();

    expect(document.body.querySelector('[data-testid="database-view-edited"]')).not.toBeNull();

    clickTestId("database-view-save-edits");
    await flush();

    expect(api.patchDatabaseView).toHaveBeenCalledWith(
      "personal-view",
      expect.objectContaining({
        display: expect.objectContaining({
          visible_fields: expect.arrayContaining(["cost_usd"]),
        }),
      }),
    );
  });
});

describe("DatabaseViewSurface paging", () => {
  const PAGE_ONE: DatabaseRowsResponse = { ...ROWS, total: 2, next_cursor: "cursor-1" };
  const PAGE_TWO: DatabaseRowsResponse = {
    ...ROWS,
    rows: [
      {
        id: "code_session:cs2",
        resource_family: "code_session",
        resource_id: "cs2",
        project_id: "p1",
        values: { resource: "Code Session", name_or_id: "cs2", status: "failed" },
      },
    ],
    total: 2,
    groups: [],
    facets: {},
    next_cursor: null,
  };

  it("appends the next page of a transient view by cursor", async () => {
    api.queryDatabaseRows.mockResolvedValueOnce(PAGE_ONE).mockResolvedValueOnce(PAGE_TWO);

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );
    expect(document.body.querySelector('[data-testid="database-load-more"]')?.textContent).toContain(
      "1 of 2 rows",
    );

    clickButton("Load more");
    await flush();

    expect(api.queryDatabaseRows).toHaveBeenLastCalledWith(
      expect.objectContaining({ cursor: "cursor-1", limit: 100 }),
    );
    expect(container.textContent).toContain("cs1");
    expect(container.textContent).toContain("cs2");
    // The last page has no cursor: the control goes away.
    expect(document.body.querySelector('[data-testid="database-load-more"]')).toBeNull();
  });

  it("pages a saved view through the saved-view rows endpoint", async () => {
    api.useProjectDatabaseViews.mockReturnValue({
      data: { views: [PROJECT_VIEW] },
      isLoading: false,
      mutate: projectMutate,
    });
    api.getSavedDatabaseViewRows.mockResolvedValueOnce(PAGE_ONE).mockResolvedValueOnce(PAGE_TWO);

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );
    clickButton("Load more");
    await flush();

    expect(api.getSavedDatabaseViewRows).toHaveBeenLastCalledWith("project-view", 100, "cursor-1");
    expect(container.textContent).toContain("cs2");
  });

  it("drops a page that lands after the view was reloaded", async () => {
    let resolveMore: (value: DatabaseRowsResponse) => void = () => {};
    api.queryDatabaseRows
      .mockResolvedValueOnce(PAGE_ONE)
      .mockImplementationOnce(
        () =>
          new Promise<DatabaseRowsResponse>((resolve) => {
            resolveMore = resolve;
          }),
      )
      .mockResolvedValue({ ...ROWS, total: 1, next_cursor: null });

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );
    clickButton("Load more");
    // A config change reloads the first page while the next page is in flight.
    clickButton("Filters");
    clickButton("Add filter Status");
    await flush();
    await act(async () => {
      resolveMore(PAGE_TWO);
      await Promise.resolve();
    });
    await flush();

    expect(container.textContent).not.toContain("cs2");
  });
});

describe("DatabaseViewSurface reload races and notices", () => {
  const FIRST: DatabaseRowsResponse = { ...ROWS, total: 2, next_cursor: "same-cursor" };
  const STALE_PAGE: DatabaseRowsResponse = {
    ...ROWS,
    rows: [
      {
        id: "code_session:stale",
        resource_family: "code_session",
        resource_id: "stale",
        project_id: "p1",
        values: { resource: "Code Session", name_or_id: "stale-row", status: "failed" },
      },
    ],
    next_cursor: null,
  };

  it("drops a Load more page when the view reloaded to the same cursor", async () => {
    let resolveMore: (value: DatabaseRowsResponse) => void = () => {};
    api.queryDatabaseRows
      .mockResolvedValueOnce(FIRST)
      .mockImplementationOnce(
        () =>
          new Promise<DatabaseRowsResponse>((resolve) => {
            resolveMore = resolve;
          }),
      )
      // The reloaded first page ends at the very same cursor.
      .mockResolvedValue(FIRST);

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );
    clickButton("Load more");
    clickButton("Filters");
    clickButton("Add filter Status");
    await flush();
    await act(async () => {
      resolveMore(STALE_PAGE);
      await Promise.resolve();
    });
    await flush();

    expect(container.textContent).not.toContain("stale-row");
  });

  it("shows what the server left out", async () => {
    api.queryDatabaseRows.mockResolvedValue({
      ...ROWS,
      partial: true,
      notices: ["Telemetry rows are unavailable right now; showing the other rows only."],
    });

    await mount(
      <DatabaseViewSurface resourceFamilies={["telemetry_session", "browser_run"]} projectId="p1" />,
    );

    expect(document.body.querySelector('[data-testid="database-notices"]')?.textContent).toContain(
      "Telemetry rows are unavailable",
    );
  });
});

describe("DatabaseViewSurface Load more notices", () => {
  it("keeps the first page's notices and adds a later page's partial notice", async () => {
    api.queryDatabaseRows
      .mockResolvedValueOnce({
        ...ROWS,
        total: 2,
        next_cursor: "c1",
        notices: ["Telemetry events and facts show the 7 days up to now."],
      })
      .mockResolvedValueOnce({
        ...ROWS,
        rows: [
          {
            id: "code_session:cs9",
            resource_family: "code_session",
            resource_id: "cs9",
            project_id: "p1",
            values: { resource: "Code Session", name_or_id: "cs9", status: "failed" },
          },
        ],
        next_cursor: null,
        partial: true,
        notices: ["Telemetry rows are unavailable right now; showing the other rows only."],
      });

    await mount(
      <DatabaseViewSurface resourceFamilies={["code_session", "browser_run"]} projectId="p1" />,
    );
    clickButton("Load more");
    await flush();

    const notices = document.body.querySelector('[data-testid="database-notices"]')?.textContent;
    expect(notices).toContain("7 days up to now");
    expect(notices).toContain("Telemetry rows are unavailable");
    expect(container.textContent).toContain("cs9");
  });
});
