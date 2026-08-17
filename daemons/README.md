# Neura daemons

Laptop / host agents that talk to this repo's API. They live here as git
submodules so one clone of `neura` is enough to build and run them.
The daemon authenticates with **your personal Neura API token** — the same
key you use to query `/api/telemetry`. Sessions belong to whoever owns that
token.

| Path | What |
|---|---|
| [`code-telemetry/`](code-telemetry/) | Tails Claude / Codex / Grok transcripts and POSTs `/api/telemetry/events`. |

```bash
git submodule update --init --recursive
```

Daemon tests run in [abhirupghosh/code-telemetry](https://github.com/abhirupghosh/code-telemetry)
CI and in Neura's `code-telemetry` job (private clone via `HARNESS_REPO_TOKEN`).
