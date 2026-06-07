"""
analysis/checklist.py
---------------------
Generates a personalized onboarding checklist for a new joiner
to quickly get up to speed with a specific codebase folder or feature.
"""

from __future__ import annotations

from pathlib import Path


def generate_onboarding_checklist(
    scope: str,
    files: list[dict],
    primary_author: str = "the primary author",
) -> str:
    """
    Generate an onboarding checklist for the scoped feature/folder.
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

    lines.append("#### 2. Local Commands to Run:")
    lines.append(" - [ ] Run the project server locally:")
    lines.append("   ```bash")
    lines.append("   python3.11 server.py")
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
