"""Orchestrate the full migration review workflow for one repository.

Usage:
    python ops/prepare_review.py \\
        --repo "owner/name" \\
        --url "https://github.com/owner/name" \\
        --target path/to/file.py \\
        [--recipe recipes/assistants_to_responses.yaml]

Walks the target file through:
    detect → bind → graph → transform → verify → bundle

No commits.  No pushes.  No PRs.  Output goes to ``ops/review_bundle.md``.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path
from typing import Optional

# --- load .env exactly as the production CLI does -----------------------------
from dotenv import load_dotenv

load_dotenv(override=False)

# ---------------------------------------------------------------------------
# Project imports (after sys.path setup for ops/ scripts)
# ---------------------------------------------------------------------------

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deprecationbot.binder import detect_file_bound
from deprecationbot.grapher import build_units
from deprecationbot.transformer import (
    TransformResult,
    apply_transform,
    load_recipe,
    transform_unit,
)
from deprecationbot.verifier import (
    aggregate_reports,
    check_syntax,
    compare_invariants,
    extract_invariants,
    render_report,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def _unified_diff(original: str, migrated: str, *, fromfile: str, tofile: str) -> str:
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            migrated.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
        )
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare a Claude review bundle for a DeprecationBot migration.",
    )
    parser.add_argument("--repo", required=True, help="Repository full name (owner/name)")
    parser.add_argument("--url", required=True, help="Repository URL")
    parser.add_argument("--target", required=True, help="Path to the Python file to migrate")
    parser.add_argument(
        "--recipe",
        default="recipes/assistants_to_responses.yaml",
        help="Path to migration recipe YAML",
    )
    args = parser.parse_args()

    repo: str = args.repo
    url: str = args.url
    target: str = args.target
    recipe_path: str = args.recipe

    # ---- validate inputs ----------------------------------------------------
    if not Path(target).is_file():
        _fail(f"Target file not found: {target}")

    # ---- 1. detect + bind ---------------------------------------------------
    confirmed, rejected, unresolved = detect_file_bound(target)
    if not confirmed:
        _fail(f"No confirmed OpenAI Assistants API detections in {target}")

    print(f"Detections: {len(confirmed)} confirmed, {len(rejected)} rejected, "
          f"{len(unresolved)} unresolved")

    # ---- 2. graph -----------------------------------------------------------
    units = build_units(confirmed, {})
    total_units = len(units)
    print(f"Migration units: {total_units}")

    # ---- 3. transform -------------------------------------------------------
    recipe = load_recipe(recipe_path)
    original_source = Path(target).read_text(encoding="utf-8")
    current_source = original_source  # track cumulative changes

    verification_reports: list = []
    any_unit_verified = False
    transform_errors: list[str] = []
    deferred: list[str] = []

    for i, unit in enumerate(units, 1):
        print(f"  Transforming unit {i}/{total_units} ... ", end="", flush=True)
        result: TransformResult = transform_unit(unit, current_source, recipe)

        if result.status == "deferred":
            deferred.append(result.reason or "unknown")
            print("DEFERRED")
            continue
        elif result.status == "error":
            transform_errors.append(result.reason or "unknown")
            print("ERROR")
            continue

        if not result.new_source:
            print("(no output)")
            continue

        # --- syntax gate (Gate 5 equivalent) ---------------------------------
        ok_syntax, syn_err = check_syntax(result.new_source)
        if not ok_syntax:
            transform_errors.append(f"LLM output failed syntax check: {syn_err}")
            print("SYNTAX FAIL")
            continue

        # --- verify -----------------------------------------------------------
        old_inv = extract_invariants(current_source)
        new_inv = extract_invariants(result.new_source)
        report = compare_invariants(old_inv, new_inv)
        verification_reports.append(report)
        any_unit_verified = True

        # --- apply (in-memory only — never write to disk) --------------------
        current_source = apply_transform(current_source, unit, result.new_source)

        # --- final syntax gate (Gate 1 equivalent) ---------------------------
        ok_syntax, syn_err = check_syntax(current_source)
        if not ok_syntax:
            transform_errors.append(f"Final output failed syntax check: {syn_err}")
            print("FINAL SYNTAX FAIL")
            continue

        status = "PASS" if report.passed else "FAIL"
        print(status)

    # ---- 4. was anything actually changed? ----------------------------------
    if current_source == original_source:
        _fail(
            "No migration changes were produced. "
            "All units were either deferred, errored, or produced no diff."
        )

    if not any_unit_verified:
        _fail(
            "No migration units were successfully verified. "
            "All units were either deferred or errored."
        )

    # ---- 5. diff ------------------------------------------------------------
    diff_text = _unified_diff(
        original_source,
        current_source,
        fromfile=target,
        tofile=f"{target} (migrated)",
    )
    if not diff_text.strip():
        _fail("Generated diff is empty — no differences between original and migrated files.")

    # ---- 6. verification report (aggregate) ---------------------------------
    final_report = aggregate_reports(verification_reports)
    verification_md = render_report(final_report)

    # ---- 7. write migrated file to temp for bundle generator ----------------
    migrated_path = Path(target + ".migrated")
    migrated_path.write_text(current_source, encoding="utf-8")
    try:
        # Import pr_bundle's builder directly (no subprocess)
        from ops.pr_bundle import build_bundle

        bundle = build_bundle(
            repo=repo,
            url=url,
            original=target,
            migrated=str(migrated_path),
            diff=diff_text,
            verification=verification_md,
            report=None,
        )
        out_path = Path(__file__).resolve().parent / "review_bundle.md"
        out_path.write_text(bundle, encoding="utf-8")
    finally:
        migrated_path.unlink(missing_ok=True)

    # ---- 8. summary ---------------------------------------------------------
    orig_lines = len(original_source.splitlines())
    new_lines = len(current_source.splitlines())
    print()
    print(f"Repository:   {repo}")
    print(f"File:         {target}")
    print(f"Lines:        {orig_lines} → {new_lines}")
    print(f"Detections:   {len(confirmed)}")
    print(f"Units:        {total_units}")
    print(f"Verification: {'PASSED' if final_report.passed else 'FAILED'}")
    if deferred:
        print(f"Deferred:     {len(deferred)} unit(s)")
    if transform_errors:
        print(f"Errors:       {len(transform_errors)} unit(s)")
    print(f"Bundle:       {out_path}")


if __name__ == "__main__":
    main()