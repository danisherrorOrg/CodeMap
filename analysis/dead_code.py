"""
analysis/dead_code.py
---------------------
Identifies functions and classes that are defined in the repository but
never called anywhere in the codebase.

Read-only — uses pre-parsed ParsedFile and CallEdge data only.
Never executes code or writes to disk.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analysis.ast_parser import CallEdge, ParsedFile, Symbol


# ---------------------------------------------------------------------------
# Names that are always safe to be "uncalled" and should never be flagged.
# ---------------------------------------------------------------------------
_ALWAYS_EXEMPT_NAMES: frozenset[str] = frozenset(
    name.lower() for name in {
        # Python dunder / magic methods
        "__init__", "__str__", "__repr__", "__len__", "__eq__", "__hash__",
        "__lt__", "__le__", "__gt__", "__ge__", "__ne__", "__bool__",
        "__enter__", "__exit__", "__iter__", "__next__", "__getitem__",
        "__setitem__", "__delitem__", "__contains__", "__call__",
        "__get__", "__set__", "__delete__", "__class_getitem__",
        "__new__", "__del__", "__format__", "__bytes__",
        # Django / DRF framework hooks
        "setUp", "tearDown", "setUpClass", "tearDownClass",
        "get", "post", "put", "patch", "delete", "head", "options",
        "create", "update", "destroy", "retrieve", "list",
        "perform_create", "perform_update", "perform_destroy",
        "get_queryset", "get_serializer_class", "get_object",
        "save", "clean", "validate", "to_representation", "to_internal_value",
        # Celery / task runners
        "run", "apply_async", "delay",
        # Common entrypoints
        "main", "handle",
    }
)


def find_dead_code(
    parsed_files: dict[str, ParsedFile],
    all_edges: list[CallEdge],
    repo_root: str | None = None,
    entry_hints: list[str] | None = None,
    url_view_names: set[str] | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """
    Find functions and classes defined but never called.

    Parameters
    ----------
    parsed_files    : Output of ast_parser.parse_file across the repo.
    all_edges       : All CallEdge objects from call_graph.build_call_graph.
    repo_root       : Absolute path to the repo root (for relative paths).
    entry_hints     : File paths listed as entry_hints in .codemap.yaml.
    url_view_names  : Set of view function names discovered by url_scanner.
    scope           : If given, restrict dead code search to this sub-path.

    Returns
    -------
    dict with:
        dead_symbols     - list of dicts: name, kind, file, line
        total_defined    - total symbols examined
        total_dead       - count of dead symbols
    """
    root = Path(repo_root).resolve() if repo_root else None
    entry_hint_paths: set[str] = set()
    if entry_hints:
        for hint in entry_hints:
            p = (root / hint).resolve() if root else Path(hint).resolve()
            entry_hint_paths.add(str(p))

    exempt_views = url_view_names or set()

    # Build set of all callee names (normalised to lowercase bare name)
    # We track both bare names (e.g. "process_payment") and qualified ones
    # (e.g. "PaymentService.process_payment") to maximise recall.
    called_names: set[str] = set()
    for edge in all_edges:
        callee = edge.callee
        # bare name after last dot
        bare = callee.split(".")[-1].strip("<>")
        called_names.add(callee.lower())
        called_names.add(bare.lower())

    dead_symbols: list[dict] = []
    total_defined = 0

    for path_str, pf in parsed_files.items():
        if pf.parse_error:
            continue

        # Optionally restrict to scope
        if scope and scope not in path_str:
            continue

        # Resolve relative path for display
        abs_path = Path(path_str)
        if root:
            try:
                rel_path = str(abs_path.resolve().relative_to(root))
            except ValueError:
                rel_path = abs_path.name
        else:
            rel_path = abs_path.name

        is_entry_file = str(abs_path.resolve()) in entry_hint_paths
        is_test_file = "test" in rel_path.lower() or "tests" in rel_path.lower()

        for sym in pf.symbols:
            if sym.kind not in ("function", "method", "class"):
                continue

            # Always skip exempt names
            if sym.name.lower() in _ALWAYS_EXEMPT_NAMES:
                continue

            # Skip dunders (any __xxx__ pattern)
            if sym.name.startswith("__") and sym.name.endswith("__"):
                continue

            # Skip @property-decorated methods — accessed as attributes,
            # never appear as call edges, would always be false-positive dead code.
            if getattr(sym, "is_property", False):
                continue

            # Skip test functions / test classes
            if sym.name.lower().startswith("test"):
                continue

            # Skip names that are entry-point views (URL-mapped)
            if sym.name in exempt_views:
                continue

            # Skip symbols in entry-hint files (they're top-level by definition)
            if is_entry_file:
                continue

            total_defined += 1

            # Build qualified name variants to check
            qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
            bare_lower = sym.name.lower()
            qname_lower = qname.lower()

            is_called = bare_lower in called_names or qname_lower in called_names

            if not is_called:
                dead_symbols.append(
                    {
                        "name": qname,
                        "kind": sym.kind,
                        "file": rel_path,
                        "line": sym.line,
                        "docstring": sym.docstring,
                        "is_test_file": is_test_file,
                    }
                )

    # Sort: non-test files first, then alphabetically
    dead_symbols.sort(key=lambda d: (d["is_test_file"], d["file"], d["name"]))

    return {
        "dead_symbols": dead_symbols,
        "total_defined": total_defined,
        "total_dead": len(dead_symbols),
    }


def format_dead_code_summary(dead_info: dict[str, Any], max_items: int = 20) -> str:
    """Format dead code results as a Markdown section."""
    dead = dead_info["dead_symbols"]
    total_defined = dead_info["total_defined"]
    total_dead = dead_info["total_dead"]

    if total_dead == 0:
        return "\n### 💀 Dead Code Detector\n\n✅ No unreferenced symbols found in scope.\n"

    lines = ["\n### 💀 Dead Code Detector\n"]
    lines.append(
        f"Found **{total_dead}** potentially unreferenced symbol(s) "
        f"out of {total_defined} examined.\n"
    )
    lines.append(
        "> These symbols have no call edges pointing to them from anywhere in the repo. "
        "Verify manually before removing — they may be called dynamically, "
        "used as Django signal receivers, or invoked by an external framework.\n"
    )

    # Separate test-file and non-test entries
    source_dead = [d for d in dead if not d["is_test_file"]]
    test_dead = [d for d in dead if d["is_test_file"]]

    if source_dead:
        lines.append("#### In source files:")
        lines.append("| Symbol | Type | Location |")
        lines.append("| :--- | :--- | :--- |")
        for d in source_dead[:max_items]:
            doc = f" — {d['docstring'][:60]}" if d["docstring"] else ""
            lines.append(
                f"| **{d['name']}**{doc} | `{d['kind']}` | `{d['file']}:{d['line']}` |"
            )
        if len(source_dead) > max_items:
            lines.append(
                f"| ... and {len(source_dead) - max_items} more | | |"
            )
        lines.append("")

    if test_dead:
        lines.append(f"#### In test files ({len(test_dead)} helpers not directly called):")
        for d in test_dead[:5]:
            lines.append(f"- `{d['name']}` at `{d['file']}:{d['line']}`")
        if len(test_dead) > 5:
            lines.append(f"- ... and {len(test_dead) - 5} more test helpers")
        lines.append("")

    return "\n".join(lines)
