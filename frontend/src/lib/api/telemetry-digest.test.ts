/**
 * `useTelemetrySessionDigest`: an optional panel that renders nothing on
 * error, so an HTTP error is final (404 no digest yet, 403, 503 not
 * available, 5xx per the no-retry policy) and only a network failure is
 * retried, at most twice.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig } from "swr";

import { shouldRetryDigestError, useTelemetrySessionDigest } from "./telemetry";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function fetchesFor(respond: () => Promise<Response>): Promise<number> {
  const fetchMock = vi.fn(respond);
  vi.stubGlobal("fetch", fetchMock);
  function Probe() {
    useTelemetrySessionDigest("s1");
    return null;
  }
  const root = createRoot(document.createElement("div"));
  await act(async () => {
    root.render(
      createElement(
        SWRConfig,
        // A fast retry interval so a retry, if one were scheduled, lands in the test.
        { value: { provider: () => new Map(), errorRetryInterval: 1 } },
        createElement(Probe),
      ),
    );
  });
  for (let i = 0; i < 20; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
  act(() => root.unmount());
  return fetchMock.mock.calls.length;
}

describe("useTelemetrySessionDigest retries", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each([403, 404, 500, 503])("fetches a %i exactly once", async (status) => {
    const calls = await fetchesFor(async () => new Response("nope", { status }));
    expect(calls).toBe(1);
  });

  it("retries a network failure at most twice", async () => {
    const calls = await fetchesFor(async () => {
      throw new TypeError("Failed to fetch");
    });
    expect(calls).toBe(3);
  });

  it("only non-HTTP failures are retryable", () => {
    expect(shouldRetryDigestError(new TypeError("Failed to fetch"))).toBe(true);
  });
});
