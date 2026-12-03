## Summary

<!-- The problem, the change, and the resulting behavior. Link the issue: "Fixes #123". -->

## Testing

<!-- Commands you ran and their results (see CONTRIBUTING.md "Local checks"). -->

## AI assistance

<!-- Leave one box checked. If an AI tool helped, name it. -->

- [ ] No AI coding tool was used.
- [ ] An AI coding tool was used: <!-- tool name -->. I have read, understood, and can explain every change in this PR.

## Checklist

- [ ] One logical change; no unrelated refactors or formatting sweeps
- [ ] Local checks for the areas I touched pass (ruff check/format, pytest, docs check, frontend tsc/lint/vitest, auth-server tests, as applicable)
- [ ] Tests added or updated for behavior changes (regression test for bug fixes)
- [ ] Docs and `.env.example` updated if behavior or configuration changed
- [ ] New Alembic migration added instead of editing an existing one (if the schema changed)
- [ ] No secrets, `.env` files, or hand-edited generated files
- [ ] Commits follow Conventional Commits and are signed off (`git commit -s`)
