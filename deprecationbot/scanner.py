"""Discover candidate repos for migration via GitHub code/repo search."""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional


@dataclass
class RepoCandidate:
    """A repo that may contain deprecated API usage."""

    full_name: str
    stars: int
    last_push: str  # ISO-8601
    url: str
    match_count: int


# ---------------------------------------------------------------------------
# GitHub search
# ---------------------------------------------------------------------------

_SEARCH_QUERIES = [
    '"client.beta.threads" language:python',
    '"beta.assistants.create" language:python',
    '"OpenAI-Beta: assistants=v2"',
]


def search_github(query: str, max_results: int = 20) -> list[RepoCandidate]:
    """Run a GitHub code search via `gh search code` and parse results.

    Falls back gracefully on rate-limit or network errors.
    """
    candidates: list[RepoCandidate] = []

    result = subprocess.run(
        ["gh", "search", "code", query, "--limit", str(max_results), "--json",
         "repository,path"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        # Rate limited or network issue — return empty
        return candidates

    try:
        items = json.loads(result.stdout)
    except json.JSONDecodeError:
        return candidates

    seen: dict[str, RepoCandidate] = {}

    for item in items:
        repo_data = item.get("repository", {})
        name = repo_data.get("fullName", repo_data.get("name", ""))
        if not name:
            continue

        if name in seen:
            seen[name].match_count += 1
            continue

        # Short name from search results; we'll enrich via repo search
        candidates.append(
            RepoCandidate(
                full_name=name,
                stars=repo_data.get("stargazersCount", 0)
                or repo_data.get("stargazerCount", 0)
                or 0,
                last_push=repo_data.get("pushedAt", "")
                or repo_data.get("updatedAt", ""),
                url=f"https://github.com/{name}",
                match_count=1,
            )
        )
        seen[name] = candidates[-1]

    return candidates


def _enrich_candidate(candidate: RepoCandidate) -> None:
    """Enrich a candidate with star count and last_push from repo metadata."""
    result = subprocess.run(
        ["gh", "repo", "view", candidate.full_name, "--json",
         "stargazerCount,pushedAt"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return

    if data.get("stargazerCount"):
        candidate.stars = data["stargazerCount"]
    if data.get("pushedAt"):
        candidate.last_push = data["pushedAt"]


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

_MIN_STARS = 10
_MAX_STARS = 5000
_MAX_AGE_DAYS = 90


def rank_candidates(
    candidates: list[RepoCandidate],
) -> list[RepoCandidate]:
    """Sort candidates by merge likelihood and filter out unlikely targets.

    Criteria:
    - Stars between 10 and 5000
    - Pushed within last 90 days
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=_MAX_AGE_DAYS)

    ranked: list[RepoCandidate] = []
    for c in candidates:
        # Star filter
        if c.stars < _MIN_STARS or c.stars > _MAX_STARS:
            continue

        # Activity filter
        try:
            pushed = datetime.fromisoformat(
                c.last_push.replace("Z", "+00:00")
            )
        except (ValueError, AttributeError):
            continue

        if pushed < cutoff:
            continue

        ranked.append(c)

    # Sort by stars descending (higher stars = more likely to merge)
    ranked.sort(key=lambda c: c.stars, reverse=True)
    return ranked


# ---------------------------------------------------------------------------
# Dashboard data
# ---------------------------------------------------------------------------


def write_dashboard_data(
    candidates: list[RepoCandidate],
    prs_opened: int = 0,
    prs_merged: int = 0,
    out: str = "docs/data.json",
) -> None:
    """Write dashboard JSON for a public-facing status page."""
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)

    total_stars = sum(c.stars for c in candidates)

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sunset_date": "2026-08-26",
        "repos_affected": len(candidates),
        "total_stars_affected": total_stars,
        "prs_opened": prs_opened,
        "prs_merged": prs_merged,
        "top_repos": [
            {
                "name": c.full_name,
                "stars": c.stars,
                "url": c.url,
            }
            for c in candidates[:10]
        ],
    }

    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)