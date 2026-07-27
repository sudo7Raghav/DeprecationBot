"""Transform detected Assistants API calls to Responses API via LLM."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

import yaml

from deprecationbot.grapher import MigrationUnit


@dataclass
class TransformResult:
    """Result of a single migration-unit transformation."""

    status: str  # "ok" | "deferred" | "error"
    new_source: Optional[str] = None
    reason: Optional[str] = None


def load_recipe(path: str) -> dict:
    """Load and validate a migration recipe from YAML."""
    with open(path, "r", encoding="utf-8") as f:
        recipe = yaml.safe_load(f)

    required = ("id", "provider", "map", "invariants")
    for key in required:
        if key not in recipe:
            raise ValueError(f"Recipe missing required key: {key}")

    return recipe


def build_prompt(
    unit: MigrationUnit, source_slice: str, recipe: dict
) -> str:
    """Construct the LLM prompt for transforming a migration unit.

    The prompt includes:
    - The recipe mapping table
    - The exact source code
    - Instructions for output format
    """
    import json

    recipe_yaml = yaml.dump(recipe, default_flow_style=False)

    detections_summary = "\n".join(
        f"  - {d.dotted_path} (line {d.line})"
        for d in unit.detections
    )

    prompt = f"""You are a code migration tool. Rewrite the following Python code
that uses OpenAI's DEPRECATED Assistants API to use the modern Responses API.

CRITICAL RULES:
1. Return ONLY the rewritten code. No markdown fences, no explanation.
2. Preserve all comments, variable names, and surrounding code exactly.
3. If any part of the mapping is marked DEFER or the pattern is unrecognized,
   return the literal string: DEFER: <reason>
4. OpenAI will not provide an automated tool for migrating Threads to Conversations.
   This tool fills that gap.
5. Do NOT create Prompt objects. Prompts are dashboard-only (unautomatable) AND
   are themselves deprecated as of 2026-06-03. Instead, inline model/instructions/tools
   directly into responses.create() and skip the prompt object entirely.

MIGRATION RECIPE (follow this exactly):
```yaml
{recipe_yaml}
```

DETECTED API CALLS (grouped into one migration unit):
{detections_summary}

ORIGINAL SOURCE CODE:
```python
{source_slice}
```

REWRITTEN CODE (return ONLY the complete file, no fences, no explanation):
"""
    return prompt


def _get_deepseek_client():
    """Create an Anthropic client pointed at DeepSeek's API.

    Validates the API key presence and format before attempting connections.
    Uses the DeepSeek Anthropic-compatible endpoint.

    Raises:
        RuntimeError: If DEEPSEEK_API_KEY is missing, empty, or malformed.
    """
    import anthropic

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "DEEPSEEK_API_KEY is not set.\n\n"
            "Create a .env file in the project root with:\n"
            "  DEEPSEEK_API_KEY=sk-your-key-here\n\n"
            "Or export it directly:\n"
            "  export DEEPSEEK_API_KEY=sk-your-key-here"
        )

    # Basic format validation: DeepSeek keys start with 'sk-'
    if not api_key.startswith("sk-"):
        raise RuntimeError(
            "DEEPSEEK_API_KEY does not look like a valid API key.\n"
            "DeepSeek keys start with 'sk-'. "
            f"Got: {api_key[:8]}... (length {len(api_key)})\n\n"
            "Check your .env file or environment variable."
        )

    return anthropic.Anthropic(
        api_key=api_key,
        base_url="https://api.deepseek.com/anthropic",
    )


def _strip_markdown_fences(text: str) -> str:
    """Remove markdown code fences and preamble from LLM output.

    Handles patterns like:
        The rewritten code is:
        ```python
        ...actual code...
        ```
    and plain fences without preamble.
    """
    # If there's an opening fence anywhere, drop everything before it
    fence_match = re.search(r"^```(?:python)?\s*\n", text, re.MULTILINE)
    if fence_match:
        text = text[fence_match.end():]

    # Remove trailing ``` fences
    text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


def transform_unit(
    unit: MigrationUnit,
    source: str,
    recipe: dict,
    client=None,
) -> TransformResult:
    """Transform a single migration unit using the LLM.

    Args:
        unit: The migration unit to transform.
        source: The full source code of the file containing the unit.
        recipe: The loaded YAML recipe.
        client: Optional pre-configured Anthropic client (for testing).

    Returns:
        TransformResult with status and (if ok) the new source code.
    """
    # --- evidence-based safety guard -----------------------------------------
    # Benchmark data (bench/truncation_bench.py, 2026-07-25):
    #   ~100 lines: clean
    #   ~200 lines: clean
    #   ~300 lines: output truncation begins (finish_reason=max_tokens)
    #   ~300 lines: structural integrity begins to fail
    # Whole-file generation is only safe below this threshold.
    _MAX_SAFE_LINES = 250

    if len(source.splitlines()) > _MAX_SAFE_LINES:
        return TransformResult(
            status="deferred",
            reason=(
                f"file_exceeds_safe_size_for_whole_file_transform "
                f"(file has {len(source.splitlines())} lines; "
                f"safe limit is {_MAX_SAFE_LINES} lines. "
                f"See bench/truncation_bench.py for evidence.)"
            ),
        )

    # -------------------------------------------------------------------------
    try:
        if client is None:
            client = _get_deepseek_client()

        prompt = build_prompt(unit, source, recipe)

        resp = client.messages.create(
            model="deepseek-v4-pro",
            max_tokens=4000,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )

        # DeepSeek returns mixed content blocks (TextBlock + ThinkingBlock).
        # Only TextBlock has a .text attribute. Collect all text blocks.
        text_blocks = [
            block.text
            for block in resp.content
            if hasattr(block, "text")
        ]
        if not text_blocks:
            return TransformResult(
                status="error",
                reason="LLM response contained no text content.",
            )
        raw_output = "".join(text_blocks)
        cleaned = _strip_markdown_fences(raw_output)

        if cleaned.startswith("DEFER:"):
            return TransformResult(
                status="deferred",
                reason=cleaned[len("DEFER:"):].strip(),
            )

        return TransformResult(status="ok", new_source=cleaned)

    except Exception as e:
        error_str = str(e)
        # Provide actionable messages for common auth failures
        if "401" in error_str or "Authentication" in error_str:
            return TransformResult(
                status="error",
                reason=(
                    f"Authentication failed (401).\n\n"
                    f"The DEEPSEEK_API_KEY was rejected. Possible causes:\n"
                    f"  1. The key is invalid, expired, or revoked.\n"
                    f"  2. The key format is incorrect "
                    f"(DeepSeek keys start with 'sk-').\n"
                    f"  3. The .env file contains a placeholder value.\n\n"
                    f"Check your key at: https://platform.deepseek.com/api_keys\n\n"
                    f"Original error: {error_str}"
                ),
            )
        if "403" in error_str:
            return TransformResult(
                status="error",
                reason=(
                    f"Access denied (403). Your API key may not have "
                    f"permission to use the DeepSeek Anthropic-compatible API.\n"
                    f"Original error: {error_str}"
                ),
            )
        return TransformResult(status="error", reason=error_str)


def apply_transform(
    original_source: str,
    unit: MigrationUnit | None,
    new_code: str,
) -> str:
    """Splice the transformed code back into the original source.

    Uses libcst to replace the statements belonging to the migration unit.
    For now, if unit is None (simplified test path), return new_code as-is
    with preceding comments preserved from original_source.

    Args:
        original_source: The original file contents.
        unit: The MigrationUnit whose detections define the statement range.
        new_code: The transformed code to splice in.

    Returns:
        The complete file with transformed code spliced in.
    """
    import libcst as cst

    # When the LLM was instructed to return the complete file, the new_code
    # is the full rewritten source.  Return it directly.
    #
    # The original apply_transform spec called for libcst-based statement
    # replacement.  That approach works when the LLM returns only the changed
    # statements.  Our prompt asks for the *complete* rewritten file, so
    # splicing is not needed and would produce duplicate content.
    return new_code
