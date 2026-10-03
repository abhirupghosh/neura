import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:7892";

// HSTS is production-only: sent from a dev server on https://localhost it
// would pin HTTPS for every localhost port in the developer's browser.
const BASELINE_SECURITY_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  ...(process.env.NODE_ENV === "production"
    ? [{ key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" }]
    : []),
];

// Pages only. Nothing frames the dashboard's pages, so they refuse all
// framing. /api/* is excluded on purpose: /d/[token] frames
// /api/proxy/documents/.../content (same origin), and the proxy forwards the
// backend's own `sandbox ...; frame-ancestors 'self'` CSP and `no-referrer`
// for it. Next drops a route handler's header when next.config has already set
// the same key, so config values here would silently replace those.
const PAGE_SECURITY_HEADERS = [
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
  { key: "X-Frame-Options", value: "DENY" },
];

const nextConfig: NextConfig = {
  output: "standalone",
  async headers() {
    return [
      { source: "/:path*", headers: BASELINE_SECURITY_HEADERS },
      { source: "/:path((?!api/).*)", headers: PAGE_SECURITY_HEADERS },
    ];
  },
  async rewrites() {
    return {
      // beforeFiles runs before file-system routes. Only put non-API backend
      // routes here (webhook, slack) — they have no Next.js route handlers
      // so the rewrite is always safe. Do NOT add /api/* entries here;
      // those belong in `fallback` to let filesystem route handlers win first.
      //
      // `/health` used to live here as a proxy to `${BACKEND_URL}/health`,
      // which coupled the FRONTEND service's healthcheck to the BACKEND
      // being reachable. On PR previews where the api wasn't yet ready (or
      // BACKEND_URL fell back to localhost because the build-arg was missing),
      // Railway's per-service healthcheck (railway.toml → "/health") timed
      // out and the frontend deploy was marked failed even though Next.js
      // itself was healthy. The frontend now owns /health locally at
      // src/app/health/route.ts.
      beforeFiles: [
        // Webhook routes → FastAPI
        { source: "/webhook/:path*", destination: `${BACKEND_URL}/webhook/:path*` },
        // Slack events → FastAPI
        { source: "/slack/:path*", destination: `${BACKEND_URL}/slack/:path*` },
      ],
      afterFiles: [],
      // fallback runs after ALL routes (including dynamic catch-alls like
      // /api/auth/[...nextauth]) — only truly unmatched /api/* paths get
      // proxied to the FastAPI backend.
      fallback: [
        { source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` },
      ],
    };
  },
};

export default nextConfig;

// railway-redeploy-stamp: force preview rebuild after CLI orphan fix
