FROM oven/bun:1.4.4-slim AS base

# --- Install dependencies ---
FROM base AS deps
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

# --- Build the Next.js app ---
FROM base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Build-time env vars — IMPORTANT: next.config.ts rewrites() are evaluated at
# build time and baked into the routes manifest. For Railway, BACKEND_URL,
# OAUTH_BACKEND_URL, and AUTH_SERVER_URL MUST be set as build-time variables
# (not just deploy variables).
ARG BACKEND_URL=http://localhost:7892
ARG OAUTH_BACKEND_URL=http://localhost:7892
ARG AUTH_SERVER_URL=http://localhost:4000

ENV BACKEND_URL=${BACKEND_URL}
ENV OAUTH_BACKEND_URL=${OAUTH_BACKEND_URL}
ENV AUTH_SERVER_URL=${AUTH_SERVER_URL}

RUN bun run build

# --- Production image (use node for Next.js standalone compatibility) ---
FROM node:22.23.4-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production

RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

# Copy standalone output + static/public assets
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
COPY --from=builder /app/public ./public

USER nextjs

EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

# Next.js standalone server.js is designed for Node.js runtime
CMD ["node", "server.js"]
