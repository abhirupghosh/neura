"""Print neura's coding-agent price table as JSON (project 035).

agent-skills' ``agent-cost-coach.sh`` hook carries its own copy of the Claude rows (the
hook runs on laptops without neura installed). Its drift test compares that copy with
this output, so the in-session coach and the efficiency dashboard price the same way::

    uv run python scripts/export_agent_prices.py > agent-prices.json

Output: ``{provider: {model_prefix: [input, output, cache_read, cache_write]}}`` in USD
per million tokens, keys sorted.
"""

from __future__ import annotations

import json

from neura.telemetry.agent_pricing import PRICES


def table() -> dict[str, dict[str, list[float]]]:
    return {
        provider: {
            prefix: [round(x, 6) for x in (p.input, p.output, p.cache_read, p.cache_write)]
            for prefix, p in sorted(rows.items())
        }
        for provider, rows in sorted(PRICES.items())
    }


if __name__ == "__main__":
    print(json.dumps(table(), indent=1, sort_keys=True))
