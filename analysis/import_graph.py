"""
analysis/import_graph.py
------------------------
Builds a directed import dependency graph from parsed Python files.
Uses networkx. Never writes to disk.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import networkx as nx
    HAS_NETWORKX = True
except ImportError:
    HAS_NETWORKX = False

from analysis.ast_parser import ParsedFile


def build_import_graph(
    parsed_files: dict[str, ParsedFile],
    repo_root: str | Path,
) -> "nx.DiGraph | dict":
    """
    Build a directed graph where nodes are Python module paths
    and edges represent import relationships.

    Returns a networkx DiGraph if networkx is available,
    otherwise returns a plain dict adjacency list.
    """
    repo_root = Path(repo_root)

    # Build a quick lookup: module dotted name → file path
    module_to_path: dict[str, str] = {}
    for file_path in parsed_files:
        rel = Path(file_path)
        try:
            rel = rel.relative_to(repo_root)
        except ValueError:
            pass
        # Convert path to dotted module name
        parts = list(rel.parts)
        if parts[-1] == "__init__.py":
            parts = parts[:-1]
        else:
            parts[-1] = parts[-1].removesuffix(".py")
        dotted = ".".join(parts)
        module_to_path[dotted] = file_path

    if HAS_NETWORKX:
        G = nx.DiGraph()
        for file_path, pf in parsed_files.items():
            if pf.parse_error:
                continue
            G.add_node(file_path)
            for imp in pf.imports:
                module = imp.get("module", "")
                name = imp.get("name", "")
                # Try to find local module
                candidates = [module, f"{module}.{name}"]
                for candidate in candidates:
                    if candidate in module_to_path:
                        target = module_to_path[candidate]
                        G.add_edge(file_path, target, label=f"imports {name or module}")
                        break
        return G
    else:
        # Fallback: plain adjacency dict
        adj: dict[str, list[str]] = {}
        for file_path, pf in parsed_files.items():
            if pf.parse_error:
                continue
            adj[file_path] = []
            for imp in pf.imports:
                module = imp.get("module", "")
                name = imp.get("name", "")
                for candidate in [module, f"{module}.{name}"]:
                    if candidate in module_to_path:
                        adj[file_path].append(module_to_path[candidate])
                        break
        return adj


def get_import_summary(graph: Any, file_path: str) -> dict:
    """Return what a file imports and what imports it."""
    if HAS_NETWORKX and isinstance(graph, object) and hasattr(graph, "predecessors"):
        import networkx as nx
        return {
            "imports": list(graph.successors(file_path)) if file_path in graph else [],
            "imported_by": list(graph.predecessors(file_path)) if file_path in graph else [],
        }
    # Plain dict
    if isinstance(graph, dict):
        imports = graph.get(file_path, [])
        imported_by = [k for k, v in graph.items() if file_path in v]
        return {"imports": imports, "imported_by": imported_by}
    return {"imports": [], "imported_by": []}
