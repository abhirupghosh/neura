# Bug Journal

A living document where agents log bugs they encounter and fix. Each entry captures the root cause, the fix, the reviewer comment that triggered it (if any), and — critically — the lesson learned so future agents avoid repeating the same mistakes.

This file is a local cache. The source of truth is on Linear (bug entries are added as comments on the relevant ticket). Read this file at the start of any implementation task. When you fix a bug, run `/log-bug` to log it to both Linear and this journal.

---

## Entry Format

```
### BUG-<NNN>: <one-line summary>
- **Date**: YYYY-MM-DD
- **Commit**: <short hash>
- **File(s)**: <affected files>
- **Root cause**: <what actually went wrong>
- **Fix**: <what was changed>
- **Lesson**: <what to do differently next time>
- **Triggered by**: <reviewer name + comment summary, or "self-discovered">
- **Tags**: <e.g., async, pydantic, sqlalchemy, testing, imports>
- **Linear**: <ticket ID>
```

---

## Entries

<!-- New entries go below this line. Keep newest at the top. -->

### BUG-001: Design-system catalog exhausted shared API rate limit
- **Date**: 2026-05-19
- **Commit**: 604da7f
- **File(s)**: `frontend/src/components/design-system/catalog/prototype-image.tsx`, `src/neura/server/api_auth.py`
- **Root cause**: The catalog mounted every component card and each card immediately called `usePrototypes`, creating a burst of per-card `/api/design-system/prototypes` requests. Those browser requests all arrived through the Next.js proxy with the same shared `API_AUTH_TOKEN`, so FastAPI counted them against one global 100/minute limiter bucket.
- **Fix**: Gate catalog prototype fetches behind viewport/interactions, and key verified proxied traffic by `request.state.user.id` instead of the shared service token.
- **Lesson**: Treat mounted list items as active work, not lazy work. When a browser proxy uses a service token, rate-limit by the verified end-user identity after auth populates it.
- **Triggered by**: User report: production `/api/proxy/design-system/components` returned HTTP 429 after deploying PR #150.
- **Tags**: frontend, rate-limiting, proxy, swr, design-system
- **Linear**: NEURA-553
