"""
analysis/utils.py
-----------------
Shared query-analysis helpers used by multiple tools.

Centralised here to eliminate duplication between tools/generate_roadmap.py
and llm/summarizer.py.

Read-only — no I/O.
"""

from __future__ import annotations

from analysis.ast_parser import ParsedFile


def is_trigger_query(question: str) -> bool:
    """
    Return True if the question is asking 'who calls X?' rather than
    'what does X call?'. Triggers a reverse (caller) graph traversal.
    """
    if not question:
        return False
    q_lower = question.lower()
    trigger_keywords = {
        "trigger", "triggered", "caller", "called by", "who calls",
        "callers", "how is", "where is", "entry point",
    }
    return any(kw in q_lower for kw in trigger_keywords)


def find_target_functions_global(
    question: str,
    parsed_files: dict[str, ParsedFile],
) -> list[str]:
    """
    Extract function/method names mentioned in *question* and match them
    against symbols across all parsed files.

    Returns a deduplicated list of qualified names (e.g. 'PaymentService.charge').
    """
    targets: list[str] = []
    if not question:
        return targets

    words = (
        question
        .replace("?", " ").replace("(", " ").replace(")", " ")
        .replace("`", " ").replace('"', " ").replace("'", " ")
        .split()
    )
    cleaned_words = {
        w.strip(".,;:()'`\"").lower()
        for w in words
        if w.strip(".,;:()'`\"")
    }

    for pf in parsed_files.values():
        for sym in pf.symbols:
            if sym.kind in ("function", "method"):
                qname = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                if sym.name.lower() in cleaned_words or qname.lower() in cleaned_words:
                    targets.append(qname)

    return list(set(targets))
