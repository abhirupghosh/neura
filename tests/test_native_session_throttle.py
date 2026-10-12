"""The native-session CLI rides out API rate limiting with a fake clock.

Production 2026-10-11: the CLI retried a 429 twice (1 s, 2 s) and gave up long before a
60 s limiter window cleared, so about 40% of backfilled sessions reported upload_failed.
Synthetic transport only: no network, object store or provider state.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from neura.sessions import cli
from neura.sessions import client as client_module
from neura.sessions.client import SessionClient, SessionClientError
from neura.sessions.publication import NativePublisher, UploadFailedNotice

BASE = "https://api.neura.abhirupghosh.com/api/employee/sessions"
EMPTY_PAGE = {"sessions": [], "next_cursor": None}


class FakeClock:
    """Stands in for the ``time`` module: ``sleep`` only advances ``monotonic``."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(client_module, "time", fake)
    monkeypatch.setenv("NEURA_API_TOKEN", "synthetic-personal-token")
    return fake


@pytest.fixture
def jitter(monkeypatch: pytest.MonkeyPatch) -> list[tuple[float, float]]:
    """Deterministic jitter: always the top of the requested range."""
    calls: list[tuple[float, float]] = []

    def uniform(low: float, high: float) -> float:
        calls.append((low, high))
        return high

    monkeypatch.setattr(client_module, "random", SimpleNamespace(uniform=uniform))
    return calls


def limited(
    retry_after: str | None = None, detail: object = None, status: int = 429
) -> httpx.Response:
    headers = {"Neura-Session-Wire": "2"}
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    body = {"detail": {"code": "rate_limited", "message": "Rate limit exceeded"}}
    return httpx.Response(status, headers=headers, json=body if detail is None else detail)


def ok(payload: object = EMPTY_PAGE) -> httpx.Response:
    return httpx.Response(200, headers={"Neura-Session-Wire": "2"}, json=payload)


def api(handler: Callable[[httpx.Request], httpx.Response]) -> SessionClient:
    return SessionClient(transport=httpx.MockTransport(handler))


def scripted(responses: list[httpx.Response], seen: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        return responses.pop(0) if len(responses) > 1 else responses[0]

    return handler


def test_retry_after_is_honored_with_jitter_then_the_call_succeeds(clock, jitter) -> None:
    seen: list[str] = []
    responses = [limited("7"), limited("0"), limited("12"), ok()]
    with api(scripted(responses, seen)) as client:
        assert client.list_sessions() == EMPTY_PAGE
    # Retry-After (at least 1 s) plus up to 1 s of jitter; "0" still waits the floor.
    assert clock.sleeps == [8.0, 2.0, 13.0]
    assert jitter == [(0.0, 1.0)] * 3
    assert len(seen) == 4


def test_retry_after_is_capped_at_sixty_seconds(clock, jitter) -> None:
    responses = [limited("3600"), ok()]
    with api(scripted(responses, [])) as client:
        client.list_sessions()
    assert clock.sleeps == [60.0]


@pytest.mark.parametrize("header", [None, "Wed, 21 Oct 2026 07:28:00 GMT", "-5", "1.5", "soon"])
def test_without_a_usable_retry_after_backoff_is_exponential_with_jitter(
    clock, jitter, header
) -> None:
    seen: list[str] = []
    with api(scripted([limited(header)], seen)) as client, pytest.raises(SessionClientError) as e:
        client.list_sessions()
    # Equal jitter (top of range): 2, 4, 8, 16, 32, 60, ... capped at 60 s per wait.
    assert clock.sleeps == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0]
    assert jitter[:3] == [(0.0, 1.0), (0.0, 2.0), (0.0, 4.0)]
    # The next 60 s wait would pass the 180 s call budget: give up, marked spent.
    assert sum(clock.sleeps) == 122.0
    assert (e.value.code, e.value.server_code) == ("retryable_request", "rate_limited")
    assert e.value.rate_limited and e.value.throttle_exhausted
    assert not e.value.retry_in_session
    assert len(seen) == 7


def test_a_call_survives_more_than_two_minutes_of_throttling(clock, jitter) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return limited("30") if clock.now < 150 else ok()

    with api(handler) as client:
        assert client.list_sessions() == EMPTY_PAGE
    assert clock.now >= 150 and sum(clock.sleeps) <= client_module.THROTTLE_CALL_BUDGET_SECONDS


def test_each_wait_and_each_call_is_bounded(clock, jitter) -> None:
    with api(scripted([limited("59")], [])) as client, pytest.raises(SessionClientError):
        client.list_sessions()
    assert max(clock.sleeps) <= client_module.THROTTLE_MAX_WAIT_SECONDS
    assert sum(clock.sleeps) <= client_module.THROTTLE_CALL_BUDGET_SECONDS
    assert clock.sleeps == [60.0, 60.0, 60.0]  # 59 + 1 s jitter, three fit in 180 s


def test_an_upload_or_pull_shares_one_operation_budget(clock, jitter) -> None:
    with api(scripted([limited("59")], [])) as client:
        with client._throttle_operation():
            for _ in range(3):
                with pytest.raises(SessionClientError):
                    client.list_sessions()
            assert sum(clock.sleeps) == 540.0
            with pytest.raises(SessionClientError) as caught:
                client.list_sessions()
            assert caught.value.throttle_exhausted
            # 540 + 60 = 600 fits; one more wait would pass the 600 s operation budget.
            assert sum(clock.sleeps) == client_module.THROTTLE_OPERATION_BUDGET_SECONDS
        assert client._operation_budget is None
        # Outside an operation, a call has only its own budget again.
        with pytest.raises(SessionClientError):
            client.list_sessions()
        assert sum(clock.sleeps) == 780.0


def test_upload_quota_429_is_never_retried(clock, jitter) -> None:
    seen: list[str] = []
    quota = limited(
        "30",
        detail={"detail": {"code": "upload_quota_exceeded", "message": "Too many uploads."}},
    )
    with api(scripted([quota], seen)) as client, pytest.raises(SessionClientError) as caught:
        client._request("POST", "/api/employee/sessions/v2/uploads", body={})
    assert (caught.value.code, caught.value.server_code) == (
        "retryable_request",
        "upload_quota_exceeded",
    )
    assert not caught.value.rate_limited and not caught.value.retry_in_session
    assert clock.sleeps == [] and len(seen) == 1


def test_shared_limiter_429_without_a_code_is_still_ridden_out(clock, jitter) -> None:
    responses = [limited("5", detail={"detail": "Rate limit exceeded"}), ok()]
    with api(scripted(responses, [])) as client:
        client.list_sessions()
    assert clock.sleeps == [6.0]


def test_server_errors_keep_the_short_transient_policy(clock, jitter) -> None:
    seen: list[str] = []
    unavailable = httpx.Response(503, json={"detail": {"code": "object_storage_unavailable"}})
    with api(scripted([unavailable], seen)) as client, pytest.raises(SessionClientError) as e:
        client.list_sessions()
    assert clock.sleeps == [] and len(seen) == 1  # _request never waits on a 503
    assert e.value.retry_in_session  # ...the caller's bounded _retrying does


def test_retrying_skips_quota_and_spent_throttle_but_repeats_transients(clock) -> None:
    def failing(error: SessionClientError) -> Mock:
        return Mock(side_effect=error)

    spent = SessionClientError("retryable_request", server_code="rate_limited", rate_limited=True)
    spent.throttle_exhausted = True
    quota = SessionClientError("retryable_request", server_code="upload_quota_exceeded")
    transient = SessionClientError("retryable_request", server_code="object_storage_unavailable")
    with api(scripted([ok()], [])) as client:
        for error, calls in ((spent, 1), (quota, 1), (transient, 3)):
            operation = failing(error)
            with pytest.raises(SessionClientError):
                client._retrying(operation)
            assert operation.call_count == calls
    assert clock.sleeps == [1, 2]


@pytest.mark.parametrize(
    ("server_code", "exhausted", "attempts"),
    [
        ("upload_quota_exceeded", False, 1),
        ("rate_limited", True, 1),
        ("object_storage_unavailable", False, 3),
    ],
)
def test_publisher_never_repeats_quota_or_spent_throttle(
    server_code: str, exhausted: bool, attempts: int
) -> None:
    error = SessionClientError("retryable_request", server_code=server_code)
    error.throttle_exhausted = exhausted
    client = Mock(spec=SessionClient)
    client.upload_snapshot.side_effect = error
    sleeps: list[float] = []
    publisher = NativePublisher(client, retry_sleep=sleeps.append)
    with pytest.raises(SessionClientError):
        publisher._upload(Mock())
    assert client.upload_snapshot.call_count == attempts
    assert len(sleeps) == attempts - 1


def test_publisher_attempts_of_one_snapshot_share_one_throttle_budget(clock, jitter) -> None:
    """Adversarial review P3: every publisher attempt re-entered upload_snapshot with a
    fresh 600 s budget, so one session could hold a watcher for about 30 minutes."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return ok() if calls % 3 == 0 else limited("59")  # each call waits 2 x 60 s

    sleeps: list[float] = []
    with api(handler) as client:

        def upload(snapshot: object) -> None:
            for _ in range(4):  # 480 s of throttle waits per attempt...
                client.list_sessions()
            # ...then a transient failure the publisher repeats.
            raise SessionClientError("retryable_request", server_code="object_storage_unavailable")

        client._upload_inline = upload  # type: ignore[method-assign]
        publisher = NativePublisher(client, retry_sleep=sleeps.append)
        with pytest.raises(SessionClientError) as caught:
            publisher._upload({"synthetic": True})
    assert caught.value.throttle_exhausted  # the second attempt ran out of shared budget
    assert sum(clock.sleeps) == client_module.THROTTLE_OPERATION_BUDGET_SECONDS
    assert sleeps == [1]  # one publisher retry, never a third attempt
    assert client._operation_budget is None


def test_publisher_passes_the_same_budget_to_every_attempt() -> None:
    client = Mock(spec=SessionClient)
    client.upload_snapshot.side_effect = SessionClientError(
        "retryable_request", server_code="object_storage_unavailable"
    )
    publisher = NativePublisher(client, retry_sleep=lambda _: None)
    with pytest.raises(SessionClientError):
        publisher._upload(Mock())
    budgets = [call.kwargs["throttle_budget"] for call in client.upload_snapshot.call_args_list]
    assert len(budgets) == 3 and all(budget is budgets[0] for budget in budgets)
    assert isinstance(budgets[0], client_module.ThrottleBudget)


def test_finalize_deadline_counts_throttle_waits(clock, jitter) -> None:
    """Throttled finalize polls never run past the finalize deadline: each throttled
    wait inside a poll is checked against it (and so is every poll)."""
    upload_id = "44444444-4444-4444-8444-444444444444"
    polls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls
        if request.method == "POST":
            return ok({"status": "finalizing", "upload_id": upload_id})
        polls += 1
        # Every poll is throttled twice (2 x 60 s) before it is answered.
        return (
            ok({"status": "finalizing", "upload_id": upload_id})
            if polls % 3 == 0
            else (limited("59"))
        )

    with api(handler) as client, pytest.raises(SessionClientError) as caught:
        client._finalize(upload_id, 0)
    deadline = client_module.finalize_deadline_seconds(0)
    assert caught.value.code == "finalize_timeout"
    assert clock.now <= deadline
    # 1 + 120 (poll 1) + 2 + 120 (poll 2) + 4, then the next 60 s wait would pass 300 s.
    assert clock.now == 247.0


# ---------------------------------------------------------------------------
# Watch mode: a bounded, rate-limited summary of failure codes
# ---------------------------------------------------------------------------


class StopWatchingError(Exception):
    pass


def test_watch_mode_summarizes_failure_codes_without_content(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    polls = [
        ["rate_limited", "rate_limited", "upload_quota_exceeded"],
        ["rate_limited"],  # 30 s later: suppressed, counted
        [],
        ["https://r2.example/key?X-Amz-Signature=abc", "object_storage_unavailable"],
        [f"code_{index}" for index in range(10)],  # more codes than one line shows
        [],
        [],
    ]
    clock = FakeClock()

    class Publisher:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def poll(self, *, on_notice, raise_upgrade_required):
            assert raise_upgrade_required is False
            codes = polls.pop(0)
            for code in codes:
                on_notice(UploadFailedNotice(code))
            return {"uploaded": 0, "skipped": 0, "failed": len(codes)}

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if not polls:
            raise StopWatchingError

    monkeypatch.setattr(cli, "NativePublisher", Publisher)
    monkeypatch.setattr(cli, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=sleep))
    monkeypatch.setattr(cli, "WATCH_FAILURE_SUMMARY_SECONDS", 90.0)
    args = argparse.Namespace(sessions_command="sync", watch=True, interval=30)
    with pytest.raises(StopWatchingError):
        cli._sync(Mock(spec=SessionClient), args)
    err = capsys.readouterr().err.splitlines()
    assert err == [
        # First failing poll: reported at once.
        "upload_failed summary: rate_limited=2 upload_quota_exceeded=1; native bytes omitted.",
        # t=90 (one interval after the first line): everything since, the URL as "unknown".
        "upload_failed summary: object_storage_unavailable=1 rate_limited=1 unknown=1; "
        "native bytes omitted.",
        # t=120 and t=150 are suppressed; t=180: the 10 codes of the fifth poll, at most
        # 8 shown, the rest folded.
        "upload_failed summary: code_0=1 code_1=1 code_2=1 code_3=1 code_4=1 code_5=1 "
        "code_6=1 code_7=1 other=2; native bytes omitted.",
    ]
    assert not any("example" in line or "Signature" in line for line in err)


def test_one_shot_runs_keep_per_session_failure_lines(capsys) -> None:
    failures = cli._WatchFailureSummary()
    cli._render_publication_notice(
        UploadFailedNotice("rate_limited"), watch=False, failures=failures
    )
    failures.emit(0.0)
    assert capsys.readouterr().err == (
        "upload_failed (rate_limited): rejected or unavailable; native bytes omitted.\n"
    )
