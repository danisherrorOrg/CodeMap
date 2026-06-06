"""
llm/prompts.py
--------------
All prompt templates used by the LLM summarizer.
Centralised here so they can be tuned independently.
"""

from __future__ import annotations


SYSTEM_PROMPT = """You are CodeMap, an expert software engineering assistant specialised in \
reading Python codebases and explaining them clearly to engineers of all experience levels.

Your role is to produce accurate, structured roadmaps of codebases. You:
- Read code structure data and call graphs — you do NOT execute code
- Produce clear prose explanations of how features and functions flow
- Generate Mermaid graph TD diagrams with conditional edge labels
- Flag unknowns honestly (dynamic calls, async tasks, signals not traced)
- Never invent callers, callees, or files that are not in the provided data
- Keep explanations practical and concise

When you see [DYNAMIC CALL], [ASYNC], or [SIGNAL] markers, include them in your output \
with a note that they require manual inspection or are out of scope for static analysis.
"""


FEATURE_ROADMAP_PROMPT = """Generate a feature roadmap for the following scope.

## Repository Structure
{file_tree}

## HTTP Entry Points Found
{routes}

## Symbol Definitions Found
{symbols}

## Call Edges (with conditions)
{call_edges}

## Dynamic Calls Detected
{dynamic_calls}

## Scope requested
{scope}

## Specific question (if any)
{question}

---

Produce a roadmap with exactly these sections:

### Entry point
Where does this feature start? List HTTP routes, CLI commands, or other entry points found.

### Flow
Numbered list of the key steps in the code flow. Include condition labels where the data shows them \
(e.g. "condition: if validation passes"). Include file names and class/function names.

### Key files
A markdown table: | File | Purpose |

### Mermaid diagram
A ```mermaid graph TD``` block showing the call flow. Use conditional edge labels \
(e.g. `-->|if valid|`, `-->|on StripeError|`). Keep it to the most important 10-15 nodes. \
Use short readable node IDs.

### Unknowns and limitations
List any dynamic calls, async tasks, or signals that could not be traced statically. \
Be honest about what is missing.
"""


TRIGGER_MAP_PROMPT = """Generate a trigger map showing all the ways `{function_name}` is called.

## Repository Structure
{file_tree}

## Callers found (with conditions)
{callers}

## HTTP Entry Points that may lead to this function
{routes}

## Dynamic calls detected near this function
{dynamic_calls}

---

Produce a trigger map with exactly these sections:

### {function_name}() — trigger map

List each caller with:
- The calling function and file/line number
- The condition under which it calls `{function_name}` (from the data above)
- Whether it's a direct call, async call (.delay()), or HTTP entry

### Mermaid diagram
A ```mermaid graph TD``` block showing all callers → {function_name}, \
with conditional edge labels. Include HTTP entry points if found.

### Dynamic and unresolved calls
List any dynamic calls that could not be resolved. Use format:
```
[DYNAMIC CALL — cannot resolve statically]
Source: <file>:<line>
Pattern: <pattern>
Action: inspect manually
```

### Notes
Any important caveats: depth limits hit, Django signals not traced (v2), async tasks flagged.
"""


SYMBOL_EXPLAIN_PROMPT = """Explain the following symbol found in the codebase.

## Symbol
Name: {name}
Kind: {kind}
File: {file_path}
Line: {line}
Docstring: {docstring}

## Source context (surrounding code)
{source_context}

## What calls this symbol
{callers}

## What this symbol calls
{callees}

---

Produce a concise explanation (3-5 sentences) covering:
1. What this {kind} does
2. When/how it is triggered (based on caller data)
3. What it delegates to (based on callee data)
4. Any notable conditions or error handling visible in the source
"""
