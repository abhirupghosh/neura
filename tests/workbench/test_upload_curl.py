"""Unit tests for large-evidence curl recipes. No Postgres required."""

from __future__ import annotations

from neura.workbench.upload_curl import (
    DEFAULT_API_ORIGIN,
    TOKEN_FILE,
    http_upload_curl_command,
    large_upload_next_steps,
    presign_curl_command,
    token_persist_hint,
)


def test_presign_curl_puts_file_last_and_quotes_url() -> None:
    cmd = presign_curl_command(
        "https://r2.test/put/evidence/abc?ttl=600&token=a+b",
        {"Content-Type": "image/png", "Content-Length": "24"},
    )
    assert cmd.startswith("curl -sS -f --globoff -X PUT ")
    assert "'https://r2.test/put/evidence/abc?ttl=600&token=a+b'" in cmd
    assert "-H 'Content-Type: image/png'" in cmd
    assert "-H 'Content-Length: 24'" in cmd
    assert '--upload-file "${EVIDENCE_FILE}"' in cmd
    assert cmd.index("--upload-file") > cmd.index("Content-Length")
    assert "Bearer" not in cmd
    assert "NEURA_API_TOKEN" not in cmd


def test_http_curl_reads_token_from_file_and_never_inlines_it() -> None:
    cmd = http_upload_curl_command(
        kind="screenshot",
        filename="shot.png",
        content_type="image/png",
        repo="abhirupghosh/neura",
        pr_number=345,
        title="After compress",
    )
    assert f"${{NEURA_API_ORIGIN:-{DEFAULT_API_ORIGIN}}}/api/evidence/" in cmd
    assert "Authorization: Bearer $NEURA_UPLOAD_TOKEN" in cmd
    assert "${NEURA_API_TOKEN:-${NEURA_BEARER:-}}" in cmd
    assert "$HOME/.config/neura/api-token" in cmd
    assert "--form-string kind=screenshot" in cmd
    assert "--form-string repo=abhirupghosh/neura" in cmd
    assert "--form-string pr_number=345" in cmd
    assert r'"file=@\"${NEURA_UPLOAD_FILE}\""' in cmd
    assert "sk-" not in cmd


def test_token_persist_hint_has_no_secret() -> None:
    hint = token_persist_hint()
    assert hint["token_file"] == TOKEN_FILE
    assert hint["token_file_mode"] == "0600"
    assert "$NEURA_API_TOKEN" in hint["save_command"]
    assert "<" not in hint["save_command"] or "$NEURA_API_TOKEN" in hint["save_command"]


def test_next_steps_name_the_complete_tool() -> None:
    text = large_upload_next_steps(evidence_id="11111111-1111-1111-1111-111111111111")
    assert "complete_evidence_upload" in text
    assert "11111111-1111-1111-1111-111111111111" in text
    assert TOKEN_FILE in text
