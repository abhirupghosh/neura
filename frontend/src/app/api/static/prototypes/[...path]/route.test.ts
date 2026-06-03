import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ORIGINAL_ENV = { ...process.env };

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response("png", {
          status: 200,
          headers: {
            "content-type": "image/png",
            "cache-control": "public, max-age=300",
          },
        }),
    ),
  );
  process.env = {
    ...ORIGINAL_ENV,
    BACKEND_URL: "http://neura-api.railway.internal:8080",
    API_AUTH_TOKEN: "test-token",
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
  return new NextRequest(`https://neura.abhirupghosh.com${path}`);
}

function lastFetchCall() {
  const fetchMock = vi.mocked(globalThis.fetch);
  const [url, init] = fetchMock.mock.calls.at(-1) ?? [];
  return { url: String(url), init };
}

describe("prototype static proxy route", () => {
  it("bypasses the Next server fetch cache while preserving response cache headers", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/static/prototypes/run-1/v0.png?v=2"), {
      params: Promise.resolve({ path: ["run-1", "v0.png"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("http://neura-api.railway.internal:8080/static/prototypes/run-1/v0.png?v=2");
    expect(init?.cache).toBe("no-store");
    expect(response.headers.get("cache-control")).toBe("public, max-age=300");
  });
});
