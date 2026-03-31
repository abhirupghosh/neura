import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:7892";

const nextConfig: NextConfig = {
  output: "standalone",
  async rewrites() {
    return [
      // Webhook routes → FastAPI
      { source: "/webhook/:path*", destination: `${BACKEND_URL}/webhook/:path*` },
      // Slack events → FastAPI
      { source: "/slack/:path*", destination: `${BACKEND_URL}/slack/:path*` },
      // Health check → FastAPI
      { source: "/health", destination: `${BACKEND_URL}/health` },
      // API routes → FastAPI (except /api/auth and /api/proxy which Next.js handles)
      { source: "/api/:path((?!auth|proxy).*)", destination: `${BACKEND_URL}/api/:path*` },
    ];
  },
};

export default nextConfig;
