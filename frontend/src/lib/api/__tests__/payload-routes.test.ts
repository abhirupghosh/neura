import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  listProjectTasks,
} from "../../api";
import {
  getIssue,
  getPR,
  getPRComments,
  getRepoHub,
  listAllPRs,
  listIssues,
  listPRs,
} from "../github";
import {
  matchFetchedTelemetryEvent,
  TelemetryApiError,
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySessionFiles,
  useTelemetrySessionMemory,
  useTelemetrySessionSpace,
  useTelemetryMessageSearch,
  useTelemetrySessionEventSearch,
  useTelemetrySessionTurns,
  sessionEventSearchKey,
  sessionTurnsKey,
  sessionCountKey,
  useTelemetrySessions,
  useTelemetrySessionTree,
  useTelemetryRepoSpace,
  useTelemetrySessionBranches,
  messageSearchKey,
  BRANCH_MAP_REFRESH_MS,
  type EventListResponse,
  type TelemetrySessionBranchMap,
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

  it("loads the repo hub from /hub so it is not shadowed by repo-config", async () => {
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ gitnexus: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    const hub = await getRepoHub("abhirupghosh", "platform");
    expect(lastFetchUrl()).toBe("/api/proxy/repos/abhirupghosh/platform/hub");
    expect(hub).toEqual({ repo: null, gitnexus: null });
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


  it("pins cross-session message search to the sessions/search route", () => {
    useTelemetryMessageSearch("inspect this", { cursor: "cursor-9", limit: 30 });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/search?q=inspect+this&cursor=cursor-9&limit=30",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("pins in-session event search to the per-session search route", () => {
    useTelemetrySessionEventSearch("s1", "foo");

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/search?q=foo&limit=50",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("keysets in-session event search on after_seq", () => {
    useTelemetrySessionEventSearch("s1", "foo", { afterSeq: 120, limit: 25 });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/search?q=foo&after_seq=120&limit=25",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("does not fetch in-session event search for queries shorter than two characters", () => {
    useTelemetrySessionEventSearch("s1", "a");

    expect(useSWRMock).toHaveBeenLastCalledWith(
      null,
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("does not fetch in-session event search before the session id is known", () => {
    useTelemetrySessionEventSearch(undefined, "foo");

    expect(useSWRMock).toHaveBeenLastCalledWith(
      null,
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("keeps today's in-session search key when speakers are omitted or empty", () => {
    expect(sessionEventSearchKey("s1", "foo")).toBe(
      "/api/proxy/telemetry/sessions/s1/search?q=foo&limit=50",
    );
    expect(sessionEventSearchKey("s1", "foo", { speakers: [] })).toBe(
      "/api/proxy/telemetry/sessions/s1/search?q=foo&limit=50",
    );
    useTelemetrySessionEventSearch("s1", "foo", { speakers: [] });
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/search?q=foo&limit=50",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("appends each speaker after q, after_seq, and limit", () => {
    useTelemetrySessionEventSearch("s1", "foo", {
      afterSeq: 120,
      limit: 25,
      speakers: ["human", "assistant"],
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/search?q=foo&after_seq=120&limit=25&speaker=human&speaker=assistant",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("pins session turns to the turns route and keysets on after_seq", () => {
    expect(sessionTurnsKey("s1")).toBe("/api/proxy/telemetry/sessions/s1/turns");
    useTelemetrySessionTurns("s1");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/turns",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );

    useTelemetrySessionTurns("s1", { afterSeq: 40, limit: 100 });
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/turns?after_seq=40&limit=100",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
        refreshInterval: 0,
      }),
    );

    useTelemetrySessionTurns("s1", { live: true });
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/turns",
      expect.any(Function),
      expect.objectContaining({
        refreshInterval: 30000,
      }),
    );
  });

  it("does not fetch session turns before the session id is known", () => {
    expect(sessionTurnsKey(undefined)).toBeNull();
    useTelemetrySessionTurns(undefined);
    expect(useSWRMock).toHaveBeenLastCalledWith(
      null,
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("does not fetch message search for queries shorter than two characters", () => {
    useTelemetryMessageSearch("a");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      null,
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );
  });

  it("pins telemetry sessions to summary list pages", () => {
    useTelemetrySessions({
      cursor: "cursor-1",
      repoKey: "abhirupghosh/neura",
      limit: 50,
      view: "summary",
    });

    // `rollUpChildren` defaults to true, so the key carries it even though
    // the caller named no facet — that default is the UI contract.
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions?cursor=cursor-1&repo_key=abhirupghosh%2Fneura&view=summary&limit=50&roll_up_children=true",
      expect.any(Function),
      expect.objectContaining({
        refreshInterval: 15000,
      }),
    );
  });

  it("spells an opt-out as roll_up_children=false", () => {
    // The backend now defaults to rolled up, so leaving the flag out would
    // ask for the very list the caller opted out of. Explicit both ways.
    useTelemetrySessions({
      cursor: "cursor-1",
      repoKey: "abhirupghosh/neura",
      limit: 50,
      view: "summary",
      rollUpChildren: false,
      // Meaningless on a flat list, so it never reaches the key.
      orphans: true,
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions?cursor=cursor-1&repo_key=abhirupghosh%2Fneura&view=summary&limit=50&roll_up_children=false",
      expect.any(Function),
      expect.objectContaining({
        refreshInterval: 15000,
      }),
    );
  });

  it("counts with the list's own facets and no paging", () => {
    expect(
      sessionCountKey({
        scope: "team",
        tool: "codex",
        repoKey: "__none__",
        orphans: true,
        since: "2026-09-01T00:00:00.000Z",
        hasErrors: true,
      }),
    ).toBe(
      "/api/proxy/telemetry/sessions/count?scope=team&tool=codex&repo_key=__none__" +
        "&roll_up_children=true&orphans=true&since=2026-09-01T00%3A00%3A00.000Z&has_errors=true",
    );
  });

  it("asks for the orphans view by flag", () => {
    useTelemetrySessions({ view: "summary", limit: 50, orphans: true });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions?view=summary&limit=50&roll_up_children=true&orphans=true",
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

  it("fetches session tree and file hotspots by neura session id", () => {
    useTelemetrySessionTree("session-1");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/tree",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );

    useTelemetrySessionFiles("session-1");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/files?limit=24",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );

    useTelemetrySessionMemory("session-1");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/memory?limit=80",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );

    useTelemetrySessionSpace("session-1");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/session-1/space",
      expect.any(Function),
      expect.objectContaining({
        dedupingInterval: 8000,
      }),
    );

    useTelemetryRepoSpace("neura");
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/repos/neura/space",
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

  it("accepts a fetched payload only when id, seq, and session match", () => {
    const selected = {
      id: "event-1",
      session_id: "session-1",
      seq: 1,
      type: "tool_result",
      payload: { _summary: true },
      payload_mode: "summary" as const,
      occurred_at: "2026-06-02T12:01:00Z",
      ingested_at: "2026-06-02T12:01:01Z",
    };
    const full = {
      ...selected,
      payload: { output: "full dump" },
      payload_mode: "full" as const,
    };

    expect(
      matchFetchedTelemetryEvent({ events: [full], next_after_seq: null }, selected)?.payload,
    ).toEqual({ output: "full dump" });
    expect(
      matchFetchedTelemetryEvent(
        { events: [{ ...full, seq: 2, id: "event-2" }], next_after_seq: null },
        selected,
      ),
    ).toBeUndefined();
    expect(
      matchFetchedTelemetryEvent(
        { events: [{ ...full, session_id: "session-2" }], next_after_seq: null },
        selected,
      ),
    ).toBeUndefined();
  });
});

describe("branching contract", () => {
  it("keeps forks and branch classification optional on the event list payload", () => {
    // An older backend that knows nothing about branching must still type-check
    // and behave exactly as before — no fork chrome is implied by its absence.
    const legacy: EventListResponse = {
      events: [
        {
          id: "event-1",
          session_id: "session-1",
          seq: 1,
          type: "user_message",
          payload: { _summary: true },
          occurred_at: "2026-06-02T12:00:00Z",
          ingested_at: "2026-06-02T12:00:01Z",
        },
      ],
      next_after_seq: null,
    };
    expect(legacy.branching).toBeUndefined();
    expect(legacy.forks).toBeUndefined();
    expect(legacy.events[0].branch).toBeUndefined();
    // `branch_version` came later still; a response predating it must remain a
    // valid payload, and its absence is what tells the reader not to fetch the
    // whole-session map at all.
    expect(legacy.branch_version).toBeUndefined();

    const branched: EventListResponse = {
      ...legacy,
      events: [{ ...legacy.events[0], branch: "abandoned", fork_id: "fork-a" }],
      branching: "computed",
      forks: [
        { fork_id: "fork-a", start_seq: 1, end_seq: 1, event_count: 1, rejoin_seq: 2 },
      ],
    };
    expect(branched.forks?.[0].rejoin_seq).toBe(2);
    expect(branched.events[0].branch).toBe("abandoned");
  });

  it("describes the whole-session branch map as sparse unless truncated", () => {
    const map: TelemetrySessionBranchMap = {
      branching: "computed",
      branch_version: "v2",
      abandoned: [
        { seq: 2, fork_id: "fork-a" },
        { seq: 3, fork_id: "fork-a" },
      ],
    };
    // Sparse and complete: listed seqs are abandoned, every other seq in the
    // session is active — which is what licenses CLEARING a stale stamp.
    expect(map.abandoned?.map((a) => a.seq)).toEqual([2, 3]);
    expect(map.truncated).toBeUndefined();

    // Clipped: the positive marks still hold, but absence means nothing, so a
    // stamp the map does not mention must be left alone.
    const clipped: TelemetrySessionBranchMap = { ...map, truncated: true };
    expect(clipped.truncated).toBe(true);
  });

  it("keys the whole-session branch map on the session alone", () => {
    useTelemetrySessionBranches("s1");

    // NOT on the classification version. The version is an output of this
    // route, and keying on the one the events page reported made the map's key
    // go null — and the re-stamp with it — for the whole duration of every
    // "Load more", which is exactly when a rewind would surface.
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/branches",
      expect.any(Function),
      expect.objectContaining({ dedupingInterval: 8000, refreshInterval: 0 }),
    );
  });

  it("polls the branch map only while the session is live", () => {
    useTelemetrySessionBranches("s1", { live: true });
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/branches",
      expect.any(Function),
      expect.objectContaining({ refreshInterval: BRANCH_MAP_REFRESH_MS }),
    );

    useTelemetrySessionBranches("s1", { live: false });
    expect(useSWRMock).toHaveBeenLastCalledWith(
      "/api/proxy/telemetry/sessions/s1/branches",
      expect.any(Function),
      expect.objectContaining({ refreshInterval: 0 }),
    );
  });

  it("does not fetch the branch map without a session id", () => {
    useTelemetrySessionBranches(undefined, { live: true });
    expect(useSWRMock).toHaveBeenLastCalledWith(
      null,
      expect.any(Function),
      expect.objectContaining({ dedupingInterval: 8000 }),
    );
  });
});

describe("messageSearchKey", () => {
  it("keeps an unfiltered team search on the bare key", () => {
    // Load-bearing: `handleRetry` rebuilds the page-1 key from scratch, so an
    // unfiltered search has to produce the byte-identical string the hook did,
    // and the backend's own defaults (team scope, all time) stay implicit.
    expect(messageSearchKey("deploy", { limit: 30 })).toBe(
      "/api/proxy/telemetry/sessions/search?q=deploy&limit=30",
    );
    expect(messageSearchKey("deploy", { limit: 30, scope: "team" })).toBe(
      "/api/proxy/telemetry/sessions/search?q=deploy&limit=30",
    );
  });

  it("serialises every facet after the paging params", () => {
    expect(
      messageSearchKey("deploy", {
        limit: 30,
        scope: "mine",
        userId: "user-2",
        repoKey: "neura",
        branch: "main",
        tool: "codex",
        speakers: ["human", "parent_agent"],
        since: "2026-09-01T00:00:00.000Z",
        hasPr: true,
      }),
    ).toBe(
      "/api/proxy/telemetry/sessions/search?q=deploy&limit=30&scope=mine&user_id=user-2" +
        "&repo_key=neura&branch=main&tool=codex&speaker=human" +
        "&speaker=parent_agent&from=2026-09-01T00%3A00%3A00.000Z&has_pr=true",
    );
  });

  it("does not fetch a query shorter than two characters", () => {
    expect(messageSearchKey(" a ", { limit: 30 })).toBeNull();
  });
});

describe("TelemetryApiError", () => {
  it("unwraps proxy JSON error bodies", () => {
    const unauthorized = new TelemetryApiError(401, '{"error":"Unauthorized"}');
    expect(unauthorized.message).toBe("Unauthorized");
    expect(unauthorized.status).toBe(401);

    const down = new TelemetryApiError(502, '{"error":"Backend unavailable"}');
    expect(down.message).toBe("Backend unavailable");
  });
});
