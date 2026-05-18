/**
 * URL rewriter for backend-served static assets (prototype shotgun PNGs).
 *
 * The backend storage layer returns host-relative paths like
 * ``/static/prototypes/<run_id>/v0.png``. When the frontend is on a
 * different origin than the API (production split: neura.abhirupghosh.com
 * vs api.neura.abhirupghosh.com), the browser resolves these paths against
 * the frontend host, which doesn't serve them.
 *
 * Rather than mint absolute URLs server-side (which would require a new
 * settings field + DB migration on existing rows), we route the static
 * path through the Next.js proxy at ``/api/static/prototypes/*``.
 *
 * This helper is the single chokepoint for that rewrite — the variant
 * card and any future surface (canonical image gallery, export, etc.)
 * call ``rewriteAssetUrl`` instead of using ``image_url`` directly.
 *
 * Idempotent: already-proxied URLs and absolute URLs are returned
 * unchanged. ``null`` / ``undefined`` pass through so the caller can
 * branch on missingness without a second guard.
 */

const STATIC_PROTOTYPES_PREFIX = "/static/prototypes/";
const PROXY_PREFIX = "/api/static/prototypes/";

export function rewriteAssetUrl<T extends string | null | undefined>(
  url: T,
): T {
  if (!url) return url;
  // Absolute URLs (http://, https://) are emitted by future S3/R2
  // backends and must reach the browser unchanged so signed query
  // params survive.
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(url)) return url;
  if (url.startsWith(PROXY_PREFIX)) return url;
  if (url.startsWith(STATIC_PROTOTYPES_PREFIX)) {
    return (PROXY_PREFIX + url.slice(STATIC_PROTOTYPES_PREFIX.length)) as T;
  }
  return url;
}
