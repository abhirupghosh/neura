# Neura Frontend

Next.js frontend for Neura. API calls go through the server-side proxy in `src/app/api/proxy/[...path]/route.ts`, which injects `API_AUTH_TOKEN` and forwards Better Auth user context to the FastAPI backend.

## Local Development

From `frontend/`:

```bash
bun install
BACKEND_URL=http://127.0.0.1:7892 \
AUTH_SERVER_URL=http://localhost:4000 \
NEXTAUTH_SECRET=dev-secret-for-testing \
bun run dev --hostname 127.0.0.1 --port 7891
```

For the full local stack, see the root `AGENTS.md` service table and `docker-compose.yml`.

## Railway Backend Routing

Production API calls go through server-side Next.js routes and rewrites before reaching FastAPI. On Railway, set the frontend service's server-only `BACKEND_URL` build/runtime variable to the private API service address, for example `http://neura-api.railway.internal:8080`, so frontend-to-backend traffic stays on Railway's private network.

Keep browser-visible URLs such as `NEXT_PUBLIC_APP_URL` public. OAuth callbacks may continue to use `OAUTH_BACKEND_URL` when a public backend origin is needed for redirect behavior.

## Production-Service E2E Testing

For PR validation, agents should test the branch's local frontend against production `neura-auth` and production `neura-api`, then record a Playwright video. The canonical runbook is:

```text
docs/agent-e2e-testing.md
```

Use it for frontend UI, auth/session, proxy route, project, chat, artifact, and integration-surface changes.

Rules for generated evidence:

- Store screenshots, traces, WebM files, and MP4 files under `/tmp/neura-e2e/<run-id>/`.
- Do not commit generated browser artifacts.
- Do not print `API_AUTH_TOKEN` or test passwords.
- For frontend PRs, leave a PR comment with the tested environment, flow, assertion, and video artifact location.

## Checks

```bash
bun run build
bun run lint
bun x tsc --noEmit
```
