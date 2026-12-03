# Contributing to Neura

Thanks for your interest in Neura. Bug reports, fixes, docs, and features are all welcome.
By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

- **Questions and ideas:** open a [feature request](https://github.com/abhirupghosh/neura/issues/new/choose)
  or start a discussion in an issue before large changes, so the design can be agreed first.
- **Bugs:** use the bug report template. Include steps to reproduce and logs.
- **Security vulnerabilities:** never open a public issue. Follow [SECURITY.md](SECURITY.md).
- **Using an AI coding agent?** Read [Contributing with AI coding agents](#contributing-with-ai-coding-agents).

## Development setup

Prerequisites: Python 3.12+ with [uv](https://docs.astral.sh/uv/), [Bun](https://bun.sh/)
1.4+ and Node.js 22 (frontend and auth server), Docker (Postgres), Redis, and Go 1.25 (only
for the `daemons/code-telemetry` submodule).

```bash
git clone https://github.com/<you>/neura.git && cd neura
git submodule update --init --recursive
uv sync --extra dev
cp .env.example .env              # fill in only what you need; .env is git-ignored
(cd frontend && bun install)      # frontend work only
(cd auth-server && bun install)   # auth-server work only
```

`GITHUB_WEBHOOK_SECRET` has no default, so set it to any placeholder locally. Service ports,
start commands, and database setup are in [AGENTS.md](AGENTS.md#running-the-stack-locally);
architecture and conventions are in [CLAUDE.md](CLAUDE.md) and [docs/index.md](docs/index.md).

## Local checks (same as CI)

CI (`.github/workflows/ci.yml`) runs the commands below. Run the ones for the areas you touch
before opening a pull request, and paste what you ran into the PR description.

```bash
# Python lint and format (CI job: Lint)
uv run ruff check src tests
uv run ruff format --check src tests      # `uv run ruff format src tests` fixes it

# Python tests (CI job: Test)
GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest

# Docs frontmatter and links (CI job: Docs), when you change docs/
GITHUB_WEBHOOK_SECRET=ci-test-secret uv run neura docs check --format json

# Frontend (CI job: Frontend Accessibility, first three steps)
cd frontend && bunx tsc --noEmit -p . && bun run lint && bun run test:ci

# Auth server (CI job: Auth Server Unit Tests)
cd auth-server && bunx tsc --noEmit -p . && bun test

# Code-telemetry daemon submodule (CI job: Code telemetry daemon)
cd daemons/code-telemetry && go test ./... -count=1
```

CI additionally runs Postgres-backed integration tests and verifies that all Alembic
migrations apply, a Playwright accessibility gate (`cd frontend && bun run a11y`), a mobile
E2E suite (`bun run e2e:mobile`), and a Docker image build. Tests that need Postgres or Redis
skip locally when those services are not configured.

## Branches and pull requests

1. Fork the repository and branch from `main`. Name the branch `<type>/<short-description>`,
   for example `fix/transcript-person-filter` or `docs/alembic-guide`.
2. Keep each pull request to **one logical change**. Unrelated refactors, formatting sweeps,
   and dependency bumps go in their own PRs.
3. Add or update tests for every behavior change; bug fixes need a regression test.
4. Update docs when behavior, configuration, or APIs change. Document new environment
   variables in `.env.example` with an empty value.
5. Fill in the pull request template: the problem, the change, how you tested it, and
   whether an AI tool helped.
6. Open the PR as a draft if it is not ready for review. A maintainer will review it once the
   checks pass. Expect review comments; push follow-up commits rather than force-pushing
   during review.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/), as in the existing history:

```
<type>(<optional scope>): <imperative summary, lower case, no period>

<optional body: what changed and why>

Signed-off-by: Your Name <you@example.com>
```

Common types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `chore`, `ci`. Scopes are
usually the area touched, for example `fix(transcripts): ...` or `feat(reviews): ...`.

## Developer Certificate of Origin

Contributions are accepted under the project license, [AGPL-3.0](LICENSE). Every commit must
carry a `Signed-off-by` line certifying the
[Developer Certificate of Origin 1.1](https://developercertificate.org/), which states that
you wrote the change or otherwise have the right to submit it under the project license.
Add it with:

```bash
git commit -s
```

Use your real name and an email you control. To sign off commits you already made, run
`git rebase --signoff main` and force-push your branch.

## Database migrations (Alembic)

The main application database has one Alembic tree in `src/neura/db/migrations/versions/`.
The telemetry database (TimescaleDB) has a separate tree in
`src/neura/db/migrations_telemetry/`, configured by `alembic_telemetry.ini`.

To add a migration to the main tree:

1. Find the current head:
   `uv run alembic -c src/neura/db/migrations/alembic.ini heads`.
2. Create `src/neura/db/migrations/versions/<NNN>_<short_slug>.py`, where `<NNN>` is the next
   number. Copy the structure of a recent revision: a module docstring explaining the change,
   `from __future__ import annotations`, `revision = "<NNN>_<short_slug>"` (the file stem),
   and `down_revision` set to the head from step 1.
3. Implement both `upgrade()` and `downgrade()`. Use the helpers in
   `src/neura/db/migrations/dialect_helpers.py` for `updated_at` triggers and boolean
   defaults. Keep DDL safe to run on a live database (for example
   `SET LOCAL lock_timeout`, `IF EXISTS` / `IF NOT EXISTS`).
4. Mirror schema changes in the `@dataclass` row model under `src/neura/db/models/` and the
   raw-SQL repository under `src/neura/db/repositories/`. The project does not use SQLAlchemy
   ORM models.
5. Apply it to a local Postgres (`docker compose up postgres`, then
   `DATABASE_URL=postgresql+asyncpg://neura:neura-dev@localhost:5433/neura uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head`),
   test the downgrade, and confirm `heads` still prints exactly one head.

Never edit a migration that is already on `main`; add a new revision instead. The raw SQL
files in `migrations/` are frozen.

## Contributing with AI coding agents

AI-assisted contributions are welcome under the same standards as any other contribution.
The rules every agent must follow are in [AGENTS.md](AGENTS.md); most agents read it
automatically. In short:

- You, the human submitter, are the author. Read and understand the whole change before
  opening the PR, and be ready to explain it in review.
- Disclose AI assistance in the PR template. `Co-Authored-By:` trailers naming the tool are
  fine; your own `Signed-off-by` line is still required.
- The agent must run the local checks above, keep the PR to one logical change, and never
  commit secrets or hand-edit generated files.
- Large, unreviewed, or low-effort generated PRs may be closed without detailed review.

## License

By contributing, you agree that your contributions are licensed under the
[GNU Affero General Public License v3.0](LICENSE).
