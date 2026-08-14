import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getSessionCookie = vi.fn();
vi.mock("better-auth/cookies", () => ({
  getSessionCookie: (...args: unknown[]) => getSessionCookie(...args),
}));

async function loadProxy() {
  return import("./proxy");
}

function request(path: string) {
  return new NextRequest(`https://neura.abhirupghosh.com${path}`);
}

describe("frontend auth proxy gate", () => {
  beforeEach(() => {
    vi.resetModules();
    getSessionCookie.mockReset();
    getSessionCookie.mockReturnValue(null);
  });

  afterEach(() => {
    getSessionCookie.mockReset();
  });

  it("sends cookieless /settings to /login?next=/settings", async () => {
    const { proxy } = await loadProxy();
    const response = proxy(request("/settings"));
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://neura.abhirupghosh.com/login?next=%2Fsettings",
    );
  });

  it("lets cookieless identity callbacks through so route.ts can run", async () => {
    const { proxy } = await loadProxy();
    for (const path of [
      "/api/proxy/identities/github/callback?code=abc&state=st",
      "/api/proxy/identities/slack/callback?code=abc&state=st",
    ]) {
      const response = proxy(request(path));
      expect(response.status).toBe(200);
      expect(response.headers.get("location")).toBeNull();
    }
  });

  it("still gates identity begin and other API proxy routes", async () => {
    const { proxy } = await loadProxy();
    const response = proxy(request("/api/proxy/identities/github/begin"));
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toContain("/login?next=");
  });

  it("lets legacy GitHub/Linear OAuth callbacks through", async () => {
    const { proxy } = await loadProxy();
    for (const path of [
      "/api/proxy/github/oauth/callback?code=abc",
      "/api/proxy/linear/oauth/callback?code=abc",
    ]) {
      const response = proxy(request(path));
      expect(response.status).toBe(200);
    }
  });

  it("honors next= when a logged-in user hits /login", async () => {
    getSessionCookie.mockReturnValue("session");
    const { proxy } = await loadProxy();
    const response = proxy(request("/login?next=/settings"));
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("https://neura.abhirupghosh.com/settings");
  });

  it("sends a logged-in /login without next to /projects", async () => {
    getSessionCookie.mockReturnValue("session");
    const { proxy } = await loadProxy();
    const response = proxy(request("/login"));
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("https://neura.abhirupghosh.com/projects");
  });
});
