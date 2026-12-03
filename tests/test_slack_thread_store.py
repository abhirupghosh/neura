"""Tests for neura.slack.thread_store — in-memory Slack thread persistence."""

from __future__ import annotations

import time

import pytest

from neura.slack.thread_store import (
    _channel_threads,
    _email_aliases,
    _slack_threads,
    configure_user_map,
    get_thread,
    list_channels,
    list_threads,
    record_interaction,
    resolve_email,
)


@pytest.fixture(autouse=True)
def _clear_store():
    """Reset module-level state before every test."""
    _slack_threads.clear()
    _channel_threads.clear()
    _email_aliases.clear()
    configure_user_map({})


# ---------------------------------------------------------------------------
# TestRecordInteraction
# ---------------------------------------------------------------------------


class TestRecordInteraction:
    def test_creates_new_thread(self):
        thread = record_interaction(
            thread_ts="1700000000.000001",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="Hello Neura",
            neura_response="Hi there!",
        )

        assert thread.thread_ts == "1700000000.000001"
        assert thread.channel_id == "C001"
        assert thread.channel_name == "general"
        assert thread.slack_user_id == "U001"
        assert thread.user_text == "Hello Neura"
        assert thread.neura_response == "Hi there!"
        assert thread.success is True
        assert thread.message_count == 2
        assert len(thread.messages) == 2
        assert thread.messages[0].sender == "user"
        assert thread.messages[0].content == "Hello Neura"
        assert thread.messages[1].sender == "neura"
        assert thread.messages[1].content == "Hi there!"

    def test_appends_to_existing_thread(self):
        record_interaction(
            thread_ts="1700000000.000001",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="Hello",
            neura_response="Hi",
        )
        thread = record_interaction(
            thread_ts="1700000000.000001",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="Follow-up",
            neura_response="Sure thing",
        )

        assert thread.message_count == 4
        assert len(thread.messages) == 4
        assert thread.messages[2].sender == "user"
        assert thread.messages[2].content == "Follow-up"
        assert thread.messages[3].sender == "neura"
        assert thread.messages[3].content == "Sure thing"
        # last_activity should be updated
        assert thread.last_activity >= thread.created_at

    def test_failed_interaction(self):
        thread = record_interaction(
            thread_ts="1700000000.000002",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="Do something",
            neura_response="Something went wrong",
            success=False,
        )

        assert thread.success is False
        neura_msg = thread.messages[1]
        assert neura_msg.content == "[Error] Something went wrong"

    def test_user_email_resolved(self):
        configure_user_map({"U123": "abhirup.ghosh@abhirupghosh.com"})
        thread = record_interaction(
            thread_ts="1700000000.000003",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U123",
            user_text="Hi",
            neura_response="Hello",
        )

        assert thread.neura_user_email == "abhirup.ghosh@abhirupghosh.com"
        assert thread.messages[0].neura_user_email == "abhirup.ghosh@abhirupghosh.com"

    def test_user_email_unresolved(self):
        thread = record_interaction(
            thread_ts="1700000000.000004",
            channel_id="C001",
            channel_name="general",
            slack_user_id="UUNKNOWN",
            user_text="Hi",
            neura_response="Hello",
        )

        assert thread.neura_user_email is None
        assert thread.messages[0].neura_user_email is None


# ---------------------------------------------------------------------------
# TestListThreads
# ---------------------------------------------------------------------------


class TestListThreads:
    def test_empty_store(self):
        assert list_threads() == []

    def test_sorted_by_last_activity(self):
        record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="first",
            neura_response="r1",
        )
        # Tiny sleep to guarantee distinct ISO timestamps
        time.sleep(0.01)
        record_interaction(
            thread_ts="ts2",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="second",
            neura_response="r2",
        )
        time.sleep(0.01)
        record_interaction(
            thread_ts="ts3",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="third",
            neura_response="r3",
        )

        threads = list_threads()
        assert len(threads) == 3
        # Newest first
        assert threads[0].thread_ts == "ts3"
        assert threads[1].thread_ts == "ts2"
        assert threads[2].thread_ts == "ts1"

    def test_filter_by_channel(self):
        record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="a",
            neura_response="b",
        )
        record_interaction(
            thread_ts="ts2",
            channel_id="C002",
            channel_name="random",
            slack_user_id="U001",
            user_text="c",
            neura_response="d",
        )

        result = list_threads(channel_id="C001")
        assert len(result) == 1
        assert result[0].channel_id == "C001"

    def test_no_filter_returns_all(self):
        record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="a",
            neura_response="b",
        )
        record_interaction(
            thread_ts="ts2",
            channel_id="C002",
            channel_name="random",
            slack_user_id="U001",
            user_text="c",
            neura_response="d",
        )

        result = list_threads()
        assert len(result) == 2


# ---------------------------------------------------------------------------
# TestGetThread
# ---------------------------------------------------------------------------


class TestGetThread:
    def test_existing_thread(self):
        record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="hi",
            neura_response="hello",
        )

        thread = get_thread("ts1")
        assert thread is not None
        assert thread.thread_ts == "ts1"
        assert len(thread.messages) == 2

    def test_missing_thread(self):
        assert get_thread("nonexistent") is None


# ---------------------------------------------------------------------------
# TestListChannels
# ---------------------------------------------------------------------------


class TestListChannels:
    def test_empty_store(self):
        assert list_channels() == []

    def test_aggregates_channels(self):
        record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="a",
            neura_response="b",
        )
        record_interaction(
            thread_ts="ts2",
            channel_id="C002",
            channel_name="random",
            slack_user_id="U001",
            user_text="c",
            neura_response="d",
        )

        summaries = list_channels()
        assert len(summaries) == 2
        by_id = {s.channel_id: s for s in summaries}
        assert by_id["C001"].channel_name == "general"
        assert by_id["C001"].thread_count == 1
        assert by_id["C002"].channel_name == "random"
        assert by_id["C002"].thread_count == 1

    def test_single_channel_multiple_threads(self):
        record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="a",
            neura_response="b",
        )
        record_interaction(
            thread_ts="ts2",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="c",
            neura_response="d",
        )

        summaries = list_channels()
        assert len(summaries) == 1
        assert summaries[0].thread_count == 2


# ---------------------------------------------------------------------------
# TestConfigureUserMap
# ---------------------------------------------------------------------------


class TestConfigureUserMap:
    def test_sets_global_map(self):
        configure_user_map({"U999": "test@abhirupghosh.com"})
        thread = record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U999",
            user_text="hi",
            neura_response="hello",
        )

        assert thread.neura_user_email == "test@abhirupghosh.com"

    def test_empty_map(self):
        configure_user_map({})
        thread = record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U001",
            user_text="hi",
            neura_response="hello",
        )

        assert thread.neura_user_email is None

    def test_list_value_uses_canonical_email(self):
        configure_user_map(
            {
                "U123": ["i-abhirup.ghosh@abhirupghosh.com", "abhirup.ghosh@abhirupghosh.com"],
            }
        )
        thread = record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U123",
            user_text="hi",
            neura_response="hello",
        )

        assert thread.neura_user_email == "i-abhirup.ghosh@abhirupghosh.com"

    def test_list_value_registers_aliases(self):
        configure_user_map(
            {
                "U123": ["i-abhirup.ghosh@abhirupghosh.com", "abhirup.ghosh@abhirupghosh.com"],
            }
        )

        assert resolve_email("abhirup.ghosh@abhirupghosh.com") == "i-abhirup.ghosh@abhirupghosh.com"
        assert (
            resolve_email("i-abhirup.ghosh@abhirupghosh.com") == "i-abhirup.ghosh@abhirupghosh.com"
        )
        assert resolve_email("unknown@example.com") == "unknown@example.com"

    def test_empty_list_value_skipped(self):
        configure_user_map({"U123": []})
        thread = record_interaction(
            thread_ts="ts1",
            channel_id="C001",
            channel_name="general",
            slack_user_id="U123",
            user_text="hi",
            neura_response="hello",
        )

        assert thread.neura_user_email is None

    def test_multiple_aliases(self):
        configure_user_map(
            {
                "U123": ["canonical@co.com", "alias1@co.com", "alias2@co.com"],
            }
        )

        assert resolve_email("alias1@co.com") == "canonical@co.com"
        assert resolve_email("alias2@co.com") == "canonical@co.com"
        assert resolve_email("canonical@co.com") == "canonical@co.com"
