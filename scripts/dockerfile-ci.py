"""Add CI-only BuildKit secrets without changing Railway's Dockerfile syntax."""

import re
from pathlib import Path

dockerfile = Path("Dockerfile").read_text()
installs_expected = (
    "RUN uv sync --no-dev --no-editable --no-install-project",
    "RUN uv sync --no-dev --no-editable",
)
fetch = "RUN neura-fetch-review-inputs /app/review-inputs"
commands = (fetch, *installs_expected)
lines = dockerfile.splitlines(keepends=True)
builder, boundary, runtime = dockerfile.partition("# ---- runtime:")
logical = re.sub(r"\\\n", " ", dockerfile)
installs = re.findall(r"(?im)^[ \t]*RUN[ \t]+[^\n]*\buv[ \t]+sync\b[^\n]*", logical)
stages = re.findall(r"(?im)^[ \t]*FROM[ \t]+[^\n]+", builder)
if (
    not boundary
    or stages != ["FROM python:3.12-slim AS builder"]
    or "<<" in dockerfile
    or re.search(r"(?im)^[ \t]*RUN[ \t]+\[", logical)
    or installs != list(installs_expected)
    or len(re.findall(r"(?im)^[ \t]*RUN[ \t]+[^\n]*neura-fetch-review-inputs", logical)) != 1
    or any(command not in builder.splitlines() for command in commands)
):
    raise SystemExit("unexpected private fetch commands; update the CI secret adapter")
mounts = "--mount=type=secret,id=GH_TOKEN --mount=type=secret,id=NEURA_REVIEW_REPO_TOKEN"
print(
    "".join(
        line.replace("RUN ", f"RUN {mounts} ", 1) if line.rstrip() in commands else line
        for line in lines
    ),
    end="",
)
