"""P0 spike (NEURA-637): prove Codex CLI + ChatGPT-account auth runs headless in a Modal sandbox.

This is a THROWAWAY de-risking spike, not production code. It validates the single
biggest unknown for the Background Coding Harness (NEURA-636 / project 015): can the
Codex CLI, authenticated with a *ChatGPT subscription* (OAuth, not an API key), run
non-interactively inside a Modal sandbox to clone a repo, edit it, and (optionally)
push a branch — and does the OAuth token refresh cleanly in that ephemeral environment?

What it proves
--------------
1. ChatGPT-account auth works headless: we inject the local ``~/.codex/auth.json``
   (``auth_mode=chatgpt``, ``tokens.{access_token,refresh_token,account_id}``) into the
   sandbox and let ``codex exec`` drive a turn. This is the exact token-broker contract
   the harness will later back with encrypted Postgres/Infisical storage.
2. ``codex exec --json`` streams a usable JSONL event log (the future bridge feed).
3. Token refresh: we diff ``last_refresh`` in auth.json before/after to see whether the
   CLI rotated the token in-sandbox (informs broker design — refresh in-sandbox and
   capture back, vs. pre-refresh server-side).

Run (auth + Modal creds come from Infisical)::

    # Safe dry-run: clone a PUBLIC repo, edit, run codex exec, NO push.
    infisical run -- uv run modal run scripts/spikes/p0_codex_modal.py

    # Full path: clone PRIVATE neura, edit, push a throwaway spike/* branch.
    infisical run -- uv run modal run scripts/spikes/p0_codex_modal.py --push

Cleanup: delete any ``spike/p0-codex-*`` branch this pushes, and ``modal app stop`` /
delete the spike app when done.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import subprocess
import time

import modal

CODEX_VERSION = "0.135.0"  # match the locally validated CLI
PUBLIC_REPO = "https://github.com/ColeMurray/background-agents.git"  # safe dry-run target
PRIVATE_REPO = "abhirupghosh/neura"  # full-path target (needs a write token)

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "curl", "ca-certificates", "openssh-client")
    .run_commands(
        "curl -fsSL https://deb.nodesource.com/setup_22.x | bash -",
        "apt-get install -y nodejs",
        f"npm install -g @openai/codex@{CODEX_VERSION}",
        "codex --version",
    )
)

app = modal.App("neura-p0-codex-spike")


@app.function(image=image, timeout=900)
def run_codex_in_sandbox(
    auth_json: str,
    repo_url: str,
    prompt: str,
    do_push: bool,
    github_token: str | None,
) -> dict:
    """Inside the Modal sandbox: place ChatGPT auth, clone, run codex exec, optionally push."""
    codex_home = "/root/.codex"
    os.makedirs(codex_home, exist_ok=True)
    auth_path = os.path.join(codex_home, "auth.json")
    with open(auth_path, "w") as f:
        f.write(auth_json)
    os.chmod(auth_path, 0o600)
    last_refresh_before = json.loads(auth_json).get("last_refresh")

    workdir = "/workspace/repo"
    os.makedirs("/workspace", exist_ok=True)

    # --- clone (token-authenticated for private repos) ---
    clone_url = repo_url
    if github_token and repo_url.startswith("https://github.com/"):
        clone_url = repo_url.replace(
            "https://github.com/", f"https://x-access-token:{github_token}@github.com/"
        )
    clone = subprocess.run(
        ["git", "clone", "--depth", "1", clone_url, workdir],
        capture_output=True,
        text=True,
    )
    if clone.returncode != 0:
        return {"stage": "clone", "ok": False, "stderr": clone.stderr[-2000:]}

    # --- drive Codex non-interactively ---
    # --dangerously-bypass-approvals-and-sandbox: Modal IS the external sandbox.
    jsonl_path = "/workspace/events.jsonl"
    last_msg_path = "/workspace/last_message.txt"
    env = {**os.environ, "CODEX_HOME": codex_home}
    t0 = time.time()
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
        )
    elapsed = round(time.time() - t0, 1)

    events = []
    with contextlib.suppress(FileNotFoundError), open(jsonl_path) as f:
        for raw in f:
            line = raw.strip()
            if line:
                with contextlib.suppress(json.JSONDecodeError):
                    events.append(json.loads(line))

    last_message = ""
    if os.path.exists(last_msg_path):
        with open(last_msg_path) as f:
            last_message = f.read()[:2000]

    diff = subprocess.run(
        ["git", "-C", workdir, "diff", "--stat"], capture_output=True, text=True
    ).stdout

    # --- token refresh check ---
    last_refresh_after = None
    with contextlib.suppress(Exception), open(auth_path) as f:
        last_refresh_after = json.load(f).get("last_refresh")

    result = {
        "stage": "exec",
        "ok": exec_proc.returncode == 0,
        "returncode": exec_proc.returncode,
        "elapsed_s": elapsed,
        "event_count": len(events),
        "event_types": sorted({e.get("type") or e.get("msg", {}).get("type", "?") for e in events}),
        "error_events": [
            e
            for e in events
            if (e.get("type") or e.get("msg", {}).get("type", "")) in ("error", "turn.failed")
        ],
        "last_message": last_message,
        "diff_stat": diff,
        "stderr_tail": exec_proc.stderr[-1500:] if exec_proc.stderr else "",
        "token_refreshed": bool(last_refresh_after and last_refresh_after != last_refresh_before),
        "last_refresh_before": last_refresh_before,
        "last_refresh_after": last_refresh_after,
        "pushed_branch": None,
    }

    # --- optional push to a throwaway branch ---
    if do_push and github_token:
        branch = f"spike/p0-codex-{int(time.time())}"
        cmds = [
            ["git", "-C", workdir, "config", "user.name", "neura-coding-harness[bot]"],
            ["git", "-C", workdir, "config", "user.email", "agent@abhirupghosh.com"],
            ["git", "-C", workdir, "checkout", "-b", branch],
            ["git", "-C", workdir, "add", "-A"],
            ["git", "-C", workdir, "commit", "-m", "chore: P0 codex-in-modal spike [NEURA-637]"],
            ["git", "-C", workdir, "push", "origin", branch],
        ]
        push_log = []
        for c in cmds:
            r = subprocess.run(c, capture_output=True, text=True)
            push_log.append({"cmd": " ".join(shlex.quote(x) for x in c), "rc": r.returncode})
            if r.returncode != 0:
                push_log[-1]["stderr"] = r.stderr[-800:]
                break
        else:
            result["pushed_branch"] = branch
        result["push_log"] = push_log

    return result


@app.local_entrypoint()
def main(push: bool = False, repo: str | None = None):
    """Resolve local ChatGPT auth + a GitHub token, then run the spike in a Modal sandbox."""
    auth_file = os.path.expanduser("~/.codex/auth.json")
    if not os.path.exists(auth_file):
        raise SystemExit("No ~/.codex/auth.json — run `codex login` (ChatGPT) first.")
    with open(auth_file) as f:
        auth_json = f.read()
    if json.loads(auth_json).get("auth_mode") != "chatgpt":
        print("WARNING: auth_mode is not 'chatgpt' — spike expects ChatGPT-account auth.")

    github_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not github_token:
        try:
            github_token = (
                subprocess.run(
                    ["gh", "auth", "token"], capture_output=True, text=True
                ).stdout.strip()
                or None
            )
        except FileNotFoundError:
            github_token = None

    if push:
        repo_url = f"https://github.com/{repo or PRIVATE_REPO}.git"
        if not github_token:
            raise SystemExit("--push needs a GitHub token (GITHUB_TOKEN/GH_TOKEN or gh).")
    else:
        repo_url = f"https://github.com/{repo}.git" if repo else PUBLIC_REPO

    prompt = (
        "Create a new file named SPIKE_NOTES.md at the repository root containing a single "
        "line: 'codex-p0-spike ok'. Make no other changes. Do not run tests or commands."
    )

    print(f"→ Modal spike: repo={repo_url} push={push} token={'yes' if github_token else 'no'}")
    res = run_codex_in_sandbox.remote(
        auth_json=auth_json,
        repo_url=repo_url,
        prompt=prompt,
        do_push=push,
        github_token=github_token,
    )
    print("\n===== P0 SPIKE RESULT =====")
    print(json.dumps({k: v for k, v in res.items() if k != "last_message"}, indent=2))
    print("\n--- codex last message ---")
    print(res.get("last_message", "")[:800])
