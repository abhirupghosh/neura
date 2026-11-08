# Adversarial review: Railway Dockerfile compatibility

- Date: 2026-11-08
- preflight: ready
- review: completed
- Reviewer: fresh-context, read-only independent source reviewer.
- Scope: Dockerfile, CI image-build step, CI-only Dockerfile adapter and regression tests against main 4daa88db65b3fb7db769af449bbbd57c0e8b5758.
- Execution: no local model CLI, test runtime or credential-file inspection. Tests and tool execution use Daytona.

## Finding and resolution

One P2: the adapter's initial drift guard could miss extra installs written with lowercase Docker instructions, additional spaces or indentation, and could accept installs moved out of the builder. The guard now checks logical install instructions, exact builder-stage placement and stage identity, and rejects unsupported heredoc and JSON RUN syntax. New negative cases cover each reported shape. The current Dockerfile itself had neither extra installs nor misplaced installs.

The independent reader otherwise found the current wiring correct: Railway source has no secret mounts, GitHub uses two named environment-backed BuildKit secrets, only the two builder installs receive mounts, no token values are supplied as CI build arguments, and runtime instructions remain unchanged.

## Static batteries

| Battery | Shapes considered | Result |
|---|---|---|
| Attack | Missing, duplicate, reordered or flag-modified installs | Initial guard rejected; retained |
| Attack | Extra lowercase, indented or double-space installs | Initial gap fixed and regression tested |
| Attack | Canonical install moved into runtime | Initial gap fixed and regression tested |
| Attack | Heredoc content resembling instructions | Unsupported form now rejected and regression tested |
| Accepted | Existing canonical Dockerfile and its two installs | Supported |
| Accepted | Unrelated comments, blank lines, final newline variation | Supported |
| Accepted | Continued or reformatted dependency install | Explicit adapter update required |

The batteries describe static reasoning. Executed validation is separate: 36 targeted tests pass in Daytona, including the real CI step with a captured Docker invocation, generated-file equivalence outside mounts, drift rejection, repository credential routing, CI input detection and Docker startup behavior. Ruff lint and formatting pass. The captured Docker invocation is not a full image build or proof of Railway recovery; those remain rollout gates.
