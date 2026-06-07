"""
analysis/file_walker.py
-----------------------
Walks a repository directory tree and returns structured information
about Python files and package boundaries. Never writes to disk.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

# Directories always skipped regardless of config
DEFAULT_IGNORE = {
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    ".env",
    "env",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
    "dist",
    "build",
    "*.egg-info",
    ".ruff_cache",
}

DEFAULT_MAX_FILE_SIZE_KB = 200


def walk_repo(
    repo_path: str | Path,
    target: str | None = None,
    ignore: list[str] | None = None,
    max_file_size_kb: int = DEFAULT_MAX_FILE_SIZE_KB,
) -> dict[str, Any]:
    """
    Walk the repository and return a structured file tree.

    Parameters
    ----------
    repo_path:       Absolute path to the repository root.
    target:          Optional subfolder to limit the walk.
    ignore:          Additional paths/patterns to ignore (from .codemap.yaml).
    max_file_size_kb: Skip files larger than this size.

    Returns
    -------
    dict with keys:
        root          - absolute repo root path (str)
        target        - scoped subtree (str or None)
        packages      - list of package dirs (have __init__.py)
        files         - list of FileInfo dicts
        skipped_files - files skipped due to size / parse errors
        stats         - summary counts
    """
    repo_path = Path(repo_path).resolve()
    if not repo_path.exists():
        raise FileNotFoundError(f"Repository path does not exist: {repo_path}")

    scan_root = repo_path
    if target:
        candidate = repo_path / target
        if candidate.exists():
            scan_root = candidate
        # else: target is a feature name hint, ignore path restriction

    ignore_list = [ig.rstrip("/") for ig in (ignore or [])]
    for def_ig in DEFAULT_IGNORE:
        if def_ig not in ignore_list:
            ignore_list.append(def_ig)

    files: list[dict] = []
    packages: list[str] = []
    skipped: list[dict] = []

    for dirpath, dirnames, filenames in os.walk(scan_root):
        dirpath_obj = Path(dirpath)

        # Prune ignored directories in-place so os.walk won't recurse into them
        pruned_names = []
        for d in dirnames:
            try:
                dir_rel = (dirpath_obj / d).relative_to(repo_path)
            except ValueError:
                try:
                    dir_rel = (dirpath_obj / d).resolve().relative_to(repo_path.resolve())
                except ValueError:
                    continue
            dir_rel_str = dir_rel.as_posix()
            
            ignored = False
            for ig in ignore_list:
                if dir_rel_str == ig or dir_rel_str.startswith(ig + "/"):
                    ignored = True
                    break
                if d == ig:
                    ignored = True
                    break
                if "*" in ig and any(d.endswith(pat.lstrip("*")) for pat in ig.split() if "*" in pat):
                    ignored = True
                    break
            if not ignored:
                pruned_names.append(d)
        dirnames[:] = pruned_names

        # Also check if the current directory itself is inside an ignored path
        try:
            rel_dir = dirpath_obj.relative_to(repo_path)
        except ValueError:
            try:
                rel_dir = dirpath_obj.resolve().relative_to(repo_path.resolve())
            except ValueError:
                continue
        rel_dir_str = rel_dir.as_posix()
        is_dir_ignored = False
        if rel_dir_str != ".":
            for ig in ignore_list:
                if rel_dir_str == ig or rel_dir_str.startswith(ig + "/"):
                    is_dir_ignored = True
                    break
        if is_dir_ignored:
            dirnames.clear()
            continue

        # Detect package directories
        if "__init__.py" in filenames:
            packages.append(rel_dir.as_posix())

        for filename in filenames:
            if not filename.endswith(".py"):
                continue

            file_path = dirpath_obj / filename
            try:
                rel_path = file_path.relative_to(repo_path).as_posix()
            except ValueError:
                try:
                    rel_path = file_path.resolve().relative_to(repo_path.resolve()).as_posix()
                except ValueError:
                    continue

            # File-level ignoring check
            ignored = False
            for ig in ignore_list:
                if rel_path == ig or filename == ig:
                    ignored = True
                    break
            if ignored:
                continue

            # Size check
            try:
                size_kb = file_path.stat().st_size / 1024
            except OSError:
                continue

            if size_kb > max_file_size_kb:
                skipped.append({
                    "path": rel_path,
                    "reason": f"size {size_kb:.0f}KB exceeds limit {max_file_size_kb}KB",
                })
                continue

            files.append({
                "path": rel_path,
                "name": filename,
                "size_kb": round(size_kb, 1),
                "is_init": filename == "__init__.py",
                "is_test": (
                    filename.startswith("test_")
                    or filename.endswith("_test.py")
                    or "tests" in rel_path.split("/")
                ),
            })

    return {
        "root": str(repo_path),
        "target": target,
        "packages": sorted(packages),
        "files": sorted(files, key=lambda f: f["path"]),
        "skipped_files": skipped,
        "stats": {
            "total_py_files": len(files),
            "total_packages": len(packages),
            "skipped": len(skipped),
        },
    }


def build_tree_text(file_info: dict) -> str:
    """
    Return a human-readable directory tree string from walk_repo output.
    Useful for prompt context.
    """
    lines = [f"Repository: {file_info['root']}"]
    if file_info["target"]:
        lines.append(f"Scope: {file_info['target']}")
    lines.append(
        f"Files: {file_info['stats']['total_py_files']} Python files, "
        f"{file_info['stats']['total_packages']} packages"
    )
    lines.append("")

    # Group by top-level directory
    tree: dict[str, list[str]] = {}
    for f in file_info["files"]:
        parts = f["path"].split(os.sep)
        top = parts[0] if len(parts) > 1 else "."
        tree.setdefault(top, []).append(f["path"])

    for top_dir in sorted(tree):
        lines.append(f"{top_dir}/")
        for path in tree[top_dir]:
            lines.append(f"  {path}")

    if file_info["skipped_files"]:
        lines.append("")
        lines.append(f"Skipped ({len(file_info['skipped_files'])} files):")
        for s in file_info["skipped_files"]:
            lines.append(f"  {s['path']} — {s['reason']}")

    return "\n".join(lines)
