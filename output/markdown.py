"""
output/markdown.py
------------------
Formats CodeMap results as Markdown with a key-files table.
Pure formatting — no file I/O.
"""

from __future__ import annotations

from analysis.file_walker import walk_repo


def format_key_files_table(
    file_roles: list[dict],
) -> str:
    """
    Format a list of {path, purpose} dicts as a Markdown table.

    Parameters
    ----------
    file_roles: list of dicts with keys 'path' and 'purpose'

    Returns
    -------
    Markdown table string.
    """
    if not file_roles:
        return "_No key files identified._"

    lines = ["| File | Purpose |", "| :--- | :--- |"]
    for item in file_roles:
        path = item.get("path", "")
        purpose = item.get("purpose", "")
        lines.append(f"| `{path}` | {purpose} |")
    return "\n".join(lines)


def format_symbol_list(symbols: list[dict]) -> str:
    """Format a list of symbol search results as a Markdown list."""
    if not symbols:
        return "_No symbols found._"

    lines = []
    for s in symbols:
        parent = f" (in `{s['parent']}`)" if s.get("parent") else ""
        doc = f" — {s['docstring']}" if s.get("docstring") else ""
        lines.append(
            f"- **{s['name']}** `{s['kind']}`{parent} — `{s['file']}:{s['line']}`{doc}"
        )
    return "\n".join(lines)


def format_dynamic_call_warnings(dynamic_calls: list[dict]) -> str:
    """Format dynamic call warnings as a Markdown block."""
    if not dynamic_calls:
        return ""

    lines = ["\n### ⚠️ Dynamic Calls — Cannot Resolve Statically\n"]
    for d in dynamic_calls:
        lines.append("```")
        lines.append("[DYNAMIC CALL — cannot resolve statically]")
        src = d.get("source_file") or d.get("file_path", "?")
        lines.append(f"Source: {src}:{d.get('line', '?')}")
        lines.append(f"Pattern: {d.get('pattern', '<unknown>')}")
        lines.append("Action: inspect manually")
        lines.append("```\n")
    return "\n".join(lines)


def format_parse_errors(parsed_files: dict) -> str:
    """Format parse errors as a Markdown warning block."""
    errors = [
        (path, pf.parse_error)
        for path, pf in parsed_files.items()
        if hasattr(pf, "parse_error") and pf.parse_error
    ]
    if not errors:
        return ""

    lines = ["\n### ⚠️ Files with Parse Errors (skipped)\n"]
    for path, err in errors:
        lines.append(f"- `{path}`: {err}")
    return "\n".join(lines)


def format_file_stats(file_info: dict) -> str:
    """Format walk_repo stats as a short Markdown summary."""
    stats = file_info["stats"]
    lines = [
        f"**Repository:** `{file_info['root']}`",
        f"**Python files:** {stats['total_py_files']}  "
        f"**Packages:** {stats['total_packages']}  "
        f"**Skipped:** {stats['skipped']}",
    ]
    if file_info.get("target"):
        lines.insert(1, f"**Scope:** `{file_info['target']}`")
    return "\n".join(lines)
