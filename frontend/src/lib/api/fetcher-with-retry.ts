/**
 * Shared SWR fetcher that retries 429 responses with backoff (NEURA-654).
 *
 * The telemetry dashboard mounts 3-7 SWR hooks per preset and clicking
 * between presets bursts 20-30 requests in ~5 seconds. Even with the
 * backend's relaxed read limiter (500/60s in `api_auth.py`), bursty
 * SWR revalidations can still hit a transient 429 — the in-memory
 * sliding window prunes lazily, so a deduped request that races a
 * window-edge prune sees a momentary overshoot. Rather than surface
 * the 429 to the user, we transparently retry with backoff:
 *
 * * If the response carries `Retry-After: <seconds>`, honor it
 *   (capped at 5s to avoid pinning the SWR cache for half a minute).
 * * Otherwise, exponential backoff `[250, 500, 1000] ms`.
 * * Maximum 3 retries; after the fourth attempt fails the original
 *   error is thrown so SWR's `error` shape carries it.
 *
 * 5xx errors are NOT retried — the assumption is that a 5xx indicates
 * a deeper substrate problem (Timescale down, repo-not-wired 503,
 * derivation lag spike) and a retry would just amplify the load.
 *
 * The helper is generic over the error class so each call-site can
 * keep its own `TelemetryAggApiError` / `TelemetryApiError` shape.
 */

const DEFAULT_BACKOFF_MS = [250, 500, 1000] as const;
const MAX_RETRY_AFTER_S = 5;

/** Factory that produces the API-specific error from a (status, body). */
export type ApiErrorFactory<E extends Error> = (status: number, body: string) => E;

/** Sleep helper that's mockable in tests via `vi.useFakeTimers()`. */
async function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Parse a `Retry-After` header. The HTTP spec allows either a
 * delta-seconds integer or an HTTP-date; we only support the
 * delta-seconds form (FastAPI's `HTTPException(429)` doesn't set the
 * header today, but a future limiter — e.g. Redis-backed — might).
 *
 * Returns the delay in ms, capped at `MAX_RETRY_AFTER_S * 1000`. Returns
 * null when the header is missing or not a positive integer.
 */
function parseRetryAfterMs(headerValue: string | null): number | null {
  if (!headerValue) return null;
  const trimmed = headerValue.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const seconds = parseInt(trimmed, 10);
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  return Math.min(seconds, MAX_RETRY_AFTER_S) * 1000;
}

/**
 * Fetch `path` with transparent 429 retry. Throws on non-2xx responses
 * after exhausting retries — the caller wires it into SWR's standard
 * `error` propagation.
 *
 * @param path - The URL to fetch.
 * @param errorFactory - Builder for the API-specific error class.
 * @param init - Optional `RequestInit` (headers, method, body, …).
 */
export async function fetcherWithRetry<T, E extends Error>(
  path: string,
  errorFactory: ApiErrorFactory<E>,
  init?: RequestInit,
): Promise<T> {
  const requestInit: RequestInit = {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  };

  let lastError: E | null = null;

  for (let attempt = 0; attempt <= DEFAULT_BACKOFF_MS.length; attempt++) {
    const res = await fetch(path, requestInit);
    if (res.ok) {
      return (await res.json()) as T;
    }

    const body = await res.text().catch(() => "");
    const err = errorFactory(res.status, body || `API error ${res.status}`);

    if (res.status !== 429) {
      // 4xx (other than 429) and 5xx fail fast — retrying won't help
      // and amplifies load on an already-stressed backend.
      throw err;
    }

    lastError = err;
    if (attempt >= DEFAULT_BACKOFF_MS.length) {
      // Exhausted all retries; surface the last 429.
      break;
    }

    const retryAfterMs = parseRetryAfterMs(res.headers.get("Retry-After"));
    const delay = retryAfterMs ?? DEFAULT_BACKOFF_MS[attempt];
    await sleep(delay);
  }

  // Unreachable in practice — the loop above either returns the
  // parsed JSON or throws. Kept for type narrowing.
  throw (
    lastError ?? errorFactory(429, "Rate limit exceeded after retries")
  );
}
