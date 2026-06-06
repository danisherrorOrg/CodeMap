"""
tools/discover.py
-----------------
Implements the `discover_structure` MCP tool.
Walks the target repository and returns a structured file tree as JSON.
Read-only: uses os.walk + pathlib only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from analysis.file_walker import walk_repo, build_tree_text


def discover_structure(
    repo_path: str,
    target: str | None = None,
    config: dict | None = None,
) -> dict[str, Any]:
    """
    Walk the target repository or folder and return a structured map
    of all Python files, packages, and top-level directories.

    Parameters
    ----------
    repo_path: Absolute path to the repository root.
    target:    Optional subfolder or feature name to narrow the scan.
    config:    Optional loaded .codemap.yaml config dict.

    Returns
    -------
    dict with:
        success      - bool
        tree_text    - human-readable text tree
        file_info    - full structured data from walk_repo
        error        - error message if failed
    """
    try:
        repo_path_obj = Path(repo_path).resolve()
        if not repo_path_obj.exists():
            return {
                "success": False,
                "error": f"Repository path does not exist: {repo_path}",
                "tree_text": "",
                "file_info": {},
            }

        ignore = (config or {}).get("ignore", [])
        max_file_size_kb = (config or {}).get("max_file_size_kb", 200)

        file_info = walk_repo(
            repo_path_obj,
            target=target,
            ignore=ignore,
            max_file_size_kb=max_file_size_kb,
        )
        tree_text = build_tree_text(file_info)

        return {
            "success": True,
            "tree_text": tree_text,
            "file_info": file_info,
            "error": "",
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "tree_text": "",
            "file_info": {},
        }
