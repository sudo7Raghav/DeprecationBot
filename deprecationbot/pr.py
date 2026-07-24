"""Fork, branch, commit, push, and open pull requests via the `gh` CLI."""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from typing import Optional

from deprecationbot.verifier import VerificationReport


# ---------------------------------------------------------------------------
# Contributing check
# ---------------------------------------------------------------------------

_RESTRICTION_PATTERNS = [
    "open an issue first",
    "discuss before",
    "no automated",
    "no bot",
    "automated pr",
    "automated pull",
    "bot-generated",
    "open a discussion",
]


def check_contributing(repo_dir: str) -> Optional[str]:
    """Scan for CONTRIBUTING.md and check for bot restrictions.

    Returns the matched phrase if a restriction is found, None otherwise.
    """
    candidates = [
        os.path.join(repo_dir, "CONTRIBUTING.md"),
        os.path.join(repo_dir, ".github", "CONTRIBUTING.md"),
    ]

    for path in candidates:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read().lower()
        except OSError:
            continue

        for pattern in _RESTRICTION_PATTERNS:
            if pattern in content:
                return pattern

    return None


# ---------------------------------------------------------------------------
# GitHub operations via `gh` CLI
# ---------------------------------------------------------------------------


def fork_and_clone(repo: str, workdir: str) -> str:
    """Fork a repo and clone it into workdir. Returns the local path."""
    result = subprocess.run(
        [
            "gh",
            "repo",
            "fork",
            repo,
            "--clone",
            "--remote",
            "--default-branch-only",
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh fork failed: {result.stderr.strip() or result.stdout.strip()}")

    # The clone creates a subdirectory named after the repo
    repo_name = repo.split("/")[-1]
    local_path = os.path.join(workdir, repo_name)
    if not os.path.isdir(local_path):
        raise RuntimeError(
            f"Expected cloned repo at {local_path}, but directory not found"
        )
    return local_path


def create_branch(repo_dir: str, name: str = "deprecationbot/assistants-migration") -> None:
    """Create and switch to a new branch."""
    # Checkout from default branch
    subprocess.run(
        ["git", "checkout", "-b", name],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )


def commit_changes(repo_dir: str, message: str, files: list[str]) -> None:
    """Stage and commit only the specified files."""
    if not files:
        return

    subprocess.run(
        ["git", "add", "--"] + files,
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )

    subprocess.run(
        ["git", "commit", "-m", message],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )


def open_pr(
    repo: str,
    repo_dir: str,
    branch: str,
    title: str,
    body_path: str,
) -> str:
    """Push branch to fork and open a PR. Returns the PR URL."""
    # Push to fork (origin remote is the fork after `gh repo fork`)
    push_result = subprocess.run(
        ["git", "push", "origin", branch],
        cwd=repo_dir,
        capture_output=True,
        text=True,
    )
    if push_result.returncode != 0:
        raise RuntimeError(f"git push failed: {push_result.stderr.strip()}")

    # Get the fork owner
    remote_result = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
    )
    fork_url = remote_result.stdout.strip()
    # Extract owner/repo from URL (handles https and git@ formats)
    fork_owner = ""
    if "github.com" in fork_url:
        # https://github.com/USER/REPO.git or git@github.com:USER/REPO.git
        parts = fork_url.rstrip("/").rstrip(".git").split("github.com")[-1]
        parts = parts.lstrip("/").lstrip(":")
        fork_owner = parts.split("/")[0] if "/" in parts else ""

    user = fork_owner or os.environ.get("USER", "unknown")
    head = f"{user}:{branch}"

    pr_result = subprocess.run(
        [
            "gh",
            "pr",
            "create",
            "--repo",
            repo,
            "--head",
            head,
            "--title",
            title,
            "--body-file",
            body_path,
        ],
        capture_output=True,
        text=True,
    )
    if pr_result.returncode != 0:
        raise RuntimeError(f"gh pr create failed: {pr_result.stderr.strip()}")

    return pr_result.stdout.strip()


# ---------------------------------------------------------------------------
# PR Body generation
# ---------------------------------------------------------------------------


def build_pr_body(
    unit_count: int,
    report: VerificationReport,
    deferred: list[str],
    sunset_date: str,
) -> str:
    """Generate the PR body as markdown."""
    lines = [
        "# Migration: Assistants API → Responses API",
        "",
        f"OpenAI has deprecated the Assistants API with a shutdown date of **{sunset_date}**.",
        "",
        "> OpenAI states: \"We will not provide an automated tool for migrating Threads to Conversations.\"",
        "",
        "This PR was generated by **DeprecationBot** to close that gap.",
        "",
        "## What Changed",
        f"- **{unit_count}** migration unit(s) found and transformed",
        "- `beta.assistants.create` → config inlined into `responses.create()`",
        "- `beta.threads.create()` → `conversations.create()`",
        "- `beta.threads.messages.create()` → `input=` parameter on `responses.create()`",
        "- `beta.threads.runs.create()` / `create_and_poll()` → `responses.create()`",
        "- `beta.threads.messages.list()` → `response.output_text`",
        "- Polling loops removed (responses.create returns completed result directly)",
        "",
        "**Note:** OpenAI's official guide recommends creating Prompt objects,",
        "but Prompts are dashboard-only (cannot be created via API) AND are",
        "themselves deprecated as of 2026-06-03. This PR instead inlines",
        "model/instructions/tools directly into `responses.create()`.",
        "",
    ]

    # Verification report
    lines.append(render_report_markdown(report))
    lines.append("")

    # Deferred units
    if deferred:
        lines.append("## Deferred (Requires Manual Review)")
        lines.append("")
        for item in deferred:
            lines.append(f"- {item}")
        lines.append("")

    # Footer
    lines.append("---")
    lines.append(
        f"*Generated by [DeprecationBot]"
        f"(https://github.com/raghav/DeprecationBot) "
        f"— a tool that automatically migrates Python codebases off "
        f"deprecated AI provider APIs.*"
    )

    return "\n".join(lines)


def render_report_markdown(report: VerificationReport) -> str:
    """Render verification report as markdown table."""
    lines = ["## Verification Report", ""]
    lines.append(
        f"**Overall result:** {'✅ PASSED' if report.passed else '❌ FAILED'}"
    )
    lines.append("")
    lines.append("| Check | Result | Detail |")
    lines.append("|-------|--------|--------|")

    for check in report.checks:
        status = "✅" if check.passed else "❌"
        lines.append(f"| {check.name} | {status} | {check.detail} |")

    lines.append("")
    verified = sum(1 for c in report.checks if c.passed)
    total = len(report.checks)
    lines.append(f"**Verified:** {verified}/{total} checks passed")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------


@dataclass
class PRBudget:
    """Rate limiter for PR creation to avoid GitHub spam detection.

    Persists state to a JSON file so it survives restarts.
    """

    max_prs_total: int = 20
    min_seconds_between: int = 300
    state_path: str = ".deprecationbot_budget.json"

    count: int = 0
    last_pr_time: float = 0.0

    def __post_init__(self):
        self._load()

    def _load(self) -> None:
        if os.path.isfile(self.state_path):
            try:
                with open(self.state_path, "r") as f:
                    data = json.load(f)
                self.count = data.get("count", 0)
                self.last_pr_time = data.get("last_pr_time", 0.0)
            except (json.JSONDecodeError, OSError):
                pass

    def _save(self) -> None:
        with open(self.state_path, "w") as f:
            json.dump(
                {"count": self.count, "last_pr_time": self.last_pr_time}, f
            )

    def can_open(self) -> tuple[bool, str]:
        """Check if a PR can be opened under the current budget.

        Returns (allowed, reason) where reason explains why not if allowed is False.
        """
        if self.count >= self.max_prs_total:
            return False, (
                f"PR budget exhausted: {self.count}/{self.max_prs_total} "
                f"PRs already opened"
            )

        if self.last_pr_time > 0:
            elapsed = time.time() - self.last_pr_time
            if elapsed < self.min_seconds_between:
                remaining = int(self.min_seconds_between - elapsed)
                return False, (
                    f"Must wait {remaining} more seconds before next PR "
                    f"(min {self.min_seconds_between}s between PRs)"
                )

        return True, "ok"

    def record(self) -> None:
        """Record that a PR was opened."""
        self.count += 1
        self.last_pr_time = time.time()
        self._save()