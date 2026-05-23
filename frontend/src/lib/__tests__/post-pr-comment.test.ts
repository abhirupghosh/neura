/**
 * Unit tests for the Phase 7b `postPRComment` client + PRCommentWriteError
 * mapping. We mock `fetch` per-test; the real network must never be hit.
 *
 * Coverage:
 *   - successful inline POST returns a payload-shaped PRInlineComment
 *   - 409 throws with reason="stale_sha"
 *   - 422 (Pydantic) throws with reason="validation" and preserves detail
 *   - 502 throws with reason="upstream"
 *   - network failure throws with reason="network"
 *   - 422 with a Pydantic list `detail` extracts the first msg
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  postPRComment,
  PRCommentWriteError,
  type PRInlineComment,
} from "../api/pr-diff";

type FetchMock = ReturnType<typeof vi.fn>;

function installFetchMock(impl: (...args: unknown[]) => Promise<Response> | Response): FetchMock {
  const mock = vi.fn(impl);
  // Cast through `unknown` because Vitest's `vi.stubGlobal` expects a wide
  // signature and we only need the call shape used by the client helper.
  (globalThis as unknown as { fetch: typeof fetch }).fetch = mock as unknown as typeof fetch;
  return mock;
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const baseInline: PRInlineComment = {
  id: 42,
  node_id: "PRRC_kw1",
  review_id: null,
  thread_id: null,
  in_reply_to_id: null,
  path: "src/main.py",
  line: 10,
  original_line: 10,
  side: "RIGHT",
  start_line: null,
  start_side: null,
  diff_hunk: "@@ -1,2 +1,2 @@",
  commit_id: "abc123",
  original_commit_id: "abc123",
  subject_type: "line",
  body: "lgtm",
  author: { login: "alice", type: "User", id: 1 },
  created_at: "2026-05-15T00:00:00Z",
  updated_at: "2026-05-15T00:00:00Z",
  reactions: {
    "+1": 0,
    "-1": 0,
    laugh: 0,
    hooray: 0,
    confused: 0,
    heart: 0,
    rocket: 0,
    eyes: 0,
    total_count: 0,
  },
  html_url: "https://github.com/x/y/pull/1#discussion_r42",
  resolved: null,
  resolved_by: null,
  outdated: null,
  collapsed: null,
  minimized: null,
  minimized_reason: null,
};

describe("postPRComment", () => {
  const originalFetch = (globalThis as unknown as { fetch: typeof fetch }).fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  });

  it("returns a payload-shaped PRInlineComment on a successful inline POST", async () => {
    const mock = installFetchMock(async (_url: unknown, init: unknown) => {
      // The client must POST JSON with the discriminator key set to 'inline'.
      const body = JSON.parse(((init as RequestInit | undefined)?.body as string) || "{}");
      expect(body.kind).toBe("inline");
      expect(body.path).toBe("src/main.py");
      expect(body.line).toBe(10);
      expect(body.side).toBe("RIGHT");
      // The client MUST NOT send commit_id; the backend resolves it.
      expect(body).not.toHaveProperty("commit_id");
      return jsonResponse(201, baseInline);
    });

    const out = await postPRComment("acme", "neura", 7, {
      kind: "inline",
      body: "lgtm",
      path: "src/main.py",
      line: 10,
      side: "RIGHT",
    });

    expect(mock).toHaveBeenCalledTimes(1);
    expect(out).toMatchObject({
      id: 42,
      path: "src/main.py",
      line: 10,
      side: "RIGHT",
      author: { login: "alice" },
    });
  });

  it("throws PRCommentWriteError(reason='stale_sha') on HTTP 409", async () => {
    installFetchMock(async () =>
      jsonResponse(409, { detail: "PR head moved during write — retry" }),
    );

    await expect(
      postPRComment("acme", "neura", 7, {
        kind: "inline",
        body: "stale",
        path: "src/main.py",
        line: 1,
        side: "RIGHT",
      }),
    ).rejects.toMatchObject({
      name: "PRCommentWriteError",
      reason: "stale_sha",
      status: 409,
      detail: "PR head moved during write — retry",
    });
  });

  it("throws PRCommentWriteError(reason='validation') on HTTP 422 and preserves detail", async () => {
    installFetchMock(async () =>
      jsonResponse(422, { detail: "start_line must be <= line" }),
    );

    const err = await postPRComment("acme", "neura", 7, {
      kind: "inline",
      body: "bad",
      path: "src/main.py",
      line: 1,
      side: "RIGHT",
      start_line: 99,
      start_side: "RIGHT",
    }).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(PRCommentWriteError);
    expect(err).toMatchObject({
      reason: "validation",
      status: 422,
      detail: "start_line must be <= line",
    });
  });

  it("extracts the first Pydantic `msg` when 422 detail is a list", async () => {
    installFetchMock(async () =>
      jsonResponse(422, {
        detail: [
          {
            type: "string_too_short",
            loc: ["body", "body"],
            msg: "String should have at least 1 character",
          },
        ],
      }),
    );

    const err = await postPRComment("acme", "neura", 7, {
      kind: "conversation",
      body: "",
    }).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(PRCommentWriteError);
    expect((err as PRCommentWriteError).detail).toBe(
      "String should have at least 1 character",
    );
  });

  it("throws PRCommentWriteError(reason='upstream') on HTTP 502", async () => {
    installFetchMock(async () =>
      jsonResponse(502, { detail: "GitHub upstream error" }),
    );

    const err = await postPRComment("acme", "neura", 7, {
      kind: "conversation",
      body: "hi",
    }).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(PRCommentWriteError);
    expect((err as PRCommentWriteError).reason).toBe("upstream");
    expect((err as PRCommentWriteError).status).toBe(502);
  });

  it("throws PRCommentWriteError(reason='not_found') on HTTP 404", async () => {
    installFetchMock(async () =>
      jsonResponse(404, { detail: "PR not found" }),
    );

    const err = await postPRComment("acme", "neura", 999, {
      kind: "conversation",
      body: "hi",
    }).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(PRCommentWriteError);
    expect((err as PRCommentWriteError).reason).toBe("not_found");
  });

  it("throws PRCommentWriteError(reason='network') when fetch rejects", async () => {
    installFetchMock(async () => {
      throw new TypeError("Failed to fetch");
    });

    const err = await postPRComment("acme", "neura", 7, {
      kind: "conversation",
      body: "hi",
    }).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(PRCommentWriteError);
    expect((err as PRCommentWriteError).reason).toBe("network");
    expect((err as PRCommentWriteError).status).toBe(0);
    expect((err as PRCommentWriteError).detail).toContain("Failed to fetch");
  });

  it("posts to the correct proxy URL with JSON content-type", async () => {
    const mock = installFetchMock(async () => jsonResponse(201, baseInline));

    await postPRComment("acme repo", "neura", 7, {
      kind: "reply",
      body: "thanks",
      in_reply_to: 1,
    });

    const [calledUrl, init] = mock.mock.calls[0] as [string, RequestInit];
    expect(calledUrl).toBe("/api/proxy/prs/acme%20repo/neura/7/comments");
    expect(init.method).toBe("POST");
    const headers = init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    const body = JSON.parse((init.body as string) ?? "{}");
    expect(body).toEqual({ kind: "reply", body: "thanks", in_reply_to: 1 });
  });
});
