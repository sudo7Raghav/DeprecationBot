"""Detect calls to OpenAI's deprecated Assistants API using libcst."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

import libcst as cst


@dataclass
class Detection:
    """A single detected call to the deprecated Assistants API."""

    file_path: str
    line: int
    column: int
    dotted_path: str  # e.g. "client.beta.threads.create"
    root_name: str  # the leftmost identifier, e.g. "client"
    method: str  # the final segment, e.g. "create"
    surface: str  # one of "assistants", "threads", "messages", "runs", "unknown"


def flatten_attribute(node: cst.CSTNode) -> Optional[str]:
    """Walk nested Attribute/Name nodes and return the dotted string.

    Returns None if the chain contains anything that isn't a plain
    attribute access (e.g. subscripts, calls in the middle).
    """
    parts: list[str] = []
    current = node
    while True:
        if isinstance(current, cst.Name):
            parts.append(current.value)
            break
        elif isinstance(current, cst.Attribute):
            attr = current.attr.value
            if isinstance(attr, str):
                parts.append(attr)
            else:
                return None
            current = current.value
        else:
            # Subscript, call, or something exotic in the middle — bail.
            return None
    parts.reverse()
    return ".".join(parts)


# Deprecated patterns to match (substring match on the dotted path,
# after the root variable):
_DEPRECATED_MARKERS = ("beta.assistants.", "beta.threads.")


def _classify_surface(dotted_path: str) -> str:
    """Determine the surface category from the dotted path."""
    lower = dotted_path.lower()
    if ".assistants." in lower:
        return "assistants"
    if ".messages." in lower:
        return "messages"
    if ".runs." in lower:
        return "runs"
    if ".threads." in lower:
        return "threads"
    return "unknown"


class AssistantsDetector(cst.CSTVisitor):
    """libcst visitor that detects deprecated Assistants API calls."""

    METADATA_DEPENDENCIES = (cst.metadata.PositionProvider,)

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.detections: list[Detection] = []

    def visit_Call(self, node: cst.Call) -> Optional[bool]:
        dotted = flatten_attribute(node.func)
        if dotted is None:
            return None

        # Check for deprecated patterns
        for marker in _DEPRECATED_MARKERS:
            if marker in dotted:
                # Extract root name (leftmost identifier)
                parts = dotted.split(".")
                root_name = parts[0]
                method = parts[-1]
                surface = _classify_surface(dotted)

                # Get position from metadata
                pos = self.get_metadata(cst.metadata.PositionProvider, node)
                line = pos.start.line if pos else 0
                column = pos.start.column if pos else 0

                self.detections.append(
                    Detection(
                        file_path=self.file_path,
                        line=line,
                        column=column,
                        dotted_path=dotted,
                        root_name=root_name,
                        method=method,
                        surface=surface,
                    )
                )
                break  # Don't double-count the same call

        return None  # Continue visiting children


def detect_file(path: str) -> list[Detection]:
    """Parse a Python file and return all deprecated API detections.

    Returns an empty list on parse failures.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            source = f.read()
    except (OSError, UnicodeDecodeError):
        return []

    try:
        module = cst.parse_module(source)
    except cst.ParserSyntaxError:
        return []

    wrapper = cst.MetadataWrapper(module)
    visitor = AssistantsDetector(file_path=path)
    wrapper.visit(visitor)
    return visitor.detections


def detect_file_raw(path: str) -> list[Detection]:
    """Raw detection without binding — kept for test use in Part 2."""
    return detect_file(path)


def detect_repo(root: str) -> list[Detection]:
    """Walk a directory tree and aggregate detections from all .py files.

    Skips common virtual-environment, dependency, and VCS directories.
    """
    skip_dirs = {".venv", "node_modules", ".git", "__pycache__", "site-packages"}
    all_detections: list[Detection] = []

    for dirpath, dirnames, filenames in os.walk(root):
        # Filter out dirs we want to skip
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]

        for filename in filenames:
            if filename.endswith(".py"):
                full_path = os.path.join(dirpath, filename)
                all_detections.extend(detect_file(full_path))

    return all_detections