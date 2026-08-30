"""Nightly GitNexus analyze for every GitHub App-accessible repo.

Clone (installation token + GIT_ASKPASS), ``gitnexus analyze --skip-agents-md``,
persist LadybugDB under ``GITNEXUS_INDEX_ROOT/{owner}/{name}``, and upsert a
bounded snapshot (stats + cluster/process labels) into ``gitnexus_snapshots``.

Gating, in order:

1. ``GITNEXUS_NIGHTLY_ENABLED`` unset/false ⇒ ``{"status": "disabled"}``.
2. No ``db_pool`` ⇒ structured no-op.
3. ``git`` or GitNexus CLI missing ⇒ ``unavailable`` with a reason (image
   wiring, not a per-repo fault).
4. Per-repo clone/analyze faults are recorded and the loop continues so one
   private-repo 404 cannot burn the rest of the night.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog

from neura.config import get_settings

logger = structlog.get_logger(__name__)

GITNEXUS_NPM_SPEC = "gitnexus@1.6.10"
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_MAX_REPOS_PER_RUN = 20
_ANALYZE_TIMEOUT_S = 12 * 60
_GIT_TIMEOUT_S = 180
_CYPHER_TIMEOUT_S = 60
_RUN_BUDGET_S = 90 * 60
_CLUSTER_CAP = 80
_PROCESS_CAP = 40
_ASKPASS_IMAGE = Path("/app/scripts/git-askpass-github.sh")
_ASKPASS_BODY = """#!/bin/sh
case "$1" in
  *[Uu]sername*) echo "x-access-token" ;;
  *) echo "${GITNEXUS_INSTALLATION_TOKEN-}" ;;
esac
"""

_CLUSTER_CYPHER = (
    "MATCH (c:Community) "
    "RETURN c.heuristicLabel AS name, c.symbolCount AS size "
    "ORDER BY size DESC LIMIT 80"
)
_PROCESS_CYPHER = "MATCH (p:Process) RETURN p.heuristicLabel AS name, p.stepCount AS steps LIMIT 40"


def _split_full_name(repo_full_name: str) -> tuple[str, str] | None:
    if "/" not in repo_full_name:
        return None
    owner, name = repo_full_name.split("/", 1)
    if not _REPO_SLUG_RE.match(owner) or not _REPO_SLUG_RE.match(name):
        return None
    return owner, name


def _clone_dir(index_root: Path, owner: str, name: str) -> Path:
    return index_root / owner / name


def _redact(text: str, token: str | None) -> str:
    if token:
        text = text.replace(token, "***")
    return text[-800:]


def _gitnexus_argv(*args: str) -> list[str]:
    exe = shutil.which("gitnexus")
    if exe:
        return [exe, *args]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--yes", GITNEXUS_NPM_SPEC, *args]
    raise FileNotFoundError("gitnexus_cli_missing")


def _ensure_askpass(index_root: Path) -> Path:
    if _ASKPASS_IMAGE.is_file():
        return _ASKPASS_IMAGE
    path = index_root / ".git-askpass-github.sh"
    path.write_text(_ASKPASS_BODY, encoding="utf-8")
    path.chmod(0o700)
    return path


def _base_env(index_root: Path, token: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    home = index_root / ".home"
    home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(home)
    env["npm_config_cache"] = str(index_root / ".npm")
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env["GIT_ASKPASS"] = str(_ensure_askpass(index_root))
    if token:
        env["GITNEXUS_INSTALLATION_TOKEN"] = token
    return env


def _stats_from_meta(meta: dict[str, Any]) -> dict[str, Any]:
    raw = meta.get("stats")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("files", "nodes", "edges", "communities", "processes", "embeddings"):
        value = raw.get(key)
        if isinstance(value, (int, float)):
            out[key] = int(value)
    return out


def _rows_from_cypher(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and payload.get("error"):
        return []
    rows: list[Any]
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        raw_rows = payload.get("rows") or payload.get("data") or payload.get("result")
        rows = raw_rows if isinstance(raw_rows, list) else []
    else:
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            out.append(row)
        elif isinstance(row, list) and row:
            name = row[0]
            size = row[1] if len(row) > 1 else None
            item: dict[str, Any] = {"name": name}
            if size is not None:
                item["size"] = size
            out.append(item)
    return out


def _label_rows(
    rows: list[dict[str, Any]], *, cap: int, size_key: str | None
) -> list[dict[str, Any]]:
    labelled: list[dict[str, Any]] = []
    for row in rows[:cap]:
        name = row.get("name") or row.get("heuristicLabel") or row.get("label")
        if not isinstance(name, str) or not name.strip():
            continue
        item: dict[str, Any] = {"name": name.strip()}
        if size_key:
            size = row.get(size_key) or row.get("size") or row.get("symbolCount")
            if isinstance(size, (int, float)):
                item["size"] = int(size)
        labelled.append(item)
    return labelled


def _parse_json_blob(stdout: str) -> Any:
    text = stdout.strip()
    if not text:
        return None
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                value, _end = decoder.raw_decode(text[i:])
            except json.JSONDecodeError:
                continue
            return value
    return None


async def _run_cmd(
    argv: list[str],
    *,
    cwd: Path | None,
    env: dict[str, str],
    timeout: float,
    token: str | None = None,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(ProcessLookupError, TimeoutError):
            await asyncio.wait_for(proc.communicate(), timeout=5)
        raise RuntimeError(f"{argv[0]} timed out after {int(timeout)}s") from None
    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")
    return proc.returncode or 0, stdout, _redact(stderr, token)


async def _git_rev_parse(clone: Path, env: dict[str, str]) -> str | None:
    code, stdout, _stderr = await _run_cmd(
        ["git", "rev-parse", "HEAD"],
        cwd=clone,
        env=env,
        timeout=30,
    )
    if code != 0:
        return None
    sha = stdout.strip()
    return sha or None


async def sync_clone(
    *,
    owner: str,
    name: str,
    dest: Path,
    token: str,
    env: dict[str, str],
) -> str:
    """Shallow clone or fast-forward ``owner/name``; return HEAD sha."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{owner}/{name}.git"
    git_env = {**env, "GITNEXUS_INSTALLATION_TOKEN": token}
    if dest.joinpath(".git").is_dir():
        fetch_argv = ["git", "-C", str(dest), "fetch", "--depth", "1", "origin"]
        code, _out, err = await _run_cmd(
            fetch_argv, cwd=None, env=git_env, timeout=_GIT_TIMEOUT_S, token=token
        )
        if code != 0:
            raise RuntimeError(f"git fetch failed: {err}")
        reset_argv = ["git", "-C", str(dest), "reset", "--hard", "FETCH_HEAD"]
        code, _out, err = await _run_cmd(
            reset_argv, cwd=None, env=git_env, timeout=_GIT_TIMEOUT_S, token=token
        )
        if code != 0:
            raise RuntimeError(f"git reset failed: {err}")
    else:
        if dest.exists():
            shutil.rmtree(dest)
        clone_argv = [
            "git",
            "clone",
            "--depth",
            "1",
            "--single-branch",
            url,
            str(dest),
        ]
        code, _out, err = await _run_cmd(
            clone_argv, cwd=None, env=git_env, timeout=_GIT_TIMEOUT_S, token=token
        )
        if code != 0:
            raise RuntimeError(f"git clone failed: {err}")
        # Drop any credential that git may have baked into the remote URL.
        await _run_cmd(
            ["git", "-C", str(dest), "remote", "set-url", "origin", url],
            cwd=None,
            env=env,
            timeout=30,
            token=token,
        )
    sha = await _git_rev_parse(dest, env)
    if not sha:
        raise RuntimeError("git rev-parse HEAD produced no sha")
    return sha


async def run_analyze(clone: Path, alias: str, env: dict[str, str]) -> None:
    argv = _gitnexus_argv("analyze", "--skip-agents-md", "--name", alias)
    code, _out, err = await _run_cmd(argv, cwd=clone, env=env, timeout=_ANALYZE_TIMEOUT_S)
    if code != 0:
        raise RuntimeError(f"gitnexus analyze failed: {err or 'exit ' + str(code)}")


async def run_cypher(
    clone: Path, query: str, alias: str, env: dict[str, str]
) -> list[dict[str, Any]]:
    argv = _gitnexus_argv("cypher", "-r", alias, query)
    code, stdout, _err = await _run_cmd(argv, cwd=clone, env=env, timeout=_CYPHER_TIMEOUT_S)
    if code != 0:
        return []
    payload = _parse_json_blob(stdout)
    return _rows_from_cypher(payload)


def read_meta(clone: Path) -> dict[str, Any]:
    meta_path = clone / ".gitnexus" / "meta.json"
    if not meta_path.is_file():
        raise RuntimeError("gitnexus meta.json missing after analyze")
    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError("gitnexus meta.json was not an object")
    return raw


async def _index_one(
    *,
    clone: Path,
    alias: str,
    last_commit: str,
    env: dict[str, str],
) -> dict[str, Any]:
    await run_analyze(clone, alias, env)
    meta = read_meta(clone)
    stats = _stats_from_meta(meta)
    clusters = _label_rows(
        await run_cypher(clone, _CLUSTER_CYPHER, alias, env),
        cap=_CLUSTER_CAP,
        size_key="size",
    )
    processes = _label_rows(
        await run_cypher(clone, _PROCESS_CYPHER, alias, env),
        cap=_PROCESS_CAP,
        size_key="steps",
    )
    return {
        "last_commit": last_commit,
        "stats": stats,
        "clusters": clusters,
        "processes": processes,
    }


async def run_gitnexus_nightly(ctx: dict[str, Any]) -> dict[str, Any]:
    """Index GitHub App repos; upsert Postgres snapshots for the repo hub."""
    settings = get_settings()
    if not settings.GITNEXUS_NIGHTLY_ENABLED:
        return {"status": "disabled"}

    db_pool = ctx.get("db_pool")
    if db_pool is None:
        logger.warning("gitnexus.nightly.db_pool_missing")
        return {"status": "unavailable", "reason": "db_pool_missing"}

    if shutil.which("git") is None:
        return {"status": "unavailable", "reason": "git_missing"}
    try:
        _gitnexus_argv("--version")
    except FileNotFoundError:
        return {"status": "unavailable", "reason": "gitnexus_cli_missing"}

    from neura.db.repositories.gitnexus_snapshot_repo import GitnexusSnapshotRepository
    from neura.github.app_auth import get_installation_token
    from neura.github.repos_enumerator import enumerate_app_accessible_repos

    snap_repo = ctx.get("gitnexus_snapshot_repo") or GitnexusSnapshotRepository(db_pool)
    index_root = Path(settings.GITNEXUS_INDEX_ROOT)
    try:
        index_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("gitnexus.nightly.index_root_unwritable", error=str(exc))
        return {"status": "unavailable", "reason": "index_root_unwritable"}

    env = _base_env(index_root)
    repos = await enumerate_app_accessible_repos(redis=ctx.get("redis"))
    started = time.monotonic()
    indexed = 0
    skipped = 0
    remaining = 0
    failed: list[dict[str, str]] = []
    considered = 0

    for repo in repos:
        if considered >= _MAX_REPOS_PER_RUN or (time.monotonic() - started) >= _RUN_BUDGET_S:
            remaining += 1
            continue
        parts = _split_full_name(repo.repo_full_name)
        if parts is None or repo.installation_id <= 0:
            failed.append({"repo": repo.repo_full_name, "reason": "invalid_repo"})
            continue
        considered += 1
        try:
            existing = await snap_repo.get(repo.repo_full_name)
        except Exception:
            logger.warning(
                "gitnexus.nightly.snapshot_get_failed",
                repo=repo.repo_full_name,
                exc_info=True,
            )
            existing = None

        try:
            token = await get_installation_token(repo.installation_id)
            owner, name = parts
            dest = _clone_dir(index_root, owner, name)
            sha = await sync_clone(owner=owner, name=name, dest=dest, token=token, env=env)
            if existing and existing.get("last_commit") == sha:
                skipped += 1
                logger.info("gitnexus.nightly.skip_current", repo=repo.repo_full_name)
                continue

            snapshot = await _index_one(
                clone=dest,
                alias=f"{owner}__{name}",
                last_commit=sha,
                env=env,
            )
            await snap_repo.upsert(
                repo_full_name=repo.repo_full_name,
                indexed_at=datetime.now(UTC),
                last_commit=snapshot["last_commit"],
                stats=snapshot["stats"],
                clusters=snapshot["clusters"],
                processes=snapshot["processes"],
            )
            indexed += 1
            logger.info(
                "gitnexus.nightly.indexed",
                repo=repo.repo_full_name,
                nodes=snapshot["stats"].get("nodes"),
                clusters=len(snapshot["clusters"]),
            )
        except Exception as exc:
            reason = str(exc)[:200]
            logger.warning(
                "gitnexus.nightly.repo_failed",
                repo=repo.repo_full_name,
                reason=reason,
                exc_info=True,
            )
            failed.append({"repo": repo.repo_full_name, "reason": reason})

    logger.info(
        "gitnexus.nightly.done",
        indexed=indexed,
        skipped=skipped,
        failed=len(failed),
        remaining=remaining,
    )
    return {
        "status": "completed",
        "indexed": indexed,
        "skipped": skipped,
        "failed": failed,
        "remaining": remaining,
    }
