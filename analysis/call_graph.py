"""
analysis/call_graph.py
----------------------
Builds a function-to-function call graph from ParsedFile data.
Supports depth-limited BFS/DFS traversal with conditional edge labels.
Flags dynamic calls explicitly. Never writes to disk.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from analysis.ast_parser import CallEdge, ParsedFile

HAS_NETWORKX = False


@dataclass
class CallNode:
    qualified_name: str   # e.g. "PaymentService.create"
    file_path: str
    depth: int = 0
    truncated: bool = False


@dataclass
class CallGraphResult:
    nodes: list[CallNode]
    edges: list[CallEdge]
    dynamic_calls: list[dict]
    truncated_branches: list[str]
    root: str
    max_depth: int


def build_call_graph(
    parsed_files: dict[str, ParsedFile],
) -> tuple[None, list[CallEdge]]:
    """
    Build a global call graph from all parsed files.
    Returns (None, flat list of all CallEdges).
    """
    all_edges: list[CallEdge] = []
    for pf in parsed_files.values():
        if not pf.parse_error:
            all_edges.extend(pf.call_edges)

    return None, all_edges


def trace_callers(
    all_edges: list[CallEdge],
    target_function: str | list[str] | set[str],
    max_depth: int = 15,
) -> CallGraphResult:
    """
    Find all callers of `target_function` up to `max_depth` hops.
    Uses BFS traversal working backwards through the call graph.

    Parameters
    ----------
    all_edges:       All CallEdge objects from parse_files.
    target_function: Function name(s) to trace.
    max_depth:       Maximum number of hops from the target.

    Returns
    -------
    CallGraphResult with nodes, edges, dynamic calls, and truncated branches.
    """
    # Build reverse lookup: callee → [CallEdge]
    callee_to_edges: dict[str, list[CallEdge]] = {}
    for edge in all_edges:
        callee_to_edges.setdefault(edge.callee, []).append(edge)

    # Find the exact callee matches
    if isinstance(target_function, (list, set)):
        target_set = {t.lower() for t in target_function}
        matching_callees = []
        for c in callee_to_edges:
            c_lower = c.lower()
            if any(t == c_lower or t.endswith("." + c_lower) or c_lower.endswith("." + t) for t in target_set):
                matching_callees.append(c)
    else:
        matching_callees = [
            c for c in callee_to_edges
            if target_function.lower() in c.lower()
        ]

    visited_nodes: set[str] = set()
    result_nodes: list[CallNode] = []
    result_edges: list[CallEdge] = []
    dynamic_calls: list[dict] = []
    truncated_branches: list[str] = []

    # Seed queue with direct callers
    queue: deque[tuple[str, int]] = deque()
    for callee in matching_callees:
        queue.append((callee, 0))
        if callee not in visited_nodes:
            visited_nodes.add(callee)
            result_nodes.append(CallNode(
                qualified_name=callee,
                file_path="",
                depth=0,
            ))

    while queue:
        current, depth = queue.popleft()

        edges_for_current = callee_to_edges.get(current, [])
        for edge in edges_for_current:
            result_edges.append(edge)

            if edge.is_dynamic:
                dynamic_calls.append({
                    "source_file": edge.file_path,
                    "line": edge.line,
                    "pattern": edge.dynamic_pattern,
                    "callee": edge.callee,
                })
                continue

            caller = edge.caller
            if caller in visited_nodes:
                continue

            visited_nodes.add(caller)
            new_depth = depth + 1

            if new_depth > max_depth:
                truncated_branches.append(
                    f"{caller} → {current} [truncated at depth {new_depth}]"
                )
                result_nodes.append(CallNode(
                    qualified_name=caller,
                    file_path=edge.file_path,
                    depth=new_depth,
                    truncated=True,
                ))
                continue

            result_nodes.append(CallNode(
                qualified_name=caller,
                file_path=edge.file_path,
                depth=new_depth,
            ))
            queue.append((caller, new_depth))

    root_str = ", ".join(target_function) if isinstance(target_function, (list, set)) else target_function
    return CallGraphResult(
        nodes=result_nodes,
        edges=result_edges,
        dynamic_calls=dynamic_calls,
        truncated_branches=truncated_branches,
        root=root_str,
        max_depth=max_depth,
    )


def trace_callees(
    all_edges: list[CallEdge],
    source_function: str | list[str] | set[str],
    max_depth: int = 15,
) -> CallGraphResult:
    """
    Find all functions called BY `source_function`, tracing outward.
    Uses BFS from source through the call graph.
    """
    # Build forward lookup: caller → [CallEdge]
    caller_to_edges: dict[str, list[CallEdge]] = {}
    for edge in all_edges:
        caller_to_edges.setdefault(edge.caller, []).append(edge)

    # Find matching callers
    if isinstance(source_function, (list, set)):
        target_set = {t.lower() for t in source_function}
        matching_callers = []
        for c in caller_to_edges:
            c_lower = c.lower()
            if any(t == c_lower or t.endswith("." + c_lower) or c_lower.endswith("." + t) for t in target_set):
                matching_callers.append(c)
    else:
        matching_callers = [
            c for c in caller_to_edges
            if source_function.lower() in c.lower()
        ]

    visited_nodes: set[str] = set()
    result_nodes: list[CallNode] = []
    result_edges: list[CallEdge] = []
    dynamic_calls: list[dict] = []
    truncated_branches: list[str] = []

    queue: deque[tuple[str, int]] = deque()
    for caller in matching_callers:
        queue.append((caller, 0))
        if caller not in visited_nodes:
            visited_nodes.add(caller)
            result_nodes.append(CallNode(
                qualified_name=caller,
                file_path="",
                depth=0,
            ))

    while queue:
        current, depth = queue.popleft()

        edges_for_current = caller_to_edges.get(current, [])
        for edge in edges_for_current:
            result_edges.append(edge)

            if edge.is_dynamic:
                dynamic_calls.append({
                    "source_file": edge.file_path,
                    "line": edge.line,
                    "pattern": edge.dynamic_pattern,
                    "callee": edge.callee,
                })
                continue

            callee = edge.callee
            if callee in visited_nodes:
                continue

            visited_nodes.add(callee)
            new_depth = depth + 1

            if new_depth > max_depth:
                truncated_branches.append(
                    f"{current} → {callee} [truncated at depth {new_depth}]"
                )
                result_nodes.append(CallNode(
                    qualified_name=callee,
                    file_path=edge.file_path,
                    depth=new_depth,
                    truncated=True,
                ))
                continue

            result_nodes.append(CallNode(
                qualified_name=callee,
                file_path=edge.file_path,
                depth=new_depth,
            ))
            queue.append((callee, new_depth))

    root_str = ", ".join(source_function) if isinstance(source_function, (list, set)) else source_function
    return CallGraphResult(
        nodes=result_nodes,
        edges=result_edges,
        dynamic_calls=dynamic_calls,
        truncated_branches=truncated_branches,
        root=root_str,
        max_depth=max_depth,
    )
