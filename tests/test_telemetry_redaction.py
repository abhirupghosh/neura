"""Unit tests for :mod:`neura.telemetry.redaction` (L1 session text, S1).

Fake credentials below are assembled from pieces so this file does not
itself trip secret scanners; each is shaped exactly like the real thing.
"""

from __future__ import annotations

import base64
import random
import secrets
import string

import pytest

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
            "abhirupghosh/neura/pull/374/files",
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


class TestVersion:
    def test_fingerprint_is_pinned_to_the_version(self) -> None:
        """Changed a pattern? Bump REDACTION_VERSION and re-pin the fingerprint.

        The version is part of the session-text rule version, so the bump
        re-projects every stored session with the new rules.
        """
        assert (REDACTION_VERSION, pattern_fingerprint()) == ("2", "9582c40069fbe5be")
