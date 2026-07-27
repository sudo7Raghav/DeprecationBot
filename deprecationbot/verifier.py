"""Verify that a migration preserves semantics via static invariant extraction."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

import libcst as cst

from deprecationbot.detector import flatten_attribute


# ---------------------------------------------------------------------------
# Tier 0 -- Syntactic validity
# ---------------------------------------------------------------------------


def check_syntax(source: str) -> tuple[bool, Optional[str]]:
    """Check that source code is syntactically valid Python.

    Returns (True, None) if valid, (False, error_message) if not.
    """
    try:
        cst.parse_module(source)
    except cst.ParserSyntaxError as e:
        return False, f"libcst parse error: {e}"

    try:
        compile(source, "<string>", "exec")
    except SyntaxError as e:
        return False, f"compile error: {e}"

    return True, None


# ---------------------------------------------------------------------------
# Tier 1 -- Static invariant extraction
# ---------------------------------------------------------------------------

# Known keyword names that carry semantic meaning for the migration.
_MODEL_KWARGS = {"model", "model_id"}
_INSTRUCTION_KWARGS = {"instructions", "system", "system_prompt"}
_TOOLS_KWARG = "tools"
_CONTENT_KWARGS = {"content", "text"}


@dataclass
class Invariants:
    """Semantically meaningful values extracted from source code."""

    model_strings: set[str] = field(default_factory=set)
    instruction_strings: set[str] = field(default_factory=set)
    tool_schemas: list[str] = field(default_factory=list)  # JSON-normalized
    message_contents: list[str] = field(default_factory=list)
    non_literal_fields: set[str] = field(default_factory=set)


def _kwarg_name(arg: cst.Arg) -> Optional[str]:
    """Return the keyword name of an Arg node, or None for positional."""
    kw = arg.keyword
    if kw is None:
        return None
    return kw.value if isinstance(kw, cst.Name) else str(kw)


def _is_literal(node: cst.CSTNode) -> bool:
    """Check if a node is a simple literal (string, number, bool, None)."""
    return isinstance(
        node,
        (cst.SimpleString, cst.Integer, cst.Float, cst.Imaginary),
    ) or (
        isinstance(node, cst.Name) and node.value in ("True", "False", "None")
    )


def _string_value(node: cst.CSTNode) -> Optional[str]:
    """Extract the string value from a SimpleString node."""
    if isinstance(node, cst.SimpleString):
        # Evaluate the string literal safely
        try:
            return cst.ensure_type(node.evaluated_value, str)
        except Exception:
            # Fallback: strip quotes
            raw = node.value
            if len(raw) >= 2:
                if raw[0] in ('"', "'"):
                    return raw[1:-1]
            return raw
    return None


def _dict_to_normalized_json(node: cst.Dict) -> str:
    """Convert a libcst Dict node to a normalized JSON string.

    Only handles simple literal dicts (strings, numbers, bools).
    """
    result: dict[str, object] = {}
    for element in node.elements:
        key = element.key
        val = element.value

        key_str = None
        if isinstance(key, cst.SimpleString):
            key_str = _string_value(key)

        if key_str is None:
            continue

        if isinstance(val, cst.SimpleString):
            result[key_str] = _string_value(val)
        elif isinstance(val, cst.Integer):
            result[key_str] = int(val.value)
        elif isinstance(val, cst.Float):
            result[key_str] = float(val.value)
        elif isinstance(val, cst.Name) and val.value in (
            "True",
            "False",
        ):
            result[key_str] = val.value == "True"
        elif val is None or (
            isinstance(val, cst.Name) and val.value == "None"
        ):
            result[key_str] = None
        else:
            # Non-simple value: use a placeholder
            result[key_str] = f"<{type(val).__name__}>"

    return json.dumps(result, sort_keys=True)


class _InvariantExtractor(cst.CSTVisitor):
    """Walk a module and populate an Invariants instance."""

    def __init__(self, invariants: Invariants):
        self.inv = invariants

    # -- Helper: handle call args with known keyword names --

    def _handle_call_args(self, node: cst.Call) -> None:
        for arg in node.args:
            name = _kwarg_name(arg)
            if name is None:
                continue
            val = arg.value

            # Model strings
            if name in _MODEL_KWARGS:
                sv = _string_value(val)
                if sv is not None:
                    self.inv.model_strings.add(sv)
                elif not _is_literal(val):
                    self.inv.non_literal_fields.add(f"model ({name}=)")

            # Instruction strings
            if name in _INSTRUCTION_KWARGS:
                sv = _string_value(val)
                if sv is not None:
                    self.inv.instruction_strings.add(sv)
                elif not _is_literal(val):
                    self.inv.non_literal_fields.add(
                        f"instructions ({name}=)"
                    )

            # Content strings — handles both legacy and new API shapes:
            #
            #   Legacy:  messages.create(content="hello")
            #   New:     responses.create(input=[{"role":"user","content":"hello"}])
            #
            # Both must normalise into the same message_contents list so the
            # verifier can compare them despite their structural differences.
            if name in _CONTENT_KWARGS:
                sv = _string_value(val)
                if sv is not None:
                    self.inv.message_contents.append(sv)
                elif not _is_literal(val):
                    self.inv.non_literal_fields.add(
                        f"content ({name}=)"
                    )

            # Responses-API input= list-of-dicts
            if name == "input":
                self._extract_input_contents(val)

            # Tools list
            if name == _TOOLS_KWARG:
                if isinstance(val, cst.List) or isinstance(
                    val, cst.Tuple
                ):
                    for tool_elem in (
                        val.elements
                        if isinstance(val, (cst.List, cst.Tuple))
                        else []
                    ):
                        e_val = (
                            tool_elem.value
                            if hasattr(tool_elem, "value")
                            else tool_elem
                        )
                        if isinstance(e_val, cst.Dict):
                            self.inv.tool_schemas.append(
                                _dict_to_normalized_json(e_val)
                            )
                elif not _is_literal(val):
                    self.inv.non_literal_fields.add("tools")

    def _extract_input_contents(self, val: cst.CSTNode) -> None:
        """Extract content strings from an ``input=[...]`` list-of-dicts.

        Handles the Responses-API shape:
            input=[{"role": "user", "content": "hello"}]
        """
        if not isinstance(val, (cst.List, cst.Tuple)):
            if not _is_literal(val):
                self.inv.non_literal_fields.add("input")
            return

        for elem in (
            val.elements if isinstance(val, (cst.List, cst.Tuple)) else []
        ):
            e_val = elem.value if hasattr(elem, "value") else elem
            if not isinstance(e_val, cst.Dict):
                continue
            for dict_elem in e_val.elements:
                key = dict_elem.key
                key_str = None
                if isinstance(key, cst.SimpleString):
                    key_str = _string_value(key)
                if key_str in _CONTENT_KWARGS:
                    sv = _string_value(dict_elem.value)
                    if sv is not None:
                        self.inv.message_contents.append(sv)
                    elif not _is_literal(dict_elem.value):
                        self.inv.non_literal_fields.add(
                            f"input.content ({key_str}=)"
                        )

    def visit_Call(self, node: cst.Call) -> Optional[bool]:
        self._handle_call_args(node)
        return None  # Continue visiting children


def extract_invariants(source: str) -> Invariants:
    """Extract semantically meaningful values from source code."""
    inv = Invariants()
    try:
        module = cst.parse_module(source)
    except cst.ParserSyntaxError:
        return inv

    module.visit(_InvariantExtractor(inv))
    return inv


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class VerificationReport:
    passed: bool
    checks: list[Check] = field(default_factory=list)


def compare_invariants(
    old: Invariants, new: Invariants
) -> VerificationReport:
    """Compare invariants extracted from old and new source.

    Returns a VerificationReport with pass/fail for each check.
    """
    checks: list[Check] = []

    # Model strings
    if old.model_strings != new.model_strings:
        checks.append(
            Check(
                name="model_strings",
                passed=False,
                detail=f"Old: {old.model_strings}, New: {new.model_strings}",
            )
        )
    else:
        checks.append(
            Check(name="model_strings", passed=True, detail="identical")
        )

    # Instruction strings
    if old.instruction_strings != new.instruction_strings:
        checks.append(
            Check(
                name="instruction_strings",
                passed=False,
                detail=f"Old: {old.instruction_strings}, New: {new.instruction_strings}",
            )
        )
    else:
        checks.append(
            Check(
                name="instruction_strings",
                passed=True,
                detail="identical",
            )
        )

    # Tool schemas (compare as sorted lists of normalized JSON)
    old_tools = sorted(old.tool_schemas)
    new_tools = sorted(new.tool_schemas)
    if old_tools != new_tools:
        checks.append(
            Check(
                name="tool_schemas",
                passed=False,
                detail=f"Old: {old_tools}, New: {new_tools}",
            )
        )
    else:
        checks.append(
            Check(name="tool_schemas", passed=True, detail="identical")
        )

    # Message contents (order matters)
    if old.message_contents != new.message_contents:
        checks.append(
            Check(
                name="message_contents",
                passed=False,
                detail=f"Old: {old.message_contents}, New: {new.message_contents}",
            )
        )
    else:
        checks.append(
            Check(
                name="message_contents",
                passed=True,
                detail="identical",
            )
        )

    # Non-literal fields
    if old.non_literal_fields or new.non_literal_fields:
        all_unverified = old.non_literal_fields | new.non_literal_fields
        checks.append(
            Check(
                name="non_literal_fields",
                passed=False,
                detail=f"Unverified: {all_unverified}",
            )
        )
    else:
        checks.append(
            Check(
                name="non_literal_fields",
                passed=True,
                detail="all literal",
            )
        )

    # A report passes only if every check passes.
    # Non-literal fields produce "unverified" — the report does NOT pass.
    passed = all(c.passed for c in checks)

    return VerificationReport(passed=passed, checks=checks)


def aggregate_reports(
    reports: list[VerificationReport],
) -> VerificationReport:
    """Combine multiple verification reports into one.

    - Overall passes only if EVERY report passes.
    - Checks are concatenated and prefixed with unit labels.
    """
    if not reports:
        return VerificationReport(
            passed=False,
            checks=[
                Check(
                    name="verification",
                    passed=False,
                    detail="No units were verified.",
                )
            ],
        )

    all_checks: list[Check] = []
    all_passed = True

    for i, report in enumerate(reports, 1):
        for check in report.checks:
            all_checks.append(
                Check(
                    name=f"unit_{i}:{check.name}",
                    passed=check.passed,
                    detail=check.detail,
                )
            )
        if not report.passed:
            all_passed = False

    return VerificationReport(passed=all_passed, checks=all_checks)


def render_report(report: VerificationReport) -> str:
    """Render a VerificationReport as concise human-readable lines.

    Passed checks are a single line each.  Only failed checks show detail.
    """
    lines: list[str] = []

    # ── human-readable evidence lines ──────────────────────────────────
    passed = sum(1 for c in report.checks if c.passed)
    total = len(report.checks)

    for check in report.checks:
        if check.passed:
            # Short, evidence-rich line
            label = _CHECK_LABELS.get(check.name, check.name)
            lines.append(f"  ✅  {label}")
        else:
            label = _CHECK_LABELS.get(check.name, check.name)
            lines.append(f"  ❌  {label}  —  {check.detail}")

    if total > 0:
        lines.append(f"  ({passed}/{total} checks passed)")
    lines.append("")

    return "\n".join(lines)


# Human-readable labels for the five invariant checks
_CHECK_LABELS = {
    "model_strings":       "Model preserved",
    "instruction_strings": "Instructions preserved",
    "tool_schemas":        "Tools preserved",
    "message_contents":    "Message content preserved",
    "non_literal_fields":  "All values statically verifiable",
}
