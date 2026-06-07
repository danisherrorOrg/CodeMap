"""
analysis/test_coverage.py
--------------------------
Produces a static test-coverage map by inspecting test files.

Approach (no runtime instrumentation needed):
  - Walk all files under a `tests/` directory (or any file whose name
    starts with `test_` / ends with `_test.py`).
  - Collect every function call and import inside those test files.
  - Match test function names and import names back to source symbols
    to determine which source symbols appear to be tested.

Read-only — uses pre-parsed ParsedFile data only.
Never executes code or writes to disk.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from analysis.ast_parser import ParsedFile, Symbol


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_test_file(path_str: str) -> bool:
    """Return True if the file is part of the test suite."""
    name = Path(path_str).name.lower()
    parts = Path(path_str).parts
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or "tests" in [p.lower() for p in parts]
        or "test" in [p.lower() for p in parts]
    )


def _bare(name: str) -> str:
    """Return the bare (last-segment) name of a qualified symbol."""
    return name.split(".")[-1].lower()


def _normalize(name: str) -> str:
    """Strip common test prefixes so test_process_payment → process_payment."""
    n = name.lower()
    for prefix in ("test_", "tests_"):
        if n.startswith(prefix):
            return n[len(prefix):]
    return n


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_test_coverage_map(
    parsed_files: dict[str, ParsedFile],
    repo_root: str | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """
    Build a static test-coverage map for source symbols in *scope*.

    Parameters
    ----------
    parsed_files : Output of ast_parser.parse_file across the whole repo.
    repo_root    : Absolute path to the repo root (for relative paths).
    scope        : If given, restrict source symbols to this sub-path.

    Returns
    -------
    dict with:
        covered      - list of dicts: name, kind, file, line, test_file
        uncovered    - list of dicts: name, kind, file, line
        total        - total source symbols examined
        pct_covered  - float 0–100
        test_files   - list of test file paths found
    """
    root = Path(repo_root).resolve() if repo_root else None

    def _rel(path_str: str) -> str:
        abs_p = Path(path_str).resolve()
        if root:
            try:
                return str(abs_p.relative_to(root))
            except ValueError:
                pass
        return Path(path_str).name

    # -----------------------------------------------------------------------
    # Step 1: Collect all test-file symbols and callees
    # -----------------------------------------------------------------------
    test_files: list[str] = []

    # Collected from test files:
    # - names of test functions (after stripping "test_" prefix)
    # - names of callees made inside test functions
    # - names of imported symbols (they are likely the subjects under test)
    tested_names: set[str] = set()      # bare lowercase names considered "tested"
    tested_files_by_name: dict[str, str] = {}  # bare_name → test file rel path

    for path_str, pf in parsed_files.items():
        if not _is_test_file(path_str):
            continue
        if pf.parse_error:
            continue

        rel = _rel(path_str)
        test_files.append(rel)

        # Extract what the test file imports (direct subjects under test)
        for imp in pf.imports:
            imp_name = (imp.get("name") or imp.get("module") or "").split(".")[-1].lower()
            if imp_name:
                tested_names.add(imp_name)
                tested_files_by_name.setdefault(imp_name, rel)

        for sym in pf.symbols:
            if sym.name.lower().startswith("test"):
                # test_process_payment → process_payment
                normalized = _normalize(sym.name)
                if normalized:
                    tested_names.add(normalized)
                    tested_files_by_name.setdefault(normalized, rel)
                # Also add the raw name
                tested_names.add(sym.name.lower())
                tested_files_by_name.setdefault(sym.name.lower(), rel)

        # Extract callees — the actual functions/classes called in tests
        for edge in pf.call_edges:
            bare = _bare(edge.callee)
            if bare and not bare.startswith("<"):
                tested_names.add(bare)
                tested_files_by_name.setdefault(bare, rel)

    # -----------------------------------------------------------------------
    # Step 2: Examine source symbols to classify covered vs uncovered
    # -----------------------------------------------------------------------
    covered: list[dict] = []
    uncovered: list[dict] = []

    SKIP_KINDS = {"import"}
    SKIP_NAMES = frozenset({
        "setUp", "tearDown", "setUpClass", "tearDownClass",
        "main", "handle", "run",
    })

    for path_str, pf in parsed_files.items():
        if _is_test_file(path_str):
            continue
        if pf.parse_error:
            continue

        # Scope filter
        if scope and scope not in path_str:
            continue

        rel = _rel(path_str)

        for sym in pf.symbols:
            if sym.kind in SKIP_KINDS:
                continue
            if sym.name.lower() in SKIP_NAMES:
                continue
            if sym.name.startswith("__") and sym.name.endswith("__"):
                continue
            if sym.kind not in ("function", "method", "class"):
                continue

            bare = sym.name.lower()
            qname_lower = f"{sym.parent.lower()}.{bare}" if sym.parent else bare

            is_covered = bare in tested_names or qname_lower in tested_names

            entry = {
                "name": f"{sym.parent}.{sym.name}" if sym.parent else sym.name,
                "kind": sym.kind,
                "file": rel,
                "line": sym.line,
            }

            if is_covered:
                entry["test_file"] = tested_files_by_name.get(bare, tested_files_by_name.get(qname_lower, "unknown"))
                covered.append(entry)
            else:
                uncovered.append(entry)

    total = len(covered) + len(uncovered)
    pct = round(100.0 * len(covered) / total, 1) if total else 0.0

    covered.sort(key=lambda d: (d["file"], d["name"]))
    uncovered.sort(key=lambda d: (d["file"], d["name"]))

    return {
        "covered": covered,
        "uncovered": uncovered,
        "total": total,
        "pct_covered": pct,
        "test_files": sorted(set(test_files)),
    }


def format_test_coverage_summary(
    coverage_info: dict[str, Any],
    max_uncovered: int = 15,
) -> str:
    """Format test coverage map as a Markdown section."""
    covered = coverage_info["covered"]
    uncovered = coverage_info["uncovered"]
    total = coverage_info["total"]
    pct = coverage_info["pct_covered"]
    test_files = coverage_info["test_files"]

    if total == 0:
        return "\n### 🧪 Test Coverage Map\n\n_No source symbols found in scope._\n"

    # Coverage bar (10 blocks)
    filled = round(pct / 10)
    bar = "█" * filled + "░" * (10 - filled)

    lines = ["\n### 🧪 Test Coverage Map\n"]
    lines.append(f"`{bar}` **{pct}%** coverage ({len(covered)}/{total} symbols appear tested)\n")

    if test_files:
        lines.append(f"**Test files found:** {len(test_files)}")
        for tf in test_files[:5]:
            lines.append(f"  - `{tf}`")
        if len(test_files) > 5:
            lines.append(f"  - ... and {len(test_files) - 5} more")
        lines.append("")

    if uncovered:
        lines.append(f"#### ⚠️ Untested symbols ({len(uncovered)}):")
        lines.append(
            "> These symbols have no matching test function or import in any test file. "
            "Verify before modifying.\n"
        )
        lines.append("| Symbol | Type | Location |")
        lines.append("| :--- | :--- | :--- |")
        for d in uncovered[:max_uncovered]:
            lines.append(
                f"| `{d['name']}` | `{d['kind']}` | `{d['file']}:{d['line']}` |"
            )
        if len(uncovered) > max_uncovered:
            lines.append(f"| ... and {len(uncovered) - max_uncovered} more | | |")
        lines.append("")

    if covered:
        lines.append(f"#### ✅ Symbols with test coverage ({len(covered)}):")
        for d in covered[:10]:
            tf = d.get("test_file", "")
            tf_note = f" ← `{tf}`" if tf and tf != "unknown" else ""
            lines.append(f"- `{d['name']}` (`{d['file']}:{d['line']}`){tf_note}")
        if len(covered) > 10:
            lines.append(f"- ... and {len(covered) - 10} more covered symbols")
        lines.append("")

    return "\n".join(lines)
