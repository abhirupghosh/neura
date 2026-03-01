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
