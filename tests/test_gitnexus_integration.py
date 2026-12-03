"""Tests for GitNexus integration: config files, hooks, and CLI validation."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _isolated_gitnexus_env(tmp_path: Path) -> dict[str, str]:
    """Point GitNexus at a registry containing only this checkout."""
    meta = json.loads((PROJECT_ROOT / ".gitnexus" / "meta.json").read_text())
    registry_dir = tmp_path / ".gitnexus"
    registry_dir.mkdir()
    registry = [
        {
            "name": "neura",
            "path": str(PROJECT_ROOT),
            "storagePath": str(PROJECT_ROOT / ".gitnexus"),
            "indexedAt": meta.get("indexedAt"),
            "lastCommit": meta.get("lastCommit"),
            "remoteUrl": meta.get("remoteUrl"),
            "stats": meta.get("stats", {}),
        }
    ]
    (registry_dir / "registry.json").write_text(json.dumps(registry), encoding="utf-8")

    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    return env


class TestMCPConfig:
    """Validate .mcp.json has correct GitNexus MCP server configuration."""

    @pytest.fixture()
    def mcp_config(self) -> dict:
        mcp_path = PROJECT_ROOT / ".mcp.json"
        assert mcp_path.exists(), ".mcp.json not found at project root"
        return json.loads(mcp_path.read_text())

    def test_mcp_json_is_valid(self, mcp_config: dict) -> None:
        assert "mcpServers" in mcp_config

    def test_gitnexus_server_present(self, mcp_config: dict) -> None:
        servers = mcp_config["mcpServers"]
        assert "gitnexus" in servers, "gitnexus MCP server not configured in .mcp.json"

    def test_gitnexus_server_type_is_stdio(self, mcp_config: dict) -> None:
        gn = mcp_config["mcpServers"]["gitnexus"]
        assert gn["type"] == "stdio"

    def test_gitnexus_server_uses_pinned_version(self, mcp_config: dict) -> None:
        gn = mcp_config["mcpServers"]["gitnexus"]
        assert gn["command"] == "npx"
        args = gn["args"]
        # Should contain a pinned version, not @latest
        version_arg = [a for a in args if "gitnexus@" in a]
        assert version_arg, "GitNexus version not pinned in MCP config args"
        assert "@latest" not in version_arg[0], "GitNexus should use pinned version, not @latest"

    def test_only_public_servers_configured(self, mcp_config: dict) -> None:
        """Outside contributors must be able to start every project MCP server."""
        servers = mcp_config["mcpServers"]
        assert set(servers) == {"gitnexus"}, f"Unexpected MCP servers: {sorted(servers)}"
        for server in servers.values():
            assert "headers" not in server, "Project MCP servers must not need credentials"

    def test_mcp_version_matches_ci(self, mcp_config: dict) -> None:
        ci = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text()
        pinned = next(a for a in mcp_config["mcpServers"]["gitnexus"]["args"] if "gitnexus@" in a)
        assert f"npm install -g {pinned}" in ci, "MCP GitNexus pin should match the CI pin"


class TestClaudeSettings:
    """Validate .claude/settings.json has correct hooks and permissions."""

    @pytest.fixture()
    def settings(self) -> dict:
        settings_path = PROJECT_ROOT / ".claude" / "settings.json"
        assert settings_path.exists(), ".claude/settings.json not found"
        return json.loads(settings_path.read_text())

    def test_settings_is_valid_json(self, settings: dict) -> None:
        assert "hooks" in settings
        assert "permissions" in settings

    def test_gitnexus_permissions_added(self, settings: dict) -> None:
        allow = settings["permissions"]["allow"]
        assert "Bash(npx gitnexus*)" in allow, "npx gitnexus permission not added"
        assert "Bash(gitnexus *)" in allow, "gitnexus CLI permission not added"
        assert "mcp__gitnexus__*" in allow, "GitNexus MCP tool permission not added"

    def test_existing_permissions_preserved(self, settings: dict) -> None:
        allow = settings["permissions"]["allow"]
        assert "Bash(git *)" in allow, "Git permission missing"
        assert "Bash(uv run pytest*)" in allow, "Test gate permission missing"
        assert "Bash(uv run ruff*)" in allow, "Lint gate permission missing"

    def test_no_private_service_permissions(self, settings: dict) -> None:
        allow = settings["permissions"]["allow"]
        private = [e for e in allow if any(k in e.lower() for k in ("greptile", "sentry", "slack"))]
        assert not private, f"Permissions for private services must stay removed: {private}"

    def test_every_hook_script_exists(self, settings: dict) -> None:
        for groups in settings["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    command = hook["command"]
                    if "/.claude/hooks/" not in command:
                        continue
                    name = command.split("/.claude/hooks/")[1].strip('"')
                    path = PROJECT_ROOT / ".claude" / "hooks" / name
                    assert path.exists(), f"Hook script {name} referenced but missing"

    def test_reindex_hook_in_post_tool_use(self, settings: dict) -> None:
        post_hooks = settings["hooks"]["PostToolUse"]
        edit_hooks = [h for h in post_hooks if h.get("matcher") == "Edit|MultiEdit|Write"]
        assert edit_hooks, "No PostToolUse hook for Edit|MultiEdit|Write"

        hook_commands = [hook["command"] for hook in edit_hooks[0]["hooks"]]
        reindex_hooks = [c for c in hook_commands if "post-edit-reindex.sh" in c]
        assert reindex_hooks, "post-edit-reindex.sh not found in PostToolUse hooks"

    def test_lint_hook_still_present(self, settings: dict) -> None:
        post_hooks = settings["hooks"]["PostToolUse"]
        edit_hooks = [h for h in post_hooks if h.get("matcher") == "Edit|MultiEdit|Write"]
        hook_commands = [hook["command"] for hook in edit_hooks[0]["hooks"]]
        lint_hooks = [c for c in hook_commands if "post-edit-lint.sh" in c]
        assert lint_hooks, "post-edit-lint.sh missing from PostToolUse hooks"

    def test_lint_hook_runs_before_reindex(self, settings: dict) -> None:
        post_hooks = settings["hooks"]["PostToolUse"]
        edit_hooks = [h for h in post_hooks if h.get("matcher") == "Edit|MultiEdit|Write"]
        hooks = edit_hooks[0]["hooks"]
        lint_idx = next(i for i, h in enumerate(hooks) if "post-edit-lint" in h["command"])
        reindex_idx = next(i for i, h in enumerate(hooks) if "post-edit-reindex" in h["command"])
        assert lint_idx < reindex_idx, "Lint hook should run before reindex hook"

    def test_reindex_hook_timeout(self, settings: dict) -> None:
        post_hooks = settings["hooks"]["PostToolUse"]
        edit_hooks = [h for h in post_hooks if h.get("matcher") == "Edit|MultiEdit|Write"]
        reindex = [h for h in edit_hooks[0]["hooks"] if "post-edit-reindex" in h["command"]]
        assert reindex[0]["timeout"] == 10, "Reindex hook timeout should be 10s"

    def test_branch_protection_hook_preserved(self, settings: dict) -> None:
        pre_hooks = settings["hooks"]["PreToolUse"]
        edit_pre = [h for h in pre_hooks if h.get("matcher") == "Edit|MultiEdit|Write"]
        assert edit_pre, "Branch protection PreToolUse hook missing"

    def test_session_start_hook_preserved(self, settings: dict) -> None:
        session_hooks = settings["hooks"]["SessionStart"]
        assert session_hooks, "SessionStart hooks missing"

    def test_deny_rules_preserved(self, settings: dict) -> None:
        deny = settings["permissions"]["deny"]
        assert "Bash(git push * main)" in deny
        assert "Bash(git push * develop)" in deny


class TestReindexHook:
    """Validate the post-edit-reindex.sh hook script."""

    @pytest.fixture()
    def hook_path(self) -> Path:
        return PROJECT_ROOT / ".claude" / "hooks" / "post-edit-reindex.sh"

    def test_hook_exists(self, hook_path: Path) -> None:
        assert hook_path.exists(), "post-edit-reindex.sh not found"

    def test_hook_is_executable(self, hook_path: Path) -> None:
        mode = hook_path.stat().st_mode
        assert mode & stat.S_IXUSR, "post-edit-reindex.sh is not executable"

    def test_hook_reads_stdin_json(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        assert "$(cat)" in content or "INPUT=$(cat)" in content, (
            "Hook should read from stdin like post-edit-lint.sh"
        )

    def test_hook_handles_file_path_variants(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        assert ".tool_input.file_path" in content, "Hook should handle file_path"
        assert ".tool_input.filePath" in content, "Hook should handle filePath (camelCase)"

    def test_hook_filters_source_extensions(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        for ext in ("py", "ts", "tsx", "js", "jsx"):
            assert ext in content, f"Hook should filter for .{ext} files"

    def test_hook_uses_flock(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        assert "flock" in content, "Hook should use flock for concurrency protection"

    def test_hook_uses_skip_agents_md(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        assert "--skip-agents-md" in content, (
            "Hook should use --skip-agents-md to avoid modifying CLAUDE.md/AGENTS.md on every edit"
        )

    def test_hook_checks_gitnexus_installed(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        assert "command -v gitnexus" in content or "which gitnexus" in content, (
            "Hook should check if gitnexus is installed before running"
        )

    def test_hook_checks_index_exists(self, hook_path: Path) -> None:
        content = hook_path.read_text()
        assert ".gitnexus" in content, "Hook should check if .gitnexus/ index exists"

    def test_hook_exits_cleanly_for_non_source_files(self) -> None:
        """Hook should exit 0 for non-source files (e.g. .md, .json)."""
        hook_path = PROJECT_ROOT / ".claude" / "hooks" / "post-edit-reindex.sh"
        input_json = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": "README.md"}})
        result = subprocess.run(
            ["bash", str(hook_path)],
            input=input_json,
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 0, f"Hook failed for non-source file: {result.stderr}"

    def test_hook_exits_cleanly_for_empty_input(self) -> None:
        """Hook should exit 0 when no file_path is provided."""
        hook_path = PROJECT_ROOT / ".claude" / "hooks" / "post-edit-reindex.sh"
        input_json = json.dumps({"tool_name": "Edit", "tool_input": {}})
        result = subprocess.run(
            ["bash", str(hook_path)],
            input=input_json,
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 0, f"Hook failed for empty input: {result.stderr}"


class TestSessionStartHook:
    """Validate session-start-context.sh GitNexus additions."""

    @pytest.fixture()
    def hook_content(self) -> str:
        hook_path = PROJECT_ROOT / ".claude" / "hooks" / "session-start-context.sh"
        assert hook_path.exists()
        return hook_path.read_text()

    def test_gitnexus_freshness_check(self, hook_content: str) -> None:
        assert "gitnexus" in hook_content.lower() or ".gitnexus" in hook_content, (
            "Session start hook should include GitNexus freshness check"
        )

    def test_checks_graph_age(self, hook_content: str) -> None:
        assert "mmin" in hook_content, "Should check graph file age with find -mmin"

    def test_background_rebuild_on_stale(self, hook_content: str) -> None:
        assert "gitnexus analyze" in hook_content, (
            "Should trigger gitnexus analyze when graph is stale"
        )

    def test_uses_skip_agents_md(self, hook_content: str) -> None:
        assert "--skip-agents-md" in hook_content, (
            "Session start should use --skip-agents-md for background rebuilds"
        )

    def test_context_loading_with_timeout(self, hook_content: str) -> None:
        assert "timeout" in hook_content, (
            "Context loading should use timeout to avoid npx cold-start latency"
        )

    def test_graceful_fallback_no_gitnexus(self, hook_content: str) -> None:
        assert "command -v gitnexus" in hook_content or "command -v npx" in hook_content, (
            "Should gracefully handle missing gitnexus installation"
        )

    def test_original_git_context_preserved(self, hook_content: str) -> None:
        assert "git branch --show-current" in hook_content, "Original git context loading missing"
        assert "git log --oneline" in hook_content, "Original commit history loading missing"

    def test_original_pr_check_preserved(self, hook_content: str) -> None:
        assert "gh pr view" in hook_content, "Original PR check missing"

    def test_points_at_agents_md(self, hook_content: str) -> None:
        assert "AGENTS.md" in hook_content, "Session start should point agents at AGENTS.md"

    def test_no_ticket_ritual(self, hook_content: str) -> None:
        assert "Active Ticket" not in hook_content, "Issue-tracking ritual must stay removed"
        assert "SAI|ENG|DEV" not in hook_content, "Linear ticket ids must stay removed"

    def test_runs_cleanly_without_optional_tools(self, tmp_path: Path) -> None:
        """Without gh or gitnexus on PATH the hook still exits 0 and emits context."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        for tool in ("git", "wc", "head", "grep", "tr", "find", "jq", "cat"):
            found = shutil.which(tool)
            if found:
                (bin_dir / tool).symlink_to(found)
        hook_path = PROJECT_ROOT / ".claude" / "hooks" / "session-start-context.sh"
        result = subprocess.run(
            [shutil.which("bash") or "bash", str(hook_path)],
            capture_output=True,
            text=True,
            timeout=15,
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PATH": str(bin_dir)},
        )
        assert result.returncode == 0, f"Session start hook failed: {result.stderr}"
        assert '"hookEventName":"SessionStart"' in result.stdout
        assert "AGENTS.md" in result.stdout


class TestPrePRReviewer:
    """Validate pre-pr-reviewer.md has GitNexus impact analysis."""

    @pytest.fixture()
    def reviewer_content(self) -> str:
        path = PROJECT_ROOT / ".claude" / "agents" / "pre-pr-reviewer.md"
        assert path.exists()
        return path.read_text()

    def test_has_frontmatter(self, reviewer_content: str) -> None:
        assert reviewer_content.startswith("---\nname: pre-pr-reviewer\n")

    def test_no_private_services(self, reviewer_content: str) -> None:
        assert "Greptile" not in reviewer_content
        assert "AGENTS.md" in reviewer_content, "Reviewer should defer to AGENTS.md gates"

    def test_gitnexus_is_optional(self, reviewer_content: str) -> None:
        assert "optional" in reviewer_content.lower()

    def test_impact_analysis_section(self, reviewer_content: str) -> None:
        assert "Impact Analysis" in reviewer_content, (
            "Pre-PR reviewer should have Impact Analysis section"
        )

    def test_gitnexus_impact_command(self, reviewer_content: str) -> None:
        assert "gitnexus impact" in reviewer_content, (
            "Pre-PR reviewer should reference gitnexus impact command"
        )

    def test_detect_changes_command(self, reviewer_content: str) -> None:
        assert "detect_changes" in reviewer_content, (
            "Pre-PR reviewer should reference detect_changes"
        )

    def test_risk_levels_mentioned(self, reviewer_content: str) -> None:
        assert "CRITICAL" in reviewer_content or "HIGH" in reviewer_content, (
            "Pre-PR reviewer should mention risk levels"
        )

    def test_original_checklist_preserved(self, reviewer_content: str) -> None:
        for section in ("Correctness", "Security", "Testing", "Code Quality", "Architecture"):
            assert section in reviewer_content, f"Original review section '{section}' missing"


class TestNoPrivateWorkflow:
    """Shipped agent config must not depend on services outside contributors cannot use."""

    PRIVATE_MARKERS = ("greptile", "/log-bug", "/update-ticket", "linear-id", "workbench")

    def test_agent_and_command_files_are_public(self) -> None:
        files = [
            *(PROJECT_ROOT / ".claude" / "agents").glob("*.md"),
            *(PROJECT_ROOT / ".claude" / "commands").glob("*.md"),
            *(PROJECT_ROOT / ".claude" / "hooks").glob("*.sh"),
        ]
        assert files, "Expected shipped .claude files"
        for path in files:
            content = path.read_text().lower()
            hits = [m for m in self.PRIVATE_MARKERS if m in content]
            assert not hits, f"{path.relative_to(PROJECT_ROOT)} references {hits}"


class TestGitIgnore:
    """Validate .gitignore includes .gitnexus."""

    def test_gitnexus_in_gitignore(self) -> None:
        gitignore_path = PROJECT_ROOT / ".gitignore"
        content = gitignore_path.read_text()
        assert ".gitnexus" in content, ".gitnexus not found in .gitignore"


@pytest.mark.skipif(
    shutil.which("gitnexus") is None,
    reason="gitnexus CLI not installed",
)
class TestGitNexusCLI:
    """Validate GitNexus CLI is installed and functional."""

    def test_gitnexus_installed(self) -> None:
        result = subprocess.run(
            ["gitnexus", "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, f"gitnexus --version failed: {result.stderr}"

    def test_gitnexus_index_exists(self) -> None:
        gitnexus_dir = PROJECT_ROOT / ".gitnexus"
        assert gitnexus_dir.exists(), ".gitnexus/ directory not found — run `gitnexus analyze`"

    def test_gitnexus_status(self, tmp_path: Path) -> None:
        result = subprocess.run(
            ["gitnexus", "status"],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(PROJECT_ROOT),
            env=_isolated_gitnexus_env(tmp_path),
        )
        assert result.returncode == 0, f"gitnexus status failed: {result.stderr}"

    def test_gitnexus_query_returns_json(self, tmp_path: Path) -> None:
        result = subprocess.run(
            ["gitnexus", "query", "Settings"],
            capture_output=True,
            text=True,
            timeout=45,
            cwd=str(PROJECT_ROOT),
            env=_isolated_gitnexus_env(tmp_path),
        )
        assert result.returncode == 0, f"gitnexus query failed: {result.stderr}"
        data = json.loads(result.stdout)
        assert "processes" in data or "definitions" in data, (
            "Query output should contain processes or definitions"
        )

    def test_gitnexus_impact_returns_json(self, tmp_path: Path) -> None:
        result = subprocess.run(
            ["gitnexus", "impact", "Settings"],
            capture_output=True,
            text=True,
            timeout=45,
            cwd=str(PROJECT_ROOT),
            env=_isolated_gitnexus_env(tmp_path),
        )
        assert result.returncode == 0, f"gitnexus impact failed: {result.stderr}"
        data = json.loads(result.stdout)
        assert "target" in data, "Impact output should contain target"
        assert "risk" in data, "Impact output should contain risk level"

    def test_gitnexus_context_returns_json(self, tmp_path: Path) -> None:
        result = subprocess.run(
            ["gitnexus", "context", "Settings"],
            capture_output=True,
            text=True,
            timeout=45,
            cwd=str(PROJECT_ROOT),
            env=_isolated_gitnexus_env(tmp_path),
        )
        assert result.returncode == 0, f"gitnexus context failed: {result.stderr}"
        data = json.loads(result.stdout)
        assert "symbol" in data or "callers" in data or "callees" in data, (
            "Context output should contain symbol info"
        )

    def test_gitnexus_analyze_noop_when_fresh(self, tmp_path: Path) -> None:
        """Re-running analyze when nothing changed should succeed."""
        result = subprocess.run(
            ["gitnexus", "analyze", "--skip-agents-md"],
            capture_output=True,
            text=True,
            timeout=90,
            cwd=str(PROJECT_ROOT),
            env=_isolated_gitnexus_env(tmp_path),
        )
        assert result.returncode == 0, f"gitnexus analyze failed: {result.stderr}"


class TestAgentDocs:
    """AGENTS.md holds the rules and the optional GitNexus guide; CLAUDE.md points at it."""

    def test_agents_md_has_optional_gitnexus_section(self) -> None:
        content = (PROJECT_ROOT / "AGENTS.md").read_text()
        assert "## GitNexus (optional)" in content, "AGENTS.md should describe GitNexus"
        assert "--skip-agents-md" in content, "Analyze must not rewrite AGENTS.md"

    def test_agents_md_has_tool_reference(self) -> None:
        content = (PROJECT_ROOT / "AGENTS.md").read_text()
        for tool in ("query", "context", "impact", "detect_changes"):
            assert f"gitnexus {tool}" in content, f"AGENTS.md should reference 'gitnexus {tool}'"

    def test_agents_md_lists_ci_gates(self) -> None:
        content = (PROJECT_ROOT / "AGENTS.md").read_text()
        for gate in (
            "uv run ruff check src tests",
            "uv run ruff format --check src tests",
            "uv run pytest",
            "uv run neura docs check --format json",
            "bunx tsc --noEmit -p .",
            "bun run test:ci",
        ):
            assert gate in content, f"AGENTS.md should list the CI gate '{gate}'"

    def test_claude_md_defers_to_agents_md(self) -> None:
        content = (PROJECT_ROOT / "CLAUDE.md").read_text()
        assert "[AGENTS.md](AGENTS.md)" in content, "CLAUDE.md should reference AGENTS.md"
        assert "MUST run impact analysis" not in content, "GitNexus is optional, not mandatory"

    def test_claude_md_preserves_original_content(self) -> None:
        content = (PROJECT_ROOT / "CLAUDE.md").read_text()
        assert "# Neura" in content, "Original CLAUDE.md header missing"
        assert "## Quick Reference" in content, "Original Quick Reference section missing"
        assert "## Project Structure" in content, "Original Project Structure section missing"
        assert "uv run pytest" in content, "Original test command missing"
