import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  GitHubUserActionError,
  approvePullRequest,
  closePullRequest,
  commentOnPullRequest,
  completeGitHubUserConnect,
  convertToDraft,
  disconnectGitHubUser,
  getGitHubUserConnection,
  isGitHubUserConnectedMessage,
  markReadyForReview,
  mergePullRequest,
  needsGitHubConnection,
  openGitHubConnectPopup,
  pullRequestPath,
  reopenPullRequest,
  replyToReviewThread,
  requestChanges,
  requestReviewers,
  resolveReviewThread,
  unresolveReviewThread,
} from "./github-user";

const ref = { owner: "abhirupghosh", repo: "neura", number: 7 };
const base = "/api/proxy/github-user/prs/abhirupghosh/neura/7";

let fetchSpy: ReturnType<typeof vi.fn>;

function respond(status: number, body: unknown) {
  fetchSpy.mockResolvedValueOnce(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function lastCall(): { url: string; method: string; body: unknown } {
  const [url, init] = fetchSpy.mock.calls.at(-1) as [string, RequestInit];
  return {
    url,
    method: init.method ?? "GET",
    body: init.body ? JSON.parse(String(init.body)) : undefined,
  };
}

beforeEach(() => {
  fetchSpy = vi.fn();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
  (globalThis as any).fetch = fetchSpy;
});

afterEach(() => {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
  delete (globalThis as any).fetch;
  vi.restoreAllMocks();
});

describe("paths", () => {
  it("encodes each path segment", () => {
    expect(pullRequestPath({ owner: "a b", repo: "c/d", number: 3 })).toBe("/prs/a%20b/c%2Fd/3");
  });
});

describe("connection", () => {
  it("reads, completes and disconnects", async () => {
    respond(200, { connected: false, state: "not_connected" });
    await getGitHubUserConnection();
    expect(lastCall()).toMatchObject({ url: "/api/proxy/github-user/connection", method: "GET" });

    respond(200, { connected: true, state: "active", github_login: "octocat" });
    const done = await completeGitHubUserConnect("tok");
    expect(done.github_login).toBe("octocat");
    expect(lastCall()).toEqual({
      url: "/api/proxy/github-user/connect/complete",
      method: "POST",
      body: { token: "tok" },
    });

    respond(200, { disconnected: true, revoked_on_github: true });
    await disconnectGitHubUser();
    expect(lastCall()).toMatchObject({ url: "/api/proxy/github-user/connection", method: "DELETE" });
  });
});

describe("PR actions", () => {
  it.each([
    [
      "merge",
      () => mergePullRequest(ref, { merge_method: "squash", expected_head_sha: "a".repeat(40) }),
      `${base}/merge`,
      { merge_method: "squash", expected_head_sha: "a".repeat(40) },
    ],
    ["approve", () => approvePullRequest(ref), `${base}/approve`, {}],
    [
      "request changes",
      () => requestChanges(ref, { body: "fix" }),
      `${base}/request-changes`,
      { body: "fix" },
    ],
    ["comment", () => commentOnPullRequest(ref, "hi"), `${base}/comments`, { body: "hi" }],
    [
      "reply",
      () => replyToReviewThread(ref, "PRRT_1", "ok"),
      `${base}/threads/PRRT_1/replies`,
      { body: "ok" },
    ],
    ["resolve", () => resolveReviewThread(ref, "PRRT_1"), `${base}/threads/PRRT_1/resolve`, undefined],
    [
      "unresolve",
      () => unresolveReviewThread(ref, "PRRT_1"),
      `${base}/threads/PRRT_1/unresolve`,
      undefined,
    ],
    [
      "reviewers",
      () => requestReviewers(ref, { reviewers: ["alice"] }),
      `${base}/reviewers`,
      { reviewers: ["alice"], team_reviewers: [] },
    ],
    ["draft", () => convertToDraft(ref), `${base}/draft`, undefined],
    ["ready", () => markReadyForReview(ref), `${base}/ready-for-review`, undefined],
    ["close", () => closePullRequest(ref), `${base}/close`, undefined],
    ["reopen", () => reopenPullRequest(ref), `${base}/reopen`, undefined],
  ])("%s posts to the right path", async (_name, call, url, body) => {
    respond(200, {});
    await call();
    expect(lastCall()).toEqual({ url, method: "POST", body });
  });

  it("passes the dry-run flag through", async () => {
    respond(200, { merged: true, sha: null, message: "Dry run: not merged on GitHub", dry_run: true });
    const result = await mergePullRequest(ref, {
      merge_method: "merge",
      expected_head_sha: "a".repeat(40),
    });
    expect(result.dry_run).toBe(true);
  });

  it("turns a structured 409 into a typed error", async () => {
    respond(409, {
      detail: {
        code: "head_sha_mismatch",
        message: "The pull request head moved",
        expected_head_sha: "a".repeat(40),
        actual_head_sha: "b".repeat(40),
      },
    });
    const err = await mergePullRequest(ref, {
      merge_method: "merge",
      expected_head_sha: "a".repeat(40),
    }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(GitHubUserActionError);
    const typed = err as GitHubUserActionError;
    expect(typed.status).toBe(409);
    expect(typed.code).toBe("head_sha_mismatch");
    expect(typed.detail.actual_head_sha).toBe("b".repeat(40));
    expect(needsGitHubConnection(typed)).toBe(false);
  });

  it("flags not-connected and reconnect errors", async () => {
    respond(409, { detail: { code: "github_not_connected", message: "Connect it" } });
    const notConnected = await commentOnPullRequest(ref, "x").catch((e: unknown) => e);
    expect(needsGitHubConnection(notConnected)).toBe(true);
    respond(409, { detail: { code: "github_reconnect_required", message: "Reconnect" } });
    const reconnect = await commentOnPullRequest(ref, "x").catch((e: unknown) => e);
    expect(needsGitHubConnection(reconnect)).toBe(true);
    expect(needsGitHubConnection(new Error("x"))).toBe(false);
  });

  it("handles string and validation details", async () => {
    respond(401, { detail: "Not authenticated" });
    const plain = (await commentOnPullRequest(ref, "x").catch((e: unknown) => e)) as GitHubUserActionError;
    expect(plain.code).toBe("http_401");
    expect(plain.message).toBe("Not authenticated");
    respond(422, { detail: [{ loc: ["body", "body"], msg: "too short" }] });
    const invalid = (await commentOnPullRequest(ref, "").catch((e: unknown) => e)) as GitHubUserActionError;
    expect(invalid.code).toBe("invalid_request");
  });
});

describe("popup", () => {
  it("opens synchronously, then navigates to the launch URL", async () => {
    const popup = { location: { href: "about:blank" }, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    respond(200, { launch_url: "https://api.neura.abhirupghosh.com/api/github-user/connect/launch?state=s" });
    const pending = openGitHubConnectPopup();
    expect(open).toHaveBeenCalledWith("about:blank", "neura-github-user", expect.any(String));
    await pending;
    expect(popup.location.href).toBe(
      "https://api.neura.abhirupghosh.com/api/github-user/connect/launch?state=s",
    );
    expect(lastCall()).toMatchObject({ url: "/api/proxy/github-user/connect", method: "POST" });
  });

  it("closes the popup when the backend refuses", async () => {
    const popup = { location: { href: "about:blank" }, close: vi.fn() };
    vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    respond(503, { detail: { code: "app_not_configured", message: "not configured" } });
    await expect(openGitHubConnectPopup()).rejects.toBeInstanceOf(GitHubUserActionError);
    expect(popup.close).toHaveBeenCalled();
  });

  it("accepts completion messages only from this origin", () => {
    const ok = new MessageEvent("message", {
      origin: window.location.origin,
      data: { source: "neura-github-user" },
    });
    const foreign = new MessageEvent("message", {
      origin: "https://evil.example",
      data: { source: "neura-github-user" },
    });
    const other = new MessageEvent("message", {
      origin: window.location.origin,
      data: { source: "neura-identity" },
    });
    expect(isGitHubUserConnectedMessage(ok)).toBe(true);
    expect(isGitHubUserConnectedMessage(foreign)).toBe(false);
    expect(isGitHubUserConnectedMessage(other)).toBe(false);
  });
});
