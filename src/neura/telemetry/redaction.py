"""Secret redaction for text derived from coding-session transcripts.

Raw transcripts carry live credentials: tokens pasted into prompts, ``.env``
files an agent printed, git remotes with a token in the userinfo. Anything
Neura derives from them for other people to read (the L1 session text, digests,
exports, rendered tool output) passes through :func:`redact` first.

Each finding is replaced in place with ``[REDACTED:<kind>]``; the result counts
the replacements per kind so a row can record how many it lost.

Two layers, applied in order:

1. **Shaped secrets** — formats with a recognisable prefix or structure:
   PEM private keys, URL userinfo, JWTs, ``Bearer`` credentials, provider
   tokens (GitHub, Anthropic / OpenAI-style ``sk-``, Slack, AWS access key
   ids, Google, Stripe, npm, Hugging Face, SendGrid, xAI) and ``NAME=value``
   assignments whose name says it holds a secret.
2. **High-entropy tokens** — what is left: a run of at least
   :data:`ENTROPY_MIN_LENGTH` token characters that mixes upper case, lower
   case and digits, has no long dictionary-like structure and enough Shannon
   entropy. Hex-only strings never match, so git SHAs, content hashes and
   UUIDs people legitimately discuss survive, as do paths, identifiers and
   placeholders (``sk-xxxxxxxx…``).

The functions are pure and deterministic: same text in, same text out.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

MARKER = "[REDACTED:{kind}]"

#: Shortest token the entropy layer considers. Shorter random-looking ids
#: (Anthropic ``toolu_…``, request ids) are common in transcripts and harmless.
ENTROPY_MIN_LENGTH = 40
#: Minimum Shannon entropy (bits per character) for the entropy layer.
ENTROPY_MIN_BITS = 4.2


@dataclass(frozen=True)
class Redaction:
    """Redacted text plus what was removed."""

    text: str
    hits: int = 0
    kinds: dict[str, int] = field(default_factory=dict)


def _marker(kind: str) -> str:
    return MARKER.format(kind=kind)


# ---------------------------------------------------------------- shaped secrets

_PEM_RE = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?)-----"
    # Truncated keys (no END line) lose the base64 lines that follow.
    r"(?:.*?-----END (?P=label)-----|(?:[ \t]*\r?\n?[ \t]*[A-Za-z0-9+/=]{16,})*)",
    re.S,
)
# ``scheme://user:password@host``. The password part must be present: a bare
# ``https://token@github.com`` is caught by the provider patterns instead.
_URL_USERINFO_RE = re.compile(
    r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]{1,20}://)(?P<user>[^\s:/@'\"`<>]*):"
    r"(?P<password>[^\s@/'\"`<>]+)@(?=[^\s@/'\"`<>]+)"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_BEARER_RE = re.compile(r"(?P<prefix>\b[Bb]earer\s+)(?P<token>[A-Za-z0-9\-._~+/]{16,}=*)")
_PROVIDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
    ),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    (
        "slack_webhook",
        re.compile(r"https://hooks\.slack\.com/(?:services|workflows)/[A-Za-z0-9/_\-]{20,}"),
    ),
    ("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("stripe_key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[0-9A-Za-z]{16,}\b")),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    ("sendgrid_key", re.compile(r"\bSG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}")),
    ("xai_key", re.compile(r"\bxai-[A-Za-z0-9]{40,}\b")),
)
# ``sk-…`` / ``sk-proj-…`` (OpenAI, OpenRouter and friends). A digit and a
# letter are required so kebab-case words that happen to start with ``sk-``
# and ``sk-xxxx…`` placeholders survive.
_SK_RE = re.compile(r"\bsk-(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{20,}")

# ``NAME=value`` / ``NAME: value`` / ``"NAME": "value"`` where NAME says secret.
_SECRET_NAME = (
    r"[A-Za-z_][A-Za-z0-9_]*?(?:API_?KEY|ACCESS_KEY|SECRET_KEY|PRIVATE_KEY|_TOKEN|_SECRET"
    r"|PASSWORD|PASSWD|_PWD)|PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY"
)
_ASSIGN_RE = re.compile(
    r"(?P<name>\b(?:" + _SECRET_NAME + r"))(?P<q1>[\"']?)(?P<sep>\s*[:=]\s*)"
    r"(?:(?P<quote>[\"'`])(?P<qval>[^\"'`\n]*)(?P=quote)|(?P<val>[^\s\"'`,;)\]}]+))",
    re.I,
)
_IDENT_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\(\)?)?$")
_PLACEHOLDER_RE = re.compile(
    r"^(?:|none|null|nil|true|false|undefined|changeme|change-me|example|redacted|secret"
    r"|password|token|xxx+|\*+|\.\.\.|…|<[^>]*>|\[[^\]]*\]|\{[^}]*\}|your[-_ ].*|my[-_ ].*"
    r"|placeholder.*|dummy.*|fake.*|test|testing|todo)$",
    re.I,
)


def _is_placeholder(value: str) -> bool:
    v = value.strip()
    if _PLACEHOLDER_RE.match(v):
        return True
    # Variable / template references: ``$VAR``, ``${VAR}``, ``{{ secrets.X }}``,
    # ``%(name)s``, ``os.environ[...]``.
    if v.startswith(("$", "%(", "{{", "process.env", "os.environ", "env.", "secrets.")):
        return True
    return v.upper().startswith("[REDACTED")


def _is_reference(value: str) -> bool:
    return "(" in value or (
        _IDENT_PATH_RE.match(value) is not None and not any(c.isdigit() for c in value)
    )


def _assignment(m: re.Match[str]) -> str | None:
    quoted = m.group("qval")
    value = quoted if quoted is not None else m.group("val") or ""
    if _is_placeholder(value):
        return None
    # An unquoted expression (``settings.api_key``, ``get_token()``,
    # ``token_value``) is a reference in code, not a literal secret.
    if quoted is None and _is_reference(value):
        return None
    if len(value) < 6:
        return None
    head = m.group("name") + m.group("q1") + m.group("sep")
    if quoted is not None:
        q = m.group("quote")
        return f"{head}{q}{_marker('secret_assignment')}{q}"
    return f"{head}{_marker('secret_assignment')}"


def _url_userinfo(m: re.Match[str]) -> str | None:
    password = m.group("password")
    if _is_placeholder(password):
        return None
    return f"{m.group('scheme')}{_marker('url_credentials')}@"


def _bearer(m: re.Match[str]) -> str | None:
    token = m.group("token")
    if _is_placeholder(token) or token.isalpha():
        return None
    return f"{m.group('prefix')}{_marker('bearer_token')}"


# ---------------------------------------------------------------- entropy layer

_CANDIDATE_RE = re.compile(
    rf"(?<![A-Za-z0-9+/_\-])[A-Za-z0-9+/_\-]{{{ENTROPY_MIN_LENGTH},}}={{0,2}}(?![A-Za-z0-9+/=_\-])"
)
_HEX_RE = re.compile(r"^[0-9a-fA-F\-]+$")
_SEPARATORS_RE = re.compile(r"[/_\-+]")
# ``Word`` / ``word`` runs of three or more letters: identifiers are mostly these.
_WORD_RE = re.compile(r"[A-Z]?[a-z]{3,}")
#: A token whose word runs cover at least this share of it is an identifier.
MAX_WORD_SHARE = 0.5


def shannon_entropy(token: str) -> float:
    """Bits of entropy per character of ``token``."""
    if not token:
        return 0.0
    n = len(token)
    return -sum(c / n * math.log2(c / n) for c in Counter(token).values())


def looks_random(token: str) -> bool:
    """True when ``token`` is a random-looking credential, not a hash, path or name."""
    core = token.rstrip("=")
    if len(core) < ENTROPY_MIN_LENGTH or _HEX_RE.match(core):
        return False
    if not (
        any(c.isupper() for c in core)
        and any(c.islower() for c in core)
        and any(c.isdigit() for c in core)
    ):
        return False
    # Paths, identifiers and slugs are many short pieces between separators;
    # a credential has at least one long unbroken random run.
    if max(len(p) for p in _SEPARATORS_RE.split(core)) < 16:
        return False
    # ``ComponentV2PropsWithLongName…`` is words; a credential is not.
    if sum(len(w) for w in _WORD_RE.findall(core)) >= MAX_WORD_SHARE * len(core):
        return False
    return shannon_entropy(core) >= ENTROPY_MIN_BITS


# ---------------------------------------------------------------- driver

_Replacer = Callable[[re.Match[str]], str | None]


def _apply(
    text: str, pattern: re.Pattern[str], kinds: Counter[str], kind: str, fn: _Replacer | None = None
) -> str:
    def sub(m: re.Match[str]) -> str:
        out = fn(m) if fn is not None else _marker(kind)
        if out is None:
            return m.group(0)
        kinds[kind] += 1
        return out

    return pattern.sub(sub, text)


def redact(text: str | None) -> Redaction:
    """Replace every secret in ``text`` with ``[REDACTED:<kind>]``."""
    if not text:
        return Redaction(text or "")
    kinds: Counter[str] = Counter()
    out = text
    if "PRIVATE KEY" in out:
        out = _apply(out, _PEM_RE, kinds, "private_key")
    if "://" in out:
        out = _apply(out, _URL_USERINFO_RE, kinds, "url_credentials", _url_userinfo)
    if "eyJ" in out:
        out = _apply(out, _JWT_RE, kinds, "jwt")
    if "earer" in out:
        out = _apply(out, _BEARER_RE, kinds, "bearer_token", _bearer)
    for kind, pattern in _PROVIDER_PATTERNS:
        out = _apply(out, pattern, kinds, kind)
    if "sk-" in out:
        out = _apply(out, _SK_RE, kinds, "api_key")
    out = _apply(out, _ASSIGN_RE, kinds, "secret_assignment", _assignment)
    out = _apply(
        out,
        _CANDIDATE_RE,
        kinds,
        "high_entropy",
        lambda m: _marker("high_entropy") if looks_random(m.group(0)) else None,
    )
    return Redaction(out, sum(kinds.values()), dict(kinds))


def redact_text(text: str | None) -> str:
    """:func:`redact` when only the text is needed."""
    return redact(text).text
