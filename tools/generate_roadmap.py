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
from analysis.call_graph import build_call_graph, trace_callees, trace_callers
from analysis.file_walker import walk_repo, build_tree_text
from analysis.url_scanner import scan_routes, format_routes
from analysis.import_graph import ImportGraph
from output.mermaid import call_graph_to_mermaid, edges_to_mermaid, wrap_mermaid
from output.markdown import (
    format_dynamic_call_warnings,
    format_parse_errors,
    format_file_stats,
)


def _is_trigger_query(question: str) -> bool:
    if not question:
        return False
    q_lower = question.lower()
    trigger_keywords = {
        "trigger", "triggered", "caller", "called by", "who calls",
        "callers", "how is", "where is", "entry point"
    }
    return any(kw in q_lower for kw in trigger_keywords)


def _find_target_functions_global(question: str, parsed_files: dict[str, ParsedFile]) -> list[str]:
    targets = []
    if not question:
        return targets
    words = question.replace("?", " ").replace("(", " ").replace(")", " ").replace("`", " ").replace('"', " ").replace("'", " ").split()
    cleaned_words = {w.strip(".,;:()'`\"").lower() for w in words if w.strip(".,;:()'`\"")}

    for pf in parsed_files.values():
        for sym in pf.symbols:
            if sym.kind in ("function", "method"):
                qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                qname_lower = qname.lower()
                if sym.name.lower() in cleaned_words or qname_lower in cleaned_words:
                    targets.append(qname)
    return list(set(targets))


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

        # Scan Django signals and extend call graph edges
        from analysis.signal_scanner import scan_signals
        signal_edges = scan_signals(parsed_files)
        all_edges.extend(signal_edges)

        # 4. Trace call chains for key symbols in scope
        scoped_symbols = []
        scoped_file_paths = {str(repo_root / f["path"]) for f in file_info["files"]}
        for path, pf in parsed_files.items():
            if path in scoped_file_paths:
                for sym in pf.symbols:
                    if sym.kind in ("function", "method"):
                        qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                        scoped_symbols.append(qname)

        # Determine if caller-tracing is requested
        is_trigger = _is_trigger_query(question)

        if is_trigger:
            targets = _find_target_functions_global(question, parsed_files)
            if not targets:
                targets = scoped_symbols

            if targets:
                outbound_result = trace_callers(all_edges, targets, max_depth=actual_max_depth)
            else:
                scope_name = resolved_scope.rstrip("/").split("/")[-1]
                outbound_result = trace_callers(all_edges, scope_name, max_depth=actual_max_depth)
        else:
            if scoped_symbols:
                outbound_result = trace_callees(all_edges, scoped_symbols, max_depth=actual_max_depth)
            else:
                scope_name = resolved_scope.rstrip("/").split("/")[-1]
                outbound_result = trace_callees(all_edges, scope_name, max_depth=actual_max_depth)

        # 5. Scan HTTP routes
        routes = scan_routes(repo_root, target=resolved_scope, ignore=ignore)
        routes_text = format_routes(routes)

        # Build import graph and summary
        import_graph = ImportGraph(repo_root, parsed_files)
        import_summary = import_graph.format_summary()

        # Build feature dependency graph and cycles
        from analysis.feature_dependency import build_feature_graph, find_feature_cycles, format_feature_dependency_summary
        feature_map_cfg = (config or {}).get("feature_map", {})
        feat_graph = build_feature_graph(
            parsed_files=parsed_files,
            all_edges=all_edges,
            repo_root=str(repo_root),
            feature_map=feature_map_cfg,
        )
        feat_cycles = find_feature_cycles(feat_graph)
        feature_dependency_summary = format_feature_dependency_summary(feat_graph, feat_cycles)

        # Build v2 analysis summaries
        from analysis.ownership import format_ownership_summary
        ownership_summary = format_ownership_summary(repo_root, file_info["files"])

        from analysis.git_context import format_git_history_summary
        git_summary = format_git_history_summary(repo_root, file_info["files"])

        from analysis.glossary import build_glossary
        glossary_summary = build_glossary(parsed_files)

        from analysis.checklist import generate_onboarding_checklist
        primary_author = "the primary author"
        if file_info["files"]:
            from analysis.ownership import get_git_ownership
            first_file_stats = get_git_ownership(repo_root / file_info["files"][0]["path"])
            primary_author = first_file_stats.get("primary_author", "the primary author")
        checklist_summary = generate_onboarding_checklist(resolved_scope, file_info["files"], primary_author)

        from analysis.blast_radius import compute_blast_radius, format_blast_radius_summary
        blast_info = compute_blast_radius(all_edges, targets if (is_trigger and targets) else scoped_symbols)
        blast_summary = format_blast_radius_summary(blast_info)

        # Dead code detector
        from analysis.dead_code import find_dead_code, format_dead_code_summary
        url_view_names = {r.view_name for r in routes} if routes else set()
        entry_hints_cfg = (config or {}).get("entry_hints", [])
        dead_code_info = find_dead_code(
            parsed_files=parsed_files,
            all_edges=all_edges,
            repo_root=str(repo_root),
            entry_hints=entry_hints_cfg,
            url_view_names=url_view_names,
            scope=str(repo_root / resolved_scope) if resolved_scope else None,
        )
        dead_code_summary = format_dead_code_summary(dead_code_info)

        # Test coverage map
        from analysis.test_coverage import build_test_coverage_map, format_test_coverage_summary
        coverage_info = build_test_coverage_map(
            parsed_files=parsed_files,
            repo_root=str(repo_root),
            scope=str(repo_root / resolved_scope) if resolved_scope else None,
        )
        coverage_summary = format_test_coverage_summary(coverage_info)

        # Data flow tracing — only when a specific question asks for it
        data_flow_summary = ""
        if question:
            from analysis.data_flow import trace_data_flow, format_data_flow_summary
            # Extract candidate field names from the question
            # e.g. "where does user_id flow" → trace "user_id"
            import re as _re
            _field_candidates = _re.findall(
                r"[`\"']([\w_]+)[`\"']",  # backtick or quote wrapped words
                question,
            )
            if not _field_candidates:
                # fall back: any snake_case word longer than 4 chars
                _field_candidates = [
                    w for w in question.replace("?", " ").split()
                    if "_" in w and len(w) > 4
                ]
            if _field_candidates:
                df_result = trace_data_flow(
                    parsed_files=parsed_files,
                    field_name=_field_candidates[0],
                    repo_root=str(repo_root),
                    scope=str(repo_root / resolved_scope) if resolved_scope else None,
                )
                data_flow_summary = format_data_flow_summary(df_result)

        # 6. Generate Mermaid diagram (always available, no LLM needed)
        diagram_title = f"Callers graph — {scope}" if is_trigger else f"Call graph — {scope}"
        mermaid_diagram = call_graph_to_mermaid(
            outbound_result,
            title=diagram_title,
        )
        mermaid_fenced = wrap_mermaid(mermaid_diagram)

        # Generate Interactive HTML Map
        from output.html_map import generate_interactive_html
        html_content = generate_interactive_html(outbound_result, title=f"CodeMap Call Graph — {scope}")
        temp_dir = repo_root / ".codemap_temp"
        temp_dir.mkdir(exist_ok=True)
        # Avoid invalid chars in filename
        safe_scope_name = scope.replace("/", "_").replace(".", "_").replace("\\", "_")
        html_file = temp_dir / f"interactive_map_{safe_scope_name}.html"
        try:
            html_file.write_text(html_content, encoding="utf-8")
            interactive_map_link = f"\n\n---\n\n### 🌐 Interactive Visual Call Map\nAn interactive, searchable version of the call graph has been generated at:\n[Open Interactive HTML Map](file://{html_file.resolve().as_posix()})\n"
            interactive_map_path = str(html_file.resolve())
        except Exception:
            interactive_map_link = ""
            interactive_map_path = ""

        # 7. Build structural roadmap (no LLM)
        entry_hints = entry_hints_cfg
        structural_roadmap = _build_structural_roadmap(
            scope=scope,
            question=question,
            file_info=file_info,
            routes_text=routes_text,
            outbound_result=outbound_result,
            parsed_files=parsed_files,
            mermaid_fenced=mermaid_fenced,
            import_summary=import_summary,
            entry_hints=entry_hints,
            ownership_summary=ownership_summary,
            git_summary=git_summary,
            glossary_summary=glossary_summary,
            checklist_summary=checklist_summary,
            blast_summary=blast_summary,
            dead_code_summary=dead_code_summary,
            coverage_summary=coverage_summary,
            data_flow_summary=data_flow_summary,
            feature_dependency_summary=feature_dependency_summary,
        )
        if interactive_map_link:
            structural_roadmap += interactive_map_link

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
                
                v2_details = []
                if blast_summary:
                    v2_details.append(blast_summary)
                if ownership_summary:
                    v2_details.append(ownership_summary)
                if git_summary:
                    v2_details.append(git_summary)
                if import_summary:
                    v2_details.append(import_summary)
                if glossary_summary:
                    v2_details.append(glossary_summary)
                if checklist_summary:
                    v2_details.append(checklist_summary)
                if dead_code_summary:
                    v2_details.append(dead_code_summary)
                if coverage_summary:
                    v2_details.append(coverage_summary)
                if data_flow_summary:
                    v2_details.append(data_flow_summary)
                if feature_dependency_summary:
                    v2_details.append(feature_dependency_summary)
                
                if v2_details:
                    roadmap = llm_roadmap + "\n\n---\n" + "\n".join(v2_details)
                else:
                    roadmap = llm_roadmap
                
                if interactive_map_link:
                    roadmap += interactive_map_link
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
            "interactive_map_path": interactive_map_path,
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
            "interactive_map_path": "",
        }


def _build_structural_roadmap(
    scope: str,
    question: str,
    file_info: dict,
    routes_text: str,
    outbound_result: Any,
    parsed_files: dict,
    mermaid_fenced: str,
    import_summary: str = "",
    entry_hints: list[str] | None = None,
    ownership_summary: str = "",
    git_summary: str = "",
    glossary_summary: str = "",
    checklist_summary: str = "",
    blast_summary: str = "",
    dead_code_summary: str = "",
    coverage_summary: str = "",
    data_flow_summary: str = "",
    feature_dependency_summary: str = "",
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
    sections.append("| File | Size | Role |")
    sections.append("| :--- | ---: | :--- |")
    entry_hints_set = {str(Path(h).as_posix()) for h in (entry_hints or [])}
    for f in file_info["files"][:20]:
        role = "Configured Entry Point" if f["path"] in entry_hints_set else ("Test File" if f.get("is_test") else "Python Module")
        sections.append(f"| `{f['path']}` | {f['size_kb']} KB | {role} |")
    if len(file_info["files"]) > 20:
        sections.append(f"| ... and {len(file_info['files']) - 20} more | | |")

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

    # Blast Radius Summary
    if blast_summary:
        sections.append(blast_summary)

    # Ownership Summary
    if ownership_summary:
        sections.append(ownership_summary)

    # Git History Context
    if git_summary:
        sections.append(git_summary)

    # Import Graph Summary
    if import_summary:
        sections.append(import_summary)

    # Glossary Summary
    if glossary_summary:
        sections.append(glossary_summary)

    # Checklist Summary
    if checklist_summary:
        sections.append(checklist_summary)

    # Dead Code Detector
    if dead_code_summary:
        sections.append(dead_code_summary)

    # Test Coverage Map
    if coverage_summary:
        sections.append(coverage_summary)

    # Data Flow Tracing
    if data_flow_summary:
        sections.append(data_flow_summary)

    # Feature Dependency Graph
    if feature_dependency_summary:
        sections.append(feature_dependency_summary)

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
