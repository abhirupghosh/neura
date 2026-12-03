"""Unit tests for :mod:`neura.telemetry.redaction` (L1 session text, S1).

Fake credentials below are assembled from pieces so this file does not
itself trip secret scanners; each is shaped exactly like the real thing.
"""

from __future__ import annotations

import base64
import random
import secrets
import string
import time

import pytest

from neura.telemetry.payload_redaction import redact_value
from neura.telemetry.redaction import (
    ENTROPY_MIN_LENGTH,
    REDACTION_VERSION,
    looks_random,
    pattern_fingerprint,
    redact,
    redact_text,
    shannon_entropy,
)

ALNUM = string.ascii_letters + string.digits
GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
GH_PAT = "github_pat_" + "11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyzABCDEF"
SK_ANT = "sk-ant-" + "api03-Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56Qr78St90"
SK_PROJ = "sk-proj-" + "Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56Qr78"
SK_PLAIN = "sk-" + "Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0"
SLACK = "xoxb-" + "123456789012-1234567890123-AbCdEfGhIjKlMnOpQrStUvWx"
AKIA = "AKIA" + "IOSFODNN7EXAMPLE"
ASIA = "ASIA" + "Q3EGUS4FDBVH7XYZ"
JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4ifQ."
    "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)
RANDOM_40 = "wJalrXUtnFEMI" + "K7MDENGbPxRfiCYzQ8xP3vL0aB9q"


def _kinds(text: str) -> dict[str, int]:
    return redact(text).kinds


class TestShapedSecrets:
    @pytest.mark.parametrize(
        ("secret", "kind"),
        [
            (GHP, "github_token"),
            ("gho_" + "x" * 2 + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7", "github_token"),
            ("ghs_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "github_token"),
            ("ghu_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "github_token"),
            ("ghr_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "github_token"),
            (GH_PAT, "github_token"),
            (SK_ANT, "anthropic_key"),
            (SK_PROJ, "api_key"),
            (SK_PLAIN, "api_key"),
            (SLACK, "slack_token"),
            ("xoxc-" + "1234567890-1234567890123-1234567890123-" + "a1b2c3d4" * 8, "slack_token"),
            ("xoxd-" + "abcdEFGH1234%2Bxyz%2FQrSt", "slack_token"),
            (AKIA, "aws_access_key_id"),
            (ASIA, "aws_access_key_id"),
            (JWT, "jwt"),
            ("AIza" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q", "google_api_key"),
            ("sk_live_" + "51H8abcDEF123ghiJKL456", "stripe_key"),
            ("npm_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "npm_token"),
            ("hf_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7", "huggingface_token"),
            ("glpat-" + "jFfBUJqa4iMkQC5vTqPp", "gitlab_token"),
            ("ak-" + "AbCdEf123456GhIjKl7890", "modal_token"),
            ("as-" + "ZyXwVu987654TsRqPo3210", "modal_token"),
        ],
    )
    def test_provider_token_in_prose(self, secret: str, kind: str) -> None:
        r = redact(f"here is the key {secret} please use it")
        assert secret not in r.text
        assert f"[REDACTED:{kind}]" in r.text
        assert r.hits == 1
        assert r.kinds == {kind: 1}

    def test_url_userinfo_keeps_scheme_and_host(self) -> None:
        url = "https://x-access-token:" + GHP + "@github.com/abhirupghosh/neura.git"
        r = redact(f"git remote add origin {url}")
        assert GHP not in r.text
        assert "https://[REDACTED:url_credentials]@github.com/abhirupghosh/neura.git" in r.text
        assert r.kinds == {"url_credentials": 1}

    def test_database_url_password(self) -> None:
        r = redact("DATABASE_URL is postgresql://neura:s3cretPw1@db.internal:5432/neura")
        assert "s3cretPw1" not in r.text
        assert "postgresql://[REDACTED:url_credentials]@db.internal:5432/neura" in r.text

    @pytest.mark.parametrize(
        ("url", "host"),
        [
            # base64-generated passwords carry unencoded ``/`` and ``+``
            ("postgresql://neura:Ab3/xY9+kLmQ2@db.railway.internal:5432/neura", "db.railway"),
            # an unencoded ``@`` (the last one before the host wins)
            ("postgres://user:p@ss@host/db", "host/db"),
            ("https://u:pw#frag?x@host.example.com/x", "host.example.com/x"),
            ("redis://default:a/b@c+d@cache.internal:6379", "cache.internal:6379"),
            ("https://me@corp.example:hunter22@git.example.com/o/r.git", "git.example.com"),
        ],
    )
    def test_url_password_with_reserved_characters(self, url: str, host: str) -> None:
        r = redact(f"DATABASE_URL={url} ok")
        assert r.kinds == {"url_credentials": 1}, r.text
        assert f"[REDACTED:url_credentials]@{host}" in r.text
        assert r.text.endswith(" ok")
        for secret in ("Ab3/xY9", "p@ss", "pw#frag", "a/b@c", "hunter22"):
            assert secret not in r.text

    @pytest.mark.parametrize(
        ("url", "host"),
        [
            ("mysql://root:12345@localhost/db", "localhost/db"),
            ("redis://:1234@cache:6379", "cache:6379"),
        ],
    )
    def test_url_numeric_password_is_not_a_port(self, url: str, host: str) -> None:
        r = redact(f"connect to {url} now")
        assert r.kinds == {"url_credentials": 1}, r.text
        assert f"[REDACTED:url_credentials]@{host}" in r.text

    @pytest.mark.parametrize(
        ("url", "host"),
        [
            ("postgresql://app:S3cretPassw0rd@[2001:db8::1]:5432/db", "[2001:db8::1]:5432/db"),
            ("redis://default:Abc123xyz@[::1]:6379", "[::1]:6379"),
        ],
    )
    def test_url_password_before_an_ipv6_host(self, url: str, host: str) -> None:
        r = redact(f"connect to {url} now")
        assert r.kinds == {"url_credentials": 1}, r.text
        assert f"[REDACTED:url_credentials]@{host}" in r.text

    @pytest.mark.parametrize(
        ("text", "secret"),
        [
            # Review round 3: libpq's empty host and a percent-encoded socket path.
            ("postgresql://app:S3cr3tPw@/mydb?host=/cloudsql/proj:region:inst", "S3cr3tPw"),
            ("postgresql://user:Secret99@%2Fvar%2Frun%2Fpostgresql/db", "Secret99"),
            ('psql "postgresql://u:Pw12345678@/db?host=/tmp"', "Pw12345678"),
        ],
    )
    def test_url_password_before_a_socket_host(self, text: str, secret: str) -> None:
        r = redact(text)
        assert r.kinds == {"url_credentials": 1}, r.text
        assert "postgresql://[REDACTED:url_credentials]@" in r.text
        assert secret not in r.text

    @pytest.mark.parametrize(
        "prefix",
        ["https://localhost:3000/proxy/", "export DATABASE_URL=https://localhost:3000/x,"],
    )
    def test_url_password_joined_to_an_earlier_url(self, prefix: str) -> None:
        r = redact(f"{prefix}postgres://admin:S3cretPass99@db.example.com/app")
        assert r.kinds == {"url_credentials": 1}, r.text
        assert r.text == f"{prefix}postgres://[REDACTED:url_credentials]@db.example.com/app"

    def test_url_without_credentials_and_a_later_at_is_kept(self) -> None:
        text = (
            "see https://localhost:3000/@alice, https://medium.com/@bob/post, "
            "https://host:8080/a@b.com and https://example.com/users/x:y@z"
        )
        assert redact_text(text) == text

    def test_url_without_password_or_with_placeholder_is_kept(self) -> None:
        text = (
            "see https://user@example.com/x and postgresql://user:${PGPASSWORD}@db/x "
            "and redis://:<password>@host:6379"
        )
        assert redact_text(text) == text

    def test_bearer_token(self) -> None:
        r = redact("curl -H 'Authorization: Bearer abcDEF123456ghiJKL789mno' https://api")
        assert "abcDEF123456ghiJKL789mno" not in r.text
        assert "Authorization: Bearer [REDACTED:bearer_token]" in r.text

    @pytest.mark.parametrize(
        "text",
        [
            "Authorization: BEARER abcdefghijklmnop1234567890",
            'curl -H "Authorization: BEARER abcdefghijklmnop1234567890"',
            "authorization: bearer abcdefghijklmnop1234567890",
        ],
    )
    def test_bearer_scheme_is_case_insensitive(self, text: str) -> None:
        r = redact(text)
        assert "abcdefghijklmnop1234567890" not in r.text
        assert r.kinds == {"bearer_token": 1}, r.text

    def test_bearer_jwt_counts_once(self) -> None:
        r = redact(f"Authorization: Bearer {JWT}")
        assert r.text == "Authorization: Bearer [REDACTED:jwt]"
        assert r.hits == 1

    def test_bearer_prose_is_kept(self) -> None:
        text = "The endpoint says Bearer token required, send Bearer <token> or Bearer ${TOKEN}"
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        "header",
        [
            "Authorization: Basic " + base64.b64encode(b"admin:S3cr3tPass").decode(),
            '"Authorization": "Basic ' + base64.b64encode(b"svc:hunter2!").decode() + '"',
            # decodes to user:password, so it counts without the header too
            "curl -H 'X-Auth: Basic " + base64.b64encode(b"user:password").decode() + "'",
        ],
    )
    def test_basic_auth_header(self, header: str) -> None:
        r = redact(header)
        assert r.kinds == {"basic_auth": 1}, r.text
        assert "Basic [REDACTED:basic_auth]" in r.text

    @pytest.mark.parametrize(
        "text",
        [
            "we use Basic authentication for the admin API",
            "Basic configuration lives in settings.py; see Basic Usage",
            "Authorization: Basic <base64 of user:pass>",
        ],
    )
    def test_basic_prose_is_kept(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            (
                "curl -u admin:S3cr3tPass! https://api.example.com",
                "curl -u admin:[REDACTED:cli_credentials] https://api.example.com",
            ),
            (
                'curl --user "deploy:hunter2xyz" https://x',
                'curl --user "deploy:[REDACTED:cli_credentials]" https://x',
            ),
            ("psql --password hunter22 -h db", "psql --password [REDACTED:cli_credentials] -h db"),
            (
                "mysqladmin --db-password='Pa55word' status",
                "mysqladmin --db-password='[REDACTED:cli_credentials]' status",
            ),
            ("sshpass -p 'Pa55word' ssh host", "sshpass -p '[REDACTED:cli_credentials]' ssh host"),
            ("cli --api-key=abc123def456", "cli --api-key=[REDACTED:cli_credentials]"),
        ],
    )
    def test_cli_credentials(self, command: str, expected: str) -> None:
        r = redact(command)
        assert r.text == expected
        assert r.kinds == {"cli_credentials": 1}

    @pytest.mark.parametrize(
        "command",
        [
            "docker run -u 1000:1000 image",
            "docker run -u root:root image",
            "git push -u origin main",
            "docker login --password-stdin",
            "pass --password <pw> or --password $PGPASSWORD",
            "gh auth login --with-token < token.txt",
            "use the --token flag",
            "mysql -p3306 -h db",
        ],
    )
    def test_cli_lookalikes_are_kept(self, command: str) -> None:
        assert redact_text(command) == command

    def test_pem_private_key_block(self) -> None:
        pem = (
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW\n"
            "QyNTUxOQAAACDx0123456789abcdefghijklmnopqrstuvwxyzABCDEFGH\n"
            "-----END OPENSSH PRIVATE KEY-----"
        )
        r = redact(f"key:\n{pem}\nthen ssh in")
        assert "b3BlbnNzaC1rZXkt" not in r.text
        assert r.text == "key:\n[REDACTED:private_key]\nthen ssh in"
        assert r.kinds == {"private_key": 1}

    def test_truncated_pem_drops_base64_lines_only(self) -> None:
        text = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEAu1SU1LfVLPHCozMxH2Mo4lgOEePzNm0tRgeLezV6ffAt0gunVTLw\n"
            "... and then I ran the tests"
        )
        r = redact(text)
        assert "MIIEowIBAAKCAQEA" not in r.text
        assert r.text.endswith("... and then I ran the tests")

    def test_public_key_is_not_redacted(self) -> None:
        text = (
            "-----BEGIN PUBLIC KEY-----\nMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE\n"
            "-----END PUBLIC KEY-----"
        )
        assert "PUBLIC KEY" in redact_text(text)


class TestAssignments:
    @pytest.mark.parametrize(
        "line",
        [
            "OPENAI_API_KEY=abcd1234efgh5678",
            "export GITHUB_TOKEN=tok_9f8e7d6c5b4a",
            "DB_PASSWORD: hunter2xyz",
            'PASSWORD="s3cr3t-Pa55"',
            '"client_secret": "abcDEF123456ghi"',
            "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            "STRIPE_SECRET='rk_abc_123456'",
            "slack_signing_secret=8f7e6d5c4b3a2918",
            # letters-only env / shell / YAML values are passwords too
            "POSTGRES_PASSWORD=SuperSecretPass",
            "export API_KEY=abcdefghijklmnop",
            "password: correcthorsebatterystaple",
            "client_secret=letterssecretvalue",
            # an unquoted env value runs to whitespace, commas included
            "PASSWORD=Abc,Xyz98765qq",
            # a quoted value may hold the other quote characters
            'PASSWORD="abc\'def123"',
            "API_TOKEN='a\"b`c1234'",
            # camelCase / npm keys
            '{"accessToken": "a8Fk2LmQ9xZ7pR4t"}',
            '"clientSecret": "s3cr3tValue"',
            "refreshToken: r3fr3shT0ken",
            "//registry.npmjs.org/:_authToken=abc123def456ghi",
            "apiKey = 'k3y-Value-99'",
            # over-broad placeholder prefixes
            "PASSWORD=my-real-prod-pass-9911",
            "PASSWORD=$ecretP4ss99",
            "SECRET=dummy-but-real-77",
            'token := "go-literal-9"',
        ],
    )
    def test_secret_assignment_values(self, line: str) -> None:
        r = redact(line)
        assert r.hits == 1, r.text
        assert "[REDACTED:" in r.text
        name = line.split("=")[0].split(":")[0]
        assert r.text.startswith(name), "the variable name stays readable"

    def test_unquoted_value_keeps_trailing_punctuation(self) -> None:
        assert redact_text("{password: hunter2xyz, user: bob}") == (
            "{password: [REDACTED:secret_assignment], user: bob}"
        )

    @pytest.mark.parametrize(
        "line",
        [
            "API_KEY=$OPENAI_API_KEY",
            "GITHUB_TOKEN=${{ secrets.GITHUB_TOKEN }}",
            "password = get_password()",
            "token = token_value",
            "settings.api_key = os.environ['API_KEY']",
            "API_KEY=<your-key-here>",
            "PASSWORD=changeme",
            "SECRET_KEY=xxxxxxxx",
            "token: ...",
            "the token: abc",
            'api_key = ""',
            "password: required",
            "AUTH_TOKEN=None",
            # code references keep working with the wider name / value rules
            "x = settings.api_key",
            "api_key = token_value",
            "def f(token: str, password: SecretStr, api_key: Optional[str] = None): ...",
            "const { accessToken: newToken } = res",
            "accessToken: string",
            "connect(password=password, token=auth_token)",
            "client_secret=config.client_secret",
            "TOKEN=$(cat ~/.token)",
            "PASSWORD=${DB_PASSWORD}",
            "postgres_password=$pg_pass",
            # true placeholders still survive the tightened prefixes
            "API_KEY=your-api-key-here",
            "TOKEN=my_token_here",
            "SECRET=placeholder",
            "PASSWORD=fake-password",
            # not secret names
            "maxTokens: 4096",
            "max_tokens=4096",
            "tokenizer: gpt2",
            '"inputTokens": 123456',
            "nextPageTokens: abcdef123456",
        ],
    )
    def test_references_and_placeholders_survive(self, line: str) -> None:
        assert redact_text(line) == line

    def test_already_redacted_value_not_double_counted(self) -> None:
        r = redact(f"export GITHUB_TOKEN={GHP}")
        assert r.text == "export GITHUB_TOKEN=[REDACTED:github_token]"
        assert r.hits == 1


class TestFalsePositiveGuards:
    @pytest.mark.parametrize(
        "text",
        [
            # git SHAs (short and full), sha256 hashes, UUIDs
            "fixed in 32a80a12 (full: 32a80a12f3b1c0e9d8a7b6c5d4e3f2a1b0c9d8e7)",
            "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
            "session 01a0fc1c-a313-7d91-aeaf-a6a02dc5bc05 and 4760be90-3eb2-4f49-8264-0e1e5082e208",
            # paths, long identifiers, URLs
            "see src/neura/telemetry/session_text_derivation.py and tests/test_telemetry_x.py",
            "TestSessionTextProjectionIsIdempotentWithForkedTranscripts2",
            "ComponentV2PropsWithVeryLongNameAndMoreStuff123Here",
            "TELEMETRY_ROLLUPS_ENABLED_FOR_EVERY_SINGLE_WORKER_INSTANCE",
            "https://github.com/abhirupghosh/neura/pull/374/files#diff-abc",
            # vendor ids that are not credentials
            "msg_0331dfe4e7b62fc6016abf844b1ba087d0bebdf413cda040e7",
            "toolu_01A09q90qw90lq917835lq9 req_011CUhxyzABC123",
            # placeholders and kebab-case
            "use sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxx; the sk-learn-style-very-long-module-name",
            "ghp_ prefix tokens and xoxb- tokens are GitHub / Slack",
            # code / prose
            "useEffect(() => fetchTranscriptSearchResultsForTeamScope2(query), [query]);",
            "I set the PASSWORD env var in Infisical, not in the repo.",
            "",
        ],
    )
    def test_text_survives(self, text: str) -> None:
        r = redact(text)
        assert r.text == text
        assert r.hits == 0

    def test_none_is_empty(self) -> None:
        assert redact(None).text == ""
        assert redact(None).hits == 0


class TestHighEntropy:
    def test_random_token_in_prose(self) -> None:
        r = redact(f"the webhook secret is {RANDOM_40} keep it safe")
        assert RANDOM_40 not in r.text
        assert r.kinds == {"high_entropy": 1}

    def test_short_random_token_kept(self) -> None:
        short = RANDOM_40[: ENTROPY_MIN_LENGTH - 5]
        assert redact_text(f"id {short}") == f"id {short}"

    def test_hex_never_matches(self) -> None:
        assert not looks_random("0123456789abcdef" * 4)

    @pytest.mark.parametrize("encode", [base64.b64encode, base64.urlsafe_b64encode])
    def test_catches_random_base64(self, encode) -> None:
        """AWS secret keys and friends are base64 with ``/ + - _`` at random."""
        rng = random.Random(20261003)
        tokens = [
            encode(rng.randbytes(rng.randrange(30, 49))).decode().rstrip("=") for _ in range(2000)
        ]
        assert all(40 <= len(t) <= 64 for t in tokens)
        missed = [t for t in tokens if "[REDACTED:" not in redact_text(f"key {t} end")]
        assert len(missed) <= 10, missed[:5]

    @pytest.mark.parametrize(
        "path",
        [
            "abhirupghosh/neura-frontend/pull/374/files",
            "src/components/Button2/ButtonGroupV2/index/Story3",
            "k8s/overlays/prod-us-east-1/ConfigMapV2/deployment",
            "docs/decisions/0088-Observability-LGTM-v2-rollout",
            "neura-worktrees/session-knowledge/Src2/tests/Unit",
        ],
    )
    def test_paths_are_not_random(self, path: str) -> None:
        assert len(path) >= ENTROPY_MIN_LENGTH
        assert redact_text(f"see {path} now") == f"see {path} now"

    def test_catches_most_random_tokens(self) -> None:
        tokens = ["".join(secrets.choice(ALNUM) for _ in range(48)) for _ in range(300)]
        caught = sum(looks_random(t) for t in tokens)
        assert caught >= 290

    def test_entropy_bounds(self) -> None:
        assert shannon_entropy("") == 0.0
        assert shannon_entropy("aaaa") == 0.0
        assert shannon_entropy("abcd") == pytest.approx(2.0)


class TestResult:
    def test_counts_every_kind(self) -> None:
        text = f"{GHP} and {SLACK} and {AKIA} and again {GHP}"
        r = redact(text)
        assert r.kinds == {"github_token": 2, "slack_token": 1, "aws_access_key_id": 1}
        assert r.hits == 4
        assert r.text.count("[REDACTED:") == 4

    def test_deterministic(self) -> None:
        text = f"a {SK_ANT} b {JWT} c"
        assert redact(text) == redact(text)

    def test_idempotent(self) -> None:
        once = redact_text(f"token {GHP} url https://u:p4ssw0rd@h/x {RANDOM_40}")
        assert redact_text(once) == once


HEX64 = "9f86d081884c7d659a2feaa0c55ad015" + "a3bf4f1b2b0b822cd15d6c15b0f00a08"
HEX32 = "5e884898da28047151d0e56f8dc62927"
B64ISH = "Zx9Lq2Wv8Rt5" + "Yu1Io4Pa7Sd"


class TestUrlUserinfoTerminators:
    """Review round 2: the host may be followed by any punctuation."""

    @pytest.mark.parametrize(
        ("text", "kept_tail"),
        [
            ("DSN: postgres://admin:Sup3rS3cret@db.example.com:5432.", "@db.example.com:5432."),
            ("Use **postgres://admin:Sup3rS3cret@db.example.com** here", "@db.example.com** here"),
            ("ping redis://default:Sup3rS3cret@redis.railway.internal:6379!", ":6379!"),
            ("| postgres://u:Sup3rS3cret@db.internal | prod |", "@db.internal | prod |"),
            ('{"url": "{redis://default:Sup3rS3cret@cache.internal:6379}"}', ':6379}"}'),
            ("postgres://app:Sup3rS3cret@db_host:5432/app", "@db_host:5432/app"),
            ("see *postgres://app:Sup3rS3cret@db.example.com*", "@db.example.com*"),
        ],
    )
    def test_password_is_redacted(self, text: str, kept_tail: str) -> None:
        r = redact(text)
        assert "Sup3rS3cret" not in r.text
        assert r.kinds == {"url_credentials": 1}, r.text
        assert r.text.endswith(kept_tail), r.text

    @pytest.mark.parametrize(
        "text",
        [
            # an ``@`` followed by more name characters or another ``@`` is not a host
            "https://localhost:3000/@alice_bob",
            "x://a:b@c:notaport",
        ],
    )
    def test_lookalikes_are_kept(self, text: str) -> None:
        assert redact_text(text) == text


class TestSecretNames:
    """Review round 2: names the assignment rule used to miss."""

    @pytest.mark.parametrize(
        "line",
        [
            f"ENCRYPTION_KEY={HEX64}",
            f"MASTER_KEY={HEX32}",
            f"SIGNING_KEY: {B64ISH}",
            f"encryption_key = '{HEX64}'",
            "DB_PASS=SuperSecretPass123",
            f"SECRET_KEY_BASE={HEX64}",
            f"export NEURA_BEARER={HEX64}",
            f'curl -H "X-API-Key: {HEX64}" https://api',
            f'{{"api-key": "{B64ISH}"}}',
            f"x-api-key: {B64ISH}",
            "pass=hunter2xx",
            "passphrase: correcthorsebattery",
            "PWD=Sup3rS3cret",
            "DB_PWD: hunter2xyz",
            f"AUTH={B64ISH}",
            f"BASIC_AUTH=admin:{B64ISH}",
            f"my-app-token: {B64ISH}",
        ],
    )
    def test_new_secret_names(self, line: str) -> None:
        r = redact(line)
        assert r.kinds == {"secret_assignment": 1}, r.text
        for secret in (HEX64, HEX32, B64ISH, "SuperSecretPass123", "hunter2", "correcthorse"):
            assert secret not in r.text

    @pytest.mark.parametrize(
        "line",
        [
            "cache_key = make_key()",
            "monkey_key=foo",
            "bearer token flow",
            "auth: true",
            "primary_key: id",
            'cache_key = "user:123:profile"',
            'foreign_key="users.id"',
            'idempotency_key="order-2024-09-01"',
            "S3_KEY=uploads/2024/report.pdf",
            "ssh_key: ~/.ssh/id_ed25519",
            "sort_key: created_at",
            "partition_key: tenant_id",
            "PWD=/home/abhirup/code",
            "TOKEN_URL=https://oauth2.googleapis.com/token",
            "SECRET_KEY_FILE=/run/secrets/key",
            "PASSWORD_MIN_LENGTH=12",
            "token_type: bearer",
            "first pass: refactor the module",
            "x-api-key: string",
            "auth: oauth2",
            "the author: Jane Doe2",
            "bypass=enabled99",
        ],
    )
    def test_lookalike_names_survive(self, line: str) -> None:
        assert redact_text(line) == line


class TestAuthorizationAndCookies:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                f"curl -H 'Authorization: Token {B64ISH}' https://api",
                "curl -H 'Authorization: Token [REDACTED:auth_header]' https://api",
            ),
            (f"Authorization: {B64ISH}", "Authorization: [REDACTED:auth_header]"),
            (
                f'{{"Authorization": "ApiKey {B64ISH}"}}',
                '{"Authorization": "ApiKey [REDACTED:auth_header]"}',
            ),
            (f"authorization={HEX64}", "authorization=[REDACTED:auth_header]"),
        ],
    )
    def test_authorization_values(self, text: str, expected: str) -> None:
        r = redact(text)
        assert r.text == expected
        assert r.kinds == {"auth_header": 1}

    @pytest.mark.parametrize(
        "text",
        [
            "Authorization: required for every endpoint listed",
            "Authorization: see docs/authentication/overview-section",
            "Authorization header must carry a Bearer token",
            "Authorization: Token $GITHUB_TOKEN",
            "Authorization: Token <token>",
        ],
    )
    def test_authorization_prose_is_kept(self, text: str) -> None:
        assert redact_text(text) == text

    def test_bearer_header_counts_once(self) -> None:
        r = redact('"authorization": "Bearer abcDEF123456ghiJKL789mno"')
        assert r.kinds == {"bearer_token": 1}

    @pytest.mark.parametrize(
        ("text", "expected", "hits"),
        [
            (
                "Cookie: theme=dark; wos-session=Fe26.2**abcdef123456; _ga=GA1.2.3",
                "Cookie: theme=dark; wos-session=[REDACTED:session_cookie]; _ga=GA1.2.3",
                1,
            ),
            (
                "Set-Cookie: sid=s%3Aabc123def456ghi; Path=/; HttpOnly",
                "Set-Cookie: sid=[REDACTED:session_cookie]; Path=/; HttpOnly",
                1,
            ),
            (
                'curl -b "PHPSESSID=abc123def456; remember_token=zz99yy88xx77" https://x',
                'curl -b "PHPSESSID=[REDACTED:session_cookie]; '
                'remember_token=[REDACTED:session_cookie]" https://x',
                2,
            ),
        ],
    )
    def test_session_cookies(self, text: str, expected: str, hits: int) -> None:
        r = redact(text)
        assert r.text == expected
        assert r.kinds == {"session_cookie": hits}

    @pytest.mark.parametrize(
        "text",
        [
            "Cookie: theme=dark; lang=en-US",
            "git checkout -b feature/session-cookie",
            "Set-Cookie: session=<value>; Path=/",
            "the cookie: session handling is in middleware.ts",
        ],
    )
    def test_other_cookies_are_kept(self, text: str) -> None:
        assert redact_text(text) == text


class TestValueShapes:
    @pytest.mark.parametrize(
        "line",
        [
            # compose / YAML environment maps: identifier-shaped values are literals
            "POSTGRES_PASSWORD: super_secret_pw",
            "DB_PASSWORD: correcthorsebattery",
            "  API_TOKEN: tokenValueHere",
            # passwords that merely contain ``.`` / ``(`` / ``[``
            "password: Correct.Horse.V5q7i2y8",
            "password: P@ss(w0rd)V5q7i2",
            "password: Pass(w0rd)V5",
            "secret: abc[1]xyz99",
            # escaped JSON bodies
            'curl -d "{\\"username\\":\\"a\\",\\"password\\":\\"Sup3rS3cret99\\"}" https://x',
            '\\"api_key\\": \\"abc123def456ghi\\"',
        ],
    )
    def test_literals_are_redacted(self, line: str) -> None:
        r = redact(line)
        assert r.kinds == {"secret_assignment": 1}, r.text
        for secret in ("super_secret", "correcthorse", "tokenValue", "Horse", "w0rd", "abc[1]"):
            assert secret not in r.text
        assert "Sup3rS3cret99" not in r.text and "abc123def456" not in r.text

    def test_escaped_json_keeps_its_quotes(self) -> None:
        text = 'body "{\\"password\\":\\"Sup3rS3cret99\\"}"'
        assert redact_text(text) == ('body "{\\"password\\":\\"[REDACTED:secret_assignment]\\"}"')

    @pytest.mark.parametrize(
        "line",
        [
            "x = settings.api_key",
            "token = get_token()",
            "token = fetch(url),",
            'password = config["db"]',
            'api_key = os.getenv("OPENAI_API_KEY")',
            "password = self.config2.db_pass",
            "API_TOKEN: settings.api_token",
            "API_TOKEN: get_token()",
            "API_TOKEN: ${API_TOKEN}",
            "password: settings.db_password",
            "token: get_token(),",
        ],
    )
    def test_code_expressions_survive(self, line: str) -> None:
        assert redact_text(line) == line


class TestNewProviderTokens:
    @pytest.mark.parametrize(
        ("secret", "kind"),
        [
            ("xapp-1-A0123456789-1234567890123-" + HEX64, "slack_app_token"),
            ("xoxe-1-" + "AbCdEf123456GhIjKl", "slack_token"),
            ("dop_v1_" + HEX64, "digitalocean_token"),
            ("shpat_" + HEX32, "shopify_token"),
            ("shpss_" + HEX32, "shopify_token"),
            ("pplx-" + "Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56Qr78St90Uv", "perplexity_key"),
            ("tvly-" + "Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56", "tavily_key"),
            ("tvly-dev-" + "Ab12Cd34Ef56Gh78Ij90Kl12", "tavily_key"),
            ("hvs." + "CAESIAbcdEfgh1234567890abcdefghij", "vault_token"),
            ("hvb." + "AAAAAQKabcdEfgh1234567890abcdefghij", "vault_token"),
            (
                "https://hooks.slack.com/services/" + "T00000000/B00000000/" + "X" * 24,
                "slack_webhook",
            ),
            ("SG." + "abcdefghIJKLMNOP1234" + "." + "qrstuvwxYZ0123456789abcd", "sendgrid_key"),
            ("xai-" + "Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56Qr78St90Uv", "xai_key"),
        ],
    )
    def test_provider_token_in_prose(self, secret: str, kind: str) -> None:
        r = redact(f"use {secret} for this")
        assert secret not in r.text
        assert r.kinds == {kind: 1}, r.text

    def test_prefix_words_survive(self) -> None:
        text = "the xapp- and dop_v1_ prefixes; tvly-search; hvs.config; pplx-api docs"
        assert redact_text(text) == text


class TestAfterLiteralEscape:
    """JSON-escaped tool output puts a token right after a literal ``\\n``.

    ``\\b`` sees two word characters there (``n`` then ``x``) and never
    matches, so these leaked before the start anchor learned the escapes.
    """

    @pytest.mark.parametrize(
        ("secret", "kind"),
        [
            ("xoxp-" + "1148123456789-1148123456789-8911cc", "slack_token"),
            ("AKIA" + "58MSETVVV15339Y0", "aws_access_key_id"),
            (AKIA, "aws_access_key_id"),
            (SK_PROJ, "api_key"),
            (GHP, "github_token"),
        ],
    )
    @pytest.mark.parametrize("escape", ["\\n", "\\r", "\\t"])
    def test_token_after_escape_is_redacted(self, secret: str, kind: str, escape: str) -> None:
        r = redact(f"x{escape}{secret} done")
        assert secret not in r.text
        assert r.kinds == {kind: 1}, r.text
        assert r.text.startswith(f"x{escape}[REDACTED:")

    def test_payload_value_after_escape_is_redacted(self) -> None:
        secret = "AKIA" + "58MSETVVV15339Y0"
        out = redact_value({"content": "export FOO=1\\n" + secret})
        assert secret not in out["content"]

    def test_words_after_escape_survive(self) -> None:
        text = "a\\nskip-this\\nAKIA docs\\tsk-learn"
        assert redact_text(text) == text


class TestAfterPercentEscape:
    """URL-encoded query strings and form bodies put a token right after ``%3D``.

    ``\\b`` sees two word characters there (a hex digit then ``x``) and never
    matches, so these leaked before the start anchor learned percent escapes.
    """

    @pytest.mark.parametrize(
        ("secret", "kind"),
        [
            ("xoxp-" + "1148123456789-1148123456789-8911cc", "slack_token"),
            ("sk-ant-" + "abcDEF123456789012345678", "anthropic_key"),
            ("sk-proj-" + "abcDEF123456789012345678", "api_key"),
        ],
    )
    @pytest.mark.parametrize(
        "prefix", ["token%3D", "%20", "%22", "x%3D", "Authorization%3A%20Bearer%20"]
    )
    def test_token_after_percent_escape_is_redacted(
        self, secret: str, kind: str, prefix: str
    ) -> None:
        r = redact(f"GET /api?{prefix}{secret}")
        assert secret not in r.text
        assert r.kinds == {kind: 1}, r.text
        assert r.text == f"GET /api?{prefix}[REDACTED:{kind}]"

    def test_payload_value_after_percent_escape_is_redacted(self) -> None:
        secret = "xoxp-" + "1148123456789-1148123456789-8911cc"
        out = redact_value({"output": "GET /api?token%3D" + secret})
        assert out["output"] == "GET /api?token%3D[REDACTED:slack_token]"

    def test_words_after_percent_escape_survive(self) -> None:
        text = "a%20skip-this%20sk-learn%20docs%2FAKIA"
        assert redact_text(text) == text


class TestAfterUnicodeEscape:
    """JSON escapes a quote, ``=`` or ``:`` as ``\\u0022`` / ``\\u003d`` / ``\\u003a``.

    The escape ends in a hex digit, so ``\\b`` sees two word characters before
    the token and never matches; these leaked before the start anchor learned
    ``\\uXXXX``.
    """

    @pytest.mark.parametrize(
        ("secret", "kind"),
        [
            (GHP, "github_token"),
            ("gho_" + "16C7e42F292c6912E7710c838347Ae178B4a", "github_token"),
            ("xoxp-" + "1234567890-1234567890-abcdefabcdef", "slack_token"),
            ("AKIA" + "Q3EGRL5XKV7HNP2M", "aws_access_key_id"),
            ("sk-" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1x", "api_key"),
        ],
    )
    @pytest.mark.parametrize("escape", ["\\u0022", "\\u0027", "\\u003d", "\\u003A"])
    def test_token_after_unicode_escape_is_redacted(
        self, secret: str, kind: str, escape: str
    ) -> None:
        r = redact(f"x{escape}{secret} done")
        assert secret not in r.text
        assert r.kinds == {kind: 1}, r.text
        assert r.text == f"x{escape}[REDACTED:{kind}] done"

    @pytest.mark.parametrize(
        "secret",
        [
            "AKIA" + "Q3EGRL5XKV7HNP2M",
            "xoxp-" + "1234567890-1234567890-abcdefabcdef",
            "gho_" + "16C7e42F292c6912E7710c838347Ae178B4a",
        ],
    )
    def test_payload_value_after_unicode_escape_is_redacted(self, secret: str) -> None:
        out = redact_value({"output": "{\\u0022token\\u0022:\\u0022" + secret + "\\u0022}"})
        assert secret not in out["output"]

    def test_words_after_unicode_escape_survive(self) -> None:
        text = "a\\u0022skip-this\\u0027sk-learn\\u003dAKIA docs"
        assert redact_text(text) == text


_ESCAPES = ["\\n", "\\u0022", "%3D", "%20", "\\x22", "\\x3d", "\\042", "\\075"]
_URL_PASSWORD = "Xk9pLm2Q" + "wErT9zz"
_BEARER_TOKEN = "abcdefghijklmnop" + "1234qrst"
# (secret, kind, the text the secret part must not survive in).
_ESCAPE_MATRIX_SHAPES = [
    (GHP, "github_token", GHP),
    ("gho_" + "16C7e42F292c6912E7710c838347Ae178B4a", "github_token", "gho_16C7"),
    ("xoxp-" + "1234567890-1234567890-abcdefabcdef", "slack_token", "abcdefabcdef"),
    (AKIA, "aws_access_key_id", AKIA),
    (ASIA, "aws_access_key_id", ASIA),
    (SK_PLAIN, "api_key", SK_PLAIN),
    (SK_PROJ, "api_key", SK_PROJ),
    (SK_ANT, "anthropic_key", SK_ANT),
    (f"postgres://app:{_URL_PASSWORD}@db/x", "url_credentials", _URL_PASSWORD),
    (f"https://deploy:{_URL_PASSWORD}@git.example.com/r.git", "url_credentials", _URL_PASSWORD),
    (f"Bearer {_BEARER_TOKEN}", "bearer_token", _BEARER_TOKEN),
]


class TestEscapeMatrix:
    """Every escape form in front of every core secret shape.

    Each escape ends in a word character (``n``, a hex or octal digit), so a
    rule anchored on a bare ``\\b`` never fires right after one. The anchors
    learned the forms one review round at a time (``\\n``, ``%XX``,
    ``\\uXXXX``); ``\\xHH`` / ``\\NNN`` and the URL / Bearer rules leaked until
    this matrix pinned them all.
    """

    @pytest.mark.parametrize(("secret", "kind", "leak"), _ESCAPE_MATRIX_SHAPES)
    @pytest.mark.parametrize("escape", _ESCAPES)
    def test_secret_after_escape_is_redacted(
        self, secret: str, kind: str, leak: str, escape: str
    ) -> None:
        r = redact(f"x{escape}{secret} done")
        assert leak not in r.text
        assert r.kinds == {kind: 1}, r.text

    @pytest.mark.parametrize(("secret", "kind", "leak"), _ESCAPE_MATRIX_SHAPES)
    @pytest.mark.parametrize("escape", _ESCAPES)
    def test_payload_value_after_escape_is_redacted(
        self, secret: str, kind: str, leak: str, escape: str
    ) -> None:
        out = redact_value({"output": f"x{escape}{secret} done"})
        assert leak not in out["output"]
        assert f"[REDACTED:{kind}]" in out["output"]

    @pytest.mark.parametrize("escape", _ESCAPES)
    def test_words_after_escape_survive(self, escape: str) -> None:
        text = f"a{escape}skip-this{escape}sk-learn{escape}AKIA docs{escape}Bearer of news"
        assert redact_text(text) == text

    def test_word_running_into_a_shape_survives(self) -> None:
        text = "D" + AKIA + " xBearer " + _BEARER_TOKEN
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                f'{{"url":"https:\\/\\/deploy:{_URL_PASSWORD}@repo.example.com"}}',
                '{"url":"https:\\/\\/[REDACTED:url_credentials]@repo.example.com"}',
            ),
            (
                "https:\\/\\/" + "0123456789abcdef" * 2 + "01234567@github.com\\/a",
                "https:\\/\\/[REDACTED:url_credentials]@github.com\\/a",
            ),
            (
                f"https:\\/\\/h:3000\\/proxy\\/postgres:\\/\\/u:{_URL_PASSWORD}@db",
                "https:\\/\\/h:3000\\/proxy\\/postgres:\\/\\/[REDACTED:url_credentials]@db",
            ),
        ],
    )
    def test_json_escaped_url_credentials_are_redacted(self, text: str, expected: str) -> None:
        assert redact_text(text) == expected
        assert redact_value({"content": f"Loading config {text}"}) == {
            "content": f"Loading config {expected}"
        }

    @pytest.mark.parametrize(
        "text",
        [
            "https:\\/\\/host:8080\\/a\\/b@x",
            '"https:\\/\\/alice@github.com\\/x"',
        ],
    )
    def test_json_escaped_urls_without_credentials_survive(self, text: str) -> None:
        assert redact_text(text) == text


class TestContextualHex:
    @pytest.mark.parametrize(
        "text",
        [
            f"my neura token {HEX64}",
            f"here is the api key: {HEX64}",
            f"NEURA bearer -> {HEX64} (rotate later)",
            f"secret {HEX64}",
            # Review: hash words matched as substrings (share, avoid, android).
            f"Here is the neura token I'll share with you: {HEX64}",
            f"neura token (avoid committing it): {HEX64}",
            f"api key for the android app: {HEX64}",
        ],
    )
    def test_hex_token_after_a_credential_word(self, text: str) -> None:
        r = redact(text)
        assert HEX64 not in r.text
        # ``api key: <hex>`` is also a spaced-name assignment; one hit either way.
        assert r.hits == 1 and set(r.kinds) <= {"hex_token", "secret_assignment"}, r.kinds

    @pytest.mark.parametrize(
        "text",
        [
            f"sha256: {HEX64}",
            f"the token file's sha256 digest is {HEX64}",
            f"commit {HEX64} touched the auth module",
            f"checksum of the key {HEX64}",
            # a 40-char SHA-1 next to a credential word is still a hash
            "token rotation landed in 32a80a12f3b1c0e9d8a7b6c5d4e3f2a1b0c9d8e7",
            # a hash word on the line above labels a digest on its own line
            f"sha256 checksum:\n{HEX64}\n",
            f"Checksum (sha256):\n```\n{HEX64}\n```",
            f"commit_sha={HEX64}",
            f"sha256sum: {HEX64}",
            # a digest quoted mid-line in longer prose
            f"The build printed {HEX64} next to the artifact name, and the release notes "
            "list the same value for the tarball we published last week.",
        ],
    )
    def test_hashes_survive(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            # Review round 3: a token pasted as a prompt has no credential word.
            f"{HEX64}",
            f"use this {HEX64}",
            f"  {HEX64}  ",
            f"token\n{HEX64}",
            f"Here is what you asked for, keep it safe:\n\n{HEX64}\n\nThanks for the help "
            "with the deploy script earlier today, it worked first time.",
        ],
    )
    def test_pasted_hex_token(self, text: str) -> None:
        r = redact(text)
        assert HEX64 not in r.text
        assert r.kinds == {"hex_token": 1}


class TestReviewRound3:
    """Shapes the round-3 review found kept, and the false positives it found."""

    @pytest.mark.parametrize(
        "text",
        [
            "Email: test@x.ai, **Password:** Hunter2pass99",
            "**Password**: Hunter2pass99",
            "- **DB_PASSWORD:** Hunter2pass99",
        ],
    )
    def test_markdown_labelled_secret(self, text: str) -> None:
        r = redact(text)
        assert "Hunter2pass99" not in r.text
        assert r.kinds == {"secret_assignment": 1}

    @pytest.mark.parametrize(
        "text",
        ["**Password:** required", "**Token:** none", "**Password:** see below"],
    )
    def test_markdown_label_placeholders_survive(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            'os.environ["SLACK_SIGNING_SECRET"] = "14f7aa98cc2b0d9e1f"',
            'config["password"] = "Hunter2pass99"',
            "os.environ['DB_PASSWORD'] = 'Hunter2pass99'",
            'secrets["api_key"] = "Ab12Cd34Ef56Gh78Ij90"',
        ],
    )
    def test_subscript_assignment(self, text: str) -> None:
        r = redact(text)
        assert r.kinds == {"secret_assignment": 1}
        assert "[REDACTED:secret_assignment]" in r.text

    @pytest.mark.parametrize(
        "text",
        [
            'config["password"] = get_password()',
            'd["token"] = token_value',
            'os.environ["GITHUB_TOKEN"] = os.environ["GH_TOKEN"]',
        ],
    )
    def test_subscript_references_survive(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        "user",
        [
            "9cc70dec" * 5,  # 40-hex GitHub OAuth token
            "-RzF9FSGo0bYGU1wFSmy-w",  # URL-safe token
            "0123456789abcdef0123456789abcdef",  # Sentry DSN key
        ],
    )
    def test_url_token_only_userinfo(self, user: str) -> None:
        r = redact(f"git remote set-url origin https://{user}@github.com/o/r.git")
        assert user not in r.text
        assert r.text == (
            "git remote set-url origin https://[REDACTED:url_credentials]@github.com/o/r.git"
        )

    @pytest.mark.parametrize(
        "text",
        [
            "ssh://git@github.com/o/r.git",
            "https://alice@example.com/x",
            "https://deploy-bot-production@example.com/x",
            "https://john.smith.2024@example.com/x",
        ],
    )
    def test_url_user_names_survive(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        ("text", "kind"),
        [
            ("daytona key dtn_" + "9f2c41d7ab3e58c6" * 4, "daytona_key"),
            ("whsec_" + "AbCdEf0123456789AbCdEf0123456789", "stripe_webhook_secret"),
            ("GOCSPX-" + "AbCdEf0123456789AbCdEf01234", "google_oauth_secret"),
            (
                "st." + "0" * 8 + "-1111-2222-3333-" + "4" * 12 + "." + "a1" * 16 + "." + "b2" * 16,
                "infisical_token",
            ),
        ],
    )
    def test_stack_provider_tokens(self, text: str, kind: str) -> None:
        assert _kinds(text) == {kind: 1}

    @pytest.mark.parametrize(
        "text",
        [
            "git checkout -b feat/x && TOKEN_LIMIT=4096 uv run pytest tests/test_auth.py -k sess",
            "run git checkout -b fix-auth then set auth_mode=interactive and continue",
        ],
    )
    def test_branch_flag_is_not_a_cookie(self, text: str) -> None:
        assert redact_text(text) == text

    def test_unquoted_curl_cookie_ends_at_whitespace(self) -> None:
        r = redact("curl -b session=abcdef123456 https://x -H auth_mode=interactive")
        assert r.text == (
            "curl -b session=[REDACTED:session_cookie] https://x -H auth_mode=interactive"
        )


class TestMarkdownCredentials:
    """Review round 3: credentials an assistant reports in markdown."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "Email: test@x.ai, **Password:** Hunter2pass99",
                "Email: test@x.ai, **Password:** [REDACTED:secret_assignment]",
            ),
            ("**Password**: Hunter2pass99", "**Password**: [REDACTED:secret_assignment]"),
            ("__password__: Hunter2pass99", "__password__: [REDACTED:secret_assignment]"),
            ("- **API key:** 9f2c41d7ab3e58c6", "- **API key:** [REDACTED:secret_assignment]"),
            ("Password: **Hunter2pass99**", "Password: [REDACTED:secret_assignment]**"),
        ],
    )
    def test_emphasised_labels(self, text: str, expected: str) -> None:
        r = redact(text)
        assert r.text == expected
        assert r.hits == 1

    @pytest.mark.parametrize(
        ("text", "secret"),
        [
            ("| password | Hunter2pass99 |", "Hunter2pass99"),
            ("| **DB_PASSWORD** | `Sup3rS3cret99` | prod |", "Sup3rS3cret99"),
            (
                "| Email | Password | Role |\n|---|---|---|\n"
                "| `test@x.ai` | `example-pass-1` | admin |\n"
                "| `agent@x.ai` | `example-pass-2` | agent |",
                "example-pass-",
            ),
            (
                "| Name | API key |\n| :--- | ---: |\n| prod | 9f2c41d7ab3e58c6aa01 |",
                "9f2c41d7ab3e58c6aa01",
            ),
        ],
    )
    def test_table_cells(self, text: str, secret: str) -> None:
        r = redact(text)
        assert secret not in r.text, r.text
        assert set(r.kinds) == {"secret_table_cell"}

    def test_table_keeps_layout(self) -> None:
        text = "| Email | Password |\n|---|---|\n| `a@x.ai` | `Hunter2pass99` |"
        assert redact_text(text) == (
            "| Email | Password |\n|---|---|\n| `a@x.ai` | `[REDACTED:secret_table_cell]` |"
        )

    #: ``railway variables``: double-line box, ``│`` between columns, a rule
    #: after every row and long values wrapped onto a blank-name row.
    RAILWAY_VARIABLES = (
        "╔═══════════════════════ Variables for platform ═══════════════════════╗\n"
        "║ DATABASE_URL     │ postgresql://localhost:5432/railway                ║\n"
        "║──────────────────────────────────────────────────────────────────────║\n"
        "║ JWT_SECRET       │ QLg3zOuoBFPUn8RRAJcGg2mdCevu18Sh                   ║\n"
        "║──────────────────────────────────────────────────────────────────────║\n"
        "║ PORT             │ 3000                                               ║\n"
        "║──────────────────────────────────────────────────────────────────────║\n"
        "║ SIGNING_KEY      │ 9f2c41d7ab3e58c6aa01b0e11170d1de123097fe8d5b065c57 ║\n"
        "║                  │ 37Zq8                                              ║\n"
        "╚══════════════════════════════════════════════════════════════════════╝"
    )
    #: ``infisical secrets``: single-line box with a header row.
    INFISICAL_SECRETS = (
        "┌─────────────────┬──────────────────────────────────┬─────────────┐\n"
        "│ SECRET NAME     │ SECRET VALUE                     │ SECRET TYPE │\n"
        "├─────────────────┼──────────────────────────────────┼─────────────┤\n"
        "│ DB_PASSWORD     │ b0e11170d1de123097fe8d5b065c5737 │ shared      │\n"
        "│ SESSION_SALT    │ Ab12Cd34Ef56Gh78                 │ shared      │\n"
        "│ REDIS_HOST      │ redis.internal                   │ shared      │\n"
        "└─────────────────┴──────────────────────────────────┴─────────────┘"
    )

    @pytest.mark.parametrize(
        "text",
        [
            "║ JWT_SECRET │ QLg3zOuoBFPUn8RRAJcGg2mdCevu18Sh ║",
            "│ DB_PASSWORD │ b0e11170d1de123097fe8d5b065c5737 │",
            "┃ API_TOKEN ┃ Zx9Yw8Vu7Ts6Rq5P ┃",
        ],
    )
    def test_box_drawn_row(self, text: str) -> None:
        r = redact(text)
        assert set(r.kinds) == {"secret_table_cell"}, r.text
        assert r.text.split()[1] in {"JWT_SECRET", "DB_PASSWORD", "API_TOKEN"}

    def test_railway_variables(self) -> None:
        out = redact_text(self.RAILWAY_VARIABLES)
        for secret in ("QLg3zOuoBFPUn8RRAJcGg2mdCevu18Sh", "9f2c41d7ab3e", "37Zq8"):
            assert secret not in out, out
        # Names, the non-secret values and the box are kept.
        for kept in ("JWT_SECRET", "SIGNING_KEY", "3000", "postgresql://localhost", "╚═"):
            assert kept in out
        assert out.count("[REDACTED:secret_table_cell]") == 3

    def test_infisical_secrets(self) -> None:
        out = redact_text(self.INFISICAL_SECRETS)
        assert "b0e11170d1de" not in out, out
        # The SECRET VALUE column covers names that are not secret-shaped.
        assert "Ab12Cd34Ef56Gh78" not in out, out
        assert "redis.internal" in out
        assert "SECRET VALUE" in out and "SESSION_SALT" in out

    def test_psql_table_header_column(self) -> None:
        text = " name  | password\n-------+---------------\n admin | Hunter2pass99\n(1 row)"
        assert "Hunter2pass99" not in redact_text(text)

    def test_table_header_row_holding_a_secret_is_data(self) -> None:
        # A rule under every row makes each row look like a header; one that
        # holds a credential is data, and its name does not become a column.
        text = "║ API_TOKEN │ Zx9Yw8Vu7Ts6Rq5P ║\n║────────║\n║ BUILD_ID2 │ Run42abc ║"
        out = redact_text(text)
        assert "Zx9Yw8Vu7Ts6Rq5P" not in out
        assert "BUILD_ID2 │ Run42abc" in out

    @pytest.mark.parametrize(
        "text",
        [
            "| password | the user's password |",
            "| token | string |",
            "| Field | Type |\n|---|---|\n| password | str |\n| api_key | Optional[str] |",
            "| Password | Notes |\n|---|---|\n| required | min 12 chars |",
            "| max_tokens | 4096000 |",
            "| api key | see vault |",
            "| Email | Password |\n|---|---|\n| a@x.ai | <set in Infisical> |",
            "a | b | c with no table",
            "│ Field    │ Type   │\n├──────────┼────────┤\n│ password │ str    │",
            "║ PORT │ 3000 ║\n║──────║\n║ HOST │ example.internal ║",
        ],
    )
    def test_table_lookalikes_survive(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            "password: *** (hidden)",
            "**Note:** the password: is required",
            "x = a ** b",
        ],
    )
    def test_emphasis_lookalikes_survive(self, text: str) -> None:
        assert redact_text(text) == text


class TestSubscriptAssignments:
    """Review round 3: ``os.environ["X_SECRET"] = "…"`` and friends."""

    @pytest.mark.parametrize(
        "line",
        [
            'os.environ["SLACK_SIGNING_SECRET"] = "14f7aa9c3b2d5e6f"',
            'config["password"] = "Hunter2pass99"',
            "os.environ['DB_PASSWORD'] = 'Hunter2pass99'",
            "secrets['api_token'] = 'Zx9Lq2Wv8Rt5'",
            '\\"env\\": {\\"API_TOKEN\\"]: \\"x\\"}; settings["client_secret"]="abcDEF123456"',
        ],
    )
    def test_subscript_literals(self, line: str) -> None:
        r = redact(line)
        assert r.kinds == {"secret_assignment": 1}, r.text
        for secret in ("14f7aa9c", "Hunter2pass99", "Zx9Lq2Wv8Rt5", "abcDEF123456"):
            assert secret not in r.text

    @pytest.mark.parametrize(
        "line",
        [
            'password = os.environ["DB_PASSWORD"]',
            'os.environ["API_TOKEN"] = os.environ["OTHER_TOKEN"]',
            'config["password"] = get_password()',
            'token = config["token"]',
        ],
    )
    def test_subscript_references_survive(self, line: str) -> None:
        assert redact_text(line) == line


class TestUrlTokenUserinfo:
    """Review round 3: ``scheme://<token>@host`` with no password part."""

    @pytest.mark.parametrize(
        ("text", "secret"),
        [
            (
                "git remote set-url origin https://9cc70dec1b2a3c4d5e6f708192a3b4c5d66c1804"
                "@github.com/o/r",
                "9cc70dec",
            ),
            ("https://-RzF9FSGo0bYGU1wFSmy-w@github.com/o/r.git", "RzF9"),
            (f"SENTRY_DSN https://{HEX32}@o12345.ingest.sentry.io/1", HEX32),
        ],
    )
    def test_token_user_is_redacted(self, text: str, secret: str) -> None:
        r = redact(text)
        assert secret not in r.text
        assert r.kinds == {"url_credentials": 1}, r.text

    def test_host_and_path_stay(self) -> None:
        assert redact_text(f"https://{HEX32}@o1.ingest.sentry.io/1") == (
            "https://[REDACTED:url_credentials]@o1.ingest.sentry.io/1"
        )

    @pytest.mark.parametrize(
        "text",
        [
            "ssh://git@github.com/o/r",
            "https://alice@github.com/o/r",
            "https://john.smith2024dev@host.com/x",
            "https://alice%40example.com@host.com/x",
            "https://deploy-bot-production@host.com/x",
            "https://${GITHUB_TOKEN}@github.com/o/r",
            "https://github.com/someone@example.com",
        ],
    )
    def test_users_survive(self, text: str) -> None:
        assert redact_text(text) == text

    def test_provider_token_user_keeps_its_kind(self) -> None:
        r = redact(f"https://{GHP}@github.com/o/r")
        assert r.kinds == {"github_token": 1}


class TestStackProviderTokens:
    """Review round 3: token shapes this stack uses."""

    @pytest.mark.parametrize(
        ("secret", "kind"),
        [
            ("dtn_" + HEX64, "daytona_key"),
            ("whsec_" + "AbCdEf0123456789AbCdEf0123456789", "stripe_webhook_secret"),
            ("GOCSPX-" + "AbCdEf0123456789AbCdEf01234", "google_oauth_secret"),
            (
                "st." + "12345678-1234-1234-1234-123456789abc." + HEX32 + "." + HEX32,
                "infisical_token",
            ),
        ],
    )
    def test_provider_token_in_prose(self, secret: str, kind: str) -> None:
        r = redact(f"daytona key {secret} for this")
        assert secret not in r.text
        assert r.kinds == {kind: 1}, r.text

    def test_prefix_words_survive(self) -> None:
        text = "the dtn_ prefix, whsec_ secrets, GOCSPX- ids and st.dev hosts"
        assert redact_text(text) == text


class TestCollectionNames:
    """Review round 3: plural / collection secret names."""

    @pytest.mark.parametrize(
        "line",
        [
            "DB_CREDENTIALS=admin:Sup3rS3cretPw",
            'credentials: "Sup3rS3cretPw!x"',
            "API_KEYS=Abc123def456ghi789jkl",
            'GITHUB_TOKENS="Q2x9Zk3mP8vR"',
            'PASSWORDS="hunter2hunter2X9"',
            "service_secrets: s3cr3tValue99",
        ],
    )
    def test_plural_names(self, line: str) -> None:
        r = redact(line)
        assert r.kinds == {"secret_assignment": 1}, r.text
        for secret in ("Sup3rS3cret", "Abc123def", "Q2x9Zk3m", "hunter2", "s3cr3t"):
            assert secret not in r.text

    @pytest.mark.parametrize(
        "line",
        [
            "max_tokens: 1000000",
            "maxTokens: 128000",
            "num_tokens=12345678",
            "total_tokens: abc12345678",
            "max_output_tokens = 64000",
            '"cachedTokens": 1234567',
            "nextPageTokens: abcdef123456",
            "credentials: 'include'",
            'credentials: "same-origin"',
            "secrets: inherit",
            "passwords: [admin, guest]",
            "TOKENS=1000000",
        ],
    )
    def test_counts_and_settings_survive(self, line: str) -> None:
        assert redact_text(line) == line


class TestCookieFlagNeedsCurl:
    """Review round 3: ``git checkout -b`` is not curl's cookie flag."""

    @pytest.mark.parametrize(
        "text",
        [
            "git checkout -b feat/x && TOKEN_LIMIT=4096 uv run pytest tests/test_auth.py -k sess",
            "run git checkout -b fix-auth then set auth_mode=interactive and continue",
            "git checkout -b x && TOKEN_LIMIT=4096 make test",
            "curl https://x\ngit checkout -b x && session_id=abcdef123456 make",
        ],
    )
    def test_git_branch_flag_is_kept(self, text: str) -> None:
        assert redact_text(text) == text

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "curl -b session=abc123def456ghi https://x",
                "curl -b session=[REDACTED:session_cookie] https://x",
            ),
            (
                "curl https://x --cookie sid=abc123def456ghi -o out",
                "curl https://x --cookie sid=[REDACTED:session_cookie] -o out",
            ),
        ],
    )
    def test_unquoted_curl_cookie_stops_at_whitespace(self, text: str, expected: str) -> None:
        r = redact(text)
        assert r.text == expected
        assert r.kinds == {"session_cookie": 1}


class TestCookieFlagAcrossContinuations:
    """Review round 4: a curl split over backslash-continued lines is one command."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "curl https://app.example.com/api \\\n  -b 'sid=4f9a8c7d6e5f4a3b2c1d'",
                "curl https://app.example.com/api \\\n  -b 'sid=[REDACTED:session_cookie]'",
            ),
            (
                "curl https://app.example.com/api \\\n  --cookie 'sid=4f9a8c7d6e5f4a3b2c1d'",
                "curl https://app.example.com/api \\\n  --cookie 'sid=[REDACTED:session_cookie]'",
            ),
            (
                # Trailing blanks after the backslash, and a CRLF line end.
                "curl -sS https://x \\  \r\n  -H 'Accept: */*' \\\n  -b session=4f9a8c7d6e5f4a3b",
                "curl -sS https://x \\  \r\n  -H 'Accept: */*' \\\n  "
                "-b session=[REDACTED:session_cookie]",
            ),
            (
                # ``--cookie`` is a cookie with or without curl on the line.
                "http --session=x GET https://x --cookie 'sid=4f9a8c7d6e5f4a3b2c1d'",
                "http --session=x GET https://x --cookie 'sid=[REDACTED:session_cookie]'",
            ),
        ],
    )
    def test_continued_curl_cookie_is_redacted(self, text: str, expected: str) -> None:
        r = redact(text)
        assert r.text == expected
        assert r.kinds == {"session_cookie": 1}

    @pytest.mark.parametrize(
        "text",
        [
            "git checkout -b feature",
            "curl https://x\ngit checkout -b session=abcdef123456",
            # A continuation joins lines, it does not reach past a real break.
            "curl https://x \\\n  -o out.json\ngit checkout -b sid=abcdef123456",
        ],
    )
    def test_git_branch_flag_is_still_kept(self, text: str) -> None:
        assert redact_text(text) == text


class TestStandaloneHex:
    """Review round 3: a 64-hex token pasted on its own (the 2026-07-30 audit shape)."""

    @pytest.mark.parametrize(
        "text",
        [
            HEX64,
            f"use this {HEX64}",
            f"{HEX64}\n",
            f"token\n{HEX64}",
            f"here it is:\n\n`{HEX64}`\n\nthanks, now continue with the deploy as we discussed",
            f"Rotated.\n- {HEX64}\nUse it for the preview environment from now on please",
        ],
    )
    def test_lone_hex_is_redacted(self, text: str) -> None:
        r = redact(text)
        assert HEX64 not in r.text
        assert r.kinds == {"hex_token": 1}, r.text

    @pytest.mark.parametrize(
        "text",
        [
            f"sha256: {HEX64}",
            f"{HEX64}  dist/app.tar.gz",
            f"SHA256 checksum:\n{HEX64}",
            f"{HEX64} is the commit",
            "The release artifact built from main yesterday has the value "
            f"{HEX64} which matches what the upstream mirror published.",
        ],
    )
    def test_digests_survive(self, text: str) -> None:
        assert redact_text(text) == text


class TestLinearTime:
    """Review round 2: pathological inputs must not stall the shared worker."""

    @pytest.mark.parametrize(
        "text",
        [
            "-" * 20000,
            "a--b" * 5000,
            ",".join(f"http://h{i}:8080/a" for i in range(3000)),
            "http://u:" * 5000,
            "-----BEGIN RSA PRIVATE KEY-----\n" * 3000,
            "eyJ-" * 20000,
            "sk-" * 20000,
            'token="' * 20000,
            "a-" * 50000,
            "--" + "a-" * 50000,
            "Authorization: " * 20000,
            "Cookie: " + "a=b;" * 50000,
            "password: a(" * 20000,
            '\\"password\\":\\"' * 20000,
            # round 3: a call / subscript value with a long run of closers
            "token: f[" + "]" * 20000 + "!",
            "token=f(" + ")" * 20000 + "a",
            "curl -b x " * 5000,
            "-b a=b " * 5000,
            "curl \\\n -b a=b " * 5000,
            "\\" + " " * 60 + "\n" * 2 + "curl -b " * 5000,
            f"use {HEX64} " * 2000,
            "| password | x |\n" * 5000,
            "| a |\n" + " " * 20000 + "x",
            "| a |\n|" + "-" * 10000 + " " * 10000 + "x",
            "https://" + "a1" * 10000 + "@h",
            "**password:** " * 10000,
            "curl " + "-b '" * 20000,
            "use " + "a" * 64 + " " + ("b" * 64 + " ") * 2000,
        ],
        ids=lambda t: repr(t[:12]),
    )
    def test_pathological_input_is_linear(self, text: str) -> None:
        """Doubling the input at most about doubles the time.

        A ratio, not a wall-clock bound, so a slow runner cannot fail it; a
        quadratic pattern quadruples. Each size is timed best-of-three.
        """
        small = min(_timed(text) for _ in range(3))
        large = min(_timed(text * 2) for _ in range(3))
        assert large < max(3 * small, 0.05), (small, large)


def _timed(text: str) -> float:
    started = time.perf_counter()
    redact(text)
    return time.perf_counter() - started


class TestVersion:
    def test_fingerprint_is_pinned_to_the_version(self) -> None:
        """Changed what is redacted? Bump REDACTION_VERSION and re-pin the fingerprint.

        The fingerprint hashes this module's code (patterns, thresholds and
        decision functions; not docstrings or comments). The version is part
        of the session-text rule version, so the bump re-projects every
        stored session with the new rules.
        """
        assert (REDACTION_VERSION, pattern_fingerprint()) == ("13", "6db30ab4ef0cf252")
