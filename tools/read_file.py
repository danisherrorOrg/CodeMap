"""
tools/read_file.py
------------------
Implements the `read_file` MCP tool.
Returns the raw content of a single file.
Read-only: uses pathlib.read_text() only.
Includes path validation to prevent directory traversal.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def read_file(
    repo_path: str,
    file_path: str,
) -> dict[str, Any]:
    """
    Return the raw content of a single file within the repository.

    Parameters
    ----------
    repo_path: Absolute path to the repository root.
    file_path: Path to file relative to repo_path.

    Returns
    -------
    dict with:
        success  - bool
        content  - file content string
        path     - resolved relative path
        lines    - number of lines
        size_kb  - file size in KB
        error    - error message if failed
    """
    try:
        repo_root = Path(repo_path).resolve()
        if not repo_root.exists():
            return {
                "success": False,
                "error": f"Repository root does not exist: {repo_path}",
                "content": "",
                "path": file_path,
                "lines": 0,
                "size_kb": 0.0,
            }

        # Resolve the target path and validate it stays within repo root
        # This prevents directory traversal attacks
        target = (repo_root / file_path).resolve()

        try:
            target.relative_to(repo_root)
        except ValueError:
            return {
                "success": False,
                "error": (
                    f"Security: file_path '{file_path}' resolves outside repository root. "
                    "Only files within the repository may be read."
                ),
                "content": "",
                "path": file_path,
                "lines": 0,
                "size_kb": 0.0,
            }

        if not target.exists():
            return {
                "success": False,
                "error": f"File not found: {file_path}",
                "content": "",
                "path": file_path,
                "lines": 0,
                "size_kb": 0.0,
            }

        if not target.is_file():
            return {
                "success": False,
                "error": f"Path is not a file: {file_path}",
                "content": "",
                "path": file_path,
                "lines": 0,
                "size_kb": 0.0,
            }

        # Read the file content — read-only, never write mode
        content = target.read_text(encoding="utf-8", errors="replace")
        size_kb = target.stat().st_size / 1024

        return {
            "success": True,
            "content": content,
            "path": str(target.relative_to(repo_root)),
            "lines": content.count("\n") + 1,
            "size_kb": round(size_kb, 1),
            "error": "",
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"OS error reading file: {e}",
            "content": "",
            "path": file_path,
            "lines": 0,
            "size_kb": 0.0,
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}",
            "content": "",
            "path": file_path,
            "lines": 0,
            "size_kb": 0.0,
        }
