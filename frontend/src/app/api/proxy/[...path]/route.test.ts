import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getSession = vi.fn();
vi.mock("@/lib/auth/server", () => ({
  getSession: (...args: unknown[]) => getSession(...args),
}));

/** A minimal Better Auth session, enough for the proxy's gate + headers. */
const SESSION = {
  session: { id: "s1", token: "t1", userId: "u1", expiresAt: "2099-01-01T00:00:00Z" },
  user: { id: "u1", name: "Ada", email: "ada@example.com" },
};

const ORIGINAL_ENV = { ...process.env };

beforeEach(() => {
  vi.resetModules();
  // Signed in by default — the anonymous cases opt out explicitly so a
  // future test can never lose its auth gate by forgetting to set one up.
  getSession.mockReset();
  getSession.mockResolvedValue(SESSION);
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

describe("frontend proxy authentication gate", () => {
  it("rejects an unauthenticated API read without contacting the backend", async () => {
    // The proxy holds API_AUTH_TOKEN, so a forwarded request is already
    // trusted by the backend. Without this gate, `curl /api/proxy/...`
    // reads the dashboard's data with no cookie at all.
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/website-inquiries?limit=200"), {
      params: Promise.resolve({ path: ["website-inquiries"] }),
    });

    expect(response.status).toBe(401);
    expect(await response.json()).toEqual({ error: "Unauthorized" });
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("never forwards the shared API token on an unauthenticated request", async () => {
    getSession.mockResolvedValue(null);
    process.env.API_AUTH_TOKEN = "super-secret";
    const route = await loadRoute();

    await route.GET(request("/api/proxy/telemetry/sessions"), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });

    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("rejects unauthenticated writes too", async () => {
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.POST(request("/api/proxy/projects"), {
      params: Promise.resolve({ path: ["projects"] }),
    });

    expect(response.status).toBe(401);
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("forwards an authenticated read and signs the user id", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/website-inquiries?limit=50"), {
      params: Promise.resolve({ path: ["website-inquiries"] }),
    });

    expect(response.status).toBe(200);
    const { init } = lastFetchCall();
    const headers = init?.headers as Record<string, string>;
    expect(headers["X-User-Id"]).toBe("u1");
    expect(headers["X-User-Id-Signature"]).toBeTruthy();
  });

  it("still allows anonymous OAuth callbacks — they are provider redirects", async () => {
    // Documented exception: gating these would silently break account
    // linking if the session cookie's SameSite policy ever changed, and the
    // callback returns a redirect, not data.
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    expect(response.status).toBe(200);
    expect(vi.mocked(globalThis.fetch)).toHaveBeenCalled();
  });

  it("does not extend the anonymous exception to non-callback oauth paths", async () => {
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/linear/oauth/authorize"), {
      params: Promise.resolve({ path: ["linear", "oauth", "authorize"] }),
    });

    expect(response.status).toBe(401);
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });
});
