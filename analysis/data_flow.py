"""
analysis/data_flow.py
----------------------
Heuristic data flow tracer for Python codebases.

Tracks how named fields / parameters propagate through the call graph:
  - Where is a field first produced (request body, model field, function arg)?
  - Where is it persisted to the database (ORM write sites)?
  - Where is it sent externally (API calls with that name as payload)?
  - Where is it read back from the database?

Approach: static heuristics on AST source text — no runtime required.
We scan assignment targets, function parameters, ORM calls, and API calls
for occurrences of the tracked field name.

Read-only — uses pre-parsed ParsedFile and raw source text only.
Never executes code or writes to disk.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from analysis.ast_parser import ParsedFile


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class DataFlowSite:
    """A single location where the tracked field appears."""
    kind: str          # "produce" | "db_write" | "db_read" | "external_send" | "pass_through"
    field_name: str
    context: str       # brief description e.g. "assigned in PaymentService.create"
    file: str          # repo-relative path
    line: int
    snippet: str = ""  # raw source line (truncated)


@dataclass
class DataFlowResult:
    field_name: str
    produce_sites: list[DataFlowSite] = field(default_factory=list)
    db_write_sites: list[DataFlowSite] = field(default_factory=list)
    db_read_sites: list[DataFlowSite] = field(default_factory=list)
    external_send_sites: list[DataFlowSite] = field(default_factory=list)
    pass_through_sites: list[DataFlowSite] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pattern constants
# ---------------------------------------------------------------------------

_DB_WRITE_PATTERNS = re.compile(
    r"\b(\.save\(|\.create\(|\.update\(|\.bulk_create\(|\.bulk_update\(|objects\.update\()",
    re.IGNORECASE,
)

_DB_READ_PATTERNS = re.compile(
    r"\b(\.get\(|\.filter\(|\.exclude\(|\.all\(|objects\.get\(|objects\.filter\()",
    re.IGNORECASE,
)

_EXTERNAL_SEND_PATTERNS = re.compile(
    r"\b(requests\.(post|put|patch|get)|httpx\.(post|put|patch|get)|"
    r"stripe\.\w+|boto3?\.\w+|twilio\.\w+|sendgrid\.\w+|"
    r"client\.(post|put|patch|get)\()",
    re.IGNORECASE,
)

_ASSIGN_PATTERNS = re.compile(
    r"^\s*(\w+)\s*=",
)


# ---------------------------------------------------------------------------
# Core tracer
# ---------------------------------------------------------------------------

def trace_data_flow(
    parsed_files: dict[str, ParsedFile],
    field_name: str,
    repo_root: str | None = None,
    scope: str | None = None,
) -> DataFlowResult:
    """
    Trace where *field_name* appears in the codebase.

    Scans every source line of every (in-scope) Python file for occurrences
    of the field name and classifies each site by its role in the data flow.

    Parameters
    ----------
    parsed_files : Pre-parsed repository files from ast_parser.
    field_name   : The field / variable / parameter to track (case-insensitive).
    repo_root    : Absolute path to the repo root (for relative paths).
    scope        : If given, restrict to files under this sub-path.

    Returns
    -------
    DataFlowResult with categorised sites.
    """
    root = Path(repo_root).resolve() if repo_root else None
    result = DataFlowResult(field_name=field_name)
    field_lower = field_name.lower()

    # Regex to find the field name as a whole word
    field_re = re.compile(rf"\b{re.escape(field_name)}\b", re.IGNORECASE)

    def _rel(path_str: str) -> str:
        abs_p = Path(path_str).resolve()
        if root:
            try:
                return str(abs_p.relative_to(root))
            except ValueError:
                pass
        return Path(path_str).name

    for path_str, pf in parsed_files.items():
        if pf.parse_error:
            continue
        if scope and scope not in path_str:
            continue

        rel = _rel(path_str)
        abs_path = Path(path_str)

        # Read raw source lines for snippet extraction
        try:
            source_lines = abs_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        # Find the enclosing function for each line via symbol table
        # Build a sorted list of (start_line, end_line, qualified_name)
        func_ranges: list[tuple[int, int, str]] = []
        for sym in pf.symbols:
            if sym.kind in ("function", "method"):
                qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                # Estimate end line: next symbol's line or end-of-file
                func_ranges.append((sym.line, None, qname))

        func_ranges.sort(key=lambda x: x[0])

        # Fill end lines
        func_ranges_filled: list[tuple[int, int, str]] = []
        for i, (start, _, qname) in enumerate(func_ranges):
            end = func_ranges[i + 1][0] - 1 if i + 1 < len(func_ranges) else len(source_lines)
            func_ranges_filled.append((start, end, qname))

        def _enclosing_func(lineno: int) -> str:
            best = "<module>"
            for start, end, qname in func_ranges_filled:
                if start <= lineno <= end:
                    best = qname
            return best

        # Scan each line
        for lineno_0, raw_line in enumerate(source_lines):
            lineno = lineno_0 + 1  # 1-indexed
            if not field_re.search(raw_line):
                continue

            snippet = raw_line.strip()[:120]
            context_func = _enclosing_func(lineno)
            line_lower = raw_line.lower()

            # --- DB write -----------------------------------------------
            if _DB_WRITE_PATTERNS.search(raw_line) and field_lower in line_lower:
                result.db_write_sites.append(DataFlowSite(
                    kind="db_write",
                    field_name=field_name,
                    context=f"DB write in `{context_func}`",
                    file=rel,
                    line=lineno,
                    snippet=snippet,
                ))
                continue

            # --- DB read ------------------------------------------------
            if _DB_READ_PATTERNS.search(raw_line) and field_lower in line_lower:
                result.db_read_sites.append(DataFlowSite(
                    kind="db_read",
                    field_name=field_name,
                    context=f"DB read in `{context_func}`",
                    file=rel,
                    line=lineno,
                    snippet=snippet,
                ))
                continue

            # --- External send ------------------------------------------
            if _EXTERNAL_SEND_PATTERNS.search(raw_line) and field_lower in line_lower:
                result.external_send_sites.append(DataFlowSite(
                    kind="external_send",
                    field_name=field_name,
                    context=f"External call in `{context_func}`",
                    file=rel,
                    line=lineno,
                    snippet=snippet,
                ))
                continue

            # --- Produce (assignment / parameter) -----------------------
            # Function parameter containing the field name
            param_re = re.compile(
                rf"\bdef\s+\w+\s*\([^)]*\b{re.escape(field_name)}\b",
                re.IGNORECASE,
            )
            if param_re.search(raw_line):
                result.produce_sites.append(DataFlowSite(
                    kind="produce",
                    field_name=field_name,
                    context=f"Function parameter in `{context_func}`",
                    file=rel,
                    line=lineno,
                    snippet=snippet,
                ))
                continue

            # Assignment: field_name = ...
            assign_re = re.compile(rf"^\s*{re.escape(field_name)}\s*=", re.IGNORECASE)
            if assign_re.search(raw_line):
                result.produce_sites.append(DataFlowSite(
                    kind="produce",
                    field_name=field_name,
                    context=f"Assigned in `{context_func}`",
                    file=rel,
                    line=lineno,
                    snippet=snippet,
                ))
                continue

            # Request data extraction: request.data.get('field_name')
            request_re = re.compile(
                rf"request\.(data|POST|GET|query_params)\.get\(['\"]"
                rf"{re.escape(field_name)}['\"]",
                re.IGNORECASE,
            )
            if request_re.search(raw_line):
                result.produce_sites.append(DataFlowSite(
                    kind="produce",
                    field_name=field_name,
                    context=f"Extracted from request in `{context_func}`",
                    file=rel,
                    line=lineno,
                    snippet=snippet,
                ))
                continue

            # --- Pass-through (all other references) --------------------
            result.pass_through_sites.append(DataFlowSite(
                kind="pass_through",
                field_name=field_name,
                context=f"Referenced in `{context_func}`",
                file=rel,
                line=lineno,
                snippet=snippet,
            ))

    return result


def format_data_flow_summary(result: DataFlowResult, max_per_section: int = 8) -> str:
    """Format data flow result as a Markdown section."""
    if not any([
        result.produce_sites,
        result.db_write_sites,
        result.db_read_sites,
        result.external_send_sites,
        result.pass_through_sites,
    ]):
        return (
            f"\n### 🔀 Data Flow — `{result.field_name}`\n\n"
            f"_No occurrences of `{result.field_name}` found in scope._\n"
        )

    lines = [f"\n### 🔀 Data Flow — `{result.field_name}`\n"]

    def _render_sites(title: str, emoji: str, sites: list[DataFlowSite]) -> None:
        if not sites:
            return
        lines.append(f"#### {emoji} {title}")
        for s in sites[:max_per_section]:
            lines.append(
                f"- **{s.context}** — `{s.file}:{s.line}`"
            )
            if s.snippet:
                lines.append(f"  ```python\n  {s.snippet}\n  ```")
        if len(sites) > max_per_section:
            lines.append(f"  _(... and {len(sites) - max_per_section} more)_")
        lines.append("")

    _render_sites("Produced / set here", "🌱", result.produce_sites)
    _render_sites("Written to database", "💾", result.db_write_sites)
    _render_sites("Read from database", "📖", result.db_read_sites)
    _render_sites("Sent externally", "📡", result.external_send_sites)
    _render_sites("Referenced / passed through", "🔗", result.pass_through_sites)

    total_refs = (
        len(result.produce_sites)
        + len(result.db_write_sites)
        + len(result.db_read_sites)
        + len(result.external_send_sites)
        + len(result.pass_through_sites)
    )
    lines.append(f"_Total references to `{result.field_name}`: {total_refs}_")

    return "\n".join(lines)
