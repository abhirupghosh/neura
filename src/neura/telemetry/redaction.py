"""Secret redaction for text derived from coding-session transcripts.

Raw transcripts carry live credentials: tokens pasted into prompts, ``.env``
files an agent printed, git remotes with a token in the userinfo. Anything
Neura derives from them for other people to read (the L1 session text, digests,
exports, rendered tool output) passes through :func:`redact` first.

Each finding is replaced in place with ``[REDACTED:<kind>]``; the result counts
the replacements per kind so a row can record how many it lost.

Three layers, applied in order:

1. **Shaped secrets** — formats with a recognisable prefix or structure:
   PEM private keys, URL userinfo, JWTs, ``Bearer`` / ``Basic`` / other
   ``Authorization`` header credentials, session cookies, CLI credential
   arguments (``curl -u user:pass``, ``--password value``,
   ``sshpass -p value``), provider tokens (GitHub, GitLab, Anthropic /
   OpenAI-style ``sk-``, Slack, AWS access key ids, Google, Stripe, npm,
   Hugging Face, SendGrid, xAI, Modal, DigitalOcean, Shopify, Perplexity,
   Tavily, Vault, Daytona, Infisical) and ``NAME=value`` / ``name: value`` /
   ``config["name"] = value`` / ``**Name:** value`` assignments whose name
   says it holds a secret (:func:`_assignment` documents which values count
   as code references rather than literals).
2. **Contextual hex** — a 64-character hex run (``secrets.token_hex(32)``,
   the shape of a Neura API token) right after a credential word, alone on
   its line, or pasted in a short unit, unless a hash word labels it. Hex is
   otherwise left alone because hashes are hex too.
3. **High-entropy tokens** — what is left: a run of at least
   :data:`ENTROPY_MIN_LENGTH` token characters that mixes upper case, lower
   case and digits, is not mostly dictionary-like words and has enough
   Shannon entropy. Hex-only strings never match, so git SHAs, content hashes
   and UUIDs people legitimately discuss survive, as do paths, identifiers and
   placeholders (``sk-xxxxxxxx…``).

The functions are pure and deterministic: same text in, same text out. Every
pattern is linear-time on adversarial input (bounded repeats, matches that
can only start at the beginning of a token run), because :func:`redact` runs
on whole transcript units — up to about a megabyte — inside a shared worker,
and a single regex call cannot yield to the event loop.

Stored text is only as good as the rules that produced it, so any change to
what this module catches or keeps bumps :data:`REDACTION_VERSION`; it is part
of :data:`neura.telemetry.session_text.RULE_VERSION`, and a new rule version
re-projects every stored session. :func:`pattern_fingerprint` hashes this
module's code (docstrings and comments excluded), and
``tests/test_telemetry_redaction.py`` pins it to the version, so any edit to a
pattern *or* to the logic around it fails CI until the version is bumped.
"""

from __future__ import annotations

import math
import re
import sys
from base64 import b64decode
from binascii import Error as Base64Error
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from neura.telemetry.rule_fingerprint import fingerprint

MARKER = "[REDACTED:{kind}]"
_MARKER_PREFIX = "[REDACTED:"

#: Bump whenever a pattern, threshold or exemption below changes what is kept.
REDACTION_VERSION = "8"

#: Shortest token the entropy layer considers. Shorter random-looking ids
#: (Anthropic ``toolu_…``, request ids) are common in transcripts and harmless.
ENTROPY_MIN_LENGTH = 40
#: Minimum Shannon entropy (bits per character) for the entropy layer.
ENTROPY_MIN_BITS = 4.2
#: Shortest literal an assignment / CLI argument must hold to count as a secret.
MIN_SECRET_LENGTH = 6
#: Shortest value a weakly secret-named assignment (``*_KEY``, ``pass``) needs.
MIN_WEAK_SECRET_LENGTH = 8
#: Shortest value a ``*_KEY`` assignment needs to count as a generated key.
MIN_KEY_VALUE_LENGTH = 16
#: Longest quoted assignment value considered (bounds the scan per name).
MAX_QUOTED_VALUE = 2048


@dataclass(frozen=True)
class Redaction:
    """Redacted text plus what was removed."""

    text: str
    hits: int = 0
    kinds: dict[str, int] = field(default_factory=dict)


def _marker(kind: str) -> str:
    return MARKER.format(kind=kind)


# ---------------------------------------------------------------- shaped secrets

# The body stops at the next BEGIN / END line, so a run of BEGIN headers with
# no END is scanned once, not once per header.
_PEM_RE = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]{0,64}PRIVATE KEY(?: BLOCK)?)-----"
    r"(?:(?:(?!-----(?:BEGIN|END) ).){0,16384}-----END (?P=label)-----"
    # Truncated keys (no END line) lose the base64 lines that follow.
    r"|(?:[ \t]*\r?\n?[ \t]*[A-Za-z0-9+/=]{16,})*)",
    re.S,
)
# ``scheme://user:password@host``. A bare ``https://token@github.com`` is
# :data:`_URL_TOKEN_USER_RE`'s.
# Like :func:`neura.telemetry.git_context.strip_userinfo`, the userinfo runs to
# the **last** ``@`` that is followed by a host: generated passwords carry
# unencoded ``/ + @ # ?``, and stopping at the first one leaks the rest. The
# host is matched whole (atomic) and must not run on into more name
# characters, so any punctuation may follow it: ``…@db.example.com.``,
# ``**…@host**``, ``{…@host:6379}``. A bracketed IPv6 literal is a host too
# (``…@[2001:db8::1]:5432``), and so are a percent-encoded socket path
# (``…@%2Fvar%2Frun%2Fpostgresql/db``) and libpq's empty host
# (``…@/db?host=/cloudsql/…``). The password never crosses ``://``: a credentialed
# URL joined to an earlier one (``https://h:3000/proxy/postgres://u:p@db``,
# ``…/x,postgres://u:p@db``) must not hide inside that URL's rejected match.
_URL_USERINFO_RE = re.compile(
    r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]{1,20}://)(?P<user>[^\s:/'\"`<>]{0,256}):"
    r"(?P<password>(?:(?!://)[^\s'\"`<>]){1,512})@"
    r"(?=(?:(?>\[[0-9A-Za-z:.%]{2,64}\]|[A-Za-z0-9._%\-]{1,253})(?::\d{1,5})?"
    r"(?![A-Za-z0-9\-\[\]@:])|[/?#]))"
)
# ``scheme://<token>@host``: userinfo that is only a token (a 40-hex GitHub
# OAuth token, a URL-safe token, a Sentry DSN key). Only credential-shaped
# users count (:func:`_url_token_user`): ``git@`` and ``alice@`` are names.
_URL_TOKEN_USER_RE = re.compile(
    r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]{1,20}://)(?P<user>[A-Za-z0-9._~\-]{16,256})@"
    r"(?=[A-Za-z0-9\[])"
)
# ``host:8080/path@x`` — a port, not a password, in front of a path ``@``.
_PORT_THEN_PATH_RE = re.compile(r"^\d{1,5}[/?#]")
_JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
)
_BEARER_RE = re.compile(r"(?P<prefix>\b(?i:bearer)\s+)(?P<token>[A-Za-z0-9\-._~+/]{16,}=*)")
# ``Authorization: Basic <base64(user:pass)>``.
_BASIC_RE = re.compile(
    r"(?P<prefix>(?P<ctx>\b[Aa]uthorization\\?[\"']?\s*[:=]\s*\\?[\"']?)?\b[Bb]asic\s+)"
    r"(?P<token>[A-Za-z0-9+/]{8,}={0,2})(?![A-Za-z0-9+/=])"
)
# Any other ``Authorization`` value: ``Token <x>`` (DRF, GitHub), a custom
# scheme, or a bare key. Bearer and Basic have their own rules above.
_AUTH_HEADER_RE = re.compile(
    r"(?P<prefix>\b(?i:authorization)\\?[\"']?\s*[:=]\s*\\?[\"']?"
    r"(?:(?!(?i:bearer|basic)\b)[A-Za-z][A-Za-z0-9_-]{0,30}\s+)?)"
    r"(?P<token>[A-Za-z0-9\-._~+/]{16,}=*)(?![A-Za-z0-9\-._~+/=])"
)
# ``Cookie:`` / ``Set-Cookie:`` headers and curl's ``-b`` / ``--cookie``: the
# value is split into ``name=value`` pairs and session-named ones redacted.
# ``-b`` only counts after ``curl`` on the same line (``git checkout -b x`` is
# a branch), and an unquoted ``-b`` value ends at whitespace.
_COOKIE_RE = re.compile(
    r"(?P<prefix>(?:\b(?i:set-cookie|cookie)\\?[\"']?\s*:\s*"
    r"|(?<![\w-])(?:-b|--cookie)(?:\s+|=))\\?[\"']?)"
    r"(?P<value>[^\r\n\"'\\]{1,8192})"
)
_COOKIE_PAIR_RE = re.compile(r"(?P<lead>\s*)(?P<name>[^=;\s]{1,128})=(?P<value>[^;]*)")
#: How far back on its line a ``-b`` / ``--cookie`` flag looks for ``curl``.
CURL_CONTEXT_CHARS = 512
_WS_RE = re.compile(r"\s")
_SESSION_COOKIE_RE = re.compile(r"sess|(?:^|[-_.])sid$|^sid|token|auth|jwt|remember", re.I)
# Credentials passed on a command line. Bare ``-p<pw>`` is left out: it is a
# port flag as often as a password one. A flag starts a word (``--x``, not
# ``a--x``) and its name is at most a few dash-separated segments, so a long
# run of dashes is not re-scanned from every position.
_CLI_FLAG = r"(?<![\w-])--(?:[A-Za-z0-9]+-){0,6}[A-Za-z0-9]*?"
_CLI_USER_RE = re.compile(
    r"(?P<prefix>(?:^|(?<=\s))(?:-u|--user)(?:\s+|=))(?P<q>[\"']?)"
    r"(?P<user>[^\s:'\"]{0,256}):(?P<pw>[^\s'\"]+)(?P=q)"
)
_CLI_PASSWORD_RE = re.compile(
    r"(?P<prefix>(?:" + _CLI_FLAG + r"(?:password|passwd)(?:=|\s+)|\bsshpass\s+-p\s*))"
    r"(?P<q>[\"']?)(?P<val>[^\s'\"]+)(?P=q)",
    re.I,
)
_CLI_TOKEN_RE = re.compile(
    r"(?P<prefix>" + _CLI_FLAG + r"(?:token|secret|api-?key)(?:=|\s+))"
    r"(?P<q>[\"']?)(?P<val>[^\s'\"]+)(?P=q)",
    re.I,
)
_PROVIDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
    ),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("slack_token", re.compile(r"\bxox[abcdeprs]-[A-Za-z0-9%\-]{10,}")),
    ("slack_app_token", re.compile(r"\bxapp-\d-[A-Za-z0-9\-]{20,}")),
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
    ("digitalocean_token", re.compile(r"\bdo[por]_v1_[a-f0-9]{64}\b")),
    ("shopify_token", re.compile(r"\bshp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}\b")),
    ("perplexity_key", re.compile(r"\bpplx-[A-Za-z0-9]{40,}\b")),
    ("tavily_key", re.compile(r"\btvly-(?:[a-z]{2,8}-)?[A-Za-z0-9]{20,}\b")),
    ("vault_token", re.compile(r"\bhv[sbr]\.[A-Za-z0-9_\-]{20,}")),
    ("daytona_key", re.compile(r"\bdtn_[0-9a-f]{32,}\b")),
    ("stripe_webhook_secret", re.compile(r"\bwhsec_[A-Za-z0-9]{24,}\b")),
    ("google_oauth_secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_\-]{20,}")),
    (
        "infisical_token",
        re.compile(r"\bst\.[0-9a-f\-]{36}\.[0-9a-f]{32}\.[0-9a-f]{32}\b"),
    ),
    # Modal ``ak-`` token ids / ``as-`` secrets; a digit and a letter are
    # required so kebab-case words survive.
    (
        "modal_token",
        re.compile(r"\b(?:ak|as)-(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{20,}\b"),
    ),
)
# ``sk-…`` / ``sk-proj-…`` (OpenAI, OpenRouter and friends). A digit and a
# letter are required so kebab-case words that happen to start with ``sk-``
# and ``sk-xxxx…`` placeholders survive. Only at the start of a token run, so
# ``sk-sk-sk-…`` is scanned once.
_SK_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])sk-(?=[A-Za-z0-9_\-]{0,255}\d)(?=[A-Za-z0-9_\-]{0,255}[A-Za-z])"
    r"[A-Za-z0-9_\-]{20,}"
)

# ``NAME=value`` / ``NAME: value`` / ``"NAME": "value"`` where NAME says secret.
# Suffixes match in any case and need no underscore, so ``accessToken``,
# ``clientSecret`` and npm's ``_authToken`` count; ``maxTokens`` /
# ``tokenizer`` do not end in one. Names may hold ``-`` (``X-API-Key``).
#
# Strong names hold a secret whatever the value looks like. Weak names —
# ``*_KEY`` (``cache_key``, ``ENCRYPTION_KEY``), ``*_AUTH``, a bare ``pass`` /
# ``pwd`` / ``auth``, and ``SECRET_KEY_BASE``-style names with a segment after
# the secret word (``TOKEN_URL``) — only count when the value is
# credential-shaped (:func:`_credential_shaped`).
_STRONG_SUFFIX = (
    r"API[-_]?KEY|ACCESS[-_]?KEY|SECRET[-_]?KEY|PRIVATE[-_]?KEY|TOKEN|SECRET|PASSWORD|PASSWD"
    r"|PASSPHRASE|CREDENTIAL|BEARER"
)
_NAME_HEAD = r"[A-Za-z_][A-Za-z0-9_\-]{0,80}?"
_SECRET_NAME = (
    rf"{_NAME_HEAD}(?:{_STRONG_SUFFIX}|[-_](?:PASS|PWD|KEY|AUTH))"
    rf"|(?:{_NAME_HEAD})?(?:SECRET[-_]?KEY|PASSWORD|TOKEN|API[-_]?KEY)(?:[-_][A-Za-z0-9]+){{1,3}}"
    rf"|{_STRONG_SUFFIX}|PASS|PWD|AUTH"
)
_STRONG_NAME_RE = re.compile(rf"(?:.*?(?:{_STRONG_SUFFIX}|[-_]PASS|[-_]PWD))", re.I)
_ASSIGN_RE = re.compile(
    # A name starts a token run (``X-API-Key``), so ``a-a-a-…`` is not
    # re-scanned from every segment.
    r"(?P<name>(?<![A-Za-z0-9_\-])(?:" + _SECRET_NAME + r"))"
    # ``config["password"] =`` closes a subscript; ``**Password:** x`` /
    # ``**Password**: x`` wrap the name in markdown emphasis.
    r"(?P<q1>\\?[\"']?\]?\*{0,3})(?P<sep>\s*(?::=|[:=])(?:\*{1,3}(?=\s))?\s*)"
    rf"(?:\\\"(?P<eq>(?:[^\\\"\n]|\\[^\"\n]){{0,{MAX_QUOTED_VALUE}}})\\\""
    rf"|\"(?P<dq>[^\"\n]{{0,{MAX_QUOTED_VALUE}}})\""
    rf"|'(?P<sq>[^'\n]{{0,{MAX_QUOTED_VALUE}}})'"
    rf"|`(?P<bq>[^`\n]{{0,{MAX_QUOTED_VALUE}}})`"
    r"|(?P<val>[^\s\"'`]+))",
    re.I,
)
_SCREAMING_RE = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# ``settings.api_key`` / ``process.env.X``: no digits, so ``Correct.Horse.V5q7``
# (a passphrase with dots) is not a path.
_DOTTED_PATH_RE = re.compile(r"^[A-Za-z_$][A-Za-z_$]*(?:\.[A-Za-z_$][A-Za-z_$]*)+$")
# In code (``x = a.b2.c``) a segment may carry digits if it is lower snake case.
_CODE_SEGMENT = r"(?:[A-Za-z_$][A-Za-z_$]*|[a-z_$][a-z0-9_$]*)"
_CODE_PATH_RE = re.compile(rf"^{_CODE_SEGMENT}(?:\.{_CODE_SEGMENT})+$")
# ``get_token()``, ``fetch(url)``, ``config["key"]``: a callee / container name
# then the call or subscript (:func:`_is_call_or_subscript`).
_CALLEE_RE = re.compile(r"[A-Za-z_][\w.]*(?P<open>[(\[])")
_CLOSER = {"(": ")", "[": "]"}
_CLOSING_PUNCT = ")]},;."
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
# A filesystem path or a file name: what ``PWD=`` / ``SSH_KEY=`` usually hold.
_PATH_LIKE_RE = re.compile(r"^(?:[/~]|\.{1,2}/|[A-Za-z]:\\)|\.[A-Za-z][A-Za-z0-9]{0,4}$")
_KEY_VALUE_RE = re.compile(r"^[A-Za-z0-9+/=_\-.]+$")
_STRICT_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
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
    # Already redacted by an earlier rule (``"Bearer [REDACTED:bearer_token]"``).
    return _MARKER_PREFIX in v.upper()


def _is_code_expression(value: str) -> bool:
    """``get_token()``, ``config["key"]``, ``settings.api_key``: code, not a literal.

    Only the shape of a whole expression counts: a password that merely
    contains ``(``, ``[`` or ``.`` (``P@ss(w0rd)V5q7``, ``Correct.Horse.V5q7``)
    is a literal.
    """
    return _is_call_or_subscript(value) or _DOTTED_PATH_RE.match(value) is not None


def _is_call_or_subscript(value: str) -> bool:
    """``name(…)`` / ``name[…]``, followed only by closing punctuation.

    The call may be cut short at a quote (``config[`` from ``config["key"]``).
    Otherwise its closer must sit in the closing run that ends the value.
    Linear: a backtracking regex for this is quadratic on ``f[]]]]…!``.
    """
    m = _CALLEE_RE.match(value)
    if m is None:
        return False
    rest = value[m.end() :]
    body = rest.rstrip(_CLOSING_PUNCT)
    return body == "" or _CLOSER[m.group("open")] in rest[len(body) :]


def _is_identifier_reference(value: str) -> bool:
    """An identifier that reads as a name in code rather than a passphrase.

    ``token_value``, ``newToken``, ``SecretStr`` and type words are names;
    ``correcthorsebatterystaple`` (one plain word) is not.
    """
    if _IDENT_RE.match(value) is None or any(c.isdigit() for c in value):
        return False
    return "_" in value or _HUMP_RE.search(value) is not None or value.lower() in _TYPE_WORDS


def _keeps_unquoted(name: str, sep: str, raw: str, value: str) -> bool:
    """True when an unquoted ``value`` assigned to secret-named ``name`` is not a literal.

    ``raw`` is the value before trailing punctuation was trimmed (a call's
    closing parenthesis is part of the expression).

    * A SCREAMING_SNAKE name is an env file, shell line or compose / YAML
      ``environment:`` map. ``NAME=value`` keeps only placeholders;
      ``NAME: value`` keeps placeholders and code expressions — an
      identifier-shaped value (``super_secret_pw``) is a literal there.
    * ``name = value`` (spaced ``=``) is code: an expression, a dotted path
      or any digit-free identifier is a reference (``token = token_value``).
    * ``name: value`` (YAML, JSON, annotations) and ``name=value`` with a
      lower / camel name (kwargs, query strings): an expression or an
      identifier that reads as a name is a reference; a plain word is a
      passphrase.
    """
    bare = sep.strip()
    screaming = _SCREAMING_RE.match(name) is not None
    if screaming and bare == "=" and sep == "=":
        return False
    code = _is_code_expression(raw) or _is_code_expression(value)
    if screaming and bare == ":":
        return code
    if code:
        return True
    if bare in ("=", ":=") and sep != bare:
        if _CODE_PATH_RE.match(value):
            return True
        return _IDENT_RE.match(value) is not None and not any(c.isdigit() for c in value)
    return _is_identifier_reference(value)


def _credential_shaped(name: str, value: str) -> bool:
    """A value a weakly secret-named field holds when it holds a credential.

    Generated passwords carry a digit and a letter, no whitespace, and are
    not a path, a file name or a URL. A ``*_KEY`` field also names cache,
    sort and idempotency keys (``user:123:profile``, ``order-2024-09-01``),
    so its value must look generated: hex, or base64-ish mixing upper case,
    lower case and digits, at least :data:`MIN_KEY_VALUE_LENGTH` long.
    """
    if len(value) < MIN_WEAK_SECRET_LENGTH or any(c.isspace() for c in value):
        return False
    if "://" in value or _PATH_LIKE_RE.search(value):
        return False
    digit = any(c.isdigit() for c in value)
    if name.upper().endswith("KEY"):
        if len(value) < MIN_KEY_VALUE_LENGTH or _KEY_VALUE_RE.match(value) is None:
            return False
        if _STRICT_HEX_RE.match(value):
            return digit and any(c.isalpha() for c in value)
        return digit and any(c.isupper() for c in value) and any(c.islower() for c in value)
    return digit and any(c.isalpha() for c in value)


def _assignment(m: re.Match[str]) -> str | None:
    name = m.group("name")
    weak = _STRONG_NAME_RE.fullmatch(name) is None
    head = name + m.group("q1") + m.group("sep")
    for group, q in (("eq", '\\"'), ("dq", '"'), ("sq", "'"), ("bq", "`")):
        quoted = m.group(group)
        if quoted is not None:
            if _is_placeholder(quoted) or len(quoted) < MIN_SECRET_LENGTH:
                return None
            if weak and not _credential_shaped(name, quoted):
                return None
            return f"{head}{q}{_marker('secret_assignment')}{q}"
    raw = m.group("val") or ""
    value = raw.rstrip(_VALUE_TAIL)
    tail = raw[len(value) :]
    if _is_placeholder(raw) or _is_placeholder(value) or len(value) < MIN_SECRET_LENGTH:
        return None
    if weak and not _credential_shaped(name, value):
        return None
    if _keeps_unquoted(name, m.group("sep").replace("*", ""), raw, value):
        return None
    return f"{head}{_marker('secret_assignment')}{tail}"


def _url_userinfo(m: re.Match[str]) -> str | None:
    password = m.group("password")
    if _is_placeholder(password) or _PORT_THEN_PATH_RE.match(password):
        return None
    return f"{m.group('scheme')}{_marker('url_credentials')}@"


def _url_token_user(m: re.Match[str]) -> str | None:
    user = m.group("user")
    hex_key = len(user) >= 32 and _STRICT_HEX_RE.match(user) is not None
    mixed = (
        any(c.isdigit() for c in user)
        and any(c.isupper() for c in user)
        and any(c.islower() for c in user)
    )
    if not (hex_key or mixed) or _is_placeholder(user):
        return None
    return f"{m.group('scheme')}{_marker('url_credentials')}@"


def _bearer(m: re.Match[str]) -> str | None:
    token = m.group("token")
    if _is_placeholder(token) or token.isalpha():
        return None
    return f"{m.group('prefix')}{_marker('bearer_token')}"


def _auth_header(m: re.Match[str]) -> str | None:
    token = m.group("token")
    # ``Authorization: see docs/authentication/overview`` is prose.
    if _is_placeholder(token) or not any(c.isdigit() for c in token):
        return None
    return f"{m.group('prefix')}{_marker('auth_header')}"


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


def _cli_token(m: re.Match[str]) -> str | None:
    # ``--token flag`` / ``--secret name``: a token value carries a digit.
    if not any(c.isdigit() for c in m.group("val")):
        return None
    return _cli_secret(m)


def _redact_cookies(text: str, kinds: Counter[str]) -> str:
    """Redact session-named ``name=value`` pairs of every cookie header."""

    def pair(p: re.Match[str]) -> str:
        value = p.group("value").strip()
        if (
            _SESSION_COOKIE_RE.search(p.group("name")) is None
            or len(value) < MIN_WEAK_SECRET_LENGTH
            or _is_placeholder(value)
        ):
            return p.group(0)
        kinds["session_cookie"] += 1
        return f"{p.group('lead')}{p.group('name')}={_marker('session_cookie')}"

    def header(m: re.Match[str]) -> str:
        prefix, value, rest = m.group("prefix"), m.group("value"), ""
        if prefix.startswith("-"):
            text, start = m.string, m.start()
            line_start = text.rfind("\n", max(0, start - CURL_CONTEXT_CHARS), start) + 1
            if "curl" not in text[max(line_start, start - CURL_CONTEXT_CHARS) : start]:
                return m.group(0)
            ws = _WS_RE.search(value) if not prefix.endswith(("'", '"')) else None
            if ws is not None:
                value, rest = value[: ws.start()], value[ws.start() :]
        return prefix + _COOKIE_PAIR_RE.sub(pair, value) + rest

    return _COOKIE_RE.sub(header, text)


# ---------------------------------------------------------------- contextual hex

# Exactly 64 hex characters on their own: ``secrets.token_hex(32)``. A 40-char
# SHA-1 or a UUID never matches.
_HEX64_RE = re.compile(r"(?<![0-9A-Za-z_\-])[0-9a-fA-F]{64}(?![0-9A-Za-z_\-])")
#: How far before a hex run a credential word may be.
HEX_CONTEXT_CHARS = 40
#: A unit this short (characters, words) that holds a bare 64-hex run is a
#: pasted token (``use this <hex64>``), not prose quoting a digest.
SHORT_UNIT_CHARS = 400
SHORT_UNIT_WORDS = 12
_CREDENTIAL_WORD_RE = re.compile(
    r"(?<![a-z])(?:token|key|bearer|secret|api|auth|neura|password|passwd|pwd|credential)s?"
    r"(?![a-z])",
    re.I,
)
# Whole words only: as bare substrings ``share``, ``avoid``, ``android`` and
# ``street`` would exempt a pasted token.
_HASH_WORD_RE = re.compile(
    r"(?<![a-z])(?:sha(?:1|224|256|384|512)?(?:sum)?|digests?|hash(?:es|ed)?|checksums?"
    r"|commit(?:s|ted)?|blobs?|trees?|oids?|fingerprints?|integrity|etags?|md5(?:sum)?)"
    r"(?![a-z])",
    re.I,
)
_MARKER_RE = re.compile(r"\[REDACTED:[a-z_]+\]")


def _hex_secret(m: re.Match[str]) -> str | None:
    """A 64-hex run counts unless a hash word precedes it.

    It counts when a credential word precedes it on its line, when it stands
    alone on its line, or when the whole unit is a short paste
    (``use this <hex64>``). Trade-off: ``my api token <hex64>`` and a pasted
    token are redacted, ``sha256: <hex64>`` and a digest quoted in longer
    prose are kept; a hash introduced as ``the key is <hex64>`` is redacted
    too (losing a digest is cheaper than leaking a token).
    """
    text = m.string
    start, end = m.start(), m.end()
    before = _MARKER_RE.sub(" ", text[max(0, start - HEX_CONTEXT_CHARS) : start])
    # A hash word on the line above still labels a digest on a line of its own.
    if _HASH_WORD_RE.search(before):
        return None
    nl = before.rfind("\n")
    line_before = before[nl + 1 :]
    if _CREDENTIAL_WORD_RE.search(line_before):
        return _marker("hex_token")
    after = text[end : end + HEX_CONTEXT_CHARS]
    nl_after = after.find("\n")
    starts_line = (nl != -1 or start <= HEX_CONTEXT_CHARS) and not line_before.strip()
    ends_line = (nl_after != -1 or end + HEX_CONTEXT_CHARS >= len(text)) and not after[
        : len(after) if nl_after == -1 else nl_after
    ].strip()
    if starts_line and ends_line:
        return _marker("hex_token")
    if len(text) <= SHORT_UNIT_CHARS and len(text.split()) <= SHORT_UNIT_WORDS:
        return _marker("hex_token")
    return None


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
        out = _apply(out, _URL_TOKEN_USER_RE, kinds, "url_credentials", _url_token_user)
    if "eyJ" in out:
        out = _apply(out, _JWT_RE, kinds, "jwt")
    lowered = out.lower()
    if "bearer" in lowered:
        out = _apply(out, _BEARER_RE, kinds, "bearer_token", _bearer)
    if "asic" in out:
        out = _apply(out, _BASIC_RE, kinds, "basic_auth", _basic)
    if "authorization" in lowered:
        out = _apply(out, _AUTH_HEADER_RE, kinds, "auth_header", _auth_header)
    if "cookie" in lowered or "-b" in out:
        out = _redact_cookies(out, kinds)
    if "-u" in out:
        out = _apply(out, _CLI_USER_RE, kinds, "cli_credentials", _cli_user)
    if "--" in out or "sshpass" in out:
        out = _apply(out, _CLI_PASSWORD_RE, kinds, "cli_credentials", _cli_secret)
        out = _apply(out, _CLI_TOKEN_RE, kinds, "cli_credentials", _cli_token)
    for kind, pattern in _PROVIDER_PATTERNS:
        out = _apply(out, pattern, kinds, kind)
    if "sk-" in out:
        out = _apply(out, _SK_RE, kinds, "api_key")
    out = _apply(out, _ASSIGN_RE, kinds, "secret_assignment", _assignment)
    out = _apply(out, _HEX64_RE, kinds, "hex_token", _hex_secret)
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
    """A short hash of this module's code: every pattern, threshold and decision.

    Pinned next to :data:`REDACTION_VERSION` in the tests: changing what is
    redacted without bumping the version (and so re-projecting stored text)
    fails CI. Docstrings, comments and formatting do not count.
    """
    return fingerprint(sys.modules[__name__])
