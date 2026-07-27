"""Discover candidate repositories using the GitHub code search.

Uses ``ops.ghcli.run_gh`` exclusively — no direct `gh` calls.
Writes deduplicated results to ``ops/discovered_repos.json``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# ops/ is not a package — resolve imports relative to project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ops.ghcli import run_gh, GhError

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_QUERIES = [
    '"client.beta.threads" language:python',
    '"beta.assistants.create" language:python',
    '"OpenAI-Beta: assistants=v2"',
    '"from openai import OpenAI" "threads.create" language:python',
    '"assistant_id" "thread_id" "runs.create" language:python',
]

_MAX_MATCHES = 100  # max results per query (GitHub cap is 1 000)

_OUT_PATH = Path(__file__).resolve().parent / "discovered_repos.json"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    seen: dict[str, dict] = {}  # full_name -> {full_name, url, matched_queries}

    for i, query in enumerate(_QUERIES, 1):
        print(f"DISCOVERING QUERY {i}/{len(_QUERIES)}")
        try:
            result = run_gh(
                ["search", "code", query, "--limit", str(_MAX_MATCHES), "--json", "repository"],
                cache=False,
            )
        except GhError as exc:
            print(f"  SKIPPED — gh error: {exc.stderr[:120] if exc.stderr else exc}")
            continue

        # result is a list of {repository: {name, fullName?, url?, ...}}
        if not isinstance(result, list):
            print(f"  SKIPPED — unexpected response type: {type(result).__name__}")
            continue

        count = 0
        for item in result:
            repo = item.get("repository", {})
            full_name = repo.get("nameWithOwner") or repo.get("fullName") or repo.get("name")
            url = repo.get("url") or f"https://github.com/{full_name}"
            if not full_name:
                continue

            if full_name not in seen:
                seen[full_name] = {
                    "full_name": full_name,
                    "url": url,
                    "matched_queries": [query],
                }
            else:
                seen[full_name]["matched_queries"].append(query)
            count += 1

        print(f"  FOUND {count} MATCHES")
        print(f"  DEDUPED TO {len(seen)} REPOS")

    repos = list(seen.values())
    _OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _OUT_PATH.write_text(json.dumps(repos, indent=2), encoding="utf-8")

    print(f"TOTAL UNIQUE REPOS: {len(repos)}")
    print(f"WRITTEN -> {_OUT_PATH}")


if __name__ == "__main__":
    main()