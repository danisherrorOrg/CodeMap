"""
analysis/git_context.py
-----------------------
Pulls recent git commit logs for files/folders to provide context on change history
and design decisions. Gracefully handles non-git repositories.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def get_git_history(file_path: str | Path, limit: int = 5) -> str:
    """
    Get the last `limit` commit messages for a given file or folder.
    """
    file_path = Path(file_path).resolve()
    if not file_path.exists():
        return ""

    try:
        res = subprocess.run(
            ["git", "log", f"-n{limit}", "--pretty=format:%h - %an, %ar : %s", file_path.name],
            cwd=str(file_path.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return ""

        lines = []
        for line in res.stdout.splitlines():
            lines.append(f"- {line.strip()}")

        return "\n".join(lines)
    except Exception:
        return ""


def format_git_history_summary(repo_path: str | Path, files: list[dict]) -> str:
    """
    Summarize recent git history across key files in a scope.
    """
    repo_path = Path(repo_path).resolve()
    lines = ["\n### 📜 Recent Git History Context\n"]

    found_any = False
    for f in files[:3]:
        fp = repo_path / f["path"]
        history = get_git_history(fp, limit=3)
        if history:
            found_any = True
            lines.append(f"#### `{f['path']}`:")
            lines.append(history)
            lines.append("")

    if not found_any:
        return ""

    return "\n".join(lines)
