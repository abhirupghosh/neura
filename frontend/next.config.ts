import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:7892";

const nextConfig: NextConfig = {
  output: "standalone",
  async rewrites() {
    return {
      // beforeFiles runs before file-system routes (pages, API handlers).
      // Put backend proxying here so that Next.js API routes (/api/auth/*,
      // /api/proxy/*) take precedence as filesystem routes.
      beforeFiles: [
        // Webhook routes → FastAPI
        { source: "/webhook/:path*", destination: `${BACKEND_URL}/webhook/:path*` },
        // Slack events → FastAPI
        { source: "/slack/:path*", destination: `${BACKEND_URL}/slack/:path*` },
        // Health check → FastAPI
        { source: "/health", destination: `${BACKEND_URL}/health` },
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
