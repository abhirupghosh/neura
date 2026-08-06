import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  getLinearBoard,
  listLinearIssues,
  listProjectSessions,
  listProjectTasks,
} from "../../api";
import {
  getIssue,
  getPR,
  getPRComments,
  listAllPRs,
  listIssues,
  listPRs,
} from "../github";
import {
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySessions,
} from "../telemetry";
import useSWR from "swr";

vi.mock("swr", () => ({
  default: vi.fn(() => ({ data: undefined, error: undefined, isLoading: false })),
}));

let fetchSpy: ReturnType<typeof vi.spyOn>;
const useSWRMock = vi.mocked(useSWR);

beforeEach(() => {
  useSWRMock.mockClear();
  fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ items: [], prs: [], comments: [], issues: [] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );
});

afterEach(() => {
  fetchSpy.mockRestore();
});

function lastFetchUrl(): string {
  const [url] = fetchSpy.mock.calls.at(-1) ?? [];
  return String(url);
}

describe("payload-efficient API route contracts", () => {
  it("pins project GitHub PR list calls to summary keyset pages", async () => {
    await listPRs("proj 1", {
      state: "open",
      cursor: "cursor 1",
      limit: 50,
      view: "summary",
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj%201/prs?state=open&cursor=cursor+1&limit=50&view=summary",
    );
  });

  it("pins org GitHub PR list calls to filtered summary pages", async () => {
    await listAllPRs({
      state: "all",
      repo: "platform/neura",
      author: "octo",
      cursor: "cursor-2",
      limit: 20,
      view: "summary",
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/repos/prs?state=all&repo=platform%2Fneura&author=octo&cursor=cursor-2&limit=20&view=summary",
    );
  });

  it("pins GitHub comment calls to active-tab cursor pages", async () => {
    await getPRComments("proj-1", 42, {
      repo: "abhirupghosh/neura",
      kind: "review_comment",
      cursor: "comment-cursor",
      limit: 50,
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj-1/prs/42/comments?repo=abhirupghosh%2Fneura&kind=review_comment&cursor=comment-cursor&limit=50",
    );
  });

  it("pins GitHub PR details to repo-disambiguated fetches", async () => {
    await getPR("proj-1", 42, { repo: "abhirupghosh/neura" });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj-1/prs/42?repo=abhirupghosh%2Fneura",
    );
  });

  it("pins project GitHub issue list calls to summary filtered pages", async () => {
    await listIssues("proj-1", {
      state: "open",
      cursor: "cursor-iss",
      limit: 50,
      q: "auth",
      view: "summary",
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj-1/issues?state=open&cursor=cursor-iss&limit=50&q=auth&view=summary",
    );
  });

  it("pins GitHub issue details to repo-disambiguated fetches", async () => {
    await getIssue("proj-1", 7, { repo: "abhirupghosh/neura" });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj-1/issues/7?repo=abhirupghosh%2Fneura",
    );
  });

  it("pins Linear issue lists to summary filtered pages", async () => {
    await listLinearIssues("proj-1", {
      stateId: "state-1",
      limit: 50,
      cursor: "50",
      q: "auth",
      view: "summary",
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/linear/projects/proj-1/issues?state_id=state-1&limit=50&cursor=50&q=auth&view=summary",
    );
  });

  it("pins Linear boards to summary per-column limits", async () => {
    await getLinearBoard("proj-1", {
      view: "summary",
      perColumnLimit: 50,
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/linear/projects/proj-1/board?view=summary&per_column_limit=50",
    );
  });

  it("pins project tasks to status-scoped cursor summary pages", async () => {
    await listProjectTasks("proj-1", {
      per_page: 25,
      cursor: "25",
      status: "pending",
      view: "summary",
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj-1/tasks?per_page=25&cursor=25&status=pending&view=summary",
    );
  });

  it("pins project sessions to cursor summary pages", async () => {
    await listProjectSessions("proj-1", {
      per_page: 25,
      cursor: "25",
      view: "summary",
    });

    expect(lastFetchUrl()).toBe(
      "/api/proxy/projects/proj-1/sessions?per_page=25&cursor=25&view=summary",
    );
  });

  it("pins telemetry sessions to summary list pages", () => {
    useTelemetrySessions({
      cursor: "cursor-1",
      repoKey: "abhirupghosh/neura",
      limit: 50,
      view: "summary",
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions?cursor=cursor-1&repo_key=abhirupghosh%2Fneura&view=summary&limit=50",
      expect.any(Function),
      expect.objectContaining({
        refreshInterval: 15000,
      }),
    );
  });

  it("pins telemetry events to summary payload pages with backend filters", () => {
    useTelemetryEvents("session-1", {
      afterSeq: 10,
      eventType: "tool_call",
      toolClass: "shell",
      limit: 200,
      payloadMode: "summary",
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/events?after_seq=10&event_type=tool_call&tool_class=shell&payload_mode=summary&limit=200",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("allows tool-class filtering without forcing a single event type", () => {
    useTelemetryEvents("session-1", {
      toolClass: "mcp",
      limit: 200,
      payloadMode: "summary",
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/events?tool_class=mcp&payload_mode=summary&limit=200",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("pins lazy telemetry payload expansion to one full event", () => {
    useTelemetryEventPayload("session-1", 11, true);

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/events?after_seq=10&limit=1&payload_mode=full",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });
});
