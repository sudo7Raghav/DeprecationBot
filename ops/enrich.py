"""Fetch raw repository metadata for every repo discovered by Task 2.

Reads ``ops/discovered_repos.json``, calls ``gh repo view`` exactly once
per repository, and writes ``ops/repos_metadata.json``.

No scoring.  No filtering.  No interpretation.  Just fetch and record.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# ops/ is not a package — resolve imports relative to project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ops.ghcli import run_gh, GhError

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_DISCOVERED = Path(__file__).resolve().parent / "discovered_repos.json"
_METADATA = Path(__file__).resolve().parent / "repos_metadata.json"

# ---------------------------------------------------------------------------
# Fields to request via `gh repo view --json`
# ---------------------------------------------------------------------------

# Core fields the next task needs for scoring
_CORE_JSON_FIELDS = (
    "stargazerCount",
    "pushedAt",
    "isArchived",
    "isFork",
    "primaryLanguage",
    "defaultBranchRef",
)

# Passively captured — included at no extra request cost
_PASSIVE_FIELDS = ("description", "licenseInfo", "owner")

_ALL_JSON_FIELDS = ",".join(_CORE_JSON_FIELDS + _PASSIVE_FIELDS)

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    # ---- load discovered repos -------------------------------------------
    print("LOADING DISCOVERED REPOSITORIES")
    discovered: list[dict] = json.loads(_DISCOVERED.read_text(encoding="utf-8"))
    total = len(discovered)

    records: list[dict] = []

    for i, repo in enumerate(discovered, 1):
        full_name: str = repo["full_name"]
        print(f"FETCHING {i}/{total}")

        # ---- fetch metadata (exactly 1 request per repo) -----------------
        try:
            result = run_gh(
                ["repo", "view", full_name, "--json", _ALL_JSON_FIELDS],
                cache=True,
            )
        except GhError as exc:
            records.append(
                {
                    "full_name": full_name,
                    "url": repo.get("url", ""),
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "core": None,
                    "core_passive": None,
                    "errors": {"core": str(exc.stderr or exc)},
                }
            )
            print("  FAILED")
            continue

        # result is a dict when --json is present
        assert isinstance(result, dict)

        # ---- map camelCase → snake_case ---------------------------------
        lang = result.get("primaryLanguage")
        lic = result.get("licenseInfo")
        owner = result.get("owner")
        branch = result.get("defaultBranchRef")

        core: dict = {
            "stargazer_count": result.get("stargazerCount"),
            "pushed_at": result.get("pushedAt"),
            "is_archived": result.get("isArchived"),
            "is_fork": result.get("isFork"),
            "primary_language": lang.get("name") if isinstance(lang, dict) else lang,
            "default_branch": (
                branch.get("name") if isinstance(branch, dict) else branch
            ),
        }

        core_passive: dict = {
            "description": result.get("description"),
            "license": lic.get("spdxId") if isinstance(lic, dict) else (
                lic.get("key") if isinstance(lic, dict) else lic
            ),
            "owner_login": owner.get("login") if isinstance(owner, dict) else owner,
        }

        records.append(
            {
                "full_name": full_name,
                "url": repo.get("url", ""),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "core": core,
                "core_passive": core_passive,
                "errors": {"core": None},
            }
        )
        print("  FETCHED")

    # ---- write --------------------------------------------------------------
    _METADATA.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"DONE — {len(records)} records written → {_METADATA}")


if __name__ == "__main__":
    main()