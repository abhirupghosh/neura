"""Employee native-history handoff, not summaries or generated continuation prompts.

``sessions publish`` and ``backfill`` capture all available complete local native
sessions. ``sync --watch`` periodically does the same and emits only counters. All
three remember confirmed uploads in a private local ledger
(~/.neura/native-uploads/ledger.json) so unchanged sessions are not re-checked with
the server on the next run, and the server's permanent refusals so an unchanged refused
session is not uploaded again for a week; ``--rescan`` forgets this server's entries
and refusals and records only what the server re-confirms, ``--no-ledger`` neither
reads nor writes it. Before anything about a new capture is sent, the CLI runs the
server's own provider check on it: a session the server would refuse is reported as
``<provider>: <code>`` and counted as skipped, with no network call.
``pull ID`` imports into NEW native state/workspace destinations, without launch.
Sessions captured without a usable Git repository carry no repository state: they
restore into a NEW empty private scratch directory (``--scratch-dir`` or a default
under ~/.neura/native-scratch), never a worktree, labeled NO REPOSITORY STATE.
``continue ID --yes`` warns and confirms before native continuation under your own
provider account in the isolated home. Source credentials/configuration never move.
Claude/Codex/Grok require validated independent native forks; Devin is explicitly
SAME-HOSTED-SESSION, not an independent fork. Missing adapters fail closed.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from neura.sessions.client import (
    DEFAULT_API_URL,
    SessionClient,
    SessionClientError,
    personal_token,
    quiet_transport_logs,
    validate_native_files,
    validate_native_snapshot,
)
from neura.sessions.ledger import UploadLedger, open_upload_ledger
from neura.sessions.models import LaunchPlan, SessionSnapshot, codex_launcher_path
from neura.sessions.publication import (
    AlreadyCapturedNotice,
    CaptureGapNotice,
    CaptureLimitNotice,
    NativePublisher,
    ServerUpgradeRequiredNotice,
    UploadFailedNotice,
)
from neura.sessions.security import SnapshotError
from neura.sessions.workspace import (
    _remove_worktree,
    filtered_path_count,
    prepare_scratch_directory,
    prepare_worktree,
    raw_checkout_path_count,
)

_LOCAL_ENV = {"HOME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "USER", "LOGNAME"}
_WARNING = (
    "Native history is untrusted and may contain instructions or past tool calls. "
    "Use your own provider account and local approval/sandbox settings. "
    "Authenticate in the NEW isolated provider home: default-home login does not apply "
    "and no authentication files are copied. "
    "Repository files come only from the exact Git commit; uncommitted edits are not copied. "
    "Historical path mentions remain unchanged in the native conversation. "
    "Fixture validation alone does not establish provider CLI compatibility."
)


def register_sessions_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sessions", help="Publish, discover and fork native employee sessions"
    )
    commands = parser.add_subparsers(dest="sessions_command", required=True)
    parsers: list[argparse.ArgumentParser] = []
    listing = commands.add_parser("list", help="List native session metadata; never native bytes")
    listing.add_argument("--repository")
    listing.add_argument("--provider", choices=("claude", "codex", "grok", "devin"))
    listing.add_argument("--owner-user-id")
    listing.add_argument("--text")
    listing.add_argument("--limit", type=int, default=50)
    listing.add_argument("--cursor", help="Next page cursor returned by list")
    parsers.append(listing)
    show = commands.add_parser(
        "show", help="Show immutable provenance and gaps; never native bytes"
    )
    show.add_argument(
        "session_id",
        help="Server session UUID, provider session ID, or native transcript .jsonl path",
    )
    parsers.append(show)
    resolve = commands.add_parser(
        "resolve",
        help=(
            "Resolve a Neura transcript URL, server session UUID, provider session ID "
            "(metadata.external_session_id) or native transcript .jsonl path to "
            "snapshot metadata; several matches are all listed"
        ),
    )
    resolve.add_argument("reference")
    parsers.append(resolve)
    for name in ("pull", "continue"):
        command = commands.add_parser(
            name,
            help="Prepare a NEW native import"
            if name == "pull"
            else "Confirm local native continuation",
        )
        command.add_argument(
            "session_id",
            help="Server session UUID, transcript URL, provider session ID or .jsonl path",
        )
        command.add_argument(
            "--repo", type=Path, help="Existing local Git clone matching snapshot origin"
        )
        command.add_argument(
            "--workspace", type=Path, help="New absolute exact-SHA worktree destination"
        )
        command.add_argument(
            "--native-root", type=Path, help="New absolute isolated native-state root"
        )
        command.add_argument(
            "--scratch-dir",
            type=Path,
            help="New absolute empty directory for a session with NO REPOSITORY STATE",
        )
        if name == "continue":
            command.add_argument("--yes", action="store_true", help="Confirm launch after warning")
            command.add_argument(
                "--with-subagents",
                action=argparse.BooleanOptionalAction,
                default=CONTINUE_RESTORES_SUBAGENTS,
                help="Also pull (one audited pull each) and restore a Codex session's "
                "sub-agent threads into the isolated home",
            )
        parsers.append(command)
    for name in ("publish", "backfill", "sync"):
        command = commands.add_parser(
            name, help="Safely capture/upload all available native sessions"
        )
        if name == "sync":
            command.add_argument(
                "--watch", action="store_true", help="Continuously capture stable state"
            )
            command.add_argument("--interval", type=int, default=30, help="Poll seconds, 1..3600")
        ledger = command.add_mutually_exclusive_group()
        ledger.add_argument(
            "--rescan",
            action="store_true",
            help="Forget this server's entries (and remembered refusals) in the local upload "
            "ledger and check every session with the server again; only what it confirms "
            "is recorded",
        )
        ledger.add_argument(
            "--no-ledger",
            action="store_true",
            help="Neither read nor write the local upload ledger",
        )
        parsers.append(command)
    for command in parsers:
        command.add_argument("--api-url", default=os.environ.get("NEURA_API_URL", DEFAULT_API_URL))
        command.add_argument(
            "--allow-loopback-http",
            action="store_true",
            help="Allow HTTP on loopback only for explicit local tests",
        )


def _capability(module: str, name: str) -> Callable[..., Any]:
    try:
        function = getattr(importlib.import_module(module), name)
        if not callable(function):
            raise AttributeError
        return function
    except (ImportError, AttributeError):
        raise SessionClientError("capability_unavailable") from None


def _metadata(snapshot: Any) -> Any:
    """Inline snapshots carry metadata directly; spooled (version-two) ones in .manifest."""
    return getattr(snapshot, "manifest", snapshot)


def _labels(metadata: Any) -> list[str]:
    labels = getattr(metadata, "handoff_labels", None)
    return list(labels()) if callable(labels) else []


def _record_json(record: Any) -> dict[str, Any]:
    """Record metadata plus the human labels (NO REPOSITORY STATE, permission mode,
    TOOL GRANTS)."""
    return {**record.model_dump(mode="json"), "labels": _labels(record.metadata)}


def _warn(snapshot: Any) -> None:
    snapshot = _metadata(snapshot)
    for label in _labels(snapshot):
        print(label, file=sys.stderr)
    print(_WARNING, file=sys.stderr)
    if snapshot.provider == "devin":
        print(
            "SAME-HOSTED-SESSION: continues the original hosted session, not a fork.",
            file=sys.stderr,
        )
    elif snapshot.git is not None and snapshot.git.dirty:
        print("Source was dirty: uncommitted changes are omitted.", file=sys.stderr)
    if snapshot.gaps:
        print("Snapshot reports omissions; inspect metadata before continuing.", file=sys.stderr)


def _workspace_labels(snapshot: Any, plan: Any) -> list[str]:
    """Labels about the prepared exact-commit worktree: what its checkout did not apply."""
    metadata = _metadata(snapshot)
    if plan.mode != "fork" or metadata.workspace is not None or metadata.git is None:
        return []
    workspace = Path(plan.cwd)
    try:
        filtered = filtered_path_count(workspace)
    except SnapshotError:
        return [
            "GIT FILTERS: could not check whether files use git filters (e.g. Git LFS); any "
            "that do were checked out unfiltered."
        ]
    labels = []
    if filtered:
        files = "1 file uses" if filtered == 1 else f"{filtered} files use"
        labels.append(
            f"GIT FILTERS: {files} git filters (e.g. Git LFS) and were checked "
            "out unfiltered; run `git lfs checkout` (or your filter) in the workspace if you "
            "trust it. Git LFS then also reads the commit's .lfsconfig (e.g. its lfs.url). "
            "Your filter's clean step may still run on these files the first time a git command "
            "such as `git status`, `diff` or `add` reads them in the workspace, as it would "
            "if you checked out this commit yourself."
        )
    try:
        raw = raw_checkout_path_count(workspace)
    except SnapshotError:
        raw = 0
    if raw:
        files = "1 file has" if raw == 1 else f"{raw} files have"
        labels.append(
            f"GIT ATTRIBUTES: {files} line-ending, encoding or ident attributes "
            "that the checkout did not apply (it ignores the commit's .gitattributes); run "
            "`git read-tree --empty && git reset --hard` in the workspace to apply them, "
            "which also runs your git filters."
        )
    return labels


def _confirm(args: argparse.Namespace, snapshot: Any = None) -> None:
    if getattr(args, "yes", False):
        return
    if sys.stdin.isatty():
        labels = _labels(_metadata(snapshot)) if snapshot is not None else []
        prompt = "".join(f"{label}\n" for label in labels)
        prompt += "Continue under your own provider account? Type yes: "
        try:
            if input(prompt).strip() == "yes":
                return
        except EOFError:
            pass
    raise SessionClientError("confirmation_required")


def _native_destination(path: Path | None) -> Path:
    if path is None or not path.is_absolute() or "\x00" in str(path):
        raise SnapshotError("invalid_workspace")
    if any(component.is_symlink() for component in (path, *path.parents)):
        raise SnapshotError("unsafe_path")
    if os.path.lexists(path) or not path.parent.is_dir():
        raise SnapshotError("invalid_workspace")
    return path


def _check_arguments(metadata: Any, args: argparse.Namespace) -> None:
    """Refuse a wrong destination combination before any audited pull or confirmation."""
    scratch = getattr(args, "scratch_dir", None)
    if metadata.provider == "devin":
        return
    if metadata.workspace is not None:
        if args.repo is not None or args.workspace is not None:
            raise SessionClientError("no_repository_state")
    elif args.repo is None or args.workspace is None or scratch is not None:
        raise SessionClientError("invalid_arguments")


# Sub-agent threads pulled beside one Codex session on `continue` (providers bounds
# what it restores), and the bytes their snapshots may take together.
MAX_PULLED_SUBAGENTS = 64
MAX_SUBAGENT_BYTES = 1024 * 1024 * 1024
# Whether `neura sessions continue` restores sub-agent threads unless told otherwise
# (--with-subagents / --no-with-subagents). Founder decision pending: one-line flip.
CONTINUE_RESTORES_SUBAGENTS = True


def _discover_subagents(client: SessionClient, record: Any) -> list[Any]:
    """The records (metadata only, no pull) of a Codex session's sub-agent threads,
    and of theirs, breadth-first, at most MAX_PULLED_SUBAGENTS.

    Only threads the server lists inside this session (its own derivation from each
    thread's bytes), owned by the same employee, that name it (or an accepted
    sub-agent) as parent in their own metadata; the importer checks each pulled one
    again under the recipient's rules. Any failure leaves that thread (and what is
    below it) out: the session itself continues either way.
    """
    metadata = record.metadata
    if metadata.provider != "codex":
        return []
    found: list[Any] = []
    queue = [(str(record.id), metadata.external_session_id)]
    seen = {metadata.external_session_id}
    while queue and len(found) < MAX_PULLED_SUBAGENTS:
        session_id, external = queue.pop(0)
        try:
            family = client.session_children(session_id)
        except Exception:
            continue
        entries = family.get("children") if isinstance(family, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            if len(found) >= MAX_PULLED_SUBAGENTS:
                break
            if not isinstance(entry, dict) or entry.get("carried") is not False:
                continue
            child_id = entry.get("session_id")
            if not isinstance(child_id, str):
                continue
            try:
                child = client.show_session(child_id)
                link = child.metadata.parent_session
                if (
                    child.owner_user_id != record.owner_user_id
                    or child.metadata.provider != "codex"
                    or link is None
                    or link.session_id != external
                    or child.metadata.external_session_id in seen
                ):
                    continue
            except Exception:
                continue
            seen.add(child.metadata.external_session_id)
            found.append(child)
            queue.append((child_id, child.metadata.external_session_id))
    return found


def _snapshot_bytes(snapshot: Any) -> int:
    """Native bytes a pulled snapshot holds (inline: decoded size; objects: manifest)."""
    if isinstance(snapshot, SessionSnapshot):
        return sum(len(artifact.data_base64) * 3 // 4 for artifact in snapshot.artifacts)
    manifest = getattr(snapshot, "manifest", None)
    artifacts = getattr(manifest, "artifacts", ())
    return sum(int(getattr(artifact, "size_bytes", 0)) for artifact in artifacts)


def _close(snapshot: Any) -> None:
    close = getattr(snapshot, "close", None)
    if callable(close):
        close()


def _pull_subagents(client: SessionClient, records: Sequence[Any]) -> tuple[list[Any], int]:
    """Pull the discovered sub-agent threads (one audited pull each) under one shared
    throttle budget and at most MAX_SUBAGENT_BYTES together. A thread that fails for
    any reason (the server, the network, a full disk) is left out and counted, never
    fatal to the session being continued. Returns (pulled snapshots, left out)."""
    pulled: list[Any] = []
    left_out = 0
    total = 0
    shared = getattr(client, "shared_throttle", None)
    try:
        with shared() if callable(shared) else contextlib.nullcontext():
            for index, child in enumerate(records):
                try:
                    snapshot = client.pull_snapshot(child)
                except Exception:
                    left_out += 1
                    continue
                size = _snapshot_bytes(snapshot)
                if total + size > MAX_SUBAGENT_BYTES:
                    _close(snapshot)
                    left_out += len(records) - index
                    break
                total += size
                pulled.append(snapshot)
    except BaseException:
        # Pulled object snapshots hold local spool files: never leave them behind.
        for snapshot in pulled:
            _close(snapshot)
        raise
    return pulled, left_out


def _prepare_local(
    snapshot: Any, args: argparse.Namespace, subagents: Sequence[Any] = ()
) -> LaunchPlan:
    # Restored beside a Codex session only; passed only when there are any.
    extra: dict[str, Any] = {"subagents": tuple(subagents)} if subagents else {}
    if isinstance(snapshot, SessionSnapshot):
        snapshot = validate_native_snapshot(snapshot)
        importer = _capability("neura.sessions.providers", "import_native_snapshot")

        def restore(**options: Any) -> Any:
            return importer(snapshot, **options, **extra)

    else:
        files = snapshot.files
        validate_native_files(snapshot.manifest, files)
        importer = _capability("neura.sessions.providers", "import_native_files")
        manifest = snapshot.manifest

        def restore(**options: Any) -> Any:
            return importer(manifest, files, **options, **extra)

        snapshot = manifest
    _check_arguments(snapshot, args)
    if snapshot.provider == "devin":
        plan = restore(workspace=Path.cwd())
    elif snapshot.workspace is not None:
        # No repository state: never a worktree, only a NEW empty private directory.
        root = _native_destination(args.native_root)
        workspace = prepare_scratch_directory(getattr(args, "scratch_dir", None))
        try:
            plan = restore(provider_home=root, workspace=workspace)
        except BaseException:
            # Only the directory this command just created, and only while empty.
            with contextlib.suppress(OSError):
                os.rmdir(workspace)
            raise
    else:
        if snapshot.git is None:
            raise SessionClientError("invalid_arguments")
        root = _native_destination(args.native_root)
        workspace = prepare_worktree(args.repo, args.workspace, snapshot.git)
        try:
            plan = restore(provider_home=root, workspace=workspace)
        except BaseException:
            # A failed import leaves no registered worktree behind: remove only the
            # one prepare_worktree just created (never the recipient's checkout).
            with contextlib.suppress(SnapshotError, OSError):
                _remove_worktree(args.repo, workspace)
            raise
    try:
        plan = LaunchPlan.model_validate(plan.model_dump())
    except (ValueError, AttributeError):
        raise SnapshotError("unsafe_state") from None
    if plan.source_session_id != snapshot.external_session_id:
        raise SnapshotError("integrity_mismatch")
    if snapshot.provider == "devin":
        if plan.mode != "same_hosted":
            raise SnapshotError("unsafe_state")
    elif (
        plan.mode != "fork"
        or plan.argv[0]
        != (codex_launcher_path(str(root)) if snapshot.provider == "codex" else snapshot.provider)
        or plan.cwd != str(workspace)
        or plan.env
        != {
            dict(claude="CLAUDE_CONFIG_DIR", codex="CODEX_HOME", grok="GROK_HOME")[
                snapshot.provider
            ]: str(root)
        }
    ):
        raise SnapshotError("unsafe_state")
    return plan


def _launch(snapshot: Any, plan: LaunchPlan, *, confirmed: bool = False) -> int:
    snapshot = _metadata(snapshot)
    if not confirmed:
        raise SessionClientError("confirmation_required")
    environment = {name: value for name, value in os.environ.items() if name in _LOCAL_ENV}
    if plan.mode == "same_hosted":
        argv = _capability("neura.sessions.providers", "devin_continuation_argv")(
            snapshot.external_session_id, confirmed=True
        )
        cwd = None
    else:
        argv = plan.argv
        cwd = plan.cwd
        environment.update(plan.env)
        # Codex is checked through its launcher: the same executable the plan runs.
        _check_provider_version(
            snapshot.provider, environment, snapshot.provider_version, executable=argv[0]
        )
    try:
        return subprocess.run(argv, cwd=cwd, env=environment, shell=False, check=False).returncode
    except (OSError, subprocess.SubprocessError):
        raise SessionClientError("launch_failed") from None


def _check_provider_version(
    provider: str,
    environment: dict[str, str],
    source_version: str | None = None,
    *,
    executable: str | None = None,
) -> None:
    """Installed CLI must meet the provider floor and the source's major.minor."""
    validator = _capability("neura.sessions.providers", "validate_provider_cli_version")
    try:
        with subprocess.Popen(
            (executable or provider, "--version"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
            shell=False,
        ) as process:
            timer = threading.Timer(10.0, process.kill)
            timer.daemon = True
            timer.start()
            try:
                assert process.stdout is not None
                output = process.stdout.read(1025)
                if len(output) > 1024:
                    raise SnapshotError("unsupported_schema")
                if process.wait(timeout=1.0) != 0:
                    if executable is not None and executable != provider:
                        # The Codex launcher refuses (exit 2) when no real codex is on
                        # PATH: a launch problem, not an unsupported provider version.
                        raise SessionClientError("launch_failed")
                    raise SnapshotError("unsupported_schema")
                validator(provider, output.decode("utf-8"), source_version)
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=1.0)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise SessionClientError("launch_failed") from None


def _constant_code(code: object) -> str | None:
    """A short snake_case error constant, or None: never free text, a URL or a secret."""
    from neura.telemetry.redaction import redact

    if (
        not isinstance(code, str)
        or not code
        or not code.isascii()
        or not code.replace("_", "").isalnum()
        or len(code) > 64
        or redact(code).hits
    ):
        return None
    return code


# A watcher prints no per-session notices, so upload failures are summarized instead:
# one stderr line of counts by constant code, at most every WATCH_FAILURE_SUMMARY_SECONDS
# (counts accumulate in between), showing at most WATCH_FAILURE_SUMMARY_CODES codes.
WATCH_FAILURE_SUMMARY_SECONDS = 300.0
WATCH_FAILURE_SUMMARY_CODES = 8
_WATCH_FAILURE_TRACKED_CODES = 32


class _WatchFailureSummary:
    """Counts of upload-failure codes for a watcher: constant codes only, no content."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._last_emitted: float | None = None

    def add(self, code: object) -> None:
        label = _constant_code(code) or "unknown"
        if label not in self._counts and len(self._counts) >= _WATCH_FAILURE_TRACKED_CODES:
            label = "other"
        self._counts[label] = min(self._counts.get(label, 0) + 1, 1_000_000)

    def emit(self, now: float) -> None:
        if not self._counts or (
            self._last_emitted is not None
            and now - self._last_emitted < WATCH_FAILURE_SUMMARY_SECONDS
        ):
            return
        ranked = sorted(self._counts.items(), key=lambda item: (-item[1], item[0]))
        shown = ranked[:WATCH_FAILURE_SUMMARY_CODES]
        folded = sum(count for _, count in ranked[WATCH_FAILURE_SUMMARY_CODES:])
        if folded:
            shown.append(("other", folded))
        counts = " ".join(f"{code}={count}" for code, count in shown)
        print(f"upload_failed summary: {counts}; native bytes omitted.", file=sys.stderr)
        self._counts.clear()
        self._last_emitted = now


def _render_publication_notice(
    notice: Any, *, watch: bool, failures: _WatchFailureSummary | None = None
) -> None:
    if isinstance(notice, ServerUpgradeRequiredNotice):
        # Only a watcher sees this notice (a one-shot run raises instead): say why once,
        # with the constant client message, and keep running for a later server upgrade.
        print(f"error: {notice.message}", file=sys.stderr)
        return
    if watch:
        if isinstance(notice, UploadFailedNotice) and failures is not None:
            failures.add(notice.code)
        return
    if isinstance(notice, CaptureGapNotice):
        provider = notice.provider
        if provider not in {"claude", "codex", "grok", "devin"}:
            provider = "unknown"
        code = _constant_code(notice.code) or "capture_gap"
        print(f"{provider}: {code} (native bytes omitted).", file=sys.stderr)
    elif isinstance(notice, AlreadyCapturedNotice):
        provider = notice.provider if notice.provider in {"claude", "codex", "grok"} else "unknown"
        print(
            f"{provider}: already_captured_with_repository (native bytes omitted).",
            file=sys.stderr,
        )
    elif isinstance(notice, UploadFailedNotice):
        code = _constant_code(notice.code)
        label = f"upload_failed ({code})" if code else "upload_failed"
        print(f"{label}: rejected or unavailable; native bytes omitted.", file=sys.stderr)
    elif isinstance(notice, CaptureLimitNotice):
        print("capture_limit: remaining sessions deferred to the next poll.", file=sys.stderr)


def _sync(client: SessionClient, args: argparse.Namespace) -> int:
    watch = args.sessions_command == "sync" and args.watch
    if args.sessions_command == "sync" and not 1 <= args.interval <= 3600:
        raise SessionClientError("invalid_arguments")
    ledger = _upload_ledger(client, args)
    publisher = NativePublisher(client, reuse_signatures=watch, ledger=ledger, check_existing=True)
    failures = _WatchFailureSummary() if watch else None

    def on_notice(notice: Any) -> None:
        _render_publication_notice(notice, watch=watch, failures=failures)

    try:
        while True:
            # A one-shot run stops on server_upgrade_required and reports it as its error.
            counters = publisher.poll(on_notice=on_notice, raise_upgrade_required=not watch)
            print(json.dumps(counters, separators=(",", ":")), flush=True)
            if not watch:
                return 1 if counters["failed"] else 0
            if failures is not None:
                failures.emit(time.monotonic())
            time.sleep(args.interval)
    finally:
        if ledger is not None:
            ledger.close()


def _upload_ledger(client: Any, args: argparse.Namespace) -> UploadLedger | None:
    """The private local upload ledger for this API origin and token, or None
    (``--no-ledger``, or it cannot be used safely: then every capture is checked with
    the server, as before the ledger existed)."""
    if getattr(args, "no_ledger", False):
        return None
    api_url = getattr(client, "api_url", None)
    if not isinstance(api_url, str):
        return None
    try:
        token = personal_token()
    except SessionClientError:
        return None
    ledger = open_upload_ledger(
        api_url=api_url, token=token, seed=not getattr(args, "rescan", False)
    )
    if ledger is None:
        print(
            "ledger_unavailable: ~/.neura/native-uploads must be a private directory you "
            "own; every session is checked with the server instead.",
            file=sys.stderr,
        )
    return ledger


def _one_record(client: SessionClient, reference: str) -> Any:
    """Exactly one record for a CLI reference; several matches (re-uploads of one
    native session) are listed on stderr to choose from by server UUID."""
    if "://" in reference:
        records = client.resolve_reference(reference)
    else:
        try:
            return client.show_session(reference)
        except SessionClientError as error:
            if error.code not in {"not_found", "invalid_session_id"}:
                raise
        records = client.resolve_external_id(reference)
    if len(records) != 1:
        _print_choices(records)
        raise SessionClientError("ambiguous_reference")
    return records[0]


def _print_choices(records: Sequence[Any]) -> None:
    print(f"{len(records)} sessions match; choose one server UUID:", file=sys.stderr)
    for record in records:
        metadata = record.metadata
        print(
            f"  {record.id}  owner={record.owner_user_id}  host={metadata.source_hostname}"
            f"  captured_at={metadata.captured_at.isoformat()}",
            file=sys.stderr,
        )


def _error_text(exc: SessionClientError | SnapshotError, args: argparse.Namespace) -> str:
    """The constant message, naming the directory to fix when the native root's parent
    is unsafe (a local path the operator chose, never remote data)."""
    root = getattr(args, "native_root", None)
    if getattr(exc, "code", None) == "unsafe_native_root_parent" and isinstance(root, Path):
        return str(exc).replace("<parent>", shlex.quote(str(root.parent)))
    return str(exc)


def run_sessions_command(args: argparse.Namespace) -> int:
    try:
        with (
            quiet_transport_logs(),
            SessionClient(args.api_url, allow_loopback_http=args.allow_loopback_http) as client,
        ):
            command = args.sessions_command
            if command == "resolve":
                records = client.resolve_reference(args.reference)
                if len(records) > 1:
                    _print_choices(records)
                print(json.dumps({"sessions": [_record_json(record) for record in records]}))
                return 0
            if command == "list":
                page = client.list_sessions(
                    repository=args.repository,
                    provider=args.provider,
                    owner_user_id=args.owner_user_id,
                    text=args.text,
                    limit=args.limit,
                    cursor=args.cursor,
                )
                page["sessions"] = [_record_json(record) for record in page["sessions"]]
                print(json.dumps(page))
                return 0
            if command == "show":
                found = _one_record(client, args.session_id)
                shown = _record_json(found)
                family = client.session_children(str(found.id))
                if isinstance(family, dict):
                    shown = {**shown, **family}
                print(json.dumps(shown))
                return 0
            if command in {"publish", "backfill", "sync"}:
                return _sync(client, args)
            if command not in {"pull", "continue"}:
                raise SessionClientError("invalid_arguments")
            if (
                command == "continue"
                and not getattr(args, "yes", False)
                and not (sys.stdin.isatty())
            ):
                # A non-interactive continue can never be confirmed; refuse before
                # pulling, auditing a prepare, or writing anything locally.
                raise SessionClientError("confirmation_required")
            record = _one_record(client, args.session_id)
            _check_arguments(record.metadata, args)
            snapshot = client.pull_snapshot(record)
            subagents: list[Any] = []
            try:
                _warn(snapshot)
                client.prepare_continuation(record)
                subagent_notes: list[str] = []
                if command == "continue" and getattr(args, "with_subagents", False):
                    found = _discover_subagents(client, record)
                    if found:
                        print(
                            f"Sub-agent threads: pulling {len(found)} snapshot(s), one "
                            "audited pull each (--no-with-subagents skips them).",
                            file=sys.stderr,
                        )
                    subagents, left_out = _pull_subagents(client, found) if found else ([], 0)
                    if left_out:
                        subagent_notes.append(
                            f"Sub-agent threads: {left_out} could not be pulled and are "
                            "not restored."
                        )
                plan = _prepare_local(snapshot, args, subagents)
                workspace_labels = [
                    *_workspace_labels(snapshot, plan),
                    *subagent_notes,
                    *(
                        item
                        for item in getattr(plan, "warnings", ())
                        if item.startswith("Sub-agent thread")
                    ),
                ]
                for label in workspace_labels:
                    print(label, file=sys.stderr)
                # Prepared exactly as pull prepares, so the workspace labels are shown
                # before the launch is confirmed; declining leaves what pull would leave.
                if command == "continue":
                    try:
                        _confirm(args, snapshot)
                    except SessionClientError:
                        print(
                            "Not launched. The prepared workspace "
                            f"({shlex.quote(str(plan.cwd))}) and isolated native home "
                            f"({shlex.quote(str(args.native_root or ''))})"
                            " were left in place; remove them when no longer needed.",
                            file=sys.stderr,
                        )
                        raise
            finally:
                # Restored native files were copied into the new isolated home.
                for pulled in (snapshot, *subagents):
                    close = getattr(pulled, "close", None)
                    if callable(close):
                        close()
            if command == "pull":
                print(
                    json.dumps(
                        {
                            "session_id": str(record.id),
                            "mode": plan.mode,
                            "prepared": True,
                            "workspace": plan.cwd,
                            "repository_state": (
                                "none" if _metadata(snapshot).workspace is not None else "git"
                            )
                            if plan.mode == "fork"
                            else None,
                            "labels": [*_labels(_metadata(snapshot)), *workspace_labels],
                            "native_home": plan.env,
                            "launch_argv": plan.argv,
                            "requires_local_confirmation": True,
                            "requires_isolated_home_login": plan.mode == "fork",
                        }
                    )
                )
                return 0
            return _launch(snapshot, plan, confirmed=True)
    except (SessionClientError, SnapshotError) as exc:
        print(f"error: {_error_text(exc, args)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        print(
            "error: session operation failed; native/provider diagnostics omitted.", file=sys.stderr
        )
        return 1
