"""
analysis/blast_radius.py
------------------------
Analyzes and computes the blast radius of a set of target symbols.
Identifies external APIs, database writes, and outbound dependent modules.
"""

from __future__ import annotations

from typing import Any
from analysis.ast_parser import CallEdge
from analysis.call_graph import trace_callees, trace_callers

# ---------------------------------------------------------------------------
# Pattern sets — ordered from most-specific to least-specific.
# DB patterns: ORM-style write/read calls.
# External API patterns: explicit library prefixes only (dot-notation).
#   We deliberately avoid bare verbs like 'get' / 'post' which collide with
#   Django ORM (objects.get) and other local helpers.
# ---------------------------------------------------------------------------
_DB_PATTERNS: tuple[str, ...] = (
    "objects.create",
    "objects.filter",
    "objects.get",
    "objects.update",
    "objects.bulk_create",
    "objects.bulk_update",
    ".save",
    ".delete",
    ".update",
)

_EXTERNAL_API_PATTERNS: tuple[str, ...] = (
    "requests.get",
    "requests.post",
    "requests.put",
    "requests.patch",
    "requests.delete",
    "requests.request",
    "httpx.get",
    "httpx.post",
    "httpx.put",
    "httpx.patch",
    "aiohttp.",
    "stripe.",
    "boto3.",
    "boto.",
    "twilio.",
    "sendgrid.",
    "client.patch",
    "client.post",
    "client.put",
    "client.get",
)


def compute_blast_radius(
    all_edges: list[CallEdge],
    target_symbols: list[str],
) -> dict[str, Any]:
    """
    Compute blast radius of target symbols.
    Returns:
        dict with:
            outbound_calls - list of downstream targets called directly or indirectly (depth 2)
            inbound_callers - list of upstream targets that call this feature (depth 2)
            db_interactions - list of database reads/writes identified
            external_apis - list of suspected external API calls (Stripe, requests, etc.)
    """
    outbound = trace_callees(all_edges, target_symbols, max_depth=2)
    inbound = trace_callers(all_edges, target_symbols, max_depth=2)

    db_interactions = []
    external_apis = []

    for edge in all_edges:
        caller_in_target = any(t.lower() in edge.caller.lower() for t in target_symbols)
        if caller_in_target:
            callee_lower = edge.callee.lower()

            # DB interactions — ORM-style patterns
            if any(pat in callee_lower for pat in _DB_PATTERNS):
                db_interactions.append(f"- `{edge.caller}` performs DB call to `{edge.callee}`")

            # External APIs — explicit library prefixes only; skip local `self.*` calls
            elif (
                not callee_lower.startswith("self.")
                and any(pat in callee_lower for pat in _EXTERNAL_API_PATTERNS)
            ):
                external_apis.append(f"- `{edge.caller}` calls external integration/API `{edge.callee}`")

    target_lowers = {t.lower() for t in target_symbols}

    outbound_targets = sorted(
        list({node.qualified_name for node in outbound.nodes if node.qualified_name.lower() not in target_lowers})
    )

    inbound_sources = sorted(
        list({node.qualified_name for node in inbound.nodes if node.qualified_name.lower() not in target_lowers})
    )

    return {
        "outbound_calls": outbound_targets[:15],
        "inbound_callers": inbound_sources[:15],
        "db_interactions": sorted(list(set(db_interactions)))[:10],
        "external_apis": sorted(list(set(external_apis)))[:10],
    }


def format_blast_radius_summary(blast_info: dict[str, Any]) -> str:
    """Format blast radius data into a Markdown section."""
    lines = ["\n### 🔍 Change Impact & Blast Radius Analyzer\n"]

    if blast_info["inbound_callers"]:
        lines.append("#### ⚠️ Upstream Dependents (What might break if you edit this feature):")
        for src in blast_info["inbound_callers"]:
            lines.append(f"- `{src}`")
        lines.append("")
    else:
        lines.append("✓ No upstream dependents found (seems isolated).\n")

    if blast_info["outbound_calls"]:
        lines.append("#### Downstream Calls (What this feature triggers):")
        for dst in blast_info["outbound_calls"]:
            lines.append(f"- `{dst}`")
        lines.append("")

    if blast_info["db_interactions"]:
        lines.append("#### Database Interactions:")
        lines.extend(blast_info["db_interactions"])
        lines.append("")

    if blast_info["external_apis"]:
        lines.append("#### External APIs & Integrations Called:")
        lines.extend(blast_info["external_apis"])
        lines.append("")

    return "\n".join(lines)
