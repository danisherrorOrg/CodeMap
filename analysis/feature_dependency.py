"""
analysis/feature_dependency.py
------------------------------
Aggregates file-level dependencies (calls and imports) into feature/package level
dependencies, highlighting package relationships and circular dependencies.
Pure read-only/static analysis.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
import networkx as nx
from analysis.ast_parser import CallEdge, ParsedFile


def _get_feature_name(
    path_str: str,
    repo_root: Path,
    feature_map: dict[str, str] | None = None,
) -> str:
    """
    Resolve which feature/package domain a file belongs to.
    Uses feature_map values first, falling back to top-level folder names.
    """
    abs_path = Path(path_str).resolve()
    try:
        rel_path = abs_path.relative_to(repo_root)
    except ValueError:
        return "external"

    parts = rel_path.parts
    if not parts:
        return "root"

    # Try feature_map first
    if feature_map:
        for feat_name, feat_path in feature_map.items():
            feat_p = Path(feat_path).rstrip("/")
            if str(rel_path).startswith(feat_p):
                return feat_name

    # Fall back to first folder name
    if len(parts) > 1:
        return parts[0]
    
    # Root level file
    return "root"


def build_feature_graph(
    parsed_files: dict[str, ParsedFile],
    all_edges: list[CallEdge],
    repo_root: str | None = None,
    feature_map: dict[str, str] | None = None,
) -> nx.DiGraph:
    """
    Build package-to-package dependency graph based on calls and imports.
    """
    graph = nx.DiGraph()
    root = Path(repo_root).resolve() if repo_root else Path(".")

    # 1. Resolve package domains and map imports
    # Resolve module-to-file mapping for import resolution
    module_to_file: dict[str, str] = {}
    for path_str in parsed_files:
        path_obj = Path(path_str).resolve()
        try:
            rel = path_obj.relative_to(root)
        except ValueError:
            continue

        parts = list(rel.parts)
        if parts:
            if parts[-1] == "__init__.py":
                parts.pop()
            elif parts[-1].endswith(".py"):
                parts[-1] = parts[-1][:-3]

            mod_name = ".".join(parts)
            module_to_file[mod_name] = str(path_obj)

    # 2. Add dependencies from imports
    for source_file, pf in parsed_files.items():
        if pf.parse_error:
            continue

        src_feat = _get_feature_name(source_file, root, feature_map)
        if src_feat in ("root", "external"):
            continue

        for imp in pf.imports:
            kind = imp.get("kind", "")
            module = imp.get("module", "")

            possible_targets = []
            if kind == "import":
                possible_targets.append(module)
            elif kind == "from_import":
                possible_targets.append(module)
                name = imp.get("name", "")
                if name:
                    possible_targets.append(f"{module}.{name}")

            for target_mod in possible_targets:
                parts = target_mod.split(".")
                for i in range(len(parts), 0, -1):
                    sub_mod = ".".join(parts[:i])
                    if sub_mod in module_to_file:
                        target_file = module_to_file[sub_mod]
                        tgt_feat = _get_feature_name(target_file, root, feature_map)
                        if tgt_feat not in ("root", "external") and src_feat != tgt_feat:
                            graph.add_edge(src_feat, tgt_feat, type="import")
                        break

    # 3. Add dependencies from call edges
    for edge in all_edges:
        # Resolve caller file
        src_feat = _get_feature_name(edge.file_path, root, feature_map)
        if src_feat in ("root", "external"):
            continue

        # Resolve callee file: find which parsed file defines this callee name
        # E.g. callee is 'PaymentService.create', we search for defining symbol
        tgt_feat = None
        callee_base = edge.callee.split(".")[0]
        for path_str, pf in parsed_files.items():
            for sym in pf.symbols:
                if sym.name == callee_base or (sym.parent and sym.parent == callee_base):
                    tgt_feat = _get_feature_name(path_str, root, feature_map)
                    break
            if tgt_feat:
                break

        if tgt_feat and tgt_feat not in ("root", "external") and src_feat != tgt_feat:
            # Add or update edge
            if graph.has_edge(src_feat, tgt_feat):
                graph[src_feat][tgt_feat]["type"] = "both"
            else:
                graph.add_edge(src_feat, tgt_feat, type="call")

    return graph


def find_feature_cycles(graph: nx.DiGraph) -> list[list[str]]:
    """Identify package-level circular dependencies."""
    try:
        return list(nx.simple_cycles(graph))
    except Exception:
        return []


def format_feature_dependency_summary(
    graph: nx.DiGraph,
    cycles: list[list[str]],
) -> str:
    """Format package dependency graph findings as a Markdown string."""
    lines = ["\n### 📦 Feature Dependency Graph\n"]

    if not graph.nodes:
        return lines[0] + "_No high-level package/feature dependencies detected._\n"

    # 1. Package-level cycles (Circular Dependencies)
    if cycles:
        lines.append("#### ⚠️ Circular Feature Dependencies Detected\n")
        lines.append("> The following packages call or import each other in a loop. ")
        lines.append("Consider decoupling them to maintain clean architecture boundaries.\n")
        for cycle in cycles:
            cycle_str = " → ".join(f"`{p}`" for p in cycle) + f" → `{cycle[0]}`"
            lines.append(f"- Cycle: **{cycle_str}**")
        lines.append("")
    else:
        lines.append("✓ No circular dependencies detected between high-level packages.\n")

    # 2. Package relationships
    lines.append("#### Package Dependencies Table\n")
    lines.append("| Package | Depends On | Dependency Type |")
    lines.append("| :--- | :--- | :--- |")
    for u, v, data in sorted(graph.edges(data=True), key=lambda x: (x[0], x[1])):
        dep_type = data.get("type", "dependency")
        lines.append(f"| `{u}` | `{v}` | `{dep_type}` |")
    lines.append("")

    return "\n".join(lines)
