import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth/server", () => ({
  getSession: vi.fn(async () => null),
}));

const ORIGINAL_ENV = { ...process.env };

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 })),
  );
  process.env = {
    ...ORIGINAL_ENV,
    BACKEND_URL: "http://neura-api.railway.internal:8080",
    OAUTH_BACKEND_URL: "https://api.neura.abhirupghosh.com",
    NEXT_PUBLIC_APP_URL: "https://neura.abhirupghosh.com",
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
  process.env = { ...ORIGINAL_ENV };
});

async function loadRoute() {
  return import("./route");
}

function request(path: string) {
  return new NextRequest(`https://neura.abhirupghosh.com${path}`, {
    headers: {
      host: "neura.abhirupghosh.com",
    },
  });
}

function lastFetchCall() {
  const fetchMock = vi.mocked(globalThis.fetch);
  const [url, init] = fetchMock.mock.calls.at(-1) ?? [];
  return { url: String(url), init };
}

describe("frontend proxy backend routing", () => {
  it("routes ordinary API traffic through BACKEND_URL for Railway private networking", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/telemetry/sessions?view=summary&limit=50"), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe(
      "http://neura-api.railway.internal:8080/api/telemetry/sessions?view=summary&limit=50",
    );
    expect(init?.redirect).toBe("follow");
    expect(init?.cache).toBe("no-store");
    expect(response.headers.get("x-neura-proxy-backend-route")).toBe("private");
  });

  it("labels ordinary API traffic as public when BACKEND_URL is public", async () => {
    process.env.BACKEND_URL = "https://api.neura.abhirupghosh.com";
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/telemetry/sessions?view=summary"), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });

    const { url } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/telemetry/sessions?view=summary");
    expect(response.headers.get("x-neura-proxy-backend-route")).toBe("public");
  });

  it("keeps GitHub OAuth callbacks on OAUTH_BACKEND_URL and preserves browser redirects", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/github/oauth/callback?code=abc");
    expect(init?.redirect).toBe("manual");
    expect(response.headers.get("x-neura-proxy-backend-route")).toBe("oauth-public");
  });

  it("keeps Linear OAuth callbacks on OAUTH_BACKEND_URL and preserves browser redirects", async () => {
    const route = await loadRoute();

    await route.GET(request("/api/proxy/linear/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["linear", "oauth", "callback"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/linear/oauth/callback?code=abc");
    expect(init?.redirect).toBe("manual");
  });

  it("passes allowed OAuth callback redirects through to the browser", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://neura.abhirupghosh.com/settings/github/installations",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://neura.abhirupghosh.com/settings/github/installations",
    );
    const { init } = lastFetchCall();
    expect(init?.redirect).toBe("manual");
  });

  it("preserves non-302 allowed OAuth callback redirect statuses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 307,
            headers: {
              location: "https://neura.abhirupghosh.com/settings/linear",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/linear/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["linear", "oauth", "callback"] }),
    });

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("https://neura.abhirupghosh.com/settings/linear");
  });

  it("blocks OAuth callback redirects to unexpected origins", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://evil.example/phish",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ error: "Redirect origin not allowed" });
  });

  it("blocks OAuth callback redirects with invalid locations", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "not a url",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/linear/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["linear", "oauth", "callback"] }),
    });

    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ error: "Redirect origin not allowed" });
  });
});
