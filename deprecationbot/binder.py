"""Resolve variable names to OpenAI client bindings using libcst's ScopeProvider."""

from __future__ import annotations

from typing import Optional

import libcst as cst
import libcst.metadata as meta

from deprecationbot.detector import Detection


def find_openai_clients(
    module: cst.CSTNode, wrapper: cst.MetadataWrapper
) -> set[str]:
    """Return the set of variable names bound to an OpenAI client.

    Detects:
    - client = OpenAI() / client = AsyncOpenAI()
    - client = openai.OpenAI() / client = openai.AsyncOpenAI()
    - client = OpenAI(api_key=...) — any kwargs
    - self.client = OpenAI()
    - import openai followed by openai.beta.threads.* usage
    """
    client_names: set[str] = set()
    has_openai_import = False

    class _ClientFinder(cst.CSTVisitor):
        METADATA_DEPENDENCIES = (meta.ScopeProvider,)

        def __init__(self):
            self._has_openai_import = False
            self._client_names: set[str] = set()

        def visit_Import(self, node: cst.Import) -> Optional[bool]:
            for name in node.names:
                if name.evaluated_name == "openai":
                    self._has_openai_import = True
                    self._client_names.add("openai")
            return None

        def visit_ImportFrom(self, node: cst.ImportFrom) -> Optional[bool]:
            if (
                node.module
                and node.module.value == "openai"
            ):
                for name in node.names:
                    imported = name.evaluated_name
                    if imported in ("OpenAI", "AsyncOpenAI"):
                        self._client_names.add(imported)
            return None

        def visit_Assign(self, node: cst.Assign) -> Optional[bool]:
            # Check if the right-hand side is an OpenAI client constructor
            target_name = _extract_target_name(node.targets[0].target)
            if target_name is None:
                return None

            rhs = node.value
            if _is_openai_constructor(rhs, self._client_names):
                self._client_names.add(target_name)
            return None

        def visit_AnnAssign(self, node: cst.AnnAssign) -> Optional[bool]:
            if node.target is None or node.value is None:
                return None
            target_name = _extract_target_name(node.target)
            if target_name is None:
                return None
            if _is_openai_constructor(node.value, self._client_names):
                self._client_names.add(target_name)
            return None

    finder = _ClientFinder()
    wrapper.visit(finder)
    client_names.update(finder._client_names)

    return client_names


def _extract_target_name(target: cst.CSTNode) -> Optional[str]:
    """Extract the variable name from an assignment target.

    Handles:
    - simple: x = ...  -> "x"
    - attribute: self.x = ... -> "self.x"
    """
    if isinstance(target, cst.Name):
        return target.value
    if isinstance(target, cst.Attribute):
        # self.client -> "self.client"
        value = target.value
        if isinstance(value, cst.Name):
            return f"{value.value}.{target.attr.value}"
    return None


def _is_openai_constructor(
    node: cst.CSTNode, known_constructors: set[str]
) -> bool:
    """Check if a node is an OpenAI client construction call.

    Matches:
    - OpenAI()
    - openai.OpenAI()
    - AsyncOpenAI()
    - Known constructor names imported from openai
    """
    if not isinstance(node, cst.Call):
        return False

    func = node.func

    # Direct: OpenAI() or AsyncOpenAI()
    if isinstance(func, cst.Name):
        if func.value in known_constructors or func.value in (
            "OpenAI",
            "AsyncOpenAI",
        ):
            return True

    # Dotted: openai.OpenAI()
    if isinstance(func, cst.Attribute):
        if func.attr.value in ("OpenAI", "AsyncOpenAI"):
            if isinstance(func.value, cst.Name) and func.value.value == "openai":
                return True

    return False


def filter_detections(
    detections: list[Detection],
    client_names: set[str],
) -> tuple[list[Detection], list[Detection], list[Detection]]:
    """Split detections into (confirmed, rejected, unresolved).

    - confirmed: root_name is in client_names
    - rejected: root_name is known but NOT an OpenAI client
    - unresolved: root_name cannot be resolved locally (e.g. function param)
    """
    confirmed: list[Detection] = []
    rejected: list[Detection] = []
    unresolved: list[Detection] = []

    for d in detections:
        if d.root_name in client_names:
            confirmed.append(d)
        else:
            # For now, any root_name not in client_names is rejected.
            # Future work: use full scope analysis to distinguish "not a client"
            # from "unresolvable" (parameter, import from another module).
            # For the decoy test, this correctly rejects the FakeSDK client.
            rejected.append(d)

    return confirmed, rejected, unresolved


def detect_file_bound(path: str) -> tuple[list[Detection], list[Detection], list[Detection]]:
    """Full detection pipeline: raw detect + bind + filter.

    Returns (confirmed, rejected, unresolved).
    """
    from deprecationbot.detector import detect_file_raw

    raw = detect_file_raw(path)
    if not raw:
        return [], [], []

    try:
        with open(path, "r", encoding="utf-8") as f:
            source = f.read()
    except (OSError, UnicodeDecodeError):
        return [], [], []

    try:
        module = cst.parse_module(source)
    except cst.ParserSyntaxError:
        return [], [], []

    wrapper = cst.MetadataWrapper(module)
    client_names = find_openai_clients(module, wrapper)
    return filter_detections(raw, client_names)