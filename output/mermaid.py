"""
output/mermaid.py
-----------------
Generates Mermaid graph TD diagrams from call graph data.
Produces conditional edge labels for if/else, try/except, while, assert branches.
Pure formatting — no file I/O.
"""

from __future__ import annotations

import re
from analysis.call_graph import CallGraphResult, CallEdge

MAX_NODES_IN_DIAGRAM = 20
MAX_LABEL_LEN = 40


def _safe_node_id(name: str) -> str:
    """Convert a qualified name to a safe Mermaid node ID."""
    # Replace anything not alphanumeric/underscore with underscore
    safe = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    # Mermaid node IDs can't start with a digit
    if safe and safe[0].isdigit():
        safe = "n_" + safe
    return safe or "unknown"


def _truncate_label(text: str, max_len: int = MAX_LABEL_LEN) -> str:
    if len(text) > max_len:
        text = text[:max_len - 3] + "..."
    return text.replace('"', "'")


def call_graph_to_mermaid(
    call_result: CallGraphResult,
    title: str = "",
    max_nodes: int = MAX_NODES_IN_DIAGRAM,
) -> str:
    """
    Convert a CallGraphResult into a Mermaid graph TD diagram string.

    Parameters
    ----------
    call_result: Output from trace_callers() or trace_callees().
    title:       Optional title comment at the top.
    max_nodes:   Limit diagram to this many nodes.

    Returns
    -------
    Mermaid diagram as a string (without ```mermaid fences — add those yourself).
    """
    lines = ["graph TD"]
    if title:
        lines.append(f"    %% {title}")

    # Collect unique nodes (limited)
    all_names: list[str] = []
    seen: set[str] = set()

    # Root node first
    root = call_result.root
    if root not in seen:
        seen.add(root)
        all_names.append(root)

    for node in call_result.nodes:
        if node.qualified_name not in seen:
            seen.add(node.qualified_name)
            all_names.append(node.qualified_name)
        if len(all_names) >= max_nodes:
            break

    # Declare nodes with display labels
    lines.append("")
    for name in all_names:
        node_id = _safe_node_id(name)
        # Shorten display label for readability, but keep class prefix if present
        if "." in name:
            parts = name.split(".")
            display = ".".join(parts[-2:])
        else:
            display = name
        if len(display) > 30:
            display = display[:27] + "..."
        lines.append(f'    {node_id}["{display}"]')

    # Mark truncated nodes
    for node in call_result.nodes:
        if node.truncated and node.qualified_name in seen:
            node_id = _safe_node_id(node.qualified_name)
            lines.append(f'    style {node_id} fill:#f9f,stroke:#999,stroke-dasharray:5 5')

    # Add edges
    lines.append("")
    drawn_edges: set[tuple[str, str, str]] = set()

    for edge in call_result.edges:
        caller = edge.caller
        callee = edge.callee

        # Only draw edges between nodes we've declared
        if caller not in seen or callee not in seen:
            continue

        caller_id = _safe_node_id(caller)
        callee_id = _safe_node_id(callee)

        label = ""
        if edge.condition:
            label = _truncate_label(edge.condition)

        edge_key = (caller_id, callee_id, label)
        if edge_key in drawn_edges:
            continue
        drawn_edges.add(edge_key)

        if label:
            lines.append(f'    {caller_id} -->|"{label}"| {callee_id}')
        else:
            lines.append(f'    {caller_id} --> {callee_id}')

    # Mark dynamic calls
    if call_result.dynamic_calls:
        lines.append("")
        lines.append("    %% Dynamic calls (cannot resolve statically)")
        for i, d in enumerate(call_result.dynamic_calls[:5]):
            dynamic_id = f"dynamic_{i}"
            lines.append(f'    {dynamic_id}["[DYNAMIC CALL]"]')
            lines.append(f'    style {dynamic_id} fill:#ffd,stroke:#cc0')

    # Mark truncated branches
    if call_result.truncated_branches:
        lines.append("")
        lines.append(f"    %% {len(call_result.truncated_branches)} branch(es) truncated at depth {call_result.max_depth}")

    return "\n".join(lines)


def edges_to_mermaid(
    edges: list[CallEdge],
    title: str = "",
    max_nodes: int = MAX_NODES_IN_DIAGRAM,
) -> str:
    """
    Convert a flat list of CallEdge objects directly to a Mermaid diagram.
    Useful when you have edges but not a full CallGraphResult.
    """
    lines = ["graph TD"]
    if title:
        lines.append(f"    %% {title}")

    # Collect unique node names
    names: set[str] = set()
    for edge in edges[:max_nodes * 3]:
        names.add(edge.caller)
        if not edge.is_dynamic:
            names.add(edge.callee)

    names_list = list(names)[:max_nodes]
    name_set = set(names_list)

    lines.append("")
    for name in names_list:
        node_id = _safe_node_id(name)
        if "." in name:
            parts = name.split(".")
            display = ".".join(parts[-2:])
        else:
            display = name
        if len(display) > 30:
            display = display[:27] + "..."
        lines.append(f'    {node_id}["{display}"]')

    lines.append("")
    drawn: set[tuple[str, str, str]] = set()
    for edge in edges:
        if edge.caller not in name_set or edge.callee not in name_set:
            continue
        if edge.is_dynamic:
            continue

        caller_id = _safe_node_id(edge.caller)
        callee_id = _safe_node_id(edge.callee)
        label = _truncate_label(edge.condition) if edge.condition else ""

        key = (caller_id, callee_id, label)
        if key in drawn:
            continue
        drawn.add(key)

        if label:
            lines.append(f'    {caller_id} -->|"{label}"| {callee_id}')
        else:
            lines.append(f'    {caller_id} --> {callee_id}')

    return "\n".join(lines)


def wrap_mermaid(diagram: str) -> str:
    """Wrap a mermaid diagram string in markdown code fences."""
    return f"```mermaid\n{diagram}\n```"
