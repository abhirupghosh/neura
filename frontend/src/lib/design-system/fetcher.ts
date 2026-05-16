/**
 * SWR fetcher for the design-system surface.
 *
 * Always goes through `/api/proxy/...` — never hits the backend directly,
 * never embeds the bearer token in the browser bundle. The proxy is the
 * single place we attach `API_AUTH_TOKEN` server-side (see
 * `frontend/src/app/api/proxy/[...path]/route.ts`).
 *
 * URL shape:
 *   client  →  /api/proxy/design-system/components
 *   proxy   →  ${BACKEND_URL}/api/design-system/components
 */

const BASE = "/api/proxy/design-system";

export class DesignSystemFetchError extends Error {
  readonly status: number;
  readonly url: string;
  readonly detail: unknown;

  constructor(message: string, status: number, url: string, detail: unknown) {
    super(message);
    this.name = "DesignSystemFetchError";
    this.status = status;
    this.url = url;
    this.detail = detail;
  }
}

export async function designSystemFetcher<T>(path: string): Promise<T> {
  // SWR keys may be the bare path (`/components`) or include a leading
  // slash; normalize so both shapes resolve to the proxy origin.
  const url = path.startsWith("http")
    ? path
    : `${BASE}${path.startsWith("/") ? path : `/${path}`}`;

  const res = await fetch(url, {
    headers: { Accept: "application/json" },
    credentials: "include",
  });

  if (!res.ok) {
    let detail: unknown = null;
    try {
      detail = await res.json();
    } catch {
      try {
        detail = await res.text();
      } catch {
        detail = null;
      }
    }
    throw new DesignSystemFetchError(
      `Design-system request failed: ${res.status} ${res.statusText}`,
      res.status,
      url,
      detail,
    );
  }

  return (await res.json()) as T;
}

/**
 * POST/PUT/DELETE through the same proxy. The proxy server-side attaches
 * both the shared ``API_AUTH_TOKEN`` (Bearer) and per-user identity headers
 * derived from the Better Auth session, so writes are attributed without
 * the browser ever seeing a token.
 */
export async function designSystemMutate<T>(
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<T> {
  const url = path.startsWith("http")
    ? path
    : `${BASE}${path.startsWith("/") ? path : `/${path}`}`;

  const res = await fetch(url, {
    method,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    credentials: "include",
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  if (!res.ok) {
    let detail: unknown = null;
    try {
      detail = await res.json();
    } catch {
      try {
        detail = await res.text();
      } catch {
        detail = null;
      }
    }
    throw new DesignSystemFetchError(
      `Design-system ${method} failed: ${res.status} ${res.statusText}`,
      res.status,
      url,
      detail,
    );
  }

  // 204 No Content — return null cast as T (callers know when to expect it).
  if (res.status === 204) return null as T;
  return (await res.json()) as T;
}

/**
 * Build a path with sanitized query params. Skips empty / null / undefined.
 */
export function buildPath(
  path: string,
  params?: Record<string, string | number | boolean | null | undefined>,
): string {
  if (!params) return path;
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    sp.set(key, String(value));
  }
  const qs = sp.toString();
  return qs ? `${path}?${qs}` : path;
}
