"""
analysis/ownership.py
---------------------
Computes file/folder ownership by running git blame and parsing output.
Identifies the primary author (most lines written) and the last contributor.
Gracefully falls back if git is not available or if the target is not in a git repo.
"""

from __future__ import annotations

import collections
import subprocess
from pathlib import Path
from typing import Any


def get_git_ownership(file_path: str | Path) -> dict[str, Any]:
    """
    Get git blame stats for a file.
    Returns:
        dict with:
            primary_author  - str
            last_author     - str
            line_count      - int
            author_stats    - dict[str, int] (lines per author)
            success         - bool
    """
    file_path = Path(file_path).resolve()

    defaults = {
        "primary_author": "Unknown",
        "last_author": "Unknown",
        "line_count": 0,
        "author_stats": {},
        "success": False,
    }

    if not file_path.exists() or not file_path.is_file():
        return defaults

    try:
        # Run git blame --line-porcelain to get detailed author and timestamp per line
        res = subprocess.run(
            ["git", "blame", "--line-porcelain", file_path.name],
            cwd=str(file_path.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return defaults

        authors = []
        author_times = {}  # author -> timestamp

        current_author = None

        for line in res.stdout.splitlines():
            if line.startswith("author "):
                current_author = line[7:].strip()
                authors.append(current_author)
            elif line.startswith("author-time ") and current_author:
                try:
                    time_val = int(line[12:].strip())
                    author_times[current_author] = max(author_times.get(current_author, 0), time_val)
                except ValueError:
                    pass

        if not authors:
            return defaults

        counter = collections.Counter(authors)
        primary = counter.most_common(1)[0][0]

        last = max(author_times.keys(), key=lambda k: author_times[k]) if author_times else primary

        return {
            "primary_author": primary,
            "last_author": last,
            "line_count": len(authors),
            "author_stats": dict(counter),
            "success": True,
        }

    except Exception:
        return defaults


def format_ownership_summary(repo_path: str | Path, files: list[dict]) -> str:
    """
    Summarize git ownership across a list of files in a scope.
    """
    repo_path = Path(repo_path).resolve()
    author_totals = collections.Counter()
    file_owners = []

    # Analyze ownership for top files in target scope (limit to first 10 for performance)
    for f in files[:10]:
        fp = repo_path / f["path"]
        stats = get_git_ownership(fp)
        if stats["success"]:
            author_totals.update(stats["author_stats"])
            file_owners.append(
                f"- `{f['path']}`: primary maintainer is **{stats['primary_author']}** "
                f"(last changed by **{stats['last_author']}**)"
            )

    if not author_totals:
        return ""

    lines = ["\n### Ownership Map (Git Blame)\n"]
    lines.append("#### Top Contributors in this Scope:")
    for author, lines_written in author_totals.most_common(3):
        lines.append(f"- **{author}**: {lines_written} lines of code")
    lines.append("")
    lines.append("#### File Maintainers:")
    lines.extend(file_owners)
    lines.append("")

    return "\n".join(lines)
