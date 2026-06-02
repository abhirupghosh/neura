import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ORIGINAL_ENV = { ...process.env };

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 })),
  );
  process.env = {
    ...ORIGINAL_ENV,
    AUTH_SERVER_URL: "https://auth.abhirupghosh.com",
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
      cookie: "better-auth.session_token=secret",
    },
  });
}

function lastFetchCall() {
  const fetchMock = vi.mocked(globalThis.fetch);
  const [url, init] = fetchMock.mock.calls.at(-1) ?? [];
  return { url: String(url), init };
}

describe("Better Auth proxy route", () => {
  it("forwards auth requests without using the Next server fetch cache", async () => {
    const route = await loadRoute();

    await route.GET(request("/api/auth/session"));

    const { url, init } = lastFetchCall();
    expect(url).toBe("https://auth.abhirupghosh.com/api/auth/session");
    expect(init?.cache).toBe("no-store");
    expect(init?.redirect).toBe("manual");
  });
});
