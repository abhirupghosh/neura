# PR Lens before opening a pull request

Every PR must carry a PR Lens diagram of the final committed change before it is
marked ready for review. This includes workflow changes: show the review process
and its unchanged checks. PR Lens supplements tests and independent code review.

## Generate locally

Requires Git, Node.js 20.11+ and npm. The helper installs
`@coldtea/pr-lens-cli@0.4.0` and its reviewed dependency graph with
`npm ci --prefix scripts/pr-lens --ignore-scripts` from the committed lockfile.
No model API key or GitHub App is needed.

1. Finish and commit the implementation. Fetch the intended target branch:
   `git fetch origin main`. Use `origin/main` below, or the actual target when
   intentionally opening a PR against another branch.
2. Read `git diff --find-renames origin/main...HEAD` and the affected code. Write
   `.pr-lens/graph.json` using the upstream
   [graph contract](https://github.com/coldteadotai/pr-lens/blob/c49b49e190d055ccd3a62743fccf8d96e2b10ba2/packages/agent-skill/references/graph-document.md)
   and [valid example](https://github.com/coldteadotai/pr-lens/blob/c49b49e190d055ccd3a62743fccf8d96e2b10ba2/packages/agent-skill/references/example.graph.json).
   Use `schemaVersion: "0.1.1"`, `kind: "graph"`, and the real repository identity
   in `provenance.repo`. Set `provenance.base.sha` to
   `git merge-base origin/main HEAD` and `provenance.head.sha` to
   `git rev-parse HEAD`. Include changed components, unchanged direct neighbours,
   file references and one useful architecture view. Add a data-flow view when
   there is an ordered sequence worth explaining.
3. Run `bash scripts/pr-lens-pre-pr.sh origin/main`. The helper fetches that
   remote branch before computing the merge base, and fails if the fetch fails.
   Use an explicit remote branch such as `origin/main`; local branches, tags and
   remote HEAD aliases are rejected. Fix every validation failure.
   Correct names and grouping in `.github/pr-lens.yml`, not generated SVGs.
4. Open the SVGs listed in `.pr-lens/rendered/manifest.json` in a browser. Verify labels,
   arrows, scope and readability against the diff. A successful renderer does not
   prove the diagram accurately represents the code.
5. Attach the architecture view near the start of the PR description and a
   data-flow view when useful. Record the base/head SHAs and validation result.
   Rebuild and replace evidence after any commit or change to the comparison base.

Generated `.pr-lens/` files remain ignored. Do not commit diagrams or graph JSON
as application source. Do not call `analyze` unless intentionally choosing a model
provider; agent-authored graphs need only `validate` and `render`.

## Attach reviewer-accessible evidence

Check `gh pr create --help` for `--attach` (upstream requires GitHub CLI 2.99+).
On supported versions, put a Markdown image referencing the local SVG in a body
file, then pass that same SVG to `--attach`:

```bash
gh pr create --base main --title "Describe the change" \
  --body-file .pr-lens/body.md --attach .pr-lens/rendered/<manifest-svg-name>.svg
```

Use `gh pr edit <number> --body-file .pr-lens/body.md --attach <svg>` to refresh it.
Read the actual filenames from the manifest; do not paste the placeholders above.

On older GitHub CLI versions, upload through the GitHub PR editor or the existing
Neura PR-evidence workflow and put a durable, access-controlled evidence link in
the description. Convert to PNG if the upload surface does not accept SVG. Link
the Neura evidence record/page rather than an expiring signed download URL.
Create a draft first if an evidence upload needs a PR number; keep it draft until
the attachment is verified. Never claim a local `.pr-lens/...` path is accessible
to reviewers. If upload is blocked, report that blocker in the draft checklist.

These repositories are private. Do not use the public `canvas push` service for
repository graphs. Upload only to the repository's approved evidence destinations.

The slot smoke-test command `scripts/agent-pre-pr-check.sh` also invokes this
helper after deploying: it checks `--from-worktree` when supplied, or the slot
worktree after its pull otherwise. Author the graph in that source worktree.
Set `PR_LENS_BASE_REF` if the slot check targets a branch other than `origin/main`.

## Check the tooling itself

Run `python3 scripts/pr-lens/test_pre_pr.py` for offline regression tests covering
clean and dirty worktrees, stale graph commits, target-branch refresh, fetch
failures and stopping before rendering invalid graphs. The PR Lens tooling CI
workflow runs this suite on pull requests. To update the renderer, update the
package manifest and lockfile together, then validate and render a real graph.
