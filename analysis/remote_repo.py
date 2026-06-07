"""
analysis/remote_repo.py
-----------------------
Supports remote repository cloning into a temporary workspace directory (.codemap_temp/)
for on-demand read-only scanning. Safely cleans up after execution.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Generator


@contextmanager
def clone_remote_repo(
    git_url: str,
    workspace_path: str | Path,
) -> Generator[Path, None, None]:
    """
    Clones a remote repository to a local temporary subdirectory in the workspace.
    Automatically deletes the directory after exiting the context.
    """
    workspace_path = Path(workspace_path).resolve()
    temp_parent = workspace_path / ".codemap_temp"
    temp_parent.mkdir(exist_ok=True)

    temp_dir = Path(tempfile.mkdtemp(dir=str(temp_parent)))

    try:
        res = subprocess.run(
            ["git", "clone", "--depth", "1", git_url, "."],
            cwd=str(temp_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Failed to clone repository: {res.stderr}")

        yield temp_dir
    finally:
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        try:
            if temp_parent.exists() and not os.listdir(temp_parent):
                temp_parent.rmdir()
        except OSError:
            pass
