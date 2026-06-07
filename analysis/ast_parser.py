"""
analysis/ast_parser.py
----------------------
Parses Python source files using the standard `ast` module.
Extracts:
  - Function definitions (with docstrings)
  - Class definitions (with methods)
  - Import statements
  - Function calls with conditional edge labels (if/else, try/except, while, assert)

Never executes code. Never writes files.
"""

from __future__ import annotations

import ast
import textwrap
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_CONDITION_LEN = 80  # chars before truncating condition text


@dataclass
class Symbol:
    name: str
    kind: str          # "function" | "class" | "method" | "import"
    file_path: str
    line: int
    col: int = 0
    docstring: str = ""
    parent: str = ""   # class name if this is a method
    is_property: bool = False  # True if decorated with @property


@dataclass
class CallEdge:
    caller: str        # qualified name e.g. "PaymentService.create"
    callee: str        # name as written in source (may be attr call)
    file_path: str
    line: int
    condition: str = ""      # human-readable condition label
    condition_type: str = "" # "if" | "else" | "try" | "except" | "while" | "assert" | ""
    is_dynamic: bool = False
    dynamic_pattern: str = ""


@dataclass
class ParsedFile:
    path: str
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[dict] = field(default_factory=list)
    call_edges: list[CallEdge] = field(default_factory=list)
    parse_error: str = ""


def _unparse_condition(node: ast.expr) -> str:
    """Convert an AST expression node to a short readable string."""
    try:
        text = ast.unparse(node)
    except Exception:
        text = "<condition>"
    if len(text) > MAX_CONDITION_LEN:
        text = text[:MAX_CONDITION_LEN - 3] + "..."
    return text


def _get_docstring(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    """Extract docstring from a function or class node."""
    doc = ast.get_docstring(node)
    if doc:
        return textwrap.shorten(doc.strip(), width=200)
    return ""


class _SymbolVisitor(ast.NodeVisitor):
    """
    First pass: collect all symbol definitions and imports.
    """

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.symbols: list[Symbol] = []
        self.imports: list[dict] = []
        self._class_stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.symbols.append(Symbol(
            name=node.name,
            kind="class",
            file_path=self.file_path,
            line=node.lineno,
            col=node.col_offset,
            docstring=_get_docstring(node),
        ))
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        parent = self._class_stack[-1] if self._class_stack else ""
        kind = "method" if parent else "function"
        # Detect @property decorator
        is_property = any(
            (isinstance(d, ast.Name) and d.id == "property") or
            (isinstance(d, ast.Attribute) and d.attr == "property")
            for d in node.decorator_list
        )
        self.symbols.append(Symbol(
            name=node.name,
            kind=kind,
            file_path=self.file_path,
            line=node.lineno,
            col=node.col_offset,
            docstring=_get_docstring(node),
            parent=parent,
            is_property=is_property,
        ))
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append({
                "kind": "import",
                "module": alias.name,
                "alias": alias.asname,
                "line": node.lineno,
                "file_path": self.file_path,
            })

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        for alias in node.names:
            self.imports.append({
                "kind": "from_import",
                "module": module,
                "name": alias.name,
                "alias": alias.asname,
                "line": node.lineno,
                "file_path": self.file_path,
            })


class _CallVisitor(ast.NodeVisitor):
    """
    Second pass: collect all call edges with conditional context labels.
    Walks the AST tracking enclosing if/try/while/assert nodes to label edges.
    """

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.call_edges: list[CallEdge] = []
        self._current_func: list[str] = []      # stack of function qualified names
        self._class_stack: list[str] = []
        self._condition_stack: list[tuple[str, str]] = []  # (label, type)

    def _current_caller(self) -> str:
        if self._current_func:
            return self._current_func[-1]
        return "<module>"

    def _current_condition(self) -> tuple[str, str]:
        if not self._condition_stack:
            return ("", "")

        conds = []
        has_if = False
        for cond, cond_type in self._condition_stack:
            if cond and cond_type not in ("try", "finally"):
                if cond_type == "if":
                    expr = cond[3:] if cond.startswith("if ") else cond
                    if not has_if:
                        conds.append(f"if {expr}")
                        has_if = True
                    else:
                        conds.append(expr)
                else:
                    conds.append(cond)

        if not conds:
            # Fallback to the last element in stack if all were try/finally
            last_cond, last_type = self._condition_stack[-1]
            return (last_cond, last_type)

        combined_cond = " AND ".join(conds)
        last_type = self._condition_stack[-1][1]
        return (combined_cond, last_type)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        prefix = f"{self._class_stack[-1]}." if self._class_stack else ""
        qualified = prefix + node.name
        self._current_func.append(qualified)
        self.generic_visit(node)
        self._current_func.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_If(self, node: ast.If) -> None:
        cond_text = _unparse_condition(node.test)

        # Visit the "if" branch
        self._condition_stack.append((f"if {cond_text}", "if"))
        for child in node.body:
            self.visit(child)
        self._condition_stack.pop()

        # Visit the "else" branch
        if node.orelse:
            self._condition_stack.append((f"else (not {cond_text})", "else"))
            for child in node.orelse:
                self.visit(child)
            self._condition_stack.pop()

    def visit_Try(self, node: ast.Try) -> None:
        # Try body — no special label, just "try"
        self._condition_stack.append(("try", "try"))
        for child in node.body:
            self.visit(child)
        self._condition_stack.pop()

        # Each except handler
        for handler in node.handlers:
            exc_label = "except"
            if handler.type:
                exc_label = f"on {_unparse_condition(handler.type)}"
            self._condition_stack.append((exc_label, "except"))
            for child in handler.body:
                self.visit(child)
            self._condition_stack.pop()

        # Else (no exception raised)
        if node.orelse:
            self._condition_stack.append(("if no exception", "else"))
            for child in node.orelse:
                self.visit(child)
            self._condition_stack.pop()

        # Finally
        if node.finalbody:
            self._condition_stack.append(("finally", "finally"))
            for child in node.finalbody:
                self.visit(child)
            self._condition_stack.pop()

    def visit_While(self, node: ast.While) -> None:
        cond_text = _unparse_condition(node.test)
        self._condition_stack.append((f"while {cond_text}", "while"))
        self.generic_visit(node)
        self._condition_stack.pop()

    def visit_Assert(self, node: ast.Assert) -> None:
        cond_text = _unparse_condition(node.test)
        self._condition_stack.append((f"if assert passes: {cond_text}", "assert"))
        self.generic_visit(node)
        self._condition_stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        caller = self._current_caller()
        condition, cond_type = self._current_condition()

        # Resolve callee name
        is_dynamic = False
        dynamic_pattern = ""
        callee = "<unknown>"

        func = node.func
        if isinstance(func, ast.Name):
            callee = func.id
        elif isinstance(func, ast.Attribute):
            # e.g. self.service.create() → "service.create" or just "create"
            parts = []
            current = func
            while isinstance(current, ast.Attribute):
                parts.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name):
                parts.append(current.id)
            
            # Rewrite self.xxxx() calls to ClassName.xxxx() if inside a class context
            if parts and parts[-1] == "self" and self._class_stack:
                parts[-1] = self._class_stack[-1]
                
            callee = ".".join(reversed(parts))

            # Check for Celery async calls
            if callee.endswith(".delay"):
                callee = callee[:-6]
                condition = f"[ASYNC task] {condition}" if condition else "[ASYNC task]"
            elif callee.endswith(".apply_async"):
                callee = callee[:-12]
                condition = f"[ASYNC task] {condition}" if condition else "[ASYNC task]"
        elif isinstance(func, ast.Call):
            # Chained call: something()()
            callee = "<chained call>"
        else:
            # getattr() or other dynamic dispatch
            is_dynamic = True
            try:
                dynamic_pattern = ast.unparse(func)[:100]
            except Exception:
                dynamic_pattern = "<unparseable>"
            callee = "<dynamic>"

        # Also flag explicit getattr() calls
        if (
            isinstance(func, ast.Name)
            and func.id == "getattr"
        ):
            is_dynamic = True
            try:
                dynamic_pattern = ast.unparse(node)[:100]
            except Exception:
                dynamic_pattern = "getattr(...)"
            callee = "<dynamic via getattr>"

        self.call_edges.append(CallEdge(
            caller=caller,
            callee=callee,
            file_path=self.file_path,
            line=node.lineno,
            condition=condition,
            condition_type=cond_type,
            is_dynamic=is_dynamic,
            dynamic_pattern=dynamic_pattern,
        ))

        # Continue visiting arguments, etc.
        self.generic_visit(node)


def parse_file(file_path: str | Path) -> ParsedFile:
    """
    Parse a single Python file and return symbols, imports, and call edges.
    On syntax error, returns a ParsedFile with parse_error set.
    Never writes to disk.
    """
    file_path = Path(file_path)
    result = ParsedFile(path=str(file_path))

    try:
        source = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        result.parse_error = f"Cannot read file: {e}"
        return result

    try:
        tree = ast.parse(source, filename=str(file_path))
    except SyntaxError as e:
        result.parse_error = f"SyntaxError at line {e.lineno}: {e.msg}"
        return result

    # Symbol pass
    sym_visitor = _SymbolVisitor(str(file_path))
    sym_visitor.visit(tree)
    result.symbols = sym_visitor.symbols
    result.imports = sym_visitor.imports

    # Call edge pass
    call_visitor = _CallVisitor(str(file_path))
    call_visitor.visit(tree)
    result.call_edges = call_visitor.call_edges

    return result


def parse_files(file_paths: list[str | Path]) -> dict[str, ParsedFile]:
    """Parse multiple files. Returns {path_str: ParsedFile}."""
    return {str(fp): parse_file(fp) for fp in file_paths}


def find_symbol(
    parsed_files: dict[str, ParsedFile],
    query: str,
    scope: str | None = None,
) -> list[dict]:
    """
    Search for a symbol by name across all parsed files.
    Returns list of match dicts.
    """
    results = []
    query_lower = query.lower()

    for path, pf in parsed_files.items():
        if scope and scope not in path:
            continue
        if pf.parse_error:
            continue
        for sym in pf.symbols:
            if query_lower in sym.name.lower():
                results.append({
                    "file": path,
                    "line": sym.line,
                    "name": sym.name,
                    "kind": sym.kind,
                    "parent": sym.parent,
                    "docstring": sym.docstring,
                })
        for imp in pf.imports:
            name = imp.get("name") or imp.get("module", "")
            module = imp.get("module", "")
            if query_lower in name.lower() or query_lower in module.lower():
                results.append({
                    "file": path,
                    "line": imp["line"],
                    "name": name,
                    "kind": "import",
                    "module": module,
                    "parent": "",
                    "docstring": "",
                })

    return results
