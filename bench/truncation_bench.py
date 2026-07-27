"""One-off measurement: does the whole-file transformer truncate on large files?

Usage:  python bench/truncation_bench.py
"""

from __future__ import annotations

import re
import sys
import textwrap
from pathlib import Path
from typing import Optional

# --- load .env exactly as the production CLI does (cli.py:504-508) ------------
from dotenv import load_dotenv
load_dotenv(override=False)

# ---------------------------------------------------------------------------
import libcst as cst

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from deprecationbot.transformer import (
    _get_deepseek_client,
    _strip_markdown_fences,
    build_prompt,
    load_recipe,
)
from deprecationbot.verifier import (
    check_syntax,
    compare_invariants,
    extract_invariants,
)
from deprecationbot.grapher import MigrationUnit
from deprecationbot.detector import Detection

RECIPE = load_recipe("recipes/assistants_to_responses.yaml")
LINE_COUNTS = [100, 200, 300, 400, 500, 700, 1000, 1500]

# ---------------------------------------------------------------------------
# Fixture generator — realistic Python, not filler
# ---------------------------------------------------------------------------

_MIGRATION_UNIT_CODE = """\
assistant = client.beta.assistants.create(
    name="Math Tutor",
    instructions="You are a personal math tutor. Be concise.",
    model="gpt-4o",
    tools=[{"type": "code_interpreter"}],
)

thread = client.beta.threads.create()

client.beta.threads.messages.create(
    thread_id=thread.id,
    role="user",
    content="Solve 3x + 11 = 14",
)

run = client.beta.threads.runs.create_and_poll(
    thread_id=thread.id,
    assistant_id=assistant.id,
)

messages = client.beta.threads.messages.list(thread_id=thread.id)
"""

_PREAMBLE = """\
\"\"\"Auto-generated fixture for truncation benchmarking.\"\"\"
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from openai import OpenAI

client = OpenAI()
logger = logging.getLogger(__name__)
"""

_BASE_FUNCTIONS = [
    textwrap.dedent("""\
    def fetch_config(path: str) -> dict[str, Any]:
        \"\"\"Load JSON configuration from disk with caching.\"\"\"
        if not os.path.isfile(path):
            logger.warning("config %s not found, using defaults", path)
            return {}
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)"""),
    textwrap.dedent("""\
    def validate_input(value: str, *, max_len: int = 256) -> bool:
        \"\"\"Reject inputs that exceed length or contain null bytes.\"\"\"
        if len(value) > max_len:
            return False
        return "\\x00" not in value"""),
    textwrap.dedent("""\
    @dataclass
    class RequestRecord:
        \"\"\"Audit log entry for every API operation.\"\"\"
        endpoint: str
        status: int
        latency_ms: float
        request_id: Optional[str] = None
        retry_count: int = 0
        payload_hash: str = ""
        extra: dict[str, str] = field(default_factory=dict)"""),
    textwrap.dedent("""\
    def build_headers(auth_token: str, *, idempotency_key: str = "") -> dict[str, str]:
        \"\"\"Construct HTTP headers with optional idempotency key.\"\"\"
        headers = {
            "Authorization": f"Bearer {auth_token}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers"""),
    textwrap.dedent("""\
    def exponential_backoff(attempt: int, base_s: float = 1.0) -> float:
        \"\"\"Return sleep duration for retry attempt N.\"\"\"
        import random
        return base_s * (2 ** attempt) + random.uniform(0, 0.5)"""),
    textwrap.dedent("""\
    def sanitize_filename(name: str) -> str:
        \"\"\"Remove characters unsafe for cross-platform filenames.\"\"\"
        unsafe = {"<", ">", ":", "\\"", "/", "\\\\", "|", "?", "*"}
        result = "".join("_" if ch in unsafe else ch for ch in name)
        return result[:255]"""),
    textwrap.dedent("""\
    class RateLimiter:
        \"\"\"Token-bucket rate limiter for outbound API calls.\"\"\"
        def __init__(self, max_calls: int, period_s: float):
            self._max = max_calls
            self._period = period_s
            self._timestamps: list[float] = []

        def acquire(self) -> bool:
            import time
            now = time.monotonic()
            self._timestamps = [t for t in self._timestamps if t > now - self._period]
            if len(self._timestamps) >= self._max:
                return False
            self._timestamps.append(now)
            return True"""),
    textwrap.dedent("""\
    def parse_response_payload(raw: bytes) -> Optional[dict[str, Any]]:
        \"\"\"Decode JSON bytes, returning None on parse failure.\"\"\"
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            logger.exception("failed to decode response payload")
            return None"""),
]


def _def_names(source: str) -> list[str]:
    """Return ordered list of top-level def/class/import names."""
    defs: list[str] = []
    try:
        mod = cst.parse_module(source)
    except cst.ParserSyntaxError:
        return defs
    for stmt in mod.body:
        if isinstance(stmt, cst.FunctionDef):
            defs.append(stmt.name.value)
        elif isinstance(stmt, cst.ClassDef):
            defs.append(stmt.name.value)
        elif isinstance(stmt, cst.SimpleStatementLine):
            first = stmt.body[0]
            if isinstance(first, cst.Import):
                for alias in first.names:
                    defs.append(cst.ensure_type(alias.name, cst.Name).value)
            elif isinstance(first, cst.ImportFrom):
                if first.module:
                    defs.append(first.module.value)
                for alias in first.names:
                    defs.append(cst.ensure_type(alias.name, cst.Name).value)
    return defs


def _generate_fixture(target_lines: int) -> tuple[str, list[str]]:
    """Return (source, list_of_top_level_names)."""
    parts = [_PREAMBLE]
    i = 0
    while True:
        parts.append(_BASE_FUNCTIONS[i % len(_BASE_FUNCTIONS)])
        i += 1
        current = "\n".join(parts)
        if len(current.splitlines()) >= target_lines * 0.4:
            break

    parts.append(_MIGRATION_UNIT_CODE)

    tail_funcs = [
        textwrap.dedent("""\
        def report_metrics(records: list[RequestRecord]) -> dict[str, float]:
            \"\"\"Aggregate latency and error stats from request log.\"\"\"
            if not records:
                return {}
            latencies = [r.latency_ms for r in records]
            errors = sum(1 for r in records if r.status >= 400)
            return {
                "count": len(records),
                "avg_latency_ms": sum(latencies) / len(latencies),
                "error_rate": errors / len(records),
                "p99_latency_ms": sorted(latencies)[int(len(latencies) * 0.99)],
            }"""),
        textwrap.dedent("""\
        def shutdown_hooks() -> None:
            \"\"\"Flush logs and close connections on SIGTERM.\"\"\"
            for handler in logging.getLogger().handlers:
                handler.flush()
            logger.info("graceful shutdown complete")"""),
    ]
    while len("\n".join(parts + tail_funcs).splitlines()) < target_lines:
        parts.append(tail_funcs[len(parts) % len(tail_funcs)])

    parts.append(
        textwrap.dedent("""\
        if __name__ == "__main__":
            cfg = fetch_config("config.json")
            print(f"loaded {len(cfg)} keys")""")
    )

    source = "\n".join(parts)
    lines = source.splitlines()
    if len(lines) > target_lines:
        lines = lines[:target_lines]
    while len(lines) < target_lines:
        lines.append("")
    source = "\n".join(lines)
    return source, _def_names(source)


# ---------------------------------------------------------------------------
# One fixture run
# ---------------------------------------------------------------------------

_FAKE_DETECTION = Detection(
    file_path="<memory>",
    line=1,
    column=0,
    dotted_path="client.beta.assistants.create",
    root_name="client",
    method="create",
    surface="assistants",
)
_FAKE_UNIT = MigrationUnit(
    detections=[_FAKE_DETECTION],
    file_paths={"<memory>"},
    is_complete=True,
)

# Markdown-wrapper patterns the model sometimes returns despite instructions
_MD_LEADING = re.compile(r"^```(?:python)?\s*\n")
_MD_TRAILING = re.compile(r"\n```\s*$")


def _has_markdown_wrapper(text: str) -> bool:
    """True if the raw output begins with markdown code fences."""
    return bool(_MD_LEADING.match(text))


def _run_one(source: str) -> dict:
    """Run transform_unit on *source* and return measurement dict."""
    result: dict = {"lines": len(source.splitlines())}

    client = _get_deepseek_client()

    try:
        prompt = build_prompt(_FAKE_UNIT, source, RECIPE)
        resp = client.messages.create(
            model="deepseek-v4-pro",
            max_tokens=4000,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as exc:
        result["error"] = str(exc)
        return result

    # --- usage ---------------------------------------------------------------
    # DeepSeek returns: input_tokens (uncached) + cache_read_input_tokens (cached).
    # Sum both for the real prompt consumption.
    usage = getattr(resp, "usage", None)
    if usage:
        result["prompt_tok"] = (getattr(usage, "input_tokens", 0) +
                                getattr(usage, "cache_read_input_tokens", 0))
        result["completion_tok"] = getattr(usage, "output_tokens", 0)
    else:
        result["prompt_tok"] = "?"
        result["completion_tok"] = "?"

    # --- finish / stop reason ------------------------------------------------
    stop = getattr(resp, "stop_reason", None)
    result["finish_reason"] = str(stop) if stop is not None else "?"

    # --- extract text blocks -------------------------------------------------
    text_blocks = [blk.text for blk in resp.content if hasattr(blk, "text")]
    raw_output = "".join(text_blocks)

    # --- snapshot for manual inspection --------------------------------------
    result["raw_preview"] = raw_output[:300].replace("\n", "\\n")

    # --- format detection -----------------------------------------------------
    result["format_raw"] = "MD" if _has_markdown_wrapper(raw_output) else "OK"

    # --- cleaned output (mirrors production _strip_markdown_fences) -----------
    cleaned = _strip_markdown_fences(raw_output)

    # --- syntax on raw + cleaned ----------------------------------------------
    ok_raw, err_raw = check_syntax(raw_output)
    ok_clean, err_clean = check_syntax(cleaned)
    result["syn_raw"] = "OK" if ok_raw else f"FAIL:{err_raw[:40]}" if err_raw else "FAIL"
    result["syn_clean"] = "OK" if ok_clean else f"FAIL:{err_clean[:40]}" if err_clean else "FAIL"

    # --- structural integrity (use cleaned output for real measurement) -------
    input_names = _def_names(source)
    output_names = _def_names(cleaned)
    missing = [n for n in input_names if n not in output_names]
    result["struct_ok"] = "OK" if not missing else "MISSING"
    result["missing_defs"] = ",".join(missing[:6]) if missing else "-"
    if missing:
        result["missing_defs"] += f" (+{len(missing)-6})" if len(missing) > 6 else ""
    result["input_defs"] = len(input_names)
    result["output_defs"] = len(output_names)

    # --- failure category -----------------------------------------------------
    is_trunc = (result["finish_reason"] in ("max_tokens",)) or (
        result["finish_reason"] not in ("?", "end_turn", "stop_sequence", "")
    )
    is_format = (result["format_raw"] != "OK") or (
        not ok_raw and ok_clean
    )
    if is_trunc and is_format:
        result["failure_mode"] = "trunc+fmt"
    elif is_trunc:
        result["failure_mode"] = "truncation"
    elif is_format:
        result["failure_mode"] = "format"
    else:
        result["failure_mode"] = "none"

    # --- verifier (cleaned) --------------------------------------------------
    try:
        old_inv = extract_invariants(source)
        new_inv = extract_invariants(cleaned)
        rep = compare_invariants(old_inv, new_inv)
        result["verifier"] = "PASS" if rep.passed else "FAIL"
    except Exception:
        result["verifier"] = "ERROR"

    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    header = (
        f"{'lines':>6} | {'prompt_t':>7} | {'compl_t':>7} | "
        f"{'finish_reason':>16} | {'fmode':>9} | {'syn_r':>8} | {'syn_c':>8} | "
        f"{'struct':>7} | {'missing':>22} | {'ver':>4}"
    )
    print(header)
    print("-" * len(header))

    first_truncation: Optional[int] = None
    first_struct_fail: Optional[int] = None

    for target in LINE_COUNTS:
        source, _ = _generate_fixture(target)
        print(f"  [{target} lines] running ...", end=" ", flush=True)
        row = _run_one(source)
        lines = row["lines"]
        print("done")

        print(
            f"{lines:>6} | "
            f"{str(row.get('prompt_tok','?')):>7} | "
            f"{str(row.get('completion_tok','?')):>7} | "
            f"{str(row.get('finish_reason','?')):>16} | "
            f"{str(row.get('failure_mode','?')):>9} | "
            f"{str(row.get('syn_raw','?')):>8} | "
            f"{str(row.get('syn_clean','?')):>8} | "
            f"{str(row.get('struct_ok','?')):>7} | "
            f"{str(row.get('missing_defs','-')):>22} | "
            f"{str(row.get('verifier','?')):>4}"
        )

        if "error" in row:
            continue

        # track thresholds
        fm = row.get("failure_mode", "")
        if first_truncation is None and "trunc" in fm:
            first_truncation = lines
        if first_struct_fail is None and row.get("struct_ok") != "OK":
            first_struct_fail = lines

    print()
    t_msg = str(first_truncation) if first_truncation is not None else "none observed"
    s_msg = str(first_struct_fail) if first_struct_fail is not None else "none observed"
    print(f"Truncation threshold (finish_reason max_tokens):  {t_msg}")
    print(f"Structural-integrity threshold:                    {s_msg}")


if __name__ == "__main__":
    main()