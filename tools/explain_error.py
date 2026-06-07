"""
tools/explain_error.py
-----------------------
Implements the `explain_error` MCP tool.
Parses a traceback/stacktrace, gathers relevant file contexts, and uses LLM
to explain the error, call path, and potential fixes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from analysis.ast_parser import parse_file
from llm.summarizer import _call_claude


def explain_error(
    repo_path: str,
    stacktrace: str,
    use_llm: bool = True,
) -> dict[str, Any]:
    """
    Parse a Python stacktrace and explain the issue with local code context.
    """
    try:
        repo_root = Path(repo_path).resolve()
        if not repo_root.exists():
            return {
                "success": False,
                "error": f"Repository root does not exist: {repo_path}",
                "explanation": "",
            }

        # Parse stacktrace to extract file, line, and function frames
        # E.g. File "payments/services.py", line 142, in process_payment
        frame_pattern = re.compile(
            r'File\s+["\'](?P<file>[^"\']+)["\'],\s+line\s+(?P<line>\d+)(?:,\s+in\s+(?P<func>\w+))?'
        )

        frames = []
        for match in frame_pattern.finditer(stacktrace):
            file_ref = match.group("file")
            line_num = int(match.group("line"))
            func_name = match.group("func") or "<unknown>"

            fp = Path(file_ref)
            if not fp.is_absolute():
                fp = repo_root / fp

            if fp.exists() and fp.is_file():
                try:
                    rel = fp.relative_to(repo_root)
                except ValueError:
                    # Resolve symlink discrepancies
                    try:
                        rel = fp.resolve().relative_to(repo_root.resolve())
                    except ValueError:
                        continue
                frames.append(
                    {
                        "path": str(rel),
                        "abs_path": str(fp.resolve()),
                        "line": line_num,
                        "function": func_name,
                    }
                )

        if not frames:
            return {
                "success": False,
                "error": "No valid source code frames could be extracted from the stacktrace.",
                "explanation": "",
            }

        # Fetch surrounding source context for each extracted frame (read-only)
        context_parts = []
        for i, frame in enumerate(frames):
            try:
                lines = Path(frame["abs_path"]).read_text(encoding="utf-8", errors="replace").splitlines()
                start = max(0, frame["line"] - 6)
                end = min(len(lines), frame["line"] + 5)
                code_snippet = "\n".join(
                    f"{idx + 1:4d}: {'->' if idx + 1 == frame['line'] else '  '} {ln}"
                    for idx, ln in enumerate(lines[start:end], start)
                )
                context_parts.append(
                    f"Frame {i+1}: `{frame['path']}` at line {frame['line']} in `{frame['function']}`:\n"
                    f"```python\n{code_snippet}\n```"
                )
            except Exception:
                continue

        source_context = "\n\n".join(context_parts)

        prompt = (
            "You are an expert debugger helping a new engineer debug an error.\n"
            "Below is the stacktrace and the local source code context at each frame.\n\n"
            f"### Stacktrace:\n{stacktrace}\n\n"
            f"### Source Context:\n{source_context}\n\n"
            "Please analyze the stacktrace, examine the code snippets, and explain:\n"
            "1. What exactly caused this exception?\n"
            "2. Trace the call chain flow leading to the error.\n"
            "3. Under what conditions does this exception trigger?\n"
            "4. How can the engineer fix this issue?"
        )

        if use_llm:
            try:
                explanation = _call_claude(prompt)
            except Exception as e:
                explanation = f"Failed to call LLM for explanation: {e}\n\n### Structural Context Gained:\n{source_context}"
        else:
            explanation = f"LLM disabled. Structural traceback contexts gathered:\n\n{source_context}"

        return {
            "success": True,
            "explanation": explanation,
            "error": "",
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "explanation": "",
        }
