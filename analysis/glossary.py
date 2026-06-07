"""
analysis/glossary.py
--------------------
Generates a living domain glossary of classes, functions, and model definitions
by extracting docstrings and symbol definitions from the target repository.
"""

from __future__ import annotations

from pathlib import Path
from analysis.ast_parser import ParsedFile


def build_glossary(
    parsed_files: dict[str, ParsedFile],
    repo_root: str | None = None,
) -> str:
    """
    Build a glossary of classes and functions defined in the repository.

    Args:
        parsed_files: Mapping of absolute path → ParsedFile from ast_parser.
        repo_root:    Absolute path to the repository root. When provided,
                      the Location column shows paths relative to the root
                      (e.g. ``payments/services.py:42``) instead of just
                      the bare filename.
    """
    lines = ["\n### 📖 Living Domain Glossary\n"]
    lines.append("| Term / Symbol | Type | Location | Description |")
    lines.append("| :--- | :--- | :--- | :--- |")

    root = Path(repo_root).resolve() if repo_root else None
    count = 0

    for path_str, pf in parsed_files.items():
        if pf.parse_error:
            continue

        # Prefer repo-relative path; fall back to bare filename
        abs_path = Path(path_str).resolve()
        if root:
            try:
                rel_path = str(abs_path.relative_to(root))
            except ValueError:
                rel_path = abs_path.name
        else:
            rel_path = abs_path.name

        for sym in sorted(pf.symbols, key=lambda s: s.name):
            if sym.kind in ("class", "function"):
                desc = sym.docstring if sym.docstring else "_No description provided._"
                desc = desc.replace("\n", " ").strip()
                lines.append(f"| **{sym.name}** | `{sym.kind}` | `{rel_path}:{sym.line}` | {desc} |")
                count += 1

    if count == 0:
        return ""

    return "\n".join(lines)
