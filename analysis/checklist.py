"""
analysis/checklist.py
---------------------
Generates a personalized onboarding checklist for a new joiner
to quickly get up to speed with a specific codebase folder or feature.
"""

from __future__ import annotations

from pathlib import Path


def _detect_run_command(repo_path: str | None) -> str:
    """
    Inspect the repository root to detect the most likely run command.

    Priority order:
    1. manage.py  → Django project
    2. main.py containing 'uvicorn' or 'fastapi'  → FastAPI / ASGI app
    3. app.py containing 'flask' / 'create_app'   → Flask app
    4. server.py  → Generic MCP / custom server
    5. Fallback   → generic python hint
    """
    if not repo_path:
        return "python3.11 -m <your_module>"

    root = Path(repo_path)

    # 1. Django
    if (root / "manage.py").exists():
        return "python3.11 manage.py runserver"

    # 2. FastAPI / uvicorn
    main_py = root / "main.py"
    if main_py.exists():
        try:
            content = main_py.read_text(encoding="utf-8", errors="replace").lower()
            if "uvicorn" in content or "fastapi" in content:
                return "uvicorn main:app --reload"
        except OSError:
            pass
        return "python3.11 main.py"

    # 3. Flask
    app_py = root / "app.py"
    if app_py.exists():
        try:
            content = app_py.read_text(encoding="utf-8", errors="replace").lower()
            if "flask" in content or "create_app" in content:
                return "flask run"
        except OSError:
            pass
        return "python3.11 app.py"

    # 4. Generic server.py
    if (root / "server.py").exists():
        return "python3.11 server.py"

    # 5. Fallback
    return "python3.11 -m <your_module>"


def generate_onboarding_checklist(
    scope: str,
    files: list[dict],
    primary_author: str = "the primary author",
    repo_path: str | None = None,
) -> str:
    """
    Generate an onboarding checklist for the scoped feature/folder.

    Args:
        scope:          The folder or feature name being onboarded.
        files:          List of file dicts from discover_structure.
        primary_author: Git-derived primary owner of the scope.
        repo_path:      Absolute path to the repository root (used for
                        dynamic run-command detection).
    """
    lines = ["\n### 📋 Onboarding & Setup Checklist\n"]
    lines.append(f"Welcome! Here is your step-by-step roadmap to understanding **{scope}**:\n")

    lines.append("#### 1. Recommended Reading Order:")

    entry_files = []
    logic_files = []
    other_files = []

    for f in files[:10]:
        path = f["path"]
        name = f["name"].lower()
        if "main" in name or "app" in name or "url" in name or "view" in name:
            entry_files.append(path)
        elif "service" in name or "logic" in name or "model" in name or "db" in name:
            logic_files.append(path)
        else:
            other_files.append(path)

    reading_order = entry_files + logic_files + other_files
    for idx, path in enumerate(reading_order[:5], 1):
        lines.append(f" {idx}. [ ] Read `{path}`")

    if len(reading_order) > 5:
        lines.append(f" 6. [ ] Scan other {len(reading_order) - 5} helper files in this folder.")

    lines.append("")

    run_cmd = _detect_run_command(repo_path)
    lines.append("#### 2. Local Commands to Run:")
    lines.append(" - [ ] Run the project server locally:")
    lines.append("   ```bash")
    lines.append(f"   {run_cmd}")
    lines.append("   ```")
    lines.append(" - [ ] Run tests to verify your setup:")
    lines.append("   ```bash")
    lines.append("   PYTHONPATH=. python3.11 -m unittest discover -s tests")
    lines.append("   ```\n")

    author_txt = f"**{primary_author}**" if primary_author and primary_author != "Unknown" else "the main maintainer"
    lines.append("#### 3. Setup Q&A:")
    lines.append(f" - [ ] Schedule a 15-minute sync with {author_txt} to align on the architecture context.")
    lines.append("")

    return "\n".join(lines)
