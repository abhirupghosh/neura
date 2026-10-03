"""Secret redaction for text derived from coding-session transcripts.

Raw transcripts carry live credentials: tokens pasted into prompts, ``.env``
files an agent printed, git remotes with a token in the userinfo. Anything
Neura derives from them for other people to read (the L1 session text, digests,
exports, rendered tool output) passes through :func:`redact` first.

Each finding is replaced in place with ``[REDACTED:<kind>]``; the result counts
the replacements per kind so a row can record how many it lost.

Two layers, applied in order:

1. **Shaped secrets** — formats with a recognisable prefix or structure:
   PEM private keys, URL userinfo, JWTs, ``Bearer`` and ``Basic``
   credentials, CLI credential arguments (``curl -u user:pass``,
   ``--password value``, ``sshpass -p value``), provider tokens (GitHub,
   GitLab, Anthropic / OpenAI-style ``sk-``, Slack, AWS access key ids,
   Google, Stripe, npm, Hugging Face, SendGrid, xAI, Modal) and
   ``NAME=value`` / ``name: value`` assignments whose name says it holds a
   secret (:func:`_assignment` documents which values count as code
   references rather than literals).
2. **High-entropy tokens** — what is left: a run of at least
   :data:`ENTROPY_MIN_LENGTH` token characters that mixes upper case, lower
   case and digits, is not mostly dictionary-like words and has enough
   Shannon entropy. Hex-only strings never match, so git SHAs, content hashes
   and UUIDs people legitimately discuss survive, as do paths, identifiers and
   placeholders (``sk-xxxxxxxx…``).

The functions are pure and deterministic: same text in, same text out.

Stored text is only as good as the rules that produced it, so any change to
what this module catches or keeps bumps :data:`REDACTION_VERSION`; it is part
of :data:`neura.telemetry.session_text.RULE_VERSION`, and a new rule version
re-projects every stored session. ``tests/test_telemetry_redaction.py`` pins
:func:`pattern_fingerprint` to the version so a silent pattern edit fails CI.
"""

from __future__ import annotations

import hashlib
import math
import re
from base64 import b64decode
from binascii import Error as Base64Error
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

MARKER = "[REDACTED:{kind}]"

#: Bump whenever a pattern, threshold or exemption below changes what is kept.
REDACTION_VERSION = "2"

#: Shortest token the entropy layer considers. Shorter random-looking ids
#: (Anthropic ``toolu_…``, request ids) are common in transcripts and harmless.
ENTROPY_MIN_LENGTH = 40
#: Minimum Shannon entropy (bits per character) for the entropy layer.
ENTROPY_MIN_BITS = 4.2
#: Shortest literal an assignment / CLI argument must hold to count as a secret.
MIN_SECRET_LENGTH = 6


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
# Like :func:`neura.telemetry.git_context.strip_userinfo`, the userinfo runs to
# the **last** ``@`` that is followed by a host: generated passwords carry
# unencoded ``/ + @ # ?``, and stopping at the first one leaks the rest.
_URL_USERINFO_RE = re.compile(
    r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]{1,20}://)(?P<user>[^\s:/'\"`<>]*):"
    r"(?P<password>[^\s'\"`<>]+)@"
    r"(?=[A-Za-z0-9.\-\[\]]+(?::\d+)?(?:[/?#\s'\"`<>),;]|$))"
)
# ``host:8080/path@x`` — a port, not a password, in front of a path ``@``.
_PORT_THEN_PATH_RE = re.compile(r"^\d{1,5}(?:[/?#]|$)")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_BEARER_RE = re.compile(r"(?P<prefix>\b[Bb]earer\s+)(?P<token>[A-Za-z0-9\-._~+/]{16,}=*)")
# ``Authorization: Basic <base64(user:pass)>``.
_BASIC_RE = re.compile(
    r"(?P<prefix>(?P<ctx>\b[Aa]uthorization[\"']?\s*[:=]\s*[\"']?)?\b[Bb]asic\s+)"
    r"(?P<token>[A-Za-z0-9+/]{8,}={0,2})(?![A-Za-z0-9+/=])"
)
# Credentials passed on a command line. Bare ``-p<pw>`` is left out: it is a
# port flag as often as a password one.
_CLI_USER_RE = re.compile(
    r"(?P<prefix>(?:^|(?<=\s))(?:-u|--user)(?:\s+|=))(?P<q>[\"']?)"
    r"(?P<user>[^\s:'\"]*):(?P<pw>[^\s'\"]+)(?P=q)"
)
_CLI_PASSWORD_RE = re.compile(
    r"(?P<prefix>(?:--[A-Za-z0-9-]*(?:password|passwd)(?:=|\s+)|\bsshpass\s+-p\s*))"
    r"(?P<q>[\"']?)(?P<val>[^\s'\"]+)(?P=q)",
    re.I,
)
_CLI_TOKEN_RE = re.compile(
    r"(?P<prefix>--[A-Za-z0-9-]*(?:token|secret|api-?key)(?:=|\s+))"
    r"(?P<q>[\"']?)(?P<val>(?=[^\s'\"]*\d)[^\s'\"]+)(?P=q)",
    re.I,
)
_PROVIDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
    ),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}")),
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
    # Modal ``ak-`` token ids / ``as-`` secrets; a digit and a letter are
    # required so kebab-case words survive.
    (
        "modal_token",
        re.compile(r"\b(?:ak|as)-(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{20,}\b"),
    ),
)
# ``sk-…`` / ``sk-proj-…`` (OpenAI, OpenRouter and friends). A digit and a
# letter are required so kebab-case words that happen to start with ``sk-``
# and ``sk-xxxx…`` placeholders survive.
_SK_RE = re.compile(r"\bsk-(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{20,}")

# ``NAME=value`` / ``NAME: value`` / ``"NAME": "value"`` where NAME says secret.
# Suffixes match in any case and need no underscore, so ``accessToken``,
# ``clientSecret`` and npm's ``_authToken`` count; ``maxTokens`` /
# ``tokenizer`` do not end in one.
_SECRET_NAME = (
    r"[A-Za-z_][A-Za-z0-9_]*?(?:API_?KEY|ACCESS_?KEY|SECRET_?KEY|PRIVATE_?KEY|TOKEN|SECRET"
    r"|PASSWORD|PASSWD|CREDENTIAL|_PWD)|PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|CREDENTIAL"
)
_ASSIGN_RE = re.compile(
    r"(?P<name>\b(?:" + _SECRET_NAME + r"))(?P<q1>[\"']?)(?P<sep>\s*(?::=|[:=])\s*)"
    r"(?:\"(?P<dq>[^\"\n]*)\"|'(?P<sq>[^'\n]*)'|`(?P<bq>[^`\n]*)`|(?P<val>[^\s\"'`]+))",
    re.I,
)
_SCREAMING_RE = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOTTED_PATH_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+$")
# ``camelCase`` / ``PascalCase``: a lower-case letter followed by an upper-case one.
_HUMP_RE = re.compile(r"[a-z][A-Z]")
#: Trailing punctuation an unquoted value is not allowed to end with.
_VALUE_TAIL = ",;)]}."
_PLACEHOLDER_RE = re.compile(
    r"^(?:|none|null|nil|true|false|undefined|changeme|change-me|example|redacted|secret"
    r"|password|token|required|optional|xxx+|\*+|\.\.\.|…|<[^>]*>|\[[^\]]*\]|\{[^}]*\}"
    # Templated ``your-api-key-here`` / ``my_token`` — never with a digit.
    r"|(?:your|my)[-_ ][a-z_\- ]*(?:key|token|secret|password|passwd|here|value|id|credentials?)"
    r"|(?:placeholder|dummy|fake)(?:[-_ ][a-z_\- ]*)?|test|todo)$",
    re.I,
)
# Variable / template references: ``$VAR``, ``${var}``, ``$(cmd …``,
# ``${{ secrets.X }}``, ``{{ x }}``, ``%(name)s``, ``os.environ[...]``. A
# variable name is one case throughout: ``$ecretP4ss99`` is a password.
_ENV_REF_RE = re.compile(
    r"^\$(?:(?:[A-Z_][A-Z0-9_]*|[a-z_][a-z0-9_]*)"
    r"|\{(?:[A-Z_][A-Z0-9_]*|[a-z_][a-z0-9_]*)\})$|^\$(?:\(|\{\{)"
)
_REFERENCE_PREFIXES = ("%(", "{{", "process.env", "os.environ", "env.", "secrets.")
#: Type names an annotation (``token: string``) or schema (``password: str``) uses.
_TYPE_WORDS = frozenset(
    {
        "any",
        "bool",
        "boolean",
        "bytes",
        "dict",
        "float",
        "int",
        "integer",
        "list",
        "never",
        "number",
        "object",
        "str",
        "string",
        "unknown",
        "void",
    }
)


def _is_placeholder(value: str) -> bool:
    v = value.strip()
    if _PLACEHOLDER_RE.match(v):
        return True
    if _ENV_REF_RE.match(v) or v.startswith(_REFERENCE_PREFIXES):
        return True
    return v.upper().startswith("[REDACTED")


def _is_code_expression(value: str) -> bool:
    """``get_token()``, ``config["key"]``, ``settings.api_key``: code, not a literal."""
    return "(" in value or "[" in value or _DOTTED_PATH_RE.match(value) is not None


def _is_identifier_reference(value: str) -> bool:
    """An identifier that reads as a name in code rather than a passphrase.

    ``token_value``, ``newToken``, ``SecretStr`` and type words are names;
    ``correcthorsebatterystaple`` (one plain word) is not.
    """
    if _IDENT_RE.match(value) is None or any(c.isdigit() for c in value):
        return False
    return "_" in value or _HUMP_RE.search(value) is not None or value.lower() in _TYPE_WORDS


def _keeps_unquoted(name: str, sep: str, value: str) -> bool:
    """True when an unquoted ``value`` assigned to secret-named ``name`` is not a literal.

    * ``NAME=value`` with a SCREAMING_SNAKE name and no spaces is an env file
      or shell line: everything but a placeholder is a literal.
    * ``name = value`` (spaced ``=``) is code: an expression or any
      digit-free identifier is a reference (``token = token_value``).
    * ``name: value`` (YAML, JSON, annotations) and ``name=value`` with a
      lower / camel name (kwargs, query strings): an expression or an
      identifier that reads as a name is a reference; a plain word is a
      passphrase.
    """
    bare = sep.strip()
    if bare == "=" and sep == "=" and _SCREAMING_RE.match(name):
        return False
    if _is_code_expression(value):
        return True
    if bare in ("=", ":=") and sep != bare:
        return _IDENT_RE.match(value) is not None and not any(c.isdigit() for c in value)
    return _is_identifier_reference(value)


def _assignment(m: re.Match[str]) -> str | None:
    head = m.group("name") + m.group("q1") + m.group("sep")
    for group, q in (("dq", '"'), ("sq", "'"), ("bq", "`")):
        quoted = m.group(group)
        if quoted is not None:
            if _is_placeholder(quoted) or len(quoted) < MIN_SECRET_LENGTH:
                return None
            return f"{head}{q}{_marker('secret_assignment')}{q}"
    raw = m.group("val") or ""
    value = raw.rstrip(_VALUE_TAIL)
    tail = raw[len(value) :]
    if _is_placeholder(raw) or _is_placeholder(value) or len(value) < MIN_SECRET_LENGTH:
        return None
    if _keeps_unquoted(m.group("name"), m.group("sep"), value):
        return None
    return f"{head}{_marker('secret_assignment')}{tail}"


def _url_userinfo(m: re.Match[str]) -> str | None:
    password = m.group("password")
    if _is_placeholder(password) or _PORT_THEN_PATH_RE.match(password):
        return None
    return f"{m.group('scheme')}{_marker('url_credentials')}@"


def _bearer(m: re.Match[str]) -> str | None:
    token = m.group("token")
    if _is_placeholder(token) or token.isalpha():
        return None
    return f"{m.group('prefix')}{_marker('bearer_token')}"


def _decodes_to_credentials(token: str) -> bool:
    try:
        decoded = b64decode(token + "=" * (-len(token) % 4), validate=True).decode("ascii")
    except (Base64Error, UnicodeDecodeError, ValueError):
        return False
    user, sep, password = decoded.partition(":")
    return bool(sep and user and password and decoded.isprintable())


def _basic(m: re.Match[str]) -> str | None:
    token = m.group("token")
    if _is_placeholder(token):
        return None
    # Prose (``Basic authentication``) only counts after an Authorization header.
    if not _decodes_to_credentials(token) and (m.group("ctx") is None or token.isalpha()):
        return None
    return f"{m.group('prefix')}{_marker('basic_auth')}"


def _cli_user(m: re.Match[str]) -> str | None:
    user, pw = m.group("user"), m.group("pw")
    # ``docker run -u 1000:1000`` / ``-u root:root`` name a uid and gid.
    if _is_placeholder(pw) or pw == user or (user.isdigit() and pw.isdigit()):
        return None
    q = m.group("q")
    return f"{m.group('prefix')}{q}{user}:{_marker('cli_credentials')}{q}"


def _cli_secret(m: re.Match[str]) -> str | None:
    value = m.group("val")
    if value.startswith("-") or value.startswith("<") or _is_placeholder(value):
        return None
    q = m.group("q")
    return f"{m.group('prefix')}{q}{_marker('cli_credentials')}{q}"


# ---------------------------------------------------------------- entropy layer

_CANDIDATE_RE = re.compile(
    rf"(?<![A-Za-z0-9+/_\-])[A-Za-z0-9+/_\-]{{{ENTROPY_MIN_LENGTH},}}={{0,2}}(?![A-Za-z0-9+/=_\-])"
)
_HEX_RE = re.compile(r"^[0-9a-fA-F\-]+$")
# ``Word`` / ``word`` runs of three or more letters: identifiers and paths are
# mostly these.
_WORD_RE = re.compile(r"[A-Z]?[a-z]{3,}")
#: A token whose word runs cover at least this share of it is an identifier or
#: a path. Random base64 reaches it about once in a thousand.
MAX_WORD_SHARE = 0.6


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
    # ``ComponentV2PropsWithLongName…`` and ``Org-Inc/repo/pull/374`` are
    # words; a credential is not. Separators are not a signal: standard and
    # URL-safe base64 secrets contain ``/ + - _`` at random.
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
    if "asic" in out:
        out = _apply(out, _BASIC_RE, kinds, "basic_auth", _basic)
    if "-u" in out:
        out = _apply(out, _CLI_USER_RE, kinds, "cli_credentials", _cli_user)
    if "--" in out or "sshpass" in out:
        out = _apply(out, _CLI_PASSWORD_RE, kinds, "cli_credentials", _cli_secret)
        out = _apply(out, _CLI_TOKEN_RE, kinds, "cli_credentials", _cli_secret)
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


def pattern_fingerprint() -> str:
    """A short hash of every pattern and threshold that decides what is redacted.

    Pinned next to :data:`REDACTION_VERSION` in the tests: editing a pattern
    without bumping the version (and so re-projecting stored text) fails CI.
    """
    parts: list[str] = [
        _PEM_RE.pattern,
        _URL_USERINFO_RE.pattern,
        _PORT_THEN_PATH_RE.pattern,
        _JWT_RE.pattern,
        _BEARER_RE.pattern,
        _BASIC_RE.pattern,
        _CLI_USER_RE.pattern,
        _CLI_PASSWORD_RE.pattern,
        _CLI_TOKEN_RE.pattern,
        *(f"{kind}={pattern.pattern}" for kind, pattern in _PROVIDER_PATTERNS),
        _SK_RE.pattern,
        _ASSIGN_RE.pattern,
        _SCREAMING_RE.pattern,
        _IDENT_RE.pattern,
        _DOTTED_PATH_RE.pattern,
        _HUMP_RE.pattern,
        _VALUE_TAIL,
        _PLACEHOLDER_RE.pattern,
        _ENV_REF_RE.pattern,
        *_REFERENCE_PREFIXES,
        *sorted(_TYPE_WORDS),
        _CANDIDATE_RE.pattern,
        _HEX_RE.pattern,
        _WORD_RE.pattern,
        f"{ENTROPY_MIN_LENGTH}|{ENTROPY_MIN_BITS}|{MAX_WORD_SHARE}|{MIN_SECRET_LENGTH}",
    ]
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:16]
