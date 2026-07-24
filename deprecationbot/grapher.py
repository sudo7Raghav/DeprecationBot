"""Group related API calls into migration units via variable dataflow analysis."""

from __future__ import annotations

import os
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import libcst as cst

from deprecationbot.detector import Detection, flatten_attribute


@dataclass
class MigrationUnit:
    """A set of detections that must be migrated together."""

    detections: list[Detection] = field(default_factory=list)
    file_paths: set[str] = field(default_factory=set)
    assistant_var: Optional[str] = None
    thread_var: Optional[str] = None
    run_var: Optional[str] = None
    is_complete: bool = False
    crosses_files: bool = False


def _find_bound_variable(
    module: cst.Module, detection: Detection
) -> Optional[str]:
    """Walk up from a call node to find the variable it's assigned to, if any.

    Returns the variable name (e.g. "assistant", "thread") or None.
    Matches by both dotted_path and line number to handle multiple
    assignments with the same call pattern (e.g. a1=...create(), a2=...create()).
    """
    class _TargetBinder(cst.CSTVisitor):
        METADATA_DEPENDENCIES = (cst.metadata.PositionProvider,)

        def __init__(self, target_path: str, target_line: int):
            self.target_path = target_path
            self.target_line = target_line
            self.bound_var: Optional[str] = None

        def visit_Assign(self, node: cst.Assign) -> Optional[bool]:
            target = node.targets[0].target
            target_name = None
            if isinstance(target, cst.Name):
                target_name = target.value
            elif isinstance(target, cst.Attribute):
                inner = target.value
                if isinstance(inner, cst.Name):
                    target_name = f"{inner.value}.{target.attr.value}"

            if target_name is not None and isinstance(node.value, cst.Call):
                dotted = flatten_attribute(node.value.func)
                if dotted == self.target_path:
                    # Also check line number to distinguish a1=create() from a2=create()
                    pos = self.get_metadata(
                        cst.metadata.PositionProvider, node
                    )
                    if pos and pos.start.line == self.target_line:
                        self.bound_var = target_name
                        return False  # stop searching
            return None

    wrapper = cst.MetadataWrapper(module)
    binder = _TargetBinder(detection.dotted_path, detection.line)
    wrapper.visit(binder)
    return binder.bound_var


def _extract_arguments(detection: Detection, source: str) -> dict[str, str]:
    """Extract the variable names passed to thread_id=, assistant_id=, run_id=.

    Returns a dict mapping kwarg name -> variable name consumed.
    Matches by line number to handle duplicate call patterns.
    """
    module = cst.parse_module(source)

    result: dict[str, str] = {}

    class _ArgExtractor(cst.CSTVisitor):
        METADATA_DEPENDENCIES = (cst.metadata.PositionProvider,)

        def visit_Call(self, node: cst.Call) -> Optional[bool]:
            dotted = flatten_attribute(node.func)
            if dotted != detection.dotted_path:
                return None

            pos = self.get_metadata(cst.metadata.PositionProvider, node)
            if not pos or pos.start.line != detection.line:
                return None

            for arg in node.args:
                kw = arg.keyword
                if kw is None:
                    continue
                name = kw.value
                if name in ("thread_id", "assistant_id", "run_id"):
                    val = arg.value
                    # Handle thread.id -> thread
                    if isinstance(val, cst.Attribute):
                        if isinstance(val.value, cst.Name):
                            result[name] = val.value.value
                    elif isinstance(val, cst.Name):
                        result[name] = val.value
            return False  # Stop searching once found

    wrapper = cst.MetadataWrapper(module)
    wrapper.visit(_ArgExtractor())
    return result


def build_units(
    detections: list[Detection], module_map: dict[str, str] | None = None
) -> list[MigrationUnit]:
    """Group detections into MigrationUnits using variable dataflow.

    Args:
        detections: Flat list of detections from one or more files.
        module_map: Optional dict of file_path -> source code.

    Returns:
        List of MigrationUnits, one per connected component.
    """
    if not detections:
        return []

    # Load sources
    if not module_map:
        module_map = {}
        for d in detections:
            if d.file_path not in module_map:
                try:
                    with open(d.file_path, "r", encoding="utf-8") as f:
                        module_map[d.file_path] = f.read()
                except OSError:
                    module_map[d.file_path] = ""

    # Step 1: For each detection, find the variable it binds (output) and
    # the variables it consumes (inputs via thread_id=, assistant_id=, etc.)
    detection_vars: dict[int, dict] = {}  # idx -> {produces, consumes}
    for idx, d in enumerate(detections):
        source = module_map.get(d.file_path, "")
        produces_var = None
        consumes: dict[str, str] = {}

        if source:
            produces_var = _find_bound_variable(
                cst.parse_module(source), d
            )
            consumes = _extract_arguments(d, source)

        detection_vars[idx] = {
            "produces": produces_var,
            "consumes": consumes,
        }

    # Step 2: Build adjacency graph
    # An edge exists between detection A and B if:
    #   - A produces a variable that B consumes (via thread_id, assistant_id, etc.)
    #   - OR A and B share the same root_name (same client object)
    n = len(detections)
    adj: dict[int, set[int]] = {i: set() for i in range(n)}

    for i in range(n):
        for j in range(i + 1, n):
            edge = False

            # Check if i produces something j consumes
            prod_i = detection_vars[i]["produces"]
            if prod_i:
                consumes_j = detection_vars[j]["consumes"]
                if prod_i in consumes_j.values():
                    edge = True

            # Check if j produces something i consumes
            prod_j = detection_vars[j]["produces"]
            if prod_j:
                consumes_i = detection_vars[i]["consumes"]
                if prod_j in consumes_i.values():
                    edge = True

            if edge:
                adj[i].add(j)
                adj[j].add(i)

    # Step 3: Connected components via DFS
    visited: set[int] = set()
    units: list[MigrationUnit] = []

    for i in range(n):
        if i in visited:
            continue

        # DFS to find component
        component: list[int] = []
        stack = [i]
        while stack:
            node = stack.pop()
            if node in visited:
                continue
            visited.add(node)
            component.append(node)
            for neighbor in adj[node]:
                if neighbor not in visited:
                    stack.append(neighbor)

        # Build MigrationUnit from component
        unit_dets = [detections[idx] for idx in component]
        file_paths = set(d.file_path for d in unit_dets)

        # Identify variables
        assistant_var = None
        thread_var = None
        run_var = None

        for idx in component:
            d = detections[idx]
            prod = detection_vars[idx]["produces"]
            if d.surface == "assistants" and prod:
                assistant_var = prod
            elif (
                d.surface == "threads"
                and d.method == "create"
                and prod
            ):
                thread_var = prod
            elif d.surface == "runs" and prod:
                run_var = prod

        # Check completeness: has a creation call + a run call
        has_creation = any(
            d.surface in ("assistants", "threads")
            and d.method == "create"
            for d in unit_dets
        )
        has_run = any(d.surface == "runs" for d in unit_dets)
        is_complete = has_creation and has_run

        unit = MigrationUnit(
            detections=unit_dets,
            file_paths=file_paths,
            assistant_var=assistant_var,
            thread_var=thread_var,
            run_var=run_var,
            is_complete=is_complete,
            crosses_files=len(file_paths) > 1,
        )
        units.append(unit)

    return units