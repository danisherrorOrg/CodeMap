"""
analysis/import_graph.py
-------------------------
Builds a file-to-file import dependency graph from ParsedFile imports.
Uses networkx to identify circular dependencies and top imported files.
Pure read-only/static analysis.
"""

from __future__ import annotations

import networkx as nx
from pathlib import Path
from typing import Any


class ImportGraph:
    def __init__(self, repo_path: str | Path, parsed_files: dict[str, Any]):
        self.repo_path = Path(repo_path).resolve()
        self.graph = nx.DiGraph()

        # Initialize nodes with all file paths
        for path in parsed_files:
            self.graph.add_node(path)

        self._build_graph(parsed_files)

    def _build_graph(self, parsed_files: dict[str, Any]):
        # Map module names to absolute file paths
        module_to_file: dict[str, str] = {}
        resolved_to_original: dict[str, str] = {}
        for path_str in parsed_files:
            path_obj = Path(path_str).resolve()
            resolved_to_original[str(path_obj)] = path_str
            try:
                rel = path_obj.relative_to(self.repo_path)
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

        # Resolve import dependencies
        for source_file, pf in parsed_files.items():
            if pf.parse_error:
                continue

            source_file_resolved = str(Path(source_file).resolve())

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
                    # Resolve longest module name match
                    # e.g., if target_mod is 'analysis.ast_parser.parse_file',
                    # check if 'analysis.ast_parser.parse_file' is in module_to_file,
                    # then 'analysis.ast_parser', then 'analysis'.
                    parts = target_mod.split(".")
                    for i in range(len(parts), 0, -1):
                        sub_mod = ".".join(parts[:i])
                        if sub_mod in module_to_file:
                            target_file_resolved = module_to_file[sub_mod]
                            orig_target = resolved_to_original.get(target_file_resolved, target_file_resolved)
                            orig_source = resolved_to_original.get(source_file_resolved, source_file)
                            if orig_target != orig_source:
                                self.graph.add_edge(orig_source, orig_target)
                            break

    def find_cycles(self) -> list[list[str]]:
        """Find circular import dependencies in the repository (as relative paths)."""
        cycles = []
        try:
            raw_cycles = list(nx.simple_cycles(self.graph))
            for cycle in raw_cycles:
                cycle_rel = []
                for p in cycle:
                    try:
                        cycle_rel.append(str(Path(p).resolve().relative_to(self.repo_path)))
                    except ValueError:
                        cycle_rel.append(p)
                cycles.append(cycle_rel)
        except Exception:
            pass
        return cycles

    def get_top_imported(self, limit: int = 10) -> list[tuple[str, int]]:
        """Get the most imported files in the repository (as relative paths)."""
        in_degrees = dict(self.graph.in_degree())
        sorted_nodes = sorted(in_degrees.items(), key=lambda x: x[1], reverse=True)

        results = []
        for p, count in sorted_nodes[:limit]:
            if count == 0:
                continue
            try:
                rel_path = str(Path(p).resolve().relative_to(self.repo_path))
            except ValueError:
                rel_path = p
            results.append((rel_path, count))
        return results

    def format_summary(self) -> str:
        """Format the import graph findings as a Markdown string."""
        sections = ["\n### Import Graph Analysis\n"]

        # 1. Circular dependencies
        cycles = self.find_cycles()
        if cycles:
            sections.append("#### ⚠️ Circular Import Dependencies Detected\n")
            for cycle in cycles:
                cycle_str = " → ".join(f"`{p}`" for p in cycle) + f" → `{cycle[0]}`"
                sections.append(f"- Cycle: {cycle_str}")
            sections.append("")
        else:
            sections.append("✓ No circular import dependencies detected.\n")

        # 2. Key/Top imports
        top_imports = self.get_top_imported(5)
        if top_imports:
            sections.append("#### Most Imported Modules\n")
            for rel_path, count in top_imports:
                sections.append(f"- `{rel_path}`: imported by {count} file(s)")
            sections.append("")

        return "\n".join(sections)
