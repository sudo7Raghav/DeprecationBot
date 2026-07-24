from unittest.mock import patch, MagicMock
from deprecationbot.pr import (
    check_contributing, build_pr_body, PRBudget
)


def test_contributing_restriction_detected(tmp_path):
    (tmp_path / "CONTRIBUTING.md").write_text(
        "Please open an issue first before submitting a PR."
    )
    assert check_contributing(str(tmp_path)) is not None


def test_contributing_permissive_passes(tmp_path):
    (tmp_path / "CONTRIBUTING.md").write_text("PRs welcome! Run tests first.")
    assert check_contributing(str(tmp_path)) is None


def test_no_contributing_file_is_fine(tmp_path):
    assert check_contributing(str(tmp_path)) is None


def test_pr_body_includes_verification_and_link():
    class R:
        passed = True
        checks = []
    body = build_pr_body(1, R(), [], "2026-08-26")
    assert "2026-08-26" in body
    assert "DeprecationBot" in body


def test_budget_blocks_after_limit(tmp_path):
    b = PRBudget(
        state_path=str(tmp_path / "b.json"),
        max_prs_total=2,
        min_seconds_between=0,
    )
    assert b.can_open()[0]
    b.record()
    assert b.can_open()[0]
    b.record()
    assert b.can_open()[0] is False


def test_budget_enforces_delay(tmp_path):
    b = PRBudget(
        state_path=str(tmp_path / "b.json"),
        max_prs_total=10,
        min_seconds_between=300,
    )
    b.record()
    ok, reason = b.can_open()
    assert ok is False
    assert "wait" in reason.lower() or "seconds" in reason.lower()


def test_budget_persists_across_instances(tmp_path):
    p = str(tmp_path / "b.json")
    b1 = PRBudget(state_path=p, max_prs_total=5, min_seconds_between=0)
    b1.record()
    b1.record()
    b2 = PRBudget(state_path=p, max_prs_total=5, min_seconds_between=0)
    assert b2.count == 2


@patch("subprocess.run")
def test_fork_calls_gh(mock_run, tmp_path):
    from deprecationbot.pr import fork_and_clone
    mock_run.return_value = MagicMock(returncode=0, stdout="")
    # Create a subdirectory so fork_and_clone can find it
    (tmp_path / "repo").mkdir()
    fork_and_clone("owner/repo", str(tmp_path))
    args = mock_run.call_args[0][0]
    assert "gh" in args[0]
    assert "fork" in args
    # Regression: --default-branch-only was removed in gh CLI v2.45+
    assert "--default-branch-only" not in args
