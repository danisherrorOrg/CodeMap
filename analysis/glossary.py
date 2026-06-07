"""
analysis/glossary.py
--------------------
Generates a living domain glossary of classes, functions, and model definitions
by extracting docstrings and symbol definitions from the target repository.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from analysis.ast_parser import ParsedFile


def build_glossary(parsed_files: dict[str, ParsedFile]) -> str:
    """
    Build a glossary of classes and functions defined in the repository.
    """
    lines = ["\n### 📖 Living Domain Glossary\n"]
    lines.append("| Term / Symbol | Type | Location | Description |")
    lines.append("| :--- | :--- | :--- | :--- |")

    count = 0
    # Walk through parsed files and collect class/function symbols
    for path_str, pf in parsed_files.items():
        if pf.parse_error:
            continue
        rel_path = Path(path_str).name

        for sym in sorted(pf.symbols, key=lambda s: s.name):
            if sym.kind in ("class", "function"):
                desc = sym.docstring if sym.docstring else "_No description provided._"
                desc = desc.replace("\n", " ").strip()
                lines.append(f"| **{sym.name}** | `{sym.kind}` | `{rel_path}:{sym.line}` | {desc} |")
                count += 1

    if count == 0:
        return ""

    return "\n".join(lines)
