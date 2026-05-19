/**
 * Frontend healthcheck endpoint.
 *
 * Railway's `healthcheckPath = "/health"` (railway.toml) probes this on
 * every deploy. The frontend service is considered healthy as long as
 * Next.js is up and serving requests — we deliberately do NOT proxy to
 * the backend (the previous next.config.ts rewrite did, and any blip
 * in BACKEND_URL or a not-yet-ready PR-preview api caused the frontend
 * deploy to be marked failed even though Next.js was running fine).
 *
 * Keep this handler trivial: no DB, no fetch, no async work — just a
 * cheap 200 so the Railway healthcheck loop succeeds within its
 * 60-second window.
 */
export const dynamic = "force-static";

export function GET() {
  return new Response("ok", {
    status: 200,
    headers: { "content-type": "text/plain", "cache-control": "no-store" },
  });
}
