/**
 * Tests for the shared 429-retry-with-backoff fetcher (NEURA-654).
 *
 * The helper is exercised against a `vi.fn()` mock of `globalThis.fetch`
 * so the assertions stay independent of MSW / a real network. Fake
 * timers ensure the backoff sleeps don't actually pin the test suite —
 * we advance time manually after each retry.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fetcherWithRetry } from "./fetcher-with-retry";

class TestApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "TestApiError";
  }
}

const errorFactory = (status: number, body: string) =>
  new TestApiError(status, body);

/**
 * Build a `Response`-like object that satisfies the subset of the Fetch
 * API the helper consumes (`ok`, `status`, `headers.get`, `text`,
 * `json`). Using a structural mock keeps the test independent of the
 * test runtime's Response polyfill (happy-dom vs. Node native).
 */
function makeResponse(opts: {
  status: number;
  body?: unknown;
  retryAfter?: string;
}): Response {
  const headers = new Headers();
  if (opts.retryAfter !== undefined) {
    headers.set("Retry-After", opts.retryAfter);
  }
  const ok = opts.status >= 200 && opts.status < 300;
  const bodyString =
    typeof opts.body === "string"
      ? opts.body
      : opts.body !== undefined
        ? JSON.stringify(opts.body)
        : "";
  return {
    ok,
    status: opts.status,
    headers,
    text: async () => bodyString,
    json: async () => (opts.body !== undefined ? opts.body : null),
  } as unknown as Response;
}

describe("fetcherWithRetry", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  it("passes 200 OK through without retrying", async () => {
    const payload = { ok: true, value: 42 };
    const fetchMock = vi
      .fn()
      .mockResolvedValue(makeResponse({ status: 200, body: payload }));
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const result = await fetcherWithRetry<typeof payload, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );

    expect(result).toEqual(payload);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("retries on 429 with Retry-After: 1, then returns 200", async () => {
    const payload = { rows: [] };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        makeResponse({ status: 429, retryAfter: "1", body: "rate limited" }),
      )
      .mockResolvedValueOnce(makeResponse({ status: 200, body: payload }));
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const promise = fetcherWithRetry<typeof payload, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );

    // First fetch resolves with 429. The helper queues a 1s sleep before
    // the second fetch. Drain microtasks, then advance the fake clock
    // by 1s so the retry fires.
    await vi.advanceTimersByTimeAsync(1000);

    const result = await promise;
    expect(result).toEqual(payload);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("falls back to exponential backoff 250/500/1000 ms when no Retry-After is set", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(makeResponse({ status: 429, body: "rate limited" }));
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const promise = fetcherWithRetry<unknown, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );
    // Surface rejections immediately so the test runner doesn't flag the
    // pending promise as an unhandled rejection while we drive the clock.
    const settled = promise.catch((e: unknown) => e);

    // Three backoff sleeps before the helper gives up and throws.
    await vi.advanceTimersByTimeAsync(250);
    await vi.advanceTimersByTimeAsync(500);
    await vi.advanceTimersByTimeAsync(1000);

    const err = (await settled) as TestApiError;
    expect(err).toBeInstanceOf(TestApiError);
    expect(err.status).toBe(429);
    // 1 initial + 3 retries = 4 total fetch calls.
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("does NOT retry on 5xx — fails fast", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(makeResponse({ status: 503, body: "downstream" }));
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const promise = fetcherWithRetry<unknown, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );
    const settled = promise.catch((e: unknown) => e);

    // Nothing should be scheduled; advance a generous window just in case.
    await vi.advanceTimersByTimeAsync(2000);

    const err = (await settled) as TestApiError;
    expect(err).toBeInstanceOf(TestApiError);
    expect(err.status).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does NOT retry on 404 — fails fast", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(makeResponse({ status: 404, body: "missing" }));
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const promise = fetcherWithRetry<unknown, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );
    const settled = promise.catch((e: unknown) => e);

    await vi.advanceTimersByTimeAsync(2000);

    const err = (await settled) as TestApiError;
    expect(err.status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("ignores malformed Retry-After and uses exponential backoff", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        makeResponse({
          status: 429,
          retryAfter: "Mon, 31 May 2026 12:00:00 GMT",
          body: "rate limited",
        }),
      )
      .mockResolvedValueOnce(
        makeResponse({ status: 200, body: { ok: true } }),
      );
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const promise = fetcherWithRetry<{ ok: boolean }, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );

    // Should fall back to the first backoff step (250ms).
    await vi.advanceTimersByTimeAsync(250);

    const result = await promise;
    expect(result).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("caps Retry-After at 5 seconds to keep the SWR cache responsive", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        makeResponse({ status: 429, retryAfter: "30", body: "rate limited" }),
      )
      .mockResolvedValueOnce(
        makeResponse({ status: 200, body: { ok: true } }),
      );
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    const promise = fetcherWithRetry<{ ok: boolean }, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
    );

    // 5s cap — the second fetch should fire after exactly 5000ms even
    // though the server asked for 30s.
    await vi.advanceTimersByTimeAsync(5000);

    const result = await promise;
    expect(result).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("forwards init headers and merges with Content-Type", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(makeResponse({ status: 200, body: { ok: true } }));
    globalThis.fetch = fetchMock as typeof globalThis.fetch;

    await fetcherWithRetry<{ ok: boolean }, TestApiError>(
      "/api/proxy/telemetry/agg/sessions",
      errorFactory,
      { method: "POST", headers: { "X-Custom": "yes" } },
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/proxy/telemetry/agg/sessions",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          "Content-Type": "application/json",
          "X-Custom": "yes",
        }),
      }),
    );
  });
});
