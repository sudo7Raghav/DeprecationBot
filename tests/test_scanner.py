from unittest.mock import patch, MagicMock
from deprecationbot.scanner import rank_candidates, write_dashboard_data, RepoCandidate
import json


def _c(name, stars, days_ago):
    from datetime import datetime, timedelta, timezone
    return RepoCandidate(
        full_name=name, stars=stars,
        last_push=(datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(),
        url=f"https://github.com/{name}", match_count=3,
    )


def test_ranking_prefers_active_midsize():
    cands = [_c("a/huge", 90000, 5), _c("b/good", 800, 10), _c("c/dead", 50, 900)]
    ranked = rank_candidates(cands)
    assert ranked[0].full_name == "b/good"


def test_dead_repos_filtered():
    ranked = rank_candidates([_c("c/dead", 50, 900)])
    assert len(ranked) == 0


def test_dashboard_json_shape(tmp_path):
    out = tmp_path / "data.json"
    write_dashboard_data([_c("b/good", 800, 10)], prs_opened=5, out=str(out))
    d = json.loads(out.read_text())
    assert "sunset_date" in d and "repos_affected" in d
    assert d["prs_opened"] == 5