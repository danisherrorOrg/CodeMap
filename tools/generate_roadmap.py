"""
tools/generate_roadmap.py
-------------------------
Implements the `generate_roadmap` MCP tool.
Orchestrates the full analysis pipeline and calls the LLM summarizer
to produce a human-readable roadmap.
Read-only: all repo access goes through read-only tools.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analysis.ast_parser import parse_file, ParsedFile
from analysis.call_graph import build_call_graph, trace_callees
from analysis.file_walker import walk_repo, build_tree_text
from analysis.url_scanner import scan_routes, format_routes
from output.mermaid import call_graph_to_mermaid, edges_to_mermaid, wrap_mermaid
from output.markdown import (
    format_dynamic_call_warnings,
    format_parse_errors,
    format_file_stats,
)


def generate_roadmap(
    repo_path: str,
    scope: str,
    question: str = "",
    max_depth: int = 15,
    config: dict | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """
    Use the discovered structure and symbol graph to generate a human-readable
    roadmap via the LLM (if available), with a structural fallback.

    Parameters
    ----------
    repo_path:  Absolute path to the repository root.
    scope:      Folder path or feature name to explain.
    question:   Optional specific aspect to explain.
    max_depth:  Maximum call chain nodes to trace (default 15).
    config:     Optional loaded .codemap.yaml config dict.
    use_llm:    If False, skip LLM and return structural output only.

    Returns
    -------
    dict with:
        success       - bool
        roadmap       - full Markdown roadmap string
        mermaid       - standalone Mermaid diagram string
        file_stats    - file count summary
        routes_found  - number of HTTP routes found
        error         - error message if failed
    """
    try:
        repo_root = Path(repo_path).resolve()
        if not repo_root.exists():
            return {
                "success": False,
                "error": f"Repository root does not exist: {repo_path}",
                "roadmap": "",
                "mermaid": "",
                "file_stats": "",
                "routes_found": 0,
            }

        ignore = (config or {}).get("ignore", [])
        max_file_size_kb = (config or {}).get("max_file_size_kb", 200)
        actual_max_depth = (config or {}).get("max_depth", max_depth)
        actual_max_depth = max(1, min(20, int(actual_max_depth)))

        # Apply feature_map if scope is a friendly name
        feature_map = (config or {}).get("feature_map", {})
        resolved_scope = feature_map.get(scope, scope)

        # 1. Walk target scope for files table and stats
        file_info = walk_repo(
            repo_root,
            target=resolved_scope,
            ignore=ignore,
            max_file_size_kb=max_file_size_kb,
        )

        # Walk the entire repository to build a global call graph
        global_file_info = walk_repo(
            repo_root,
            target=None,
            ignore=ignore,
            max_file_size_kb=max_file_size_kb,
        )

        # 2. Parse all files in the repository
        parsed_files: dict[str, ParsedFile] = {}
        for f in global_file_info["files"]:
            fp = repo_root / f["path"]
            pf = parse_file(fp)
            parsed_files[str(fp)] = pf

        # 3. Build call graph
        _, all_edges = build_call_graph(parsed_files)

        # 4. Trace call chains for key symbols in scope
        scoped_symbols = []
        scoped_file_paths = {str(repo_root / f["path"]) for f in file_info["files"]}
        for path, pf in parsed_files.items():
            if path in scoped_file_paths:
                for sym in pf.symbols:
                    if sym.kind in ("function", "method"):
                        qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                        scoped_symbols.append(qname)

        if scoped_symbols:
            outbound_result = trace_callees(all_edges, scoped_symbols, max_depth=actual_max_depth)
        else:
            scope_name = resolved_scope.rstrip("/").split("/")[-1]
            outbound_result = trace_callees(all_edges, scope_name, max_depth=actual_max_depth)

        # 5. Scan HTTP routes
        routes = scan_routes(repo_root, target=resolved_scope, ignore=ignore)
        routes_text = format_routes(routes)

        # 6. Generate Mermaid diagram (always available, no LLM needed)
        mermaid_diagram = call_graph_to_mermaid(
            outbound_result,
            title=f"Call graph — {scope}",
        )
        mermaid_fenced = wrap_mermaid(mermaid_diagram)

        # 7. Build structural roadmap (no LLM)
        structural_roadmap = _build_structural_roadmap(
            scope=scope,
            question=question,
            file_info=file_info,
            routes_text=routes_text,
            outbound_result=outbound_result,
            parsed_files=parsed_files,
            mermaid_fenced=mermaid_fenced,
        )

        # 8. Optionally call LLM for prose explanation
        if use_llm:
            try:
                from llm.summarizer import generate_feature_roadmap
                llm_roadmap = generate_feature_roadmap(
                    repo_path=repo_root,
                    scope=resolved_scope,
                    question=question,
                    max_depth=actual_max_depth,
                    parsed_files=parsed_files,
                    config=config,
                )
                roadmap = llm_roadmap
            except Exception as llm_err:
                # Graceful fallback to structural output
                roadmap = structural_roadmap + (
                    f"\n\n---\n_⚠️ LLM unavailable ({llm_err}). "
                    "Showing structural analysis only._"
                )
        else:
            roadmap = structural_roadmap

        return {
            "success": True,
            "roadmap": roadmap,
            "mermaid": mermaid_fenced,
            "file_stats": format_file_stats(file_info),
            "routes_found": len(routes),
            "error": "",
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "roadmap": "",
            "mermaid": "",
            "file_stats": "",
            "routes_found": 0,
        }


def _build_structural_roadmap(
    scope: str,
    question: str,
    file_info: dict,
    routes_text: str,
    outbound_result: Any,
    parsed_files: dict,
    mermaid_fenced: str,
) -> str:
    """Build a structural roadmap without LLM, from raw analysis data."""
    sections = []

    sections.append(f"# CodeMap — {scope}")
    if question:
        sections.append(f"\n**Question:** {question}\n")

    # File stats
    stats = file_info["stats"]
    sections.append(
        f"**Files scanned:** {stats['total_py_files']} Python files "
        f"across {stats['total_packages']} packages"
    )

    # HTTP Entry Points
    sections.append("\n## HTTP Entry Points\n")
    sections.append(routes_text)

    # Key files table
    sections.append("\n## Key Files\n")
    sections.append("| File | Size |")
    sections.append("| :--- | ---: |")
    for f in file_info["files"][:20]:
        sections.append(f"| `{f['path']}` | {f['size_kb']} KB |")
    if len(file_info["files"]) > 20:
        sections.append(f"| ... and {len(file_info['files']) - 20} more | |")

    # Call chain
    sections.append("\n## Call Chain\n")
    if outbound_result.edges:
        sections.append(f"Traced {len(outbound_result.edges)} call edges "
                        f"(max depth {outbound_result.max_depth}):\n")
        for edge in outbound_result.edges[:30]:
            cond = f" ← `{edge.condition}`" if edge.condition else ""
            flag = " **[DYNAMIC]**" if edge.is_dynamic else ""
            sections.append(
                f"- `{edge.caller}` → `{edge.callee}`{cond}{flag}  "
                f"_{edge.file_path}:{edge.line}_"
            )
    else:
        sections.append("_No call edges found for this scope._")

    # Dynamic call warnings
    dyn_warnings = format_dynamic_call_warnings(outbound_result.dynamic_calls)
    if dyn_warnings:
        sections.append(dyn_warnings)

    # Truncation notes
    if outbound_result.truncated_branches:
        sections.append(f"\n_⚠️ {len(outbound_result.truncated_branches)} branch(es) "
                        f"truncated at depth {outbound_result.max_depth}_")

    # Parse errors
    parse_err_text = format_parse_errors(parsed_files)
    if parse_err_text:
        sections.append(parse_err_text)

    # Mermaid diagram
    sections.append("\n## Call Graph Diagram\n")
    sections.append(mermaid_fenced)

    return "\n".join(sections)
