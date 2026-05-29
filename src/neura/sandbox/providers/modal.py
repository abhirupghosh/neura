"""``ModalSandboxProvider`` — Modal + Codex CLI background coding sandbox.

This is the production wrapper around the validated P0 spike
(``scripts/spikes/p0_codex_modal.py``, NEURA-637): a Modal image with the Codex
CLI, the actor's ChatGPT-account ``auth.json`` injected into ``CODEX_HOME``,
and ``codex exec --json`` driving a headless turn that clones → edits → pushes.

The chief P0 unknown — *Codex CLI authenticated by a ChatGPT subscription
running headless in a Modal sandbox* — passed; this module promotes that exact
recipe into a ``SandboxProvider``.

Importability contract
-----------------------
``modal`` is imported **lazily inside methods**, never at module top level, so
this file imports cleanly with no Modal creds present and tests can construct /
mock ``ModalSandboxProvider`` freely. The in-sandbox body lives in the
module-level :func:`run_codex_in_sandbox` (mirrors the spike) so it is unit
-testable without Modal and easy to mock at the call boundary.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import subprocess
from typing import Any

import structlog

from neura.config import Settings, get_settings
from neura.sandbox.providers.base import SandboxConfig, SandboxProvider, SandboxRunResult

log = structlog.get_logger(__name__)

# Apt + npm recipe proven in the P0 spike. Kept here as the single source of
# truth for the image so the provider and any Modal deploy script agree.
_IMAGE_APT = ("git", "curl", "ca-certificates", "openssh-client")


def _build_image(settings: Settings) -> Any:
    """Build the Modal image (Debian + Node 22 + Codex CLI). ``modal`` lazy.

    Mirrors the spike image: ``debian_slim`` + Node 22 + the pinned
    ``@openai/codex`` npm package. Pulled into its own function so it can be
    mocked and so ``modal`` stays out of module import.
    """
    import modal

    codex_version = settings.CODEX_CLI_VERSION
    return (
        modal.Image.debian_slim(python_version="3.12")
        .apt_install(*_IMAGE_APT)
        .run_commands(
            "curl -fsSL https://deb.nodesource.com/setup_22.x | bash -",
            "apt-get install -y nodejs",
            f"npm install -g @openai/codex@{codex_version}",
            "codex --version",
        )
    )


def run_codex_in_sandbox(
    *,
    auth_json: str | None,
    repo_url: str,
    branch: str,
    prompt: str,
    github_token: str | None,
    timeout_seconds: int,
) -> dict[str, Any]:
    """In-sandbox body: place auth, clone, run ``codex exec --json``, push.

    Runs *inside* the Modal sandbox (no ``modal`` import here — it executes in
    the remote container). Returns a plain dict the provider maps onto
    :class:`SandboxRunResult`. Mirrors the validated spike logic; never raises
    for a runtime failure — failures are encoded in the returned dict.
    """
    codex_home = "/root/.codex"
    os.makedirs(codex_home, exist_ok=True)
    if auth_json:
        auth_path = os.path.join(codex_home, "auth.json")
        with open(auth_path, "w") as f:
            f.write(auth_json)
        os.chmod(auth_path, 0o600)

    workdir = "/workspace/repo"
    os.makedirs("/workspace", exist_ok=True)

    # --- clone (token-authenticated for private repos) ---
    clone_url = repo_url
    if github_token and repo_url.startswith("https://github.com/"):
        clone_url = repo_url.replace(
            "https://github.com/", f"https://x-access-token:{github_token}@github.com/"
        )
    clone = subprocess.run(
        ["git", "clone", clone_url, workdir],
        capture_output=True,
        text=True,
    )
    if clone.returncode != 0:
        return {
            "ok": False,
            "error": f"clone failed: {clone.stderr[-2000:]}",
            "events": [],
            "last_message": "",
            "diff_stat": "",
            "pr_url": None,
        }

    # --- drive Codex non-interactively ---
    # --dangerously-bypass-approvals-and-sandbox: Modal IS the external sandbox.
    jsonl_path = "/workspace/events.jsonl"
    last_msg_path = "/workspace/last_message.txt"
    env = {**os.environ, "CODEX_HOME": codex_home}
    with open(jsonl_path, "w") as out:
        exec_proc = subprocess.run(
            [
                "codex",
                "exec",
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "-C",
                workdir,
                "-o",
                last_msg_path,
                prompt,
            ],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            timeout=timeout_seconds,
        )

    events: list[dict[str, Any]] = []
    with contextlib.suppress(FileNotFoundError), open(jsonl_path) as f:
        for raw in f:
            line = raw.strip()
            if line:
                with contextlib.suppress(json.JSONDecodeError):
                    events.append(json.loads(line))

    last_message = ""
    if os.path.exists(last_msg_path):
        with open(last_msg_path) as f:
            last_message = f.read()[:4000]

    diff_stat = subprocess.run(
        ["git", "-C", workdir, "diff", "--stat"], capture_output=True, text=True
    ).stdout

    runtime_ok = exec_proc.returncode == 0
    error: str | None = None
    if not runtime_ok:
        tail = exec_proc.stderr[-1500:] if exec_proc.stderr else ""
        error = f"codex exec exited {exec_proc.returncode}: {tail}"

    pr_url: str | None = None
    if runtime_ok and github_token:
        pr_url = _push_branch(workdir, branch, prompt)

    return {
        "ok": runtime_ok,
        "error": error,
        "events": events,
        "last_message": last_message,
        "diff_stat": diff_stat,
        "pr_url": pr_url,
    }


def _push_branch(workdir: str, branch: str, prompt: str) -> str | None:
    """Commit the working tree onto ``branch`` and push to ``origin``.

    Returns None when nothing was committed or the push failed — the provider
    treats a missing PR URL as "no PR opened", not a hard error. PR *creation*
    (gh/API) lands with the dispatch path; here we only ensure the branch is
    pushed so a PR can be opened against it.
    """
    commit_msg = f"chore: background coding session\n\n{prompt[:500]}"
    cmds = [
        ["git", "-C", workdir, "config", "user.name", "neura-coding-harness[bot]"],
        ["git", "-C", workdir, "config", "user.email", "agent@abhirupghosh.com"],
        ["git", "-C", workdir, "checkout", "-b", branch],
        ["git", "-C", workdir, "add", "-A"],
        ["git", "-C", workdir, "commit", "-m", commit_msg],
        ["git", "-C", workdir, "push", "origin", branch],
    ]
    for c in cmds:
        r = subprocess.run(c, capture_output=True, text=True)
        if r.returncode != 0:
            log.warning(
                "sandbox.push_step_failed",
                cmd=" ".join(shlex.quote(x) for x in c),
                rc=r.returncode,
                stderr=r.stderr[-500:],
            )
            return None
    return None


class ModalSandboxProvider(SandboxProvider):
    """Run a background coding session in a Modal sandbox.

    Boots a Modal app + image (Codex CLI), authenticates the Modal client from
    ``Settings`` (``MODAL_TOKEN_ID`` / ``MODAL_TOKEN_SECRET``), and executes
    :func:`run_codex_in_sandbox` remotely. ``modal`` is imported lazily inside
    the methods that touch it, so the class constructs in test environments
    with no Modal creds.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _set_modal_credentials(self) -> None:
        """Push Modal creds into the env Modal's client reads. ``modal`` lazy."""
        if self._settings.MODAL_TOKEN_ID:
            os.environ.setdefault("MODAL_TOKEN_ID", self._settings.MODAL_TOKEN_ID)
        if self._settings.MODAL_TOKEN_SECRET:
            os.environ.setdefault("MODAL_TOKEN_SECRET", self._settings.MODAL_TOKEN_SECRET)

    async def run_session(self, config: SandboxConfig) -> SandboxRunResult:
        if config.runtime != "codex":
            # OpenCode + Pi are imaged + selectable from P2; v1 is Codex-only.
            return SandboxRunResult(
                ok=False,
                branch=config.branch,
                error=f"runtime {config.runtime!r} not supported yet (P2); only 'codex' in v1",
            )

        try:
            import modal
        except ImportError as exc:  # pragma: no cover - exercised via mocking
            return SandboxRunResult(
                ok=False,
                branch=config.branch,
                error=f"modal is not installed: {exc}",
            )

        self._set_modal_credentials()
        repo_url = f"https://github.com/{config.repo_full_name}.git"
        timeout = self._settings.SANDBOX_RUN_TIMEOUT_SECONDS

        log.info(
            "sandbox.session_start",
            repo=config.repo_full_name,
            branch=config.branch,
            runtime=config.runtime,
            actor_user_id=config.actor_user_id,
            has_github_token=bool(config.github_token),
            has_codex_auth=bool(config.codex_auth_json),
        )

        try:
            app = modal.App(self._settings.MODAL_SANDBOX_APP_NAME)
            image = _build_image(self._settings)
            remote = app.function(image=image, timeout=timeout)(run_codex_in_sandbox)
            with app.run():
                raw: dict[str, Any] = await remote.remote.aio(
                    auth_json=config.codex_auth_json,
                    repo_url=repo_url,
                    branch=config.branch,
                    prompt=config.prompt,
                    github_token=config.github_token,
                    timeout_seconds=timeout,
                )
        except Exception as exc:  # provider/infra failure → structured result
            log.error("sandbox.session_failed", error=str(exc), repo=config.repo_full_name)
            return SandboxRunResult(
                ok=False,
                branch=config.branch,
                error=f"modal sandbox error: {exc}",
            )

        result = SandboxRunResult(
            ok=bool(raw.get("ok")),
            branch=config.branch,
            pr_url=raw.get("pr_url"),
            diff_stat=raw.get("diff_stat") or "",
            events=raw.get("events") or [],
            last_message=raw.get("last_message") or "",
            cost_usd=raw.get("cost_usd"),
            error=raw.get("error"),
        )
        log.info(
            "sandbox.session_done",
            repo=config.repo_full_name,
            branch=config.branch,
            ok=result.ok,
            event_count=len(result.events),
            pr_url=result.pr_url,
        )
        return result


__all__ = ["ModalSandboxProvider", "run_codex_in_sandbox"]
