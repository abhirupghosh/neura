# Contributing to Neura

1. Fork the repo and create a branch from `main`.
2. Install dependencies with `uv sync --extra dev` (and `bun install` in `frontend/` for UI work).
3. Make your change with tests. Run `uv run pytest`, `uv run ruff check src tests` and
   `uv run ruff format --check src tests` before opening a pull request.
4. Keep pull requests to one logical change and describe the problem and the fix.

By contributing you agree that your contributions are licensed under the AGPL-3.0, the
license of this project. Sign off your commits (`git commit -s`) to certify the
[Developer Certificate of Origin](https://developercertificate.org/).
