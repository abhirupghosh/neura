# Neura Frontend

Next.js frontend for Neura. API calls go through the server-side proxy in `src/app/api/proxy/[...path]/route.ts`, which injects `API_AUTH_TOKEN` and forwards Better Auth user context to the FastAPI backend.

## Local Development

From `frontend/`:

```bash
bun install
BACKEND_URL=http://127.0.0.1:7892 \
AUTH_SERVER_URL=http://localhost:4000 \
bun run dev --hostname 127.0.0.1 --port 7891
```

For the full local stack, see the root `AGENTS.md` service table and `docker-compose.yml`.

## Backend Routing

API calls go through server-side Next.js routes and rewrites before reaching FastAPI. In a deployment, set the server-only `BACKEND_URL` build/runtime variable to the API service address on your private network (for example `http://neura-api:8080`) so frontend-to-backend traffic does not leave it.

Keep browser-visible URLs such as `NEXT_PUBLIC_APP_URL` public. OAuth callbacks may use `OAUTH_BACKEND_URL` when a public backend origin is needed for redirect behavior.

## E2E Testing

Playwright specs live under `e2e/`. The end-to-end runbook is [`docs/runbooks/agent-e2e-testing.md`](../docs/runbooks/agent-e2e-testing.md); run it against a local or staging stack you control.

Rules for generated evidence:

- Store screenshots, traces, WebM files, and MP4 files under `/tmp/neura-e2e/<run-id>/`.
- Do not commit generated browser artifacts.
- Do not print `API_AUTH_TOKEN` or test passwords.

## Checks

```bash
bun run build
bun run lint
bun x tsc --noEmit
```
