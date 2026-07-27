"""Command-line interface for DeprecationBot — wire all components together."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

import click
from rich.console import Console
from rich.table import Table

from deprecationbot.detector import detect_file, detect_repo
from deprecationbot.binder import detect_file_bound
from deprecationbot.grapher import build_units
from deprecationbot.transformer import (
    load_recipe,
    transform_unit,
    apply_transform,
    TransformResult,
)
from deprecationbot.verifier import (
    check_syntax,
    extract_invariants,
    compare_invariants,
    aggregate_reports,
    render_report,
)
from deprecationbot.pr import (
    check_contributing,
    fork_and_clone,
    create_branch,
    commit_changes,
    open_pr,
    build_pr_body,
    PRBudget,
)
from deprecationbot.scanner import (
    search_github,
    rank_candidates,
    write_dashboard_data,
)

console = Console()

# Exit codes
EXIT_SUCCESS = 0
EXIT_VERIFY_FAILED = 1
EXIT_SAFETY_TRIP = 2
EXIT_NOTHING_DETECTED = 3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _print_detections_table(
    confirmed, rejected, unresolved, title="Detections"
) -> None:
    """Print a rich table of detection results."""
    total = len(confirmed) + len(rejected) + len(unresolved)
    if total == 0:
        console.print(f"[yellow]No detections found.[/yellow]")
        return

    table = Table(title="Deprecated API Calls Found")
    table.add_column("File", style="dim", min_width=30, max_width=60)
    table.add_column("Line", justify="right")
    table.add_column("API Call", style="cyan", min_width=30)
    table.add_column("Status")

    for d in confirmed:
        table.add_row(d.file_path, str(d.line), d.dotted_path, "✅ confirmed")

    for d in rejected:
        table.add_row(
            d.file_path, str(d.line), d.dotted_path, "❌ rejected (not OpenAI)"
        )

    for d in unresolved:
        table.add_row(
            d.file_path,
            str(d.line),
            d.dotted_path,
            "⚠️  unresolved",
        )

    parts = [f"{len(confirmed)} call{'s' if len(confirmed) != 1 else ''} found"]
    if rejected:
        parts.append(f"{len(rejected)} rejected")
    if unresolved:
        parts.append(f"{len(unresolved)} unresolved")
    console.print("  " + " · ".join(parts))


def _print_units_table(units) -> None:
    """Print a rich table of migration units."""
    if not units:
        console.print("[yellow]No migration units formed.[/yellow]")
        return

    table = Table(title="Migration Units")
    table.add_column("Unit", justify="right")
    table.add_column("Detections", justify="right")
    table.add_column("Complete")
    table.add_column("Assistant Var")
    table.add_column("Thread Var")
    table.add_column("Run Var")

    for i, u in enumerate(units, 1):
        table.add_row(
            str(i),
            str(len(u.detections)),
            "✅" if u.is_complete else "⚠️  partial",
            u.assistant_var or "-",
            u.thread_var or "-",
            u.run_var or "-",
        )

    console.print(table)
    console.print(f"Total: {len(units)} unit(s)")


# ---------------------------------------------------------------------------
# CLI Commands
# ---------------------------------------------------------------------------


@click.group()
@click.option("--verbose", is_flag=True, help="Verbose output.")
@click.option("--json", "json_output", is_flag=True, help="Machine-readable JSON output.")
@click.pass_context
def cli(ctx, verbose, json_output):
    """DeprecationBot — Automatically migrate off deprecated AI provider APIs."""
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose
    ctx.obj["json_output"] = json_output


@cli.command()
@click.argument("path", type=click.Path(exists=True))
@click.pass_context
def scan(ctx, path):
    """Detect deprecated API calls, bind, and group. No changes made."""
    verbose = ctx.obj.get("verbose", False)
    json_output = ctx.obj.get("json_output", False)

    path_obj = Path(path)
    if path_obj.is_file():
        confirmed, rejected, unresolved = detect_file_bound(str(path_obj))
        if not confirmed:
            if json_output:
                console.print(json.dumps({"units": 0, "detections": 0}))
            else:
                console.print(
                    "[dim]No OpenAI Assistants API usage detected in "
                    f"{path_obj}[/dim]"
                )
            sys.exit(EXIT_NOTHING_DETECTED)

        if json_output:
            console.print(
                json.dumps(
                    {
                        "confirmed": [
                            {
                                "file": d.file_path,
                                "line": d.line,
                                "path": d.dotted_path,
                                "surface": d.surface,
                            }
                            for d in confirmed
                        ],
                        "rejected": len(rejected),
                        "unresolved": len(unresolved),
                    },
                    indent=2,
                )
            )
        else:
            _print_detections_table(confirmed, rejected, unresolved)

        # Group into units (shown only in verbose mode)
        if verbose:
            units = build_units(confirmed, {})
            if not json_output:
                _print_units_table(units)

        # Next-step hint
        if not json_output:
            console.print(
                "\n[dim]Run [bold]deprecationbot migrate <path>[/bold] "
                "for a dry-run preview.[/dim]"
            )
        sys.exit(EXIT_SUCCESS)

    else:
        # Directory scan
        raw = detect_repo(str(path_obj))
        if not raw:
            if json_output:
                console.print(json.dumps({"units": 0, "detections": 0}))
            else:
                console.print("[yellow]No detections found in repo.[/yellow]")
            sys.exit(EXIT_NOTHING_DETECTED)

        console.print(f"Raw detections: {len(raw)} (binding not applied for directory scans yet)")
        sys.exit(EXIT_SUCCESS)


@cli.command()
@click.argument("path", type=click.Path(exists=True))
@click.option("--write", is_flag=True, help="Apply changes to files.")
@click.option("--recipe", "recipe_path", default="recipes/assistants_to_responses.yaml",
              help="Path to migration recipe YAML.")
@click.pass_context
def migrate(ctx, path, write, recipe_path):
    """Full pipeline: detect → group → transform → verify."""
    verbose = ctx.obj.get("verbose", False)

    path_obj = Path(path)
    recipe = load_recipe(recipe_path)

    if path_obj.is_file():
        confirmed, rejected, unresolved = detect_file_bound(str(path_obj))
        if not confirmed:
            console.print("[yellow]No confirmed detections.[/yellow]")
            sys.exit(EXIT_NOTHING_DETECTED)

        if verbose:
            console.print(f"Found {len(confirmed)} confirmed detections")

        units = build_units(confirmed, {})
        if verbose:
            console.print(f"Formed {len(units)} migration unit(s)")

        source = path_obj.read_text(encoding="utf-8")

        console.print("\n[bold]  Migrating...[/bold]")

        any_error = False
        for i, unit in enumerate(units, 1):
            result = transform_unit(unit, source, recipe)

            if result.status == "deferred":
                # Rewrite the internal reason for user display
                if "file_exceeds_safe_size" in (result.reason or ""):
                    lines = len(source.splitlines())
                    console.print(
                        f"  [yellow]⚠️  Deferred — file too large ({lines} lines). "
                        f"DeprecationBot safely handles files up to 250 lines.[/yellow]"
                    )
                    console.print(
                        "  [dim]This file will be listed in the PR body for "
                        "manual review.[/dim]"
                    )
                else:
                    console.print(
                        f"  [yellow]⚠️  Skipped — {result.reason}[/yellow]"
                    )
                continue
            elif result.status == "error":
                console.print(f"  [red]Failed — {result.reason}[/red]")
                any_error = True
                continue

            # Show the generated output first, then verify
            if result.new_source:
                if write:
                    pass  # Will write after verification passes
                else:
                    # Dry run — show diff
                    final = apply_transform(source, unit, result.new_source)
                    console.print("[dim]--- Dry run diff ---[/dim]")
                    import difflib

                    diff = difflib.unified_diff(
                        source.splitlines(keepends=True),
                        final.splitlines(keepends=True),
                        fromfile=str(path_obj),
                        tofile=str(path_obj) + " (migrated)",
                    )
                    console.print("".join(diff))

            # Verify
            old_inv = extract_invariants(source)
            new_inv = extract_invariants(result.new_source or "")
            report = compare_invariants(old_inv, new_inv)

            console.print(render_report(report))

            if not report.passed:
                console.print(
                    "\n[bold red]⚠️  Verification found differences.[/bold red] "
                    "[dim]Changes not applied. Review the diff above first.[/dim]"
                )
                if write:
                    console.print(
                        "[dim]If the diff looks correct, run without --write "
                        "to preview, then with --write to apply.[/dim]"
                    )
                sys.exit(EXIT_VERIFY_FAILED)

            if write and result.new_source:
                final = apply_transform(source, unit, result.new_source)
                path_obj.write_text(final, encoding="utf-8")
                console.print(f"[green]  ✔  Written to {path_obj}[/green]")

        if any_error:
            console.print(
                f"\n[bold red]  Migration could not complete.[/bold red] "
                f"[dim]See errors above. No files were modified.[/dim]"
            )
            sys.exit(EXIT_VERIFY_FAILED)

        console.print(
            f"\n[dim]── Migration preview complete ──[/dim]"
        )
        console.print(
            f"  [dim]No files were modified. "
            f"Run with [bold]--write[/bold] to apply changes.[/dim]"
        )
        console.print(
            f"  [dim]Then run [bold]python ops/prepare_review.py[/bold] "
            f"to generate a review bundle.[/dim]"
        )
        sys.exit(EXIT_SUCCESS)

    else:
        console.print("[yellow]Directory migration not yet implemented. Use a single file.[/yellow]")
        sys.exit(EXIT_NOTHING_DETECTED)


@cli.command()
@click.argument("old_file", type=click.Path(exists=True))
@click.argument("new_file", type=click.Path(exists=True))
def verify(old_file, new_file):
    """Standalone invariant comparison between two files."""
    old_source = Path(old_file).read_text(encoding="utf-8")
    new_source = Path(new_file).read_text(encoding="utf-8")

    old_inv = extract_invariants(old_source)
    new_inv = extract_invariants(new_source)

    report = compare_invariants(old_inv, new_inv)
    console.print(render_report(report))

    sys.exit(EXIT_SUCCESS if report.passed else EXIT_VERIFY_FAILED)


@cli.command()
@click.option("--limit", default=20, help="Max results per query.")
@click.option("--out", default="work/candidates.json", help="Output JSON path.")
def search(limit, out):
    """Find candidate repos using GitHub code search."""
    all_candidates = []

    queries = [
        '"client.beta.threads" language:python',
        '"beta.assistants.create" language:python',
    ]

    for query in queries:
        console.print(f"[dim]Searching: {query}[/dim]")
        candidates = search_github(query, max_results=limit)
        all_candidates.extend(candidates)
        console.print(f"  Found {len(candidates)} results")

    # Deduplicate by full_name
    seen: dict[str, RepoCandidate] = {}  # noqa: F821
    from deprecationbot.scanner import RepoCandidate
    for c in all_candidates:
        if c.full_name in seen:
            seen[c.full_name].match_count += c.match_count
        else:
            seen[c.full_name] = c

    unique = list(seen.values())
    ranked = rank_candidates(unique)

    console.print(f"\n[bold]Unique candidates: {len(unique)}"
                  f" | Ranked: {len(ranked)}[/bold]")

    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    write_dashboard_data(ranked, out=out)
    console.print(f"[green]Wrote: {out}[/green]")

    sys.exit(EXIT_SUCCESS)


@cli.command()
@click.argument("repo")
@click.option("--yes", is_flag=True, help="Skip confirmation prompt.")
@click.option("--recipe", "recipe_path", default="recipes/assistants_to_responses.yaml",
              help="Path to migration recipe YAML.")
@click.pass_context
def pr(ctx, repo, yes, recipe_path):
    """Fork, migrate, verify, and open a PR."""
    verbose = ctx.obj.get("verbose", False)

    # Safety rail 1: PR budget
    budget = PRBudget()
    ok, reason = budget.can_open()
    if not ok:
        console.print(f"[red]PR budget check failed: {reason}[/red]")
        sys.exit(EXIT_SAFETY_TRIP)

    # Confirmation
    if not yes:
        console.print(f"[bold]About to migrate {repo} and open a PR.[/bold]")
        console.print("This will fork, clone, run detection + transformation, and open a PR.")
        if not click.confirm("Continue?"):
            console.print("Aborted.")
            sys.exit(EXIT_SUCCESS)

    # Set up work directory
    workdir = Path("work")
    workdir.mkdir(exist_ok=True)

    console.print(f"[dim]Forking and cloning {repo}...[/dim]")
    try:
        local_path = fork_and_clone(repo, str(workdir))
    except RuntimeError as e:
        console.print(f"[red]Fork failed: {e}[/red]")
        sys.exit(EXIT_SAFETY_TRIP)

    # Safety rail 2: Check CONTRIBUTING
    restriction = check_contributing(local_path)
    if restriction:
        console.print(
            f"[red]Bot restriction detected: '{restriction}'[/red]"
        )
        console.print(
            "[yellow]This repo does not accept automated PRs. "
            "Please open an issue manually.[/yellow]"
        )
        sys.exit(EXIT_SAFETY_TRIP)

    # Detect and transform
    console.print(f"[dim]Scanning {local_path}...[/dim]")
    detections = detect_repo(local_path)
    if not detections:
        console.print("[yellow]No detections found.[/yellow]")
        sys.exit(EXIT_NOTHING_DETECTED)

    console.print(f"Found {len(detections)} raw detections")

    # For now, process files one at a time
    from deprecationbot.binder import find_openai_clients, filter_detections
    import libcst as cst

    recipe = load_recipe(recipe_path)
    # filepath -> (original_source, new_source) — stored in memory for Gate 2 diff
    modified_files: dict[str, tuple[str, str]] = {}
    all_deferred: list[str] = []
    total_units = 0
    verification_reports: list = []  # Gate 4: collect ALL reports
    any_unit_verified = False  # Gate 3: track whether any unit reached verification

    files = set(d.file_path for d in detections)
    for filepath in files:
        file_dets = [d for d in detections if d.file_path == filepath]
        if not file_dets:
            continue

        # Bind
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                orig_src = f.read()
        except OSError:
            continue

        src = orig_src  # preserve original for diff later

        wrapper = cst.MetadataWrapper(cst.parse_module(src))
        client_names = find_openai_clients(wrapper.module, wrapper)
        confirmed, rejected, unresolved = filter_detections(file_dets, client_names)

        if not confirmed:
            continue

        units = build_units(confirmed, {})
        total_units += len(units)

        for unit in units:
            result = transform_unit(unit, src, recipe)

            if result.status == "deferred":
                all_deferred.append(result.reason or "unknown")
                continue
            elif result.status == "error":
                all_deferred.append(f"Error: {result.reason}")
                continue

            if result.new_source:
                any_unit_verified = True  # Gate 3: we reached at least one verification

                # Gate 5: whole-file safety — reject syntactically invalid LLM output
                ok_syntax, syntax_err = check_syntax(result.new_source)
                if not ok_syntax:
                    console.print(
                        f"[red]Syntax error in LLM output for {filepath}: "
                        f"{syntax_err}[/red]"
                    )
                    console.print(
                        "[red]Refusing to use broken LLM output. "
                        "The model may have returned a fragment.[/red]"
                    )
                    sys.exit(EXIT_VERIFY_FAILED)

                # Verify invariants
                old_inv = extract_invariants(src)
                new_inv = extract_invariants(result.new_source)
                report = compare_invariants(old_inv, new_inv)

                # Gate 4: collect ALL reports, not just the last one
                verification_reports.append(report)

                if report.passed:
                    final_source = apply_transform(src, unit, result.new_source)

                    # Gate 1: syntax gate on the final output before committing
                    ok_syntax, syntax_err = check_syntax(final_source)
                    if not ok_syntax:
                        console.print(
                            f"[red]Syntax error in transformed {filepath}: "
                            f"{syntax_err}[/red]"
                        )
                        console.print("[red]Refusing to commit broken Python.[/red]")
                        sys.exit(EXIT_VERIFY_FAILED)

                    modified_files[filepath] = (orig_src, final_source)
                    console.print(f"[green]Migrated {filepath}[/green]")
                else:
                    console.print(f"[red]Verification failed for {filepath}[/red]")
                    console.print(render_report(report))
                    sys.exit(EXIT_VERIFY_FAILED)

    # Gate 3: refuse if no unit was verified
    if not any_unit_verified:
        console.print(
            "[red]No migration units were successfully verified. "
            "All units were either deferred or errored.[/red]"
        )
        console.print("[yellow]Refusing to open a PR with unverified changes.[/yellow]")
        sys.exit(EXIT_VERIFY_FAILED)

    if not modified_files:
        console.print("[yellow]No files were modified.[/yellow]")
        sys.exit(EXIT_NOTHING_DETECTED)

    # Gate 4: aggregate all reports
    final_report = aggregate_reports(verification_reports)

    # Gate 2: diff preview before any files are written
    console.print("[dim]--- Changes to be committed ---[/dim]")
    import difflib
    for filepath, (orig, new) in modified_files.items():
        diff = difflib.unified_diff(
            orig.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=filepath,
            tofile=f"{filepath} (migrated)",
        )
        console.print("".join(diff))

    console.print(f"[dim]Modified {len(modified_files)} file(s)[/dim]")

    # Write changes to disk
    for filepath, (_, new_source) in modified_files.items():
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(new_source)

    # Branch and commit
    branch = "deprecationbot/assistants-migration"
    create_branch(local_path, branch)

    commit_msg = "Migrate Assistants API → Responses API (DeprecationBot)"
    commit_changes(local_path, commit_msg, list(modified_files.keys()))

    # Build PR body
    body = build_pr_body(
        total_units, final_report, all_deferred, "2026-08-26"
    )
    body_path = str(workdir / "pr_body.md")
    with open(body_path, "w", encoding="utf-8") as f:
        f.write(body)

    # Open PR
    title = "Migrate Assistants API → Responses API (DeprecationBot)"
    console.print(f"[dim]Opening PR...[/dim]")
    try:
        pr_url = open_pr(repo, local_path, branch, title, body_path)
        budget.record()
        console.print(f"[green]PR opened: {pr_url}[/green]")
    except RuntimeError as e:
        console.print(f"[red]Failed to open PR: {e}[/red]")
        sys.exit(EXIT_SAFETY_TRIP)

    sys.exit(EXIT_SUCCESS)


def main():
    """Entry point."""
    # Load .env before anything else, but don't overwrite existing env vars
    import importlib.util
    if importlib.util.find_spec("dotenv"):
        from dotenv import load_dotenv
        load_dotenv(override=False)
    cli(obj={})


if __name__ == "__main__":
    main()