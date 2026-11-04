"""List-price table for coding-agent sessions (project 035, efficiency score phase 1).

Prices a telemetry session's token totals into **compute units** (CU). One CU is
one US dollar at the provider's published standard-tier list price. It is a
normaliser across providers, not an invoice: most employees run on flat-rate
subscriptions, so what Neura actually pays differs (see the project spec,
*Risks*).

Keyed by ``(provider, model prefix)``. A model id is normalised (lowercased,
any ``vendor/`` prefix, ``[1m]``-style suffix and ``-YYYYMMDD`` date stripped)
and matched against the longest prefix listed for its provider. A model with no
match is **unpriced**: its tokens are reported separately so a missing row
never reads as a cheap session.

Sources (USD per million tokens, read 2026-10-19):

* Anthropic: first-party API list prices (Claude API model table, cached
  2026-10-06). Cache write is the 1-hour rate, 2x input: Claude Code writes
  every cache entry with the 1h TTL (``usage.cache_creation`` reports only
  ``ephemeral_1h_input_tokens``), and the 5-minute rate (1.25x) would undercount.
* OpenAI (Codex): the Vercel AI Gateway GPT-6 prices already used by
  :mod:`neura.llm.models`. Other Codex model ids stay unpriced until a list
  price is added here.
* xAI (Grok): docs.x.ai/developers/pricing, read 2026-10-20, standard rates for
  prompts under 200k tokens. xAI bills no separate cache-write rate, so cache
  writes price as input. Ingest does not capture Grok token usage yet, so Grok
  sessions still read as unpriced in practice.
* Devin bills Agent Compute Units, not tokens. :data:`DEVIN_USD_PER_ACU` is the
  contract rate; it is unset until the rate is confirmed, and
  :func:`devin_compute_units` returns ``None`` (unpriced) until then.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from neura.llm.models import CHAT_MODELS

_M = 1_000_000


@dataclass(frozen=True, slots=True)
class TokenPrice:
    """USD per million tokens, by token class."""

    input: float
    output: float
    cache_read: float
    cache_write: float


def _claude(inp: float, out: float, cache_read: float | None = None) -> TokenPrice:
    return TokenPrice(
        input=inp,
        output=out,
        cache_read=inp * 0.1 if cache_read is None else cache_read,
        cache_write=inp * 2.0,
    )


def _gateway(model_id: str) -> TokenPrice:
    p = CHAT_MODELS[model_id].pricing
    return TokenPrice(
        input=p.input * _M,
        output=p.output * _M,
        cache_read=p.input_cache_read * _M,
        cache_write=p.input_cache_write * _M,
    )


#: provider -> model prefix -> price. Longest matching prefix wins.
PRICES: dict[str, dict[str, TokenPrice]] = {
    "claude": {
        "claude-fable-5": _claude(10.0, 50.0, cache_read=0.25),
        "claude-mythos-5": _claude(10.0, 50.0, cache_read=0.25),
        "claude-opus-5-5": _claude(4.0, 20.0, cache_read=0.20),
        "claude-opus-5": _claude(5.0, 25.0),
        "claude-opus-4": _claude(5.0, 25.0),
        "claude-sonnet-5": _claude(2.0, 10.0, cache_read=0.20),
        "claude-sonnet-4": _claude(3.0, 15.0),
        "claude-haiku-5": _claude(0.10, 0.50),
        "claude-haiku-4": _claude(1.0, 5.0),
    },
    "codex": {
        "gpt-6.1-sol": _gateway("openai/gpt-6.1-sol"),
        "gpt-6-luna": _gateway("openai/gpt-6-luna"),
    },
    "grok": {
        "grok-4.7": TokenPrice(input=2.00, output=6.00, cache_read=0.50, cache_write=2.00),
        "grok-4.6": TokenPrice(input=2.00, output=6.00, cache_read=0.50, cache_write=2.00),
        "grok-4.5": TokenPrice(input=2.00, output=6.00, cache_read=0.30, cache_write=2.00),
        "grok-4.3": TokenPrice(input=1.25, output=2.50, cache_read=0.20, cache_write=1.25),
        "grok-4.20": TokenPrice(input=1.25, output=2.50, cache_read=0.20, cache_write=1.25),
        "grok-build-0.1": TokenPrice(input=1.00, output=2.00, cache_read=0.20, cache_write=1.00),
    },
    "devin": {},
}

#: Devin's contract price in USD per Agent Compute Unit. ``None`` until the rate is
#: confirmed: until then Devin usage is unpriced, never zero.
DEVIN_USD_PER_ACU: float | None = None


def devin_compute_units(acus: float | None) -> float | None:
    """CU for a Devin session's ACUs at the contract rate; ``None`` while it is unset."""
    if acus is None or DEVIN_USD_PER_ACU is None:
        return None
    return acus * DEVIN_USD_PER_ACU


#: Providers whose ``input_tokens`` already include cache reads (OpenAI-style
#: usage). For these the cache-read count is subtracted before pricing input.
INPUT_INCLUDES_CACHE_READ: frozenset[str] = frozenset({"codex", "grok"})

_DATE_SUFFIX = re.compile(r"-\d{8}$")
_BRACKET_SUFFIX = re.compile(r"\[[^\]]*\]$")


def normalize_model(model: str | None) -> str | None:
    if not model:
        return None
    m = model.strip().lower()
    m = m.rsplit("/", 1)[-1]
    m = _BRACKET_SUFFIX.sub("", m)
    return _DATE_SUFFIX.sub("", m) or None


def price_for(provider: str, model: str | None) -> TokenPrice | None:
    """List price for ``model`` under ``provider``, or ``None`` when unpriced."""
    norm = normalize_model(model)
    table = PRICES.get(provider, {})
    if norm is None:
        return None
    best = max((k for k in table if norm.startswith(k)), key=len, default=None)
    return table[best] if best else None


@dataclass(frozen=True, slots=True)
class TokenCounts:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_read + self.cache_write

    def unique_total(self, provider: str) -> int:
        """Tokens counted once: where ``input`` already includes cache reads (Codex,
        Grok), the cache reads are not added a second time."""
        if provider in INPUT_INCLUDES_CACHE_READ:
            return max(self.input, self.cache_read) + self.output + self.cache_write
        return self.total


def compute_units(provider: str, model: str | None, tokens: TokenCounts) -> float | None:
    """CU (USD at list price) for one session's tokens; ``None`` when unpriced."""
    price = price_for(provider, model)
    if price is None:
        return None
    uncached = tokens.input
    if provider in INPUT_INCLUDES_CACHE_READ:
        uncached = max(0, tokens.input - tokens.cache_read)
    return (
        uncached * price.input
        + tokens.output * price.output
        + tokens.cache_read * price.cache_read
        + tokens.cache_write * price.cache_write
    ) / _M


@dataclass(slots=True)
class RootCost:
    """Cost of one lineage root (a session plus its resumes, forks and subagents)."""

    root_id: str
    user_id: str
    compute_units: float = 0.0
    sessions: int = 0
    unpriced_tokens: int = 0
    priced_tokens: int = 0
    by_model: dict[str, float] = field(default_factory=dict)


def _tokens(row: dict) -> TokenCounts:
    return TokenCounts(
        input=int(row.get("input_tokens") or 0),
        output=int(row.get("output_tokens") or 0),
        cache_read=int(row.get("cache_read_tokens") or 0),
        cache_write=int(row.get("cache_create_tokens") or 0),
    )


def cost_by_root(rows: Iterable[dict]) -> dict[str, RootCost]:
    """Fold ``(root_id, user_id, provider, model, sessions, *_tokens)`` rows into roots.

    A root belongs to the user of its first row; lineages do not cross users.
    """
    roots: dict[str, RootCost] = {}
    for row in rows:
        root = roots.get(row["root_id"])
        if root is None:
            root = roots[row["root_id"]] = RootCost(row["root_id"], row["user_id"])
        # ``sessions`` is the family size, repeated on each of its per-model rows.
        root.sessions = max(root.sessions, int(row.get("sessions") or 0))
        tokens = _tokens(row)
        cu = compute_units(row["provider"], row.get("model"), tokens)
        if cu is None:
            root.unpriced_tokens += tokens.unique_total(row["provider"])
            continue
        root.compute_units += cu
        root.priced_tokens += tokens.unique_total(row["provider"])
        key = f"{row['provider']}:{normalize_model(row.get('model'))}"
        root.by_model[key] = root.by_model.get(key, 0.0) + cu
    return roots
