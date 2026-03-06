## Cursor Cloud specific instructions

### Services Overview

| Service | Port | Start Command |
|---------|------|---------------|
| FastAPI backend | 7892 | `GITHUB_WEBHOOK_SECRET=dev-test-secret MYSQL_HOST=localhost MYSQL_PORT=3306 MYSQL_USER=neura MYSQL_PASSWORD=neura-dev MYSQL_DATABASE=neura uv run uvicorn neura.main:app --host 127.0.0.1 --port 7892` |
| Next.js frontend | 7891 | `cd frontend && BACKEND_URL=http://127.0.0.1:7892 NEXTAUTH_SECRET=dev-secret-for-testing npm run dev` |
| MySQL | 3306 | `sudo mysqld --user=mysql --datadir=/var/lib/mysql &` |
| Redis | 6379 | `redis-server --daemonize yes` |

### Non-obvious gotchas

- **MySQL must be started manually** — `systemd` is not available in the Cloud VM. Use `sudo mysqld --user=mysql --datadir=/var/lib/mysql &` and wait ~5s before connecting. Socket permission fix may be needed: `sudo chmod 755 /var/run/mysqld`.
- **DB pool requires MYSQL_PASSWORD** — The bootstrap in `src/neura/bootstrap.py` (line 214) gates DB pool creation on `settings.MYSQL_PASSWORD` being truthy. The dev user `neura` has password `neura-dev`. If the password is empty, login and DB-backed features return 503.
- **GITHUB_WEBHOOK_SECRET is required** — The `Settings` model has no default for this field. Without it, the app crashes on import. Use `dev-test-secret` for local dev.
- **Alembic migrations** — Run from workspace root: `MYSQL_HOST=localhost MYSQL_USER=neura MYSQL_PASSWORD=neura-dev MYSQL_DATABASE=neura uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head`. Seeded test users are created by migration `005_seed_users`.
- **Test suite** — Uses `GITHUB_WEBHOOK_SECRET=ci-test-secret` per `CLAUDE.md`. Run: `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/ -q`.
- **Frontend has its own lockfile** — `frontend/package-lock.json`. Run `npm install` inside `frontend/` separately from the root `package.json`.

### Standard commands

See `CLAUDE.md` for lint (`uv run ruff check/format`), test (`uv run pytest`), and dependency install (`uv sync --extra dev`) commands.
