"""
tools/explain_pr.py
--------------------
Implements the `explain_pr` MCP tool.

Given a repo path and a git ref (branch name, commit SHA, or diff text), this tool:
1. Extracts changed files from `git diff`.
2. Cross-references them with the static call graph to find blast radius.
3. Lists affected HTTP routes.
4. Generates a Markdown summary without pushing to any external service.

Read-only: never modifies the target repository.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from analysis.ast_parser import parse_file, ParsedFile
from analysis.call_graph import build_call_graph, trace_callees
from analysis.file_walker import walk_repo
from analysis.blast_radius import compute_blast_radius, format_blast_radius_summary
from analysis.url_scanner import scan_routes, format_routes


# ---------------------------------------------------------------------------
# Diff parsing helpers
# ---------------------------------------------------------------------------

def _get_git_diff(repo_root: Path, base_ref: str, head_ref: str = "HEAD") -> str:
    """
    Run `git diff <base_ref>..<head_ref>` and return raw unified-diff text.
    Returns empty string on any error.
    """
    try:
        result = subprocess.run(
            ["git", "diff", f"{base_ref}..{head_ref}", "--unified=0", "--name-only"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ""


def _parse_changed_files(diff_output: str, repo_root: Path) -> list[Path]:
    """
    Parse `git diff --name-only` output (or a raw unified diff) to extract
    changed .py files.
    """
    changed: list[Path] = []
    for line in diff_output.splitlines():
        line = line.strip()
        # unified diff header: +++ b/path
        if line.startswith("+++ b/"):
            rel = line[6:]
            if rel.endswith(".py"):
                changed.append(repo_root / rel)
        # --name-only output: plain relative paths
        elif line and not line.startswith(("---", "+++", "@@", "diff", "index", "\\")) and line.endswith(".py"):
            changed.append(repo_root / line)
    # Deduplicate while preserving order
    seen: set[str] = set()
    unique: list[Path] = []
    for p in changed:
        k = str(p.resolve())
        if k not in seen:
            seen.add(k)
            unique.append(p)
    return unique


def _extract_changed_symbols(
    changed_files: list[Path],
    parsed_files: dict[str, ParsedFile],
) -> list[str]:
    """
    Given a list of changed .py files, return the qualified names of every
    function/method defined in those files (they may have changed behaviour).
    """
    symbols: list[str] = []
    for fp in changed_files:
        abs_key = str(fp.resolve())
        pf = parsed_files.get(abs_key)
        if pf is None or pf.parse_error:
            continue
        for sym in pf.symbols:
            if sym.kind in ("function", "method"):
                qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                symbols.append(qname)
    return list(set(symbols))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def explain_pr(
    repo_path: str,
    base_ref: str = "main",
    head_ref: str = "HEAD",
    diff_text: str = "",
    use_llm: bool = True,
    config: dict | None = None,
) -> dict[str, Any]:
    """
    Analyse the impact of a PR / code diff.

    Parameters
    ----------
    repo_path  : Absolute path to the repository root.
    base_ref   : Git ref (branch or commit SHA) to diff against.
    head_ref   : Git ref for the PR head (default "HEAD").
    diff_text  : Optional raw unified-diff text. When provided, skips git.
    use_llm    : If True, append a Claude prose summary of the PR impact.
    config     : Optional loaded .codemap.yaml config dict.

    Returns
    -------
    dict with:
        success          – bool
        changed_files    – list of .py files changed
        changed_symbols  – list of function/method names changed
        blast_radius_md  – Markdown blast-radius section
        routes_md        – Markdown HTTP route impact section
        llm_summary      – Plain-English LLM impact summary (empty if use_llm=False)
        summary_md       – Full Markdown impact report
        error            – error message if failed
    """
    try:
        repo_root = Path(repo_path).resolve()
        if not repo_root.exists():
            return {
                "success": False,
                "error": f"Repository root does not exist: {repo_path}",
                "changed_files": [],
                "changed_symbols": [],
                "blast_radius_md": "",
                "routes_md": "",
                "summary_md": "",
            }

        ignore = (config or {}).get("ignore", [])
        max_file_size_kb = (config or {}).get("max_file_size_kb", 200)

        # 1. Obtain diff text
        if not diff_text:
            diff_text = _get_git_diff(repo_root, base_ref, head_ref)

        # 2. Parse changed files from diff
        changed_files = _parse_changed_files(diff_text, repo_root)

        # If git diff returned only file names (--name-only), the list is ready.
        # If zero changed files were detected and diff_text is non-empty, fall back
        # to treating every line as a potential relative path.
        if not changed_files and diff_text:
            for line in diff_text.splitlines():
                line = line.strip()
                if line.endswith(".py"):
                    p = repo_root / line
                    if p.exists():
                        changed_files.append(p)

        # 3. Walk full repo and parse all .py files
        global_file_info = walk_repo(
            repo_root,
            target=None,
            ignore=ignore,
            max_file_size_kb=max_file_size_kb,
        )
        parsed_files: dict[str, ParsedFile] = {}
        for f in global_file_info["files"]:
            fp = repo_root / f["path"]
            pf = parse_file(fp)
            parsed_files[str(fp.resolve())] = pf

        # 4. Build global call graph
        _, all_edges = build_call_graph(parsed_files)

        # 5. Extract changed symbols
        changed_symbols = _extract_changed_symbols(changed_files, parsed_files)

        # 6. Compute blast radius for changed symbols
        blast_info = compute_blast_radius(all_edges, changed_symbols)
        blast_radius_md = format_blast_radius_summary(blast_info)

        # 7. Scan affected HTTP routes
        routes = scan_routes(repo_root, target=None, ignore=ignore)
        # Filter routes whose view names intersect with changed symbols
        changed_sym_set = {s.split(".")[-1] for s in changed_symbols}
        affected_routes = [r for r in routes if r.view_name in changed_sym_set]
        all_routes_md = format_routes(affected_routes) if affected_routes else (
            format_routes(routes) if not changed_symbols else
            "_No HTTP routes directly reference the changed symbols._"
        )
        routes_md = f"\n### 🌐 Affected HTTP Routes\n\n{all_routes_md}\n"

        # 8. Compose Markdown report
        lines = [
            f"# 🔀 PR Impact Analysis — `{base_ref}` → `{head_ref}`\n",
            f"**Changed Python files:** {len(changed_files)}\n",
        ]

        if changed_files:
            lines.append("### Changed Files\n")
            for fp in changed_files:
                try:
                    rel = fp.resolve().relative_to(repo_root)
                except ValueError:
                    rel = fp
                lines.append(f"- `{rel}`")
            lines.append("")

        if changed_symbols:
            lines.append("### Changed Symbols\n")
            for sym in sorted(changed_symbols):
                lines.append(f"- `{sym}`")
            lines.append("")
        else:
            lines.append("_No Python function/method symbols detected in the diff._\n")

        lines.append(blast_radius_md)
        lines.append(routes_md)

        summary_md = "\n".join(lines)

        # 9. Optional LLM prose summary
        llm_summary = ""
        if use_llm and (changed_files or changed_symbols):
            try:
                from llm.summarizer import _call_claude
                pr_prompt = (
                    f"You are a senior engineer reviewing a pull request.\n\n"
                    f"Changed files ({len(changed_files)}): "
                    f"{', '.join(str(Path(f).name) for f in changed_files[:10])}\n"
                    f"Changed symbols: {', '.join(sorted(changed_symbols)[:15]) or 'none detected'}\n"
                    f"Blast radius summary:\n{blast_radius_md}\n"
                    f"Affected routes:\n{routes_md}\n\n"
                    "In 3–5 concise bullet points, summarise:\n"
                    "1. What code changed and what it likely does\n"
                    "2. What downstream callers or routes are at risk\n"
                    "3. What a reviewer should specifically test or check\n"
                    "Be direct and technical. No filler sentences."
                )
                llm_summary = _call_claude(pr_prompt)
                summary_md = f"## 🤖 AI Impact Summary\n\n{llm_summary}\n\n---\n\n" + summary_md
            except Exception:
                llm_summary = ""  # Graceful fallback — no LLM available

        return {
            "success": True,
            "changed_files": [str(fp) for fp in changed_files],
            "changed_symbols": sorted(changed_symbols),
            "blast_radius_md": blast_radius_md,
            "routes_md": routes_md,
            "llm_summary": llm_summary,
            "summary_md": summary_md,
            "error": "",
        }

    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "changed_files": [],
            "changed_symbols": [],
            "blast_radius_md": "",
            "routes_md": "",
            "summary_md": "",
        }
