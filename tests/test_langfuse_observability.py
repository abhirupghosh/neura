"""Tests for Langfuse observability helpers."""

from __future__ import annotations

from neura.config import Settings
from neura.observability import langfuse
from neura.observability.langfuse import (
    REDACTION_PLACEHOLDER,
    feedback_score_id,
    feedback_value_to_langfuse_boolean,
    feedback_value_to_score,
    get_langfuse_client,
    redact_secrets,
    start_langfuse_observation,
    submit_langfuse_user_thumbs_score,
    update_langfuse_observation,
    with_neura_langfuse_metadata,
)


def test_redact_secrets_masks_secret_keys() -> None:
    payload = {
        "messages": [{"role": "user", "content": "Please summarize this production chat."}],
        "metadata": {
            "openrouter_api_key": "sk-or-secret-value",
            "nested": {"SLACK_BOT_TOKEN": "xoxb-secret-token"},
        },
    }

    redacted = redact_secrets(payload)

    assert redacted["messages"][0]["content"] == "Please summarize this production chat."
    assert redacted["metadata"]["openrouter_api_key"] == REDACTION_PLACEHOLDER
    assert redacted["metadata"]["nested"]["SLACK_BOT_TOKEN"] == REDACTION_PLACEHOLDER


def test_redact_secrets_masks_token_strings_inside_text() -> None:
    redacted = redact_secrets(
        {
            "headers": {"Authorization": "Bearer super-secret-token-value"},
            "debug": "calling with Bearer abcdefghijklmnopqrstuvwxyz",
            "prompt": "Tokenization is not a credential.",
        }
    )

    assert redacted["headers"]["Authorization"] == REDACTION_PLACEHOLDER
    assert redacted["debug"] == f"calling with {REDACTION_PLACEHOLDER}"
    assert redacted["prompt"] == "Tokenization is not a credential."


def test_redact_secrets_preserves_regular_lists_and_scalars() -> None:
    payload = [
        {"role": "assistant", "content": "Full response text should remain visible."},
        123,
        None,
        True,
    ]

    assert redact_secrets(payload) == payload


def test_redact_secrets_preserves_observability_fields() -> None:
    payload = {
        "session_id": "conversation-123",
        "trace_id": "0123456789abcdef0123456789abcdef",
        "usage_details": {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30},
    }

    assert redact_secrets(payload) == payload


def test_get_langfuse_client_returns_none_when_unconfigured() -> None:
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test-secret",
        LANGFUSE_PUBLIC_KEY="",
        LANGFUSE_SECRET_KEY="",
        LANGFUSE_HOST="",
        LANGFUSE_BASE_URL="",
    )

    assert get_langfuse_client(settings) is None


def test_feedback_value_mappings() -> None:
    assert feedback_value_to_score("thumbs_up") == 1
    assert feedback_value_to_score("thumbs_down") == -1
    assert feedback_value_to_langfuse_boolean("thumbs_up") == 1
    assert feedback_value_to_langfuse_boolean("thumbs_down") == 0
    assert (
        feedback_score_id(source="neura-chat", message_id=12, user_key="u1")
        == "neura:neura-chat:12:u1"
    )


def test_with_neura_langfuse_metadata_adds_filtering_fields() -> None:
    metadata = with_neura_langfuse_metadata(
        {"source": "chat", "langfuse_tags": ["workflow:web-chat"]}
    )

    assert metadata["source"] == "chat"
    assert metadata["application"] == "neura"
    assert metadata["neura_app"] == "neura"
    assert metadata["langfuse_project"] == "neura"
    assert metadata["langfuse_tags"] == [
        "app:neura",
        "project:neura",
        "workflow:web-chat",
    ]


def test_start_and_update_langfuse_observation_apply_neura_metadata() -> None:
    class FakeObservation:
        def __init__(self) -> None:
            self.updates: list[dict] = []

        def update(self, **kwargs) -> None:
            self.updates.append(kwargs)

    class FakeOwner:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.observation = FakeObservation()

        def start_observation(self, **kwargs) -> FakeObservation:
            self.calls.append(kwargs)
            return self.observation

    owner = FakeOwner()

    observation = start_langfuse_observation(
        owner,
        name="neura.test",
        metadata={"source": "unit-test"},
    )
    update_langfuse_observation(observation, metadata={"stage": "complete"})

    assert owner.calls[0]["metadata"]["application"] == "neura"
    assert owner.calls[0]["metadata"]["source"] == "unit-test"
    assert owner.calls[0]["metadata"]["langfuse_tags"] == ["app:neura", "project:neura"]
    assert owner.observation.updates[0]["metadata"]["application"] == "neura"
    assert owner.observation.updates[0]["metadata"]["stage"] == "complete"


def test_submit_langfuse_user_thumbs_score(monkeypatch) -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.flushed = False

        def create_score(self, **kwargs) -> None:
            self.calls.append(kwargs)

        def flush(self) -> None:
            self.flushed = True

    client = FakeClient()
    monkeypatch.setattr(langfuse, "get_langfuse_client", lambda settings=None: client)

    submitted = submit_langfuse_user_thumbs_score(
        trace_id="trace-1",
        observation_id="obs-1",
        value="thumbs_down",
        score_id="score-1",
        metadata={"source": "neura_chat"},
    )

    assert submitted is True
    assert client.calls == [
        {
            "name": "user-thumbs",
            "value": 0,
            "trace_id": "trace-1",
            "observation_id": "obs-1",
            "score_id": "score-1",
            "data_type": "BOOLEAN",
            "comment": None,
            "metadata": {
                "source": "neura_chat",
                "application": "neura",
                "neura_app": "neura",
                "langfuse_project": "neura",
                "langfuse_tags": ["app:neura", "project:neura"],
            },
        }
    ]
    assert client.flushed is True
