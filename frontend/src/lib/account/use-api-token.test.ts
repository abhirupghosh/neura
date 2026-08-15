import { describe, expect, it } from "vitest";

import { readApiTokenError } from "./use-api-token";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("readApiTokenError", () => {
  it("surfaces FastAPI 409 detail from mint-at-cap", async () => {
    const err = await readApiTokenError(
      jsonResponse(409, {
        detail: "at most 10 active API tokens are allowed",
      }),
      "Failed to mint token",
    );
    expect(err.message).toBe("at most 10 active API tokens are allowed");
  });

  it("surfaces FastAPI 404 detail from foreign token id", async () => {
    const err = await readApiTokenError(
      jsonResponse(404, { detail: "API token not found" }),
      "Failed to revoke token",
    );
    expect(err.message).toBe("API token not found");
  });

  it("falls back to status text when the body is empty", async () => {
    const err = await readApiTokenError(
      new Response(null, { status: 500 }),
      "Failed to mint token",
    );
    expect(err.message).toBe("Failed to mint token (500)");
  });
});
