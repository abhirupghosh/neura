# Neura daemons

Laptop / host agents that talk to this repo's API. They live here as git
submodules so one clone of `neura` is enough to build and run them,
and so they share Infisical `API_AUTH_TOKEN`.

| Path | What |
|---|---|
| [`code-telemetry/`](code-telemetry/) | Tails Claude / Codex / Grok transcripts and POSTs `/api/telemetry/events`. |

```bash
git submodule update --init --recursive
```
