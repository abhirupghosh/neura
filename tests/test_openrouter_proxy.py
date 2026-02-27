"""Tests for OpenRouterProxy helper functions.

Covers:
- _flatten_content_block(): tool_result content array -> string conversion
- _sanitize_messages(): full message rewriting for OpenRouter compatibility
- OpenRouterProxy._is_streaming_response(): SSE/chunked detection
"""

from __future__ import annotations

import copy
from unittest.mock import MagicMock

from neura.agents.openrouter_proxy import (
    OpenRouterProxy,
    _flatten_content_block,
    _sanitize_messages,
)

# ---------------------------------------------------------------------------
# _flatten_content_block
# ---------------------------------------------------------------------------


class TestFlattenContentBlock:
    """Unit tests for _flatten_content_block()."""

    def test_non_tool_result_returned_unchanged(self) -> None:
        block = {"type": "text", "text": "hello"}
        result = _flatten_content_block(block)
        assert result == block

    def test_tool_result_with_string_content_unchanged(self) -> None:
        block = {"type": "tool_result", "tool_use_id": "x", "content": "plain string"}
        result = _flatten_content_block(block)
        assert result is not None
        assert result["content"] == "plain string"

    def test_tool_result_with_text_blocks(self) -> None:
        block = {
            "type": "tool_result",
            "tool_use_id": "x",
            "content": [
                {"type": "text", "text": "line1"},
                {"type": "text", "text": "line2"},
            ],
        }
        result = _flatten_content_block(block)
        assert result is not None
        assert result["content"] == "line1\nline2"

    def test_tool_result_with_string_items(self) -> None:
        block = {
            "type": "tool_result",
            "tool_use_id": "x",
            "content": ["raw string"],
        }
        result = _flatten_content_block(block)
        assert result is not None
        assert result["content"] == "raw string"

    def test_tool_result_with_mixed_content(self) -> None:
        block = {
            "type": "tool_result",
            "tool_use_id": "x",
            "content": [
                {"type": "text", "text": "text part"},
                "string part",
                {"type": "image", "source": "data:..."},
            ],
        }
        result = _flatten_content_block(block)
        assert result is not None
        parts = result["content"].split("\n")
        assert parts[0] == "text part"
        assert parts[1] == "string part"
        # Non-text dict blocks are JSON-serialized
        assert '"type": "image"' in parts[2]

    def test_tool_result_with_empty_content_list(self) -> None:
        block = {
            "type": "tool_result",
            "tool_use_id": "x",
            "content": [],
        }
        result = _flatten_content_block(block)
        assert result is not None
        assert result["content"] == ""

    def test_tool_result_with_missing_content(self) -> None:
        block = {"type": "tool_result", "tool_use_id": "x"}
        result = _flatten_content_block(block)
        assert result is not None
        # No content key -> returned unchanged
        assert "content" not in result or result.get("content") is None

    def test_preserves_other_keys(self) -> None:
        block = {
            "type": "tool_result",
            "tool_use_id": "abc123",
            "content": [{"type": "text", "text": "ok"}],
        }
        result = _flatten_content_block(block)
        assert result is not None
        assert result["tool_use_id"] == "abc123"


# ---------------------------------------------------------------------------
# _sanitize_messages
# ---------------------------------------------------------------------------


class TestSanitizeMessages:
    """Unit tests for _sanitize_messages()."""

    def test_plain_text_messages_unchanged(self) -> None:
        messages = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi there"},
        ]
        original = copy.deepcopy(messages)
        result = _sanitize_messages(messages)
        assert result == original

    def test_tool_result_in_user_message_flattened(self) -> None:
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "x",
                        "content": [{"type": "text", "text": "result data"}],
                    }
                ],
            }
        ]
        result = _sanitize_messages(messages)
        tool_block = result[0]["content"][0]
        assert tool_block["content"] == "result data"

    def test_redacted_thinking_blocks_removed(self) -> None:
        messages = [
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "visible"},
                    {"type": "redacted_thinking", "data": "secret"},
                    {"type": "text", "text": "also visible"},
                ],
            }
        ]
        result = _sanitize_messages(messages)
        content = result[0]["content"]
        assert len(content) == 2
        assert all(b.get("type") != "redacted_thinking" for b in content)
        assert content[0]["text"] == "visible"
        assert content[1]["text"] == "also visible"

    def test_mixed_tool_result_and_redacted_thinking(self) -> None:
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": [{"type": "text", "text": "output"}],
                    },
                    {"type": "redacted_thinking", "data": "hidden"},
                    {"type": "text", "text": "user text"},
                ],
            }
        ]
        result = _sanitize_messages(messages)
        content = result[0]["content"]
        # redacted_thinking should be removed
        assert len(content) == 2
        # tool_result content should be flattened
        assert content[0]["content"] == "output"
        assert content[1]["text"] == "user text"

    def test_empty_messages_list(self) -> None:
        assert _sanitize_messages([]) == []

    def test_message_with_empty_content_list(self) -> None:
        messages = [{"role": "user", "content": []}]
        result = _sanitize_messages(messages)
        assert result[0]["content"] == []

    def test_non_dict_blocks_preserved(self) -> None:
        """Non-dict items in content arrays should be kept as-is."""
        messages = [{"role": "user", "content": ["just a string"]}]
        result = _sanitize_messages(messages)
        assert result[0]["content"] == ["just a string"]

    def test_multiple_messages_processed(self) -> None:
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "a",
                        "content": [{"type": "text", "text": "r1"}],
                    }
                ],
            },
            {"role": "assistant", "content": "plain"},
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "b",
                        "content": [{"type": "text", "text": "r2"}],
                    }
                ],
            },
        ]
        result = _sanitize_messages(messages)
        assert result[0]["content"][0]["content"] == "r1"
        assert result[1]["content"] == "plain"
        assert result[2]["content"][0]["content"] == "r2"


# ---------------------------------------------------------------------------
# _is_streaming_response
# ---------------------------------------------------------------------------


class TestIsStreamingResponse:
    """Unit tests for OpenRouterProxy._is_streaming_response()."""

    def _make_resp(self, content_type: str = "", transfer_encoding: str = "") -> MagicMock:
        resp = MagicMock()
        resp.headers = {}
        if content_type:
            resp.headers["Content-Type"] = content_type
        if transfer_encoding:
            resp.headers["Transfer-Encoding"] = transfer_encoding
        return resp

    def test_sse_content_type(self) -> None:
        resp = self._make_resp(content_type="text/event-stream")
        assert OpenRouterProxy._is_streaming_response(resp) is True

    def test_sse_with_charset(self) -> None:
        resp = self._make_resp(content_type="text/event-stream; charset=utf-8")
        assert OpenRouterProxy._is_streaming_response(resp) is True

    def test_chunked_non_json(self) -> None:
        resp = self._make_resp(content_type="text/plain", transfer_encoding="chunked")
        assert OpenRouterProxy._is_streaming_response(resp) is True

    def test_chunked_json_not_streaming(self) -> None:
        resp = self._make_resp(content_type="application/json", transfer_encoding="chunked")
        assert OpenRouterProxy._is_streaming_response(resp) is False

    def test_plain_json_not_streaming(self) -> None:
        resp = self._make_resp(content_type="application/json")
        assert OpenRouterProxy._is_streaming_response(resp) is False

    def test_no_headers_not_streaming(self) -> None:
        resp = self._make_resp()
        assert OpenRouterProxy._is_streaming_response(resp) is False
