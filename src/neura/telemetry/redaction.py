"""Secret redaction for text derived from coding-session transcripts.

Raw transcripts carry live credentials: tokens pasted into prompts, ``.env``
files an agent printed, git remotes with a token in the userinfo. Anything
Neura derives from them for other people to read (the L1 session text, digests,
exports, rendered tool output) passes through :func:`redact` first.

Each finding is replaced in place with ``[REDACTED:<kind>]``; the result counts
the replacements per kind so a row can record how many it lost.

Three layers, applied in order:

1. **Shaped secrets** — formats with a recognisable prefix or structure:
   PEM private keys, URL userinfo (``user:password@`` or a generated token
   alone before the ``@``), JWTs, ``Bearer`` / ``Basic`` / other
   ``Authorization`` header credentials, session cookies (curl's ``-b`` only
   on a ``curl`` line), CLI credential arguments (``curl -u user:pass``,
   ``--password value``, ``sshpass -p value``), provider tokens (GitHub,
   GitLab, Anthropic / OpenAI-style ``sk-``, Slack, AWS access key ids,
   Google, Stripe, npm, Hugging Face, SendGrid, xAI, Modal, DigitalOcean,
   Shopify, Perplexity, Tavily, Vault, Daytona, Infisical), ``NAME=value`` /
   ``name: value`` / ``os.environ["NAME"] = value`` assignments whose name
   says it holds a secret, markdown labels included (``**Password:** x``;
   :func:`_assignment` documents which values count as code references
   rather than literals), and markdown table cells a secret name labels
   (:func:`_redact_tables`).
2. **Contextual hex** — a 64-character hex run (``secrets.token_hex(32)``,
   the shape of a Neura API token) right after a credential word, or pasted
   on its own (:func:`_hex_secret`). Hex next to a hash word, or quoted in
   longer prose, is left alone because hashes are hex too.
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
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from neura.telemetry.rule_fingerprint import fingerprint

MARKER = "[REDACTED:{kind}]"
_MARKER_PREFIX = "[REDACTED:"

#: Bump whenever a pattern, threshold or exemption below changes what is kept.
REDACTION_VERSION = "13"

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
# Where a secret may start: a word boundary, right after a literal ``\n`` /
# ``\r`` / ``\t``, ``\uXXXX``, ``\xHH`` or octal ``\NNN`` escape, or right
# after a percent escape (``%3D``, ``%20``). JSON-escaped tool output (``cat``
# of a .jsonl file, printed JSON, ``\u0022`` for a quote), JS / C string
# literals (``\x3d``, ``\042``) and URL-encoded query strings or form bodies
# put a token straight after one, where ``\b`` sees two word characters and
# never matches.
_AFTER_ESCAPE = (
    r"(?<=\\[nrt])|(?<=\\u[0-9A-Fa-f]{4})|(?<=\\x[0-9A-Fa-f]{2})|(?<=\\[0-7]{3})"
    r"|(?<=%[0-9A-Fa-f]{2})"
)
_START = r"(?:\b|" + _AFTER_ESCAPE + ")"
# ``://``, or ``:\/\/`` in JSON that escapes ``/`` (PHP, composer).
_SCHEME_SEP = r":(?:\\?/){2}"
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
# (``…@/db?host=/cloudsql/…``). The password never crosses ``://`` (or ``:\/\/``): a credentialed
# URL joined to an earlier one (``https://h:3000/proxy/postgres://u:p@db``,
# ``…/x,postgres://u:p@db``) must not hide inside that URL's rejected match.
_URL_USERINFO_RE = re.compile(
    r"(?P<scheme>" + _START + r"[a-zA-Z][a-zA-Z0-9+.\-]{1,20}" + _SCHEME_SEP + ")"
    r"(?P<user>[^\s:/'\"`<>]{0,256}):"
    r"(?P<password>(?:(?!" + _SCHEME_SEP + r")[^\s'\"`<>]){1,512})@"
    r"(?=(?:(?>\[[0-9A-Za-z:.%]{2,64}\]|[A-Za-z0-9._%\-]{1,253})(?::\d{1,5})?"
    r"(?![A-Za-z0-9\-\[\]@:])|[/?#]))"
)
# ``host:8080/path@x`` (or JSON's ``8080\/path``) — a port, not a password,
# in front of a path ``@``.
_PORT_THEN_PATH_RE = re.compile(r"^\d{1,5}(?:\\?/|[?#])")
# ``scheme://<token>@host`` with no password part: a classic 40-hex GitHub PAT
# or OAuth token in a git remote, a URL-safe token, a Sentry DSN key. The user
# part only counts when it looks generated (:func:`_url_token_user`), so
# ``ssh://git@host`` and ``https://alice@host`` survive. The host is
# :data:`_URL_USERINFO_RE`'s (IPv6 literals and socket paths included).
_URL_TOKEN_USER_RE = re.compile(
    r"(?P<scheme>" + _START + r"[a-zA-Z][a-zA-Z0-9+.\-]{1,20}" + _SCHEME_SEP + ")"
    r"(?P<user>[A-Za-z0-9._~%+\-]{16,256})@"
    r"(?=(?:(?>\[[0-9A-Za-z:.%]{2,64}\]|[A-Za-z0-9._%\-]{1,253})(?::\d{1,5})?"
    r"(?![A-Za-z0-9\-\[\]@:])|[/?#]))"
)
#: Shortest hex user part that counts as a token whatever else it looks like.
MIN_HEX_USER_LENGTH = 32
_JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
)
_BEARER_RE = re.compile(
    r"(?P<prefix>" + _START + r"(?i:bearer)\s+)(?P<token>[A-Za-z0-9\-._~+/]{16,}=*)"
)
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
# ``-b`` is also ``git checkout -b``, so the flag form only counts on a line
# that runs ``curl`` (:func:`_redact_cookies`), and an unquoted flag value
# stops at whitespace.
_COOKIE_RE = re.compile(
    r"(?P<prefix>\b(?i:set-cookie|cookie)\\?[\"']?\s*:\s*\\?[\"']?)"
    r"(?P<value>[^\r\n\"'\\]{1,8192})"
    r"|(?P<flag>(?<![\w-])(?:-b|--cookie)(?:\s+|=))"
    r"(?:(?P<fq>\\?[\"'])(?P<qvalue>[^\r\n\"'\\]{1,8192})|(?P<uvalue>[^\s\"'\\]{1,8192}))"
)
_CURL_RE = re.compile(r"(?<![\w-])curl(?![\w-])")
_NEWLINE_RE = re.compile(r"\n")
# A shell line continuation: the newline after a trailing backslash (and any
# trailing blanks) does not end the command, so ``curl URL \`` then
# ``  -b 'sid=…'`` on the next physical line is still one curl invocation.
_CONTINUATION_RE = re.compile(r"\\[ \t]{0,64}\r?\n")
_COOKIE_PAIR_RE = re.compile(r"(?P<lead>\s*)(?P<name>[^=;\s]{1,128})=(?P<value>[^;]*)")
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
        re.compile(_START + r"(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
    ),
    ("gitlab_token", re.compile(_START + r"glpat-[A-Za-z0-9_\-]{20,}")),
    ("anthropic_key", re.compile(_START + r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("slack_token", re.compile(_START + r"xox[abcdeprs]-[A-Za-z0-9%\-]{10,}")),
    ("slack_app_token", re.compile(_START + r"xapp-\d-[A-Za-z0-9\-]{20,}")),
    (
        "slack_webhook",
        re.compile(r"https://hooks\.slack\.com/(?:services|workflows)/[A-Za-z0-9/_\-]{20,}"),
    ),
    ("aws_access_key_id", re.compile(_START + r"(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(_START + r"AIza[0-9A-Za-z_\-]{35}\b")),
    ("stripe_key", re.compile(_START + r"(?:sk|rk|pk)_(?:live|test)_[0-9A-Za-z]{16,}\b")),
    ("npm_token", re.compile(_START + r"npm_[A-Za-z0-9]{36}\b")),
    ("huggingface_token", re.compile(_START + r"hf_[A-Za-z0-9]{30,}\b")),
    ("sendgrid_key", re.compile(_START + r"SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}")),
    ("xai_key", re.compile(_START + r"xai-[A-Za-z0-9]{40,}\b")),
    ("digitalocean_token", re.compile(_START + r"do[por]_v1_[a-f0-9]{64}\b")),
    ("shopify_token", re.compile(_START + r"shp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}\b")),
    ("perplexity_key", re.compile(_START + r"pplx-[A-Za-z0-9]{40,}\b")),
    ("tavily_key", re.compile(_START + r"tvly-(?:[a-z]{2,8}-)?[A-Za-z0-9]{20,}\b")),
    ("vault_token", re.compile(_START + r"hv[sbr]\.[A-Za-z0-9_\-]{20,}")),
    ("daytona_key", re.compile(_START + r"dtn_[0-9a-f]{32,}\b")),
    ("stripe_webhook_secret", re.compile(_START + r"whsec_[A-Za-z0-9]{24,}\b")),
    ("google_oauth_secret", re.compile(_START + r"GOCSPX-[A-Za-z0-9_\-]{20,}")),
    (
        "infisical_token",
        re.compile(_START + r"st\.[0-9a-f\-]{36}\.[0-9a-f]{32}\.[0-9a-f]{32}\b"),
    ),
    # Modal ``ak-`` token ids / ``as-`` secrets; a digit and a letter are
    # required so kebab-case words survive.
    (
        "modal_token",
        re.compile(
            _START + r"(?:ak|as)-(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{20,}\b"
        ),
    ),
)
# ``sk-…`` / ``sk-proj-…`` (OpenAI, OpenRouter and friends). A digit and a
# letter are required so kebab-case words that happen to start with ``sk-``
# and ``sk-xxxx…`` placeholders survive. Only at the start of a token run, so
# ``sk-sk-sk-…`` is scanned once.
_SK_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_\-])|" + _AFTER_ESCAPE + r")"
    r"sk-(?=[A-Za-z0-9_\-]{0,255}\d)(?=[A-Za-z0-9_\-]{0,255}[A-Za-z])"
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
# Plural / collection names (``DB_CREDENTIALS``, ``API_KEYS``, ``*_TOKENS``)
# and the spaced ``API key`` of prose and markdown are weak: they also name
# counts, lists and settings (``credentials: 'include'``, ``secrets:
# inherit``), so only a credential-shaped value counts.
_PLURAL_SUFFIX = (
    r"(?:API[-_]?KEY|ACCESS[-_]?KEY|SECRET[-_]?KEY|PRIVATE[-_]?KEY|TOKEN|SECRET|PASSWORD"
    r"|PASSWD|PASSPHRASE|CREDENTIAL)S"
)
_SPACED_KEY = r"(?:API|ACCESS|SECRET|PRIVATE)[ ]KEY"
_SECRET_NAME = (
    rf"{_NAME_HEAD}(?:{_STRONG_SUFFIX}|[-_](?:PASS|PWD|KEY|AUTH))"
    rf"|(?:{_NAME_HEAD})?(?:SECRET[-_]?KEY|PASSWORD|TOKEN|API[-_]?KEY)(?:[-_][A-Za-z0-9]+){{1,3}}"
    rf"|(?:{_NAME_HEAD})?{_PLURAL_SUFFIX}|{_SPACED_KEY}"
    rf"|{_STRONG_SUFFIX}|PASS|PWD|AUTH"
)
_SECRET_NAME_RE = re.compile(_SECRET_NAME, re.I)
_STRONG_NAME_RE = re.compile(rf"(?:.*?(?:{_STRONG_SUFFIX}|[-_]PASS|[-_]PWD))", re.I)
# ``max_tokens`` / ``inputTokens`` / ``nextPageTokens`` (in snake case): a
# count or a pagination cursor, not a credential.
_COUNT_NAME_RE = re.compile(
    r"(?:^|[-_.])(?:max|min|num|n|total|input|output|prompt|completion|cached|reasoning"
    r"|context|thinking|budget|remaining|used|estimated|count|page|next|prev|previous"
    r"|continuation)[-_]?tokens$"
)
_HUMP_SPLIT_RE = re.compile(r"([a-z0-9])([A-Z])")
#: Markdown emphasis around a name or after its separator (``**Password:** x``).
_EMPHASIS = r"[*_]{0,3}"
_ASSIGN_RE = re.compile(
    # A name starts a token run (``X-API-Key``), so ``a-a-a-…`` is not
    # re-scanned from every segment. ``q1`` takes the quote (and the ``]``)
    # closing a subscript name: ``os.environ["DB_PASSWORD"] = …``.
    r"(?P<name>(?<![A-Za-z0-9_\-])(?:" + _SECRET_NAME + r"))"
    rf"(?P<q1>\\?[\"']?\]?)(?P<em1>{_EMPHASIS})(?P<sep>\s*(?::=|[:=]))"
    r"(?P<em2>[*_]{1,3}(?=\s)|)(?P<ws>\s*)"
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
_CALLEE_RE = re.compile(r"[A-Za-z_][\w.]*")
_CLOSERS = {"(": ")", "[": "]"}
#: Closing punctuation that may trail a call or subscript.
_CLOSING_TAIL = ")]},;."
# ``camelCase`` / ``PascalCase``: a lower-case letter followed by an upper-case one.
_HUMP_RE = re.compile(r"[a-z][A-Z]")
#: Trailing punctuation an unquoted value is not allowed to end with
#: (markdown emphasis closing a bold value included).
_VALUE_TAIL = ",;)]}.*"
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
    """``name(…)`` / ``name[…]`` followed only by closing punctuation.

    The call or subscript may be cut short at a quote (``config[`` from
    ``config["key"]``, as an unquoted value stops there). Linear time: the
    closer must sit in the run of closing punctuation that ends the value,
    so nothing is re-scanned per closing bracket.
    """
    callee = _CALLEE_RE.match(value)
    if callee is None or callee.end() >= len(value):
        return False
    closer = _CLOSERS.get(value[callee.end()])
    if closer is None:
        return False
    rest = value[callee.end() + 1 :]
    body = rest.rstrip(_CLOSING_TAIL)
    return body == "" or closer in rest[len(body) :]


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


def _is_count_name(name: str) -> bool:
    return _COUNT_NAME_RE.search(_HUMP_SPLIT_RE.sub(r"\1_\2", name).lower()) is not None


def _literal_secret(name: str, value: str, *, weak: bool) -> bool:
    """A literal (quoted) ``value`` held by secret-named ``name`` is a credential."""
    if _is_placeholder(value) or len(value) < MIN_SECRET_LENGTH:
        return False
    return not weak or _credential_shaped(name, value)


def _assignment(m: re.Match[str]) -> str | None:
    name = m.group("name")
    if _is_count_name(name):
        return None
    em2 = m.group("em2")
    # Emphasis after the separator closes a bold label (``**Password:** x``);
    # without an opening one before the name it is not markdown.
    opener = m.string[m.start() - 1] if m.start() else ""
    if em2 and not m.group("em1") and opener not in ("*", "_"):
        return None
    weak = _STRONG_NAME_RE.fullmatch(name) is None
    sep = m.group("sep") + m.group("ws")
    head = name + m.group("q1") + m.group("em1") + m.group("sep") + em2 + m.group("ws")
    for group, q in (("eq", '\\"'), ("dq", '"'), ("sq", "'"), ("bq", "`")):
        quoted = m.group(group)
        if quoted is not None:
            if not _literal_secret(name, quoted, weak=weak):
                return None
            return f"{head}{q}{_marker('secret_assignment')}{q}"
    raw = m.group("val") or ""
    value = raw.rstrip(_VALUE_TAIL)
    tail = raw[len(value) :]
    if _is_placeholder(raw) or _is_placeholder(value) or len(value) < MIN_SECRET_LENGTH:
        return None
    if weak and not _credential_shaped(name, value):
        return None
    if _keeps_unquoted(name, sep, raw, value):
        return None
    return f"{head}{_marker('secret_assignment')}{tail}"


def _url_userinfo(m: re.Match[str]) -> str | None:
    password = m.group("password")
    if _is_placeholder(password) or _PORT_THEN_PATH_RE.match(password):
        return None
    return f"{m.group('scheme')}{_marker('url_credentials')}@"


def _url_token_user(m: re.Match[str]) -> str | None:
    """``scheme://<token>@host``: the user part counts when it looks generated.

    Hex of :data:`MIN_HEX_USER_LENGTH` or more (a classic GitHub PAT, a Sentry
    DSN key), or letters mixed with digits that are not mostly words.
    ``git``, ``alice`` (too short), ``john.smith2024dev`` (words) and
    ``alice%40example.com`` (an e-mail) are users.
    """
    user = m.group("user")
    if "%40" in user or _is_placeholder(user):
        return None
    letters = any(c.isalpha() for c in user)
    digits = any(c.isdigit() for c in user)
    if _STRICT_HEX_RE.match(user):
        generated = len(user) >= MIN_HEX_USER_LENGTH and letters and digits
    else:
        words = sum(len(w) for w in _WORD_RE.findall(user))
        generated = letters and digits and words < MAX_WORD_SHARE * len(user)
    if not generated:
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

    # Where ``curl`` and logical line breaks are, so a ``-b`` flag can tell in
    # O(log n) whether a curl invocation precedes it on its (logical) line.
    curls = [c.start() for c in _CURL_RE.finditer(text)] if "curl" in text else []
    newlines: list[int] = []
    if curls:
        continued = {c.end() - 1 for c in _CONTINUATION_RE.finditer(text)}
        newlines = [n.start() for n in _NEWLINE_RE.finditer(text) if n.start() not in continued]

    def on_curl_line(at: int) -> bool:
        i = bisect_right(curls, at) - 1
        if i < 0:
            return False
        j = bisect_right(newlines, at) - 1
        return j < 0 or newlines[j] < curls[i]

    def header(m: re.Match[str]) -> str:
        flag = m.group("flag")
        if flag is None:
            return m.group("prefix") + _COOKIE_PAIR_RE.sub(pair, m.group("value"))
        # ``--cookie`` means a cookie wherever it appears; ``-b`` only on a
        # curl line (it is also ``git checkout -b``).
        if not flag.startswith("--") and not on_curl_line(m.start()):
            return m.group(0)
        quoted = m.group("qvalue")
        value = quoted if quoted is not None else m.group("uvalue")
        prefix = m.group("flag") + (m.group("fq") or "")
        return prefix + _COOKIE_PAIR_RE.sub(pair, value)

    return _COOKIE_RE.sub(header, text)


# ---------------------------------------------------------------- markdown tables

# One cell of a delimiter row: ``---``, ``:---``, ``---:``, ``:---:``.
_DELIM_CELL_RE = re.compile(r":?-{3,}:?")
_DELIM_CHARS = frozenset("|+-: \t\r")
#: ASCII delimiter-row cell separators: markdown ``|``, psql / mysql ``+``.
_DELIM_SPLIT_RE = re.compile(r"[|+]")
#: Cell separators: the markdown pipe and the box-drawing verticals CLI tables
#: draw with (``railway variables`` ``║ NAME │ value ║``, ``infisical
#: secrets`` ``│ NAME │ value │``).
_CELL_SEPARATORS = frozenset("|\u2502\u2503\u2551")
#: Horizontal box-drawing rules (``─━═``).
_BOX_RULES = frozenset("\u2500\u2501\u2550")
#: Every character a box-drawn border / rule row is made of: the rules, the
#: verticals and every corner / tee / cross (single, heavy and double).
_BOX_BORDER_CHARS = (
    _BOX_RULES
    | _CELL_SEPARATORS
    | frozenset(
        "\u250c\u252c\u2510\u251c\u253c\u2524\u2514\u2534\u2518"  # ┌┬┐├┼┤└┴┘
        "\u250f\u2533\u2513\u2523\u254b\u252b\u2517\u253b\u251b"  # ┏┳┓┣╋┫┗┻┛
        "\u2554\u2566\u2557\u2560\u256c\u2563\u255a\u2569\u255d"  # ╔╦╗╠╬╣╚╩╝
        "\u255f\u2562\u2564\u2567\u256a\u256b\u2552\u2555\u2558\u255b"  # ╟╢╤╧╪╫╒╕╘╛
        "\u2553\u2556\u2559\u255c\u255e\u2561\u2565\u2568"  # ╓╖╙╜╞╡╥╨
        "+-=: \t\r"
    )
)
#: Markdown wrapping a table cell's text: emphasis, code spans, quotes.
_CELL_WRAP = "*_`\"'"
#: Longest table cell considered as a name or value.
MAX_CELL_CHARS = 512


def _has_separator(line: str) -> bool:
    return any(ch in line for ch in _CELL_SEPARATORS)


def _is_delimiter_row(line: str) -> bool:
    """``|---|:---:|`` (pipes optional at the edges), a psql / mysql
    ``---+---`` rule, or a box-drawn border (``├────┼────┤``, ``║─────║``).
    Split, not one regex: a pattern with optional pipes between runs of
    blanks backtracks quadratically on a long line of spaces."""
    if any(ch in _BOX_RULES for ch in line):
        return _BOX_BORDER_CHARS.issuperset(line)
    if "-" not in line or not _DELIM_CHARS.issuperset(line):
        return False
    cells = _DELIM_SPLIT_RE.split(line.strip().strip("|+"))
    return all(_DELIM_CELL_RE.fullmatch(c.strip()) for c in cells)


def _cells(line: str) -> list[tuple[int, int]]:
    """``(start, end)`` of each cell's text in a separator-delimited row."""
    bounds = [i for i, ch in enumerate(line) if ch in _CELL_SEPARATORS]
    edges = [-1, *bounds, len(line)]
    spans = [(edges[i] + 1, edges[i + 1]) for i in range(len(edges) - 1)]
    # A leading / trailing pipe leaves an empty edge cell, not a column.
    if spans and not line[spans[0][0] : spans[0][1]].strip():
        spans = spans[1:]
    if spans and not line[spans[-1][0] : spans[-1][1]].strip():
        spans = spans[:-1]
    return spans


def _cell_core(line: str, span: tuple[int, int]) -> tuple[int, int]:
    """The span of a cell's text without padding and markdown wrapping."""
    start, end = span
    while start < end and (line[start].isspace() or line[start] in _CELL_WRAP):
        start += 1
    while end > start and (line[end - 1].isspace() or line[end - 1] in _CELL_WRAP):
        end -= 1
    return start, end


#: A column header that names the secrets column of a secret manager's
#: listing (``infisical secrets``: ``SECRET NAME │ SECRET VALUE``).
_SECRET_VALUE_HEADER_RE = re.compile(r"secrets?[ _-]?values?", re.I)


def _secret_column_name(text: str) -> bool:
    return len(text) <= MAX_CELL_CHARS and (
        (_SECRET_NAME_RE.fullmatch(text) is not None and not _is_count_name(text))
        or _SECRET_VALUE_HEADER_RE.fullmatch(text) is not None
    )


def _secret_cell(name: str, value: str) -> bool:
    return (
        len(value) <= MAX_CELL_CHARS
        and not _is_placeholder(value)
        and _credential_shaped(name, value)
    )


def _adjacent_targets(line: str, spans: list[tuple[int, int]]) -> dict[int, str]:
    """Cells whose left neighbour names a secret, by column."""
    targets: dict[int, str] = {}
    for col, span in enumerate(spans[:-1]):
        start, end = _cell_core(line, span)
        if _secret_column_name(line[start:end]):
            targets.setdefault(col + 1, line[start:end])
    return targets


def _redact_row(
    line: str,
    spans: list[tuple[int, int]],
    targets: dict[int, str],
    carried: set[int],
    kinds: Counter[str],
) -> tuple[str, set[int]]:
    """Replace the credential-shaped ``targets`` cells and every non-blank
    ``carried`` cell (a wrapped value's tail is part of the secret whatever
    its shape). Returns the row and the columns redacted."""
    redacted: set[int] = set()
    out = []
    last = 0
    for col, span in enumerate(spans):
        if col not in targets and col not in carried:
            continue
        start, end = _cell_core(line, span)
        if start == end:
            continue
        if col not in carried and not _secret_cell(targets[col], line[start:end]):
            continue
        out.append(line[last:start])
        out.append(_marker("secret_table_cell"))
        last = end
        redacted.add(col)
        kinds["secret_table_cell"] += 1
    return ("".join(out) + line[last:] if out else line), redacted


def _redact_tables(text: str, kinds: Counter[str]) -> str:
    """Redact credential-shaped table cells a secret name labels.

    Two shapes: a row whose cell names a secret and whose next cell holds it
    (``| password | Hunter2pass99 |``), and a column whose header names one
    (``| Email | Password |`` over ``|---|---|``, the seed-user table). The
    value must be credential-shaped (:func:`_credential_shaped`) whatever
    the name, so descriptions (``| password | the user's password |``) and
    type columns (``| token | string |``) are kept.

    Markdown pipes and box-drawn CLI tables alike (``railway variables``,
    ``infisical secrets``): their rows are separated by rules, so only the
    first row of a table can be its header, and a "header" holding a
    credential next to a secret name is a data row. A value the CLI wraps
    onto continuation rows (blank name cell) is redacted to its end. Line by
    line, linear.
    """
    lines = text.split("\n")
    columns: dict[int, str] = {}
    # Cells redacted on the previous row, and that row's width.
    wrapped: set[int] = set()
    width = 0
    header_open = True
    changed = False
    for i, line in enumerate(lines):
        if _is_delimiter_row(line):
            wrapped = set()
            continue
        if not _has_separator(line):
            columns, wrapped, header_open = {}, set(), True
            continue
        spans = _cells(line)
        targets = _adjacent_targets(line, spans)
        if header_open and i + 1 < len(lines) and _is_delimiter_row(lines[i + 1]):
            header_open = False
            new, redacted = _redact_row(line, spans, targets, set(), kinds)
            columns = {}
            if not redacted:
                for col, span in enumerate(spans):
                    start, end = _cell_core(line, span)
                    if _secret_column_name(line[start:end]):
                        columns[col] = line[start:end]
        else:
            header_open = False
            for col, name in columns.items():
                targets[col] = name
            name_start, name_end = _cell_core(line, spans[0]) if spans else (0, 0)
            blank_name = name_start == name_end
            carried = wrapped if blank_name and len(spans) == width else set()
            new, redacted = _redact_row(line, spans, targets, carried, kinds)
        wrapped, width = redacted, len(spans)
        if new is not line:
            lines[i] = new
            changed = True
    return "\n".join(lines) if changed else text


# ---------------------------------------------------------------- contextual hex

# Exactly 64 hex characters on their own: ``secrets.token_hex(32)``. A 40-char
# SHA-1 or a UUID never matches.
_HEX64_RE = re.compile(r"(?<![0-9A-Za-z_\-])[0-9a-fA-F]{64}(?![0-9A-Za-z_\-])")
#: How far before a hex run a credential word may be.
HEX_CONTEXT_CHARS = 40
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


#: A unit of at most this many words is a pasted value, not prose: a lone
#: 64-hex run in it (``use this <hex64>``) counts without a credential word.
SHORT_UNIT_WORDS = 12
#: How many characters of list bullets, quotes and emphasis may sit between a
#: hex run and the edges of its line for it to count as alone on the line.
HEX_LINE_SLACK = 8
_LINE_LEAD = " \t>*`\"'-"
_LINE_TAIL = " \t*`\"'.,;:)"
# ``sha256sum`` output: the digest, two spaces (or `` *``) and a file name.
_DIGEST_LISTING_RE = re.compile(r"(?:  | \*|\t)\S")


def _is_short_unit(text: str) -> bool:
    return len(text.split(None, SHORT_UNIT_WORDS)) <= SHORT_UNIT_WORDS


def _alone_on_line(text: str, start: int, end: int) -> bool:
    """Only bullets, quotes or emphasis share the hex run's line (bounded look)."""
    left_from = max(0, start - HEX_LINE_SLACK)
    left = text[left_from:start].rstrip(_LINE_LEAD)
    if not (left.endswith("\n") or (left == "" and left_from == 0)):
        return False
    right_to = end + HEX_LINE_SLACK
    right = text[end:right_to].lstrip(_LINE_TAIL)
    return right.startswith(("\n", "\r")) or (right == "" and right_to >= len(text))


def _hex_secret(m: re.Match[str], short_unit: bool = False) -> str | None:
    """A 64-hex run that reads as a pasted token rather than a digest.

    It counts when a credential word, not a hash word, precedes it on its line
    (``my api token <hex64>``). Failing that, a hex run with no hash word
    within :data:`HEX_CONTEXT_CHARS` either side (across lines) counts when it
    is alone on its line or the whole unit is a short paste
    (``short_unit``: ``use this <hex64>``, a bare ``<hex64>``) — the shape of
    a Neura API token pasted as a prompt. ``sha256: <hex64>``, ``sha256sum``
    listings and a digest quoted inside longer prose are kept; a hash
    introduced as ``the key is <hex64>`` is redacted too (losing a digest is
    cheaper than leaking a token).
    """
    text = m.string
    start, end = m.start(), m.end()
    line_start = text.rfind("\n", max(0, start - HEX_CONTEXT_CHARS), start) + 1
    window = _MARKER_RE.sub(" ", text[max(line_start, start - HEX_CONTEXT_CHARS) : start])
    if _HASH_WORD_RE.search(window) is None and _CREDENTIAL_WORD_RE.search(window):
        return _marker("hex_token")
    around = (
        text[max(0, start - HEX_CONTEXT_CHARS) : start] + " " + text[end : end + HEX_CONTEXT_CHARS]
    )
    if _HASH_WORD_RE.search(_MARKER_RE.sub(" ", around)):
        return None
    if _DIGEST_LISTING_RE.match(text, end):
        return None
    if short_unit or _alone_on_line(text, start, end):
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


def redact(text: str | None, *, structural: bool = False) -> Redaction:
    """Replace every secret in ``text`` with ``[REDACTED:<kind>]``.

    ``structural`` is for identifier-like values (an id, a ``name``, a
    content hash) whose shape the contextual-hex and entropy layers would
    mistake for a pasted token: only shaped secrets are redacted.
    """
    if not text:
        return Redaction(text or "")
    kinds: Counter[str] = Counter()
    out = text
    if "PRIVATE KEY" in out:
        out = _apply(out, _PEM_RE, kinds, "private_key")
    has_url = "://" in out or ":\\/\\/" in out
    if has_url:
        out = _apply(out, _URL_USERINFO_RE, kinds, "url_credentials", _url_userinfo)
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
    if has_url:
        out = _apply(out, _URL_TOKEN_USER_RE, kinds, "url_credentials", _url_token_user)
    out = _apply(out, _ASSIGN_RE, kinds, "secret_assignment", _assignment)
    if _has_separator(out):
        out = _redact_tables(out, kinds)
    if structural:
        return Redaction(out, sum(kinds.values()), dict(kinds))
    if _HEX64_RE.search(out):
        short = _is_short_unit(out)
        out = _apply(out, _HEX64_RE, kinds, "hex_token", lambda m: _hex_secret(m, short))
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


@lru_cache(maxsize=4096)
def is_secret_name(name: str) -> bool:
    """True when a field / variable called ``name`` says it holds a credential.

    The names :data:`_ASSIGN_RE` treats as secret (``password``,
    ``DB_PASSWORD``, ``accessToken``, ``X-API-Key``), minus token *counts*
    (``max_tokens``).
    """
    return _SECRET_NAME_RE.fullmatch(name) is not None and not _is_count_name(name)


def redact_named_value(name: str, value: str) -> Redaction:
    """Redact a string stored under a key (a JSON / dict field) called ``name``.

    A structured payload drops the ``name=`` context the text rules key on:
    ``{"password": "Hunter2pass99"}`` reaches the redactor as a bare
    ``Hunter2pass99``. When ``name`` is secret-named, the value is judged as
    a quoted literal assigned to it would be (placeholders and short values
    kept; weak names need a credential-shaped value) and replaced whole;
    otherwise it gets the ordinary text rules.
    """
    if value and is_secret_name(name):
        weak = _STRONG_NAME_RE.fullmatch(name) is None
        if _literal_secret(name, value.strip(), weak=weak):
            return Redaction(_marker("secret_assignment"), 1, {"secret_assignment": 1})
    return redact(value)


def pattern_fingerprint() -> str:
    """A short hash of this module's code: every pattern, threshold and decision.

    Pinned next to :data:`REDACTION_VERSION` in the tests: changing what is
    redacted without bumping the version (and so re-projecting stored text)
    fails CI. Docstrings, comments and formatting do not count.
    """
    return fingerprint(sys.modules[__name__])
