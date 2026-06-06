"""
llm/summarizer.py
-----------------
Calls the Anthropic Claude API to produce human-readable roadmaps
from the structured data gathered by the analysis layer.

Requires ANTHROPIC_API_KEY in the environment.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from analysis.ast_parser import ParsedFile, find_symbol
from analysis.call_graph import CallGraphResult, trace_callers, trace_callees, build_call_graph
from analysis.file_walker import walk_repo, build_tree_text
from analysis.url_scanner import scan_routes, format_routes
from llm.prompts import (
    SYSTEM_PROMPT,
    FEATURE_ROADMAP_PROMPT,
    TRIGGER_MAP_PROMPT,
)

try:
    import anthropic
    HAS_ANTHROPIC = True
except ImportError:
    HAS_ANTHROPIC = False

MODEL = "claude-sonnet-4-20250514"
MAX_TOKENS = 4096


def _get_client():
    if not HAS_ANTHROPIC:
        raise ImportError(
            "anthropic package not installed. Run: pip install anthropic"
        )
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise EnvironmentError(
            "ANTHROPIC_API_KEY environment variable not set."
        )
    return anthropic.Anthropic(api_key=api_key)


def _call_edges_to_text(call_result: CallGraphResult, limit: int = 60) -> str:
    """Format call edges for the prompt."""
    if not call_result.edges:
        return "No call edges found."

    lines = []
    for edge in call_result.edges[:limit]:
        cond = f" [{edge.condition}]" if edge.condition else ""
        flag = " [DYNAMIC]" if edge.is_dynamic else ""
        lines.append(
            f"  {edge.caller} → {edge.callee}{cond}{flag}  ({edge.file_path}:{edge.line})"
        )
    if len(call_result.edges) > limit:
        lines.append(f"  ... and {len(call_result.edges) - limit} more edges (truncated)")
    return "\n".join(lines)


def _symbols_to_text(symbol_matches: list[dict], limit: int = 40) -> str:
    """Format symbol search results for the prompt."""
    if not symbol_matches:
        return "No symbols found."
    lines = []
    for s in symbol_matches[:limit]:
        parent = f" (in {s['parent']})" if s.get("parent") else ""
        doc = f" — {s['docstring']}" if s.get("docstring") else ""
        lines.append(f"  {s['kind']}: {s['name']}{parent}  [{s['file']}:{s['line']}]{doc}")
    return "\n".join(lines)


def _dynamic_calls_to_text(dynamic_calls: list[dict]) -> str:
    if not dynamic_calls:
        return "None detected."
    lines = []
    for d in dynamic_calls:
        lines.append(
            f"  [DYNAMIC CALL] {d['file_path'] if 'file_path' in d else d.get('source_file', '?')}:{d['line']} "
            f"pattern={d['pattern']}"
        )
    return "\n".join(lines)


def generate_feature_roadmap(
    repo_path: str | Path,
    scope: str,
    question: str = "",
    max_depth: int = 15,
    parsed_files: dict[str, ParsedFile] | None = None,
    config: dict | None = None,
) -> str:
    """
    Generate a full feature roadmap for the given scope using the LLM.

    Parameters
    ----------
    repo_path:     Absolute path to the repository root.
    scope:         Folder path or feature name to explain.
    question:      Optional specific question to answer.
    max_depth:     Maximum call chain depth.
    parsed_files:  Pre-parsed files (avoids re-parsing if already done).
    config:        Loaded .codemap.yaml config dict.

    Returns
    -------
    Markdown string with prose, key files table, and Mermaid diagram.
    """
    repo_path = Path(repo_path).resolve()
    ignore = (config or {}).get("ignore", [])
    actual_max_depth = (config or {}).get("max_depth", max_depth)

    # 1. File tree
    file_info = walk_repo(repo_path, target=scope, ignore=ignore)
    file_tree = build_tree_text(file_info)

    # 2. Parse all files in scope
    if parsed_files is None:
        from analysis.ast_parser import parse_file
        parsed_files = {}
        for f in file_info["files"]:
            fp = repo_path / f["path"]
            parsed_files[str(fp)] = parse_file(fp)

    # 3. Find symbols related to scope
    all_symbols = find_symbol(parsed_files, scope.split("/")[-1].split(".")[0])
    symbols_text = _symbols_to_text(all_symbols)

    # 4. Build call graph
    _, all_edges = build_call_graph(parsed_files)

    # Build a forward call trace from the main entry symbols
    all_dynamic: list[dict] = []
    all_edges_text_parts = []
    for sym in all_symbols[:5]:  # limit to top 5 symbols as entry points
        result = trace_callees(all_edges, sym["name"], max_depth=actual_max_depth)
        all_edges_text_parts.append(_call_edges_to_text(result))
        all_dynamic.extend(result.dynamic_calls)

    call_edges_text = "\n".join(all_edges_text_parts) or "No call edges found."
    dynamic_text = _dynamic_calls_to_text(all_dynamic)

    # 5. URL routes
    routes = scan_routes(repo_path, target=scope, ignore=ignore)
    routes_text = format_routes(routes)

    # 6. Build prompt
    prompt = FEATURE_ROADMAP_PROMPT.format(
        file_tree=file_tree,
        routes=routes_text,
        symbols=symbols_text,
        call_edges=call_edges_text,
        dynamic_calls=dynamic_text,
        scope=scope,
        question=question or "Give a general roadmap of this feature.",
    )

    return _call_claude(prompt)


def generate_trigger_map(
    repo_path: str | Path,
    function_name: str,
    max_depth: int = 15,
    parsed_files: dict[str, ParsedFile] | None = None,
    config: dict | None = None,
) -> str:
    """
    Generate a trigger map showing all callers of `function_name`.
    """
    repo_path = Path(repo_path).resolve()
    ignore = (config or {}).get("ignore", [])
    actual_max_depth = (config or {}).get("max_depth", max_depth)

    # File tree
    file_info = walk_repo(repo_path, ignore=ignore)
    file_tree = build_tree_text(file_info)

    # Parse files
    if parsed_files is None:
        from analysis.ast_parser import parse_file
        parsed_files = {}
        for f in file_info["files"]:
            fp = repo_path / f["path"]
            parsed_files[str(fp)] = parse_file(fp)

    # Build call graph
    _, all_edges = build_call_graph(parsed_files)

    # Trace callers
    result = trace_callers(all_edges, function_name, max_depth=actual_max_depth)

    # Format callers
    callers_lines = []
    seen_callers: set[str] = set()
    for edge in result.edges:
        if edge.caller in seen_callers or edge.is_dynamic:
            continue
        seen_callers.add(edge.caller)
        cond = f" | condition: {edge.condition}" if edge.condition else " | condition: always"
        callers_lines.append(
            f"  {edge.caller}  [{edge.file_path}:{edge.line}]{cond}"
        )
    callers_text = "\n".join(callers_lines) or "No direct callers found."

    dynamic_text = _dynamic_calls_to_text(result.dynamic_calls)

    # URL routes
    routes = scan_routes(repo_path, ignore=ignore)
    routes_text = format_routes(routes)

    # Truncation notes
    if result.truncated_branches:
        trunc_note = "\n".join(result.truncated_branches)
        callers_text += f"\n\n[Truncated branches at depth {actual_max_depth}:]\n{trunc_note}"

    prompt = TRIGGER_MAP_PROMPT.format(
        function_name=function_name,
        file_tree=file_tree,
        callers=callers_text,
        routes=routes_text,
        dynamic_calls=dynamic_text,
    )

    return _call_claude(prompt)


def _call_claude(user_prompt: str) -> str:
    """Send prompt to Claude and return the text response."""
    client = _get_client()
    message = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
    )
    # Extract text from content blocks
    parts = []
    for block in message.content:
        if hasattr(block, "text"):
            parts.append(block.text)
    return "\n".join(parts)
