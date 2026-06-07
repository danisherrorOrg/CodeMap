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
import time
from pathlib import Path
from typing import Any

from analysis.ast_parser import ParsedFile, find_symbol
from analysis.call_graph import trace_callees, trace_callers, build_call_graph, CallGraphResult
from analysis.file_walker import walk_repo, build_tree_text
from analysis.url_scanner import scan_routes, format_routes
from llm.prompts import (
    SYSTEM_PROMPT,
    FEATURE_ROADMAP_PROMPT,
)

try:
    import anthropic
    HAS_ANTHROPIC = True
except ImportError:
    HAS_ANTHROPIC = False

MODEL = "claude-sonnet-4-20250514"
MAX_TOKENS = 4096
_CONFIG: dict | None = None  # set by generate_feature_roadmap when config is known


def _get_model(config: dict | None = None) -> str:
    """Return the Claude model to use — from config if set, else the built-in default."""
    if config:
        return config.get("llm_model", MODEL)
    return MODEL


from analysis.utils import is_trigger_query, find_target_functions_global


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

    # 3. Find symbols defined in the files of this scope
    in_scope_symbols = []
    scope_files = {str(repo_path / f["path"]) for f in file_info["files"]}
    for path, pf in parsed_files.items():
        if path in scope_files:
            for sym in pf.symbols:
                if sym.kind in ("function", "method"):
                    in_scope_symbols.append({
                        "file": str(Path(sym.file_path).relative_to(repo_path)),
                        "line": sym.line,
                        "name": sym.name,
                        "kind": sym.kind,
                        "parent": sym.parent,
                        "docstring": sym.docstring,
                    })

    symbols_text = _symbols_to_text(in_scope_symbols)

    # 4. Build call graph
    _, all_edges = build_call_graph(parsed_files)

    # Build a call trace (forward or backward depending on trigger query status)
    is_trigger = is_trigger_query(question)
    all_dynamic: list[dict] = []
    all_edges_text_parts = []

    # We extract qualified names of in-scope symbols to trace
    starting_names = []
    for sym in in_scope_symbols:
        qname = f"{sym['parent']}.{sym['name']}" if sym['parent'] else sym['name']
        starting_names.append(qname)

    if is_trigger:
        targets = find_target_functions_global(question, parsed_files)
        if not targets:
            targets = starting_names

        if targets:
            result = trace_callers(all_edges, targets, max_depth=actual_max_depth)
            all_edges_text_parts.append(_call_edges_to_text(result))
            all_dynamic.extend(result.dynamic_calls)
        else:
            fallback_query = scope.rstrip("/").split("/")[-1].split(".")[0]
            result = trace_callers(all_edges, fallback_query, max_depth=actual_max_depth)
            all_edges_text_parts.append(_call_edges_to_text(result))
            all_dynamic.extend(result.dynamic_calls)
    else:
        if starting_names:
            result = trace_callees(all_edges, starting_names[:15], max_depth=actual_max_depth)
            all_edges_text_parts.append(_call_edges_to_text(result))
            all_dynamic.extend(result.dynamic_calls)
        else:
            # Fallback to scope name substring matching if no symbols are defined in scope
            fallback_query = scope.rstrip("/").split("/")[-1].split(".")[0]
            result = trace_callees(all_edges, fallback_query, max_depth=actual_max_depth)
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





def _call_claude(
    user_prompt: str,
    config: dict | None = None,
    timeout: int = 60,
    retries: int = 1,
) -> str:
    """Send prompt to Claude and return the text response.

    Parameters
    ----------
    user_prompt : The user-turn message to send.
    config      : Optional config dict to resolve the model name.
    timeout     : Seconds before giving up on a single attempt.
    retries     : Number of additional attempts after the first failure.
    """
    client = _get_client()
    model = _get_model(config)
    last_exc: Exception | None = None

    for attempt in range(retries + 1):
        try:
            message = client.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_prompt}],
                timeout=timeout,
            )
            parts = []
            for block in message.content:
                if hasattr(block, "text"):
                    parts.append(block.text)
            return "\n".join(parts)
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(2 ** attempt)  # 1s then 2s backoff

    raise RuntimeError(f"LLM call failed after {retries + 1} attempt(s): {last_exc}")
