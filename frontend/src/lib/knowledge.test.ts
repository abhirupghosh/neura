import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  KnowledgeApiError,
  controlKnowledgeSchedule,
  queryKnowledgeMemory,
  readKnowledgeMemoryCredentials,
  readKnowledgeActivity,
  readKnowledgeBriefs,
  readKnowledgeConversations,
  readKnowledgeReasoning,
  readKnowledgeReview,
  readKnowledgeSchedules,
  readKnowledgeStore,
  readKnowledgeSources,
  readKnowledgeStatus,
  refreshAllKnowledgeSources,
  refreshKnowledgeSource,
  revokeKnowledgeMemoryCredentials,
} from "./knowledge";

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ enabled: true }), { status: 200 })),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function lastFetchCall() {
  const fetchMock = vi.mocked(globalThis.fetch);
  const [url, init] = fetchMock.mock.calls.at(-1) ?? [];
  return { url: String(url), init };
}

describe("knowledge API client", () => {
  it("routes status and source requests through the frontend proxy", async () => {
    await readKnowledgeStatus();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/status");

    await readKnowledgeSources();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/sources");

    await readKnowledgeStore();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/store");

    await readKnowledgeActivity(8);
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/activity?limit=8");

    await readKnowledgeConversations(8);
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/conversations?limit=8");

    await readKnowledgeReasoning(8);
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/reasoning?limit=8");

    await readKnowledgeBriefs(8);
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/briefs?limit=8");

    await readKnowledgeSchedules();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/schedules");

    await readKnowledgeReview();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/review");

    await readKnowledgeMemoryCredentials();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/memory/credentials");

    await refreshKnowledgeSource("github");
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/sources/github/refresh");
    expect(lastFetchCall().init?.method).toBe("POST");

    await refreshAllKnowledgeSources();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/sources/refresh");
    expect(lastFetchCall().init?.method).toBe("POST");

    await controlKnowledgeSchedule("daily-source-refresh", "run");
    expect(lastFetchCall().url).toBe(
      "/api/proxy/knowledge/schedules/daily-source-refresh/control",
    );
    expect(lastFetchCall().init?.method).toBe("POST");
    expect(JSON.parse(String(lastFetchCall().init?.body))).toEqual({
      action: "run",
    });

    await revokeKnowledgeMemoryCredentials();
    expect(lastFetchCall().url).toBe("/api/proxy/knowledge/memory/credentials");
    expect(lastFetchCall().init?.method).toBe("DELETE");
  });

  it("throws a typed disabled error with backend detail", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: "Knowledge status is disabled" }), {
            status: 503,
            headers: { "content-type": "application/json" },
          }),
      ),
    );

    await expect(readKnowledgeStatus()).rejects.toMatchObject({
      status: 503,
      detail: "Knowledge status is disabled",
    } satisfies Partial<KnowledgeApiError>);
  });

  it("posts scoped memory questions without exposing implementation details", async () => {
    await queryKnowledgeMemory({
      question: "What did I decide?",
      scope: "user",
      limit: 3,
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("/api/proxy/knowledge/memory/query");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      question: "What did I decide?",
      scope: "user",
      limit: 3,
    });
  });
});
