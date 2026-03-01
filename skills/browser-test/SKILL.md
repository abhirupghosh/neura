---
name: browser-test
description: Define and run headless browser UI tests with video recording and assertion checking
version: "1.0"
triggers:
  - browser-test
  - ui-test
  - e2e-test
  - browser
  - playwright
tools:
  - agent-browser
  - screenshot
  - record
references: {}
---

# Browser Test Skill

Execute headless browser tests against target URLs using the `agent-browser` CLI.

## Workflow

1. **Define** — Create a test with a target URL, natural-language instructions, and assertions
2. **Authenticate** — Optionally provide encrypted credentials for login
3. **Execute** — Run the instructions step by step in a headless browser
4. **Assert** — Evaluate assertions against page content (contains, not contains, url contains)
5. **Record** — Capture video recording and per-step screenshots as artifacts
6. **Report** — Generate a structured report with pass/fail status and timing

## Assertion Types

- `contains "text"` — page body contains the given text
- `not contains "text"` — page body does not contain the given text
- `url contains "path"` — current URL contains the given substring

## Artifacts

Each run produces:
- `recording.webm` — full video of the test session
- `step_NNN.png` — screenshot after each instruction step
- `final.png` — screenshot at completion
