"""Thin wrapper around the GitHub CLI (`gh`).

Centralises subprocess execution, JSON parsing, response caching, and
retry/backoff logic.  Every ops script that needs `gh` should import
this module instead of calling `gh` directly.

Public API
----------
run_gh(args, *, cache=True, max_retries=3, backoff_base=2.0, backoff_factor=2.0) -> dict | list | str
clear_cache() -> None
gh_available() -> bool
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Union

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CACHE_DIR = Path(__file__).resolve().parent / "cache" / "responses"

# Rate-limit signals we look for in stderr
_RATE_LIMIT_MARKERS = (
    "rate limit",
    "secondary rate limit",
    "403 ",
    "API rate limit exceeded",
    "You have exceeded a secondary rate limit",
)

# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------


class GhError(RuntimeError):
    """Raised when a `gh` command fails or produces unparseable output."""

    def __init__(
        self,
        message: str,
        *,
        stdout: str = "",
        stderr: str = "",
        args: list[str] | None = None,
    ):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr
        self.args_ = args or []


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _cache_path(args: list[str]) -> Path:
    """Return the cache-file path for *args* (SHA-256 of their serialisation)."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()
    return _CACHE_DIR / f"{key}.json"


def _read_cache(path: Path) -> dict[str, object] | None:
    """Return cached (stdout, code) dict or *None*."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "stdout" in data:
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return None


def _write_cache(path: Path, stdout: str, returncode: int) -> None:
    """Persist raw stdout + exit code to *path*."""
    payload: dict[str, object] = {"stdout": stdout, "returncode": returncode}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _is_rate_limit(stderr: str) -> bool:
    """True when *stderr* indicates we were rate-limited."""
    lower = stderr.lower()
    return any(marker in lower for marker in _RATE_LIMIT_MARKERS)


def _execute(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run `gh` *args* via subprocess and return the completed process.

    Raises GhError on non-zero exit (unless the caller handles retries).
    """
    cmd = ["gh"] + args
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _parse_output(
    stdout: str, args: list[str]
) -> dict | list | str:
    """Parse *stdout* as JSON when `--json` appears in *args*, else str.

    Raises GhError if `--json` is present but parsing fails.
    """
    if "--json" not in args:
        return stdout

    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise GhError(
            f"gh --json returned unparseable output",
            stdout=stdout,
            stderr="",
            args=args,
        ) from exc


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_gh(
    args: list[str],
    *,
    cache: bool = True,
    max_retries: int = 3,
    backoff_base: float = 2.0,
    backoff_factor: float = 2.0,
) -> dict | list | str:
    """Execute `gh *args`, parse the result, and return it.

    Parameters
    ----------
    args:
        Positional arguments passed to `gh` (e.g. ``["search", "code", ...]``).
    cache:
        When *True* (default) use ``ops/cache/responses/`` to memoise results
        keyed by SHA-256 of *args*.  Call :func:`clear_cache` to flush.
    max_retries:
        Number of retries on rate-limit errors before giving up.
    backoff_base / backoff_factor:
        Exponential backoff: ``base * factor ** attempt`` seconds.

    Returns
    -------
    dict | list
        When ``--json`` is present in *args*.
    str
        Otherwise — raw stdout.

    Raises
    ------
    GhError
        On non-zero exit that is NOT a retryable rate-limit, or after
        exhausting retries.
    """
    cache_path = _cache_path(args) if cache else None

    # --- cache hit ----------------------------------------------------------
    if cache_path is not None:
        cached = _read_cache(cache_path)
        if cached is not None:
            print("  [CACHE HIT]")
            stdout = str(cached["stdout"])
            code = int(cached["returncode"])
            if code != 0:
                raise GhError(
                    f"gh exited with code {code} (cached)", stdout=stdout, args=args,
                )
            return _parse_output(stdout, args)

    # --- execute with retry -------------------------------------------------
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        if attempt > 1:
            delay = backoff_base * (backoff_factor ** (attempt - 1))
            print(f"  [RETRY {attempt}/{max_retries}] sleeping {delay:.1f}s")
            time.sleep(delay)

        print("  [GH EXEC]")
        result = _execute(args)

        # --- success --------------------------------------------------------
        if result.returncode == 0:
            if cache_path is not None:
                _write_cache(cache_path, result.stdout, 0)
            return _parse_output(result.stdout, args)

        # --- retryable? -----------------------------------------------------
        if not _is_rate_limit(result.stderr):
            raise GhError(
                f"gh exited with code {result.returncode}",
                stdout=result.stdout,
                stderr=result.stderr,
                args=args,
            )

        last_exc = GhError(
            f"gh rate-limited (attempt {attempt}/{max_retries})",
            stdout=result.stdout,
            stderr=result.stderr,
            args=args,
        )
        # If we still have retries left the loop continues; otherwise we fall
        # through to the raise below.

    raise last_exc  # type: ignore[unreachable]


def clear_cache() -> None:
    """Remove all cached `gh` responses from disk."""
    if _CACHE_DIR.exists():
        shutil.rmtree(_CACHE_DIR)
    print("[CACHE CLEARED]")


def gh_available() -> bool:
    """Return *True* if ``gh --version`` runs successfully."""
    try:
        result = _execute(["--version"])
        return result.returncode == 0
    except Exception:
        return False