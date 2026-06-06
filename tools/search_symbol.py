"""
tools/search_symbol.py
-----------------------
Implements the `search_symbol` MCP tool.
Searches for classes, functions, and imports matching a query
across all Python files in scope using ast.parse.
Read-only: uses ast.parse() on file content strings, no execution.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analysis.ast_parser import parse_file, find_symbol, ParsedFile
from analysis.file_walker import walk_repo


def search_symbol(
    repo_path: str,
    query: str,
    scope: str | None = None,
    config: dict | None = None,
) -> dict[str, Any]:
    """
    Search for a class name, function name, or import pattern
    across all Python files in scope.

    Parameters
    ----------
    repo_path: Absolute path to the repository root.
    query:     Name or pattern to find (case-insensitive substring match).
    scope:     Optional subfolder to limit search.
    config:    Optional loaded .codemap.yaml config dict.

    Returns
    -------
    dict with:
        success       - bool
        matches       - list of match dicts
        total_matches - int
        files_scanned - int
        parse_errors  - list of files that failed to parse
        error         - error message if failed
    """
    try:
        repo_root = Path(repo_path).resolve()
        if not repo_root.exists():
            return {
                "success": False,
                "error": f"Repository root does not exist: {repo_path}",
                "matches": [],
                "total_matches": 0,
                "files_scanned": 0,
                "parse_errors": [],
            }

        ignore = (config or {}).get("ignore", [])
        max_file_size_kb = (config or {}).get("max_file_size_kb", 200)

        # Walk files
        file_info = walk_repo(
            repo_root,
            target=scope,
            ignore=ignore,
            max_file_size_kb=max_file_size_kb,
        )

        # Parse all files
        parsed_files: dict[str, ParsedFile] = {}
        parse_errors: list[dict] = []

        for f in file_info["files"]:
            fp = repo_root / f["path"]
            pf = parse_file(fp)
            parsed_files[str(fp)] = pf
            if pf.parse_error:
                parse_errors.append({"file": f["path"], "error": pf.parse_error})

        # Search
        matches = find_symbol(parsed_files, query, scope=scope)

        # Make paths relative to repo root for cleaner output
        for match in matches:
            try:
                match["file"] = str(Path(match["file"]).relative_to(repo_root))
            except ValueError:
                pass

        return {
            "success": True,
            "matches": matches,
            "total_matches": len(matches),
            "files_scanned": len(parsed_files),
            "parse_errors": parse_errors,
            "error": "",
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "matches": [],
            "total_matches": 0,
            "files_scanned": 0,
            "parse_errors": [],
        }
