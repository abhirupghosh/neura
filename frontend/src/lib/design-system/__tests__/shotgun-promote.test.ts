/**
 * Tests for the promote-to-canonical lib helper.
 *
 * Asserts the PATCH wiring: the helper PATCHes
 * ``/api/design-system/prototypes/<id>`` with
 * ``{is_live_rendition: true}`` and returns the parsed JSON body.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { promotePrototypeToCanonical } from "@/lib/design-system/shotgun";

describe("promotePrototypeToCanonical", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    globalThis.fetch = vi.fn();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it("PATCHes the prototype id with is_live_rendition=true", async () => {
    const promoted = {
      id: "p1",
      is_live_rendition: true,
      target_kind: "component",
    };
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(promoted), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const result = await promotePrototypeToCanonical("p1");

    expect(result.is_live_rendition).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/prototypes/p1");
    expect(init.method).toBe("PATCH");
    const body = JSON.parse(String(init.body));
    expect(body).toEqual({ is_live_rendition: true });
  });

  it("throws DesignSystemFetchError on 4xx", async () => {
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ error: "forbidden" }), {
        status: 403,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await expect(promotePrototypeToCanonical("p1")).rejects.toMatchObject({
      status: 403,
    });
  });
});
