"""Generate a Markdown review bundle for a DeprecationBot migration.

Usage:
    python ops/pr_bundle.py \\
        --repo "owner/name" \\
        --url "https://github.com/owner/name" \\
        --original path/to/old.py \\
        --migrated path/to/new.py \\
        [--diff path/to/diff.patch] \\
        [--verification path/to/verification.md] \\
        [--report path/to/report.md]

Writes ``ops/review_bundle.md`` containing everything a reviewer
needs to evaluate the migration before a PR is opened.

Refuses to generate a bundle when no actual migration is detected.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from datetime import datetime, timezone
from pathlib import Path

_OUT_PATH = Path(__file__).resolve().parent / "review_bundle.md"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_optional(path: str | None) -> str | None:
    """Return file contents or *None* if path is empty / missing / unreadable."""
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _fenced(label: str, content: str) -> str:
    """Wrap *content* in a fenced code block with optional language label."""
    lang = f" {label}" if label else ""
    return f"```{lang}\n{content.rstrip()}\n```"


def _unified_diff(old_path: str, new_path: str) -> str:
    """Compute unified diff between two files (stdlib only)."""
    old = Path(old_path).read_text(encoding="utf-8")
    new = Path(new_path).read_text(encoding="utf-8")
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=old_path,
        tofile=new_path,
    )
    return "".join(diff)


def _fail(message: str) -> None:
    """Print error and exit non-zero."""
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# Bundle builder
# ---------------------------------------------------------------------------


def build_bundle(
    repo: str,
    url: str,
    original: str,
    migrated: str,
    diff: str,
    verification: str | None,
    report: str | None,
) -> str:
    """Return the complete review bundle as a Markdown string."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    original_text = Path(original).read_text(encoding="utf-8")
    migrated_text = Path(migrated).read_text(encoding="utf-8")

    orig_lines = len(original_text.splitlines())
    mig_lines = len(migrated_text.splitlines())

    parts: list[str] = []
    parts.append(f"# Migration Review — {repo}")
    parts.append("")
    parts.append(f"**Repository:** [{repo}]({url})  ")
    parts.append(f"**Generated:** {now}  ")
    parts.append("")
    parts.append("## Migration Summary")
    parts.append("")
    parts.append(f"- Files affected: 1")
    parts.append(f"- Lines changed: {orig_lines} → {mig_lines}")
    parts.append("")
    parts.append("## Original File")
    parts.append("")
    parts.append(_fenced("python", original_text))
    parts.append("")
    parts.append("## Migrated File")
    parts.append("")
    parts.append(_fenced("python", migrated_text))
    parts.append("")
    parts.append("## Unified Diff")
    parts.append("")
    parts.append(_fenced("diff", diff))
    parts.append("")
    parts.append("## Verification Results")
    parts.append("")
    if verification:
        parts.append(verification)
    else:
        parts.append("No verification report supplied.")
    parts.append("")
    parts.append("## Migration Report")
    parts.append("")
    if report:
        parts.append(report)
    else:
        parts.append("No migration report supplied.")
    parts.append("")
    parts.append("## Questions for Reviewer")
    parts.append("")
    parts.append("Please review:")
    parts.append("")
    parts.append("1. Is the migration technically correct?")
    parts.append("2. Are there unnecessary edits?")
    parts.append("3. Is anything risky?")
    parts.append("4. Would you merge this?")
    parts.append("5. Should this be submitted as a PR or discussed in an issue first?")
    parts.append("6. Rate merge probability (1–10).")
    parts.append("7. Suggest only changes that materially improve merge probability.")
    parts.append("")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a PR review bundle for a DeprecationBot migration.",
    )
    parser.add_argument("--repo", required=True, help="Repository full name (owner/name)")
    parser.add_argument("--url", required=True, help="Repository URL")
    parser.add_argument("--original", required=True, help="Path to original source file")
    parser.add_argument("--migrated", required=True, help="Path to migrated source file")
    parser.add_argument("--diff", default=None, help="Path to unified diff (optional)")
    parser.add_argument("--verification", default=None, help="Path to verification report (optional)")
    parser.add_argument("--report", default=None, help="Path to migration report (optional)")
    args = parser.parse_args()

    # ------------------------------------------------------------------
    # Validation — fail loudly before producing any output
    # ------------------------------------------------------------------

    # 1. Files must differ
    try:
        orig_bytes = Path(args.original).read_bytes()
        mig_bytes = Path(args.migrated).read_bytes()
    except OSError as exc:
        _fail(f"Cannot read input files: {exc}")

    if orig_bytes == mig_bytes:
        _fail(
            "No migration detected. "
            "Original and migrated files are byte-for-byte identical."
        )

    # 2. Diff must actually contain changes
    diff_text: str | None = _read_optional(args.diff)
    if args.diff is not None and (diff_text is None or diff_text.strip() == ""):
        _fail(
            f"Diff file '{args.diff}' was supplied but is empty. "
            "No code changes were detected."
        )

    # 3. If no diff supplied, generate one — and verify it's non-empty
    if diff_text is None:
        diff_text = _unified_diff(args.original, args.migrated)
        if diff_text.strip() == "":
            _fail(
                "Generated diff is empty — no differences between original "
                "and migrated files. Bundle not created."
            )

    # 4. Verification and report are optional — continue regardless

    verif_text = _read_optional(args.verification)
    report_text = _read_optional(args.report)

    # ------------------------------------------------------------------
    # All validations passed — produce the bundle
    # ------------------------------------------------------------------

    bundle = build_bundle(
        repo=args.repo,
        url=args.url,
        original=args.original,
        migrated=args.migrated,
        diff=diff_text,
        verification=verif_text,
        report=report_text,
    )

    _OUT_PATH.write_text(bundle, encoding="utf-8")
    print(f"Review bundle written → {_OUT_PATH}")


if __name__ == "__main__":
    main()