"""
analysis/url_scanner.py
-----------------------
Scans Django / Flask / FastAPI route definitions and returns HTTP entry points.
Reads only. Never writes to disk.

Supports:
  - Django urls.py  (path(), re_path(), url())
  - Flask / FastAPI @app.route / @router.get/post/put/delete/patch decorators
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from analysis.file_walker import walk_repo


@dataclass
class RouteEntry:
    method: str          # "GET", "POST", "ANY", etc.
    url_pattern: str     # e.g. "/payments/"
    view_name: str       # e.g. "PaymentCreateView" or "create_payment"
    file_path: str
    line: int
    framework: str       # "django" | "flask" | "fastapi"


def scan_routes(
    repo_path: str | Path,
    target: str | None = None,
    ignore: list[str] | None = None,
) -> list[RouteEntry]:
    """
    Scan all Python files for HTTP route definitions.
    Returns a list of RouteEntry objects.
    """
    repo_path = Path(repo_path)
    file_info = walk_repo(repo_path, target=target, ignore=ignore)
    routes: list[RouteEntry] = []

    for file_meta in file_info["files"]:
        file_path = repo_path / file_meta["path"]
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=str(file_path))
        except (OSError, SyntaxError):
            continue

        rel_path = file_meta["path"]

        # Django-style urls.py scanning
        if file_meta["name"] in ("urls.py", "url_patterns.py") or "urls" in rel_path:
            routes.extend(_scan_django_urls(tree, rel_path))

        # Decorator-based scanning (Flask / FastAPI)
        routes.extend(_scan_decorator_routes(tree, rel_path))

    return routes


def _resolve_view_name(node: ast.AST) -> str:
    """Recursively resolve name of a view from AST node (Name, Attribute, Call, Constant)."""
    if isinstance(node, ast.Name):
        return node.id
    elif isinstance(node, ast.Attribute):
        val = _resolve_view_name(node.value)
        return f"{val}.{node.attr}"
    elif isinstance(node, ast.Call):
        func_val = _resolve_view_name(node.func)
        return f"{func_val}()"
    elif isinstance(node, ast.Constant):
        return str(node.value)
    return "?"


def _scan_django_urls(tree: ast.AST, file_path: str) -> list[RouteEntry]:
    """Extract Django path()/re_path()/url() calls."""
    routes: list[RouteEntry] = []

    class UrlVisitor(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            func = node.func
            func_name = ""
            if isinstance(func, ast.Name):
                func_name = func.id
            elif isinstance(func, ast.Attribute):
                func_name = func.attr

            if func_name in ("path", "re_path", "url") and len(node.args) >= 2:
                # First arg: URL pattern
                url_pattern = "<pattern>"
                if isinstance(node.args[0], ast.Constant):
                    url_pattern = str(node.args[0].value)
                else:
                    try:
                        url_pattern = ast.unparse(node.args[0])
                    except Exception:
                        url_pattern = "<pattern>"

                # Second arg: view
                view_name = _resolve_view_name(node.args[1])

                routes.append(RouteEntry(
                    method="ANY",
                    url_pattern=url_pattern,
                    view_name=view_name,
                    file_path=file_path,
                    line=node.lineno,
                    framework="django",
                ))
            self.generic_visit(node)

    UrlVisitor().visit(tree)
    return routes


# HTTP method decorators for Flask/FastAPI
_ROUTE_DECORATORS = {
    "get": "GET",
    "post": "POST",
    "put": "PUT",
    "patch": "PATCH",
    "delete": "DELETE",
    "route": "ANY",
    "api_route": "ANY",
}


def _scan_decorator_routes(tree: ast.AST, file_path: str) -> list[RouteEntry]:
    """Extract Flask / FastAPI decorator-based routes."""
    routes: list[RouteEntry] = []

    # Detect FastAPI imports to classify framework accurately
    has_fastapi_import = False
    for subnode in ast.walk(tree):
        if isinstance(subnode, ast.Import):
            for alias in subnode.names:
                if "fastapi" in alias.name:
                     has_fastapi_import = True
        elif isinstance(subnode, ast.ImportFrom):
            if subnode.module and "fastapi" in subnode.module:
                 has_fastapi_import = True

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        for decorator in node.decorator_list:
            method = None
            url_pattern = None
            framework = "flask"

            # @app.get("/path") or @router.post("/path")
            if isinstance(decorator, ast.Call):
                dec_func = decorator.func
                dec_name = ""
                if isinstance(dec_func, ast.Attribute):
                    dec_name = dec_func.attr
                elif isinstance(dec_func, ast.Name):
                    dec_name = dec_func.id

                dec_name_lower = dec_name.lower()
                if dec_name_lower in _ROUTE_DECORATORS:
                    method = _ROUTE_DECORATORS[dec_name_lower]
                    
                    # Extract URL pattern (positional or keyword argument)
                    if decorator.args:
                        if isinstance(decorator.args[0], ast.Constant):
                            url_pattern = str(decorator.args[0].value)
                        else:
                            try:
                                url_pattern = ast.unparse(decorator.args[0])
                            except Exception:
                                url_pattern = "<path>"
                    elif decorator.keywords:
                        for kw in decorator.keywords:
                            if kw.arg in ("rule", "path"):
                                if isinstance(kw.value, ast.Constant):
                                    url_pattern = str(kw.value.value)
                                else:
                                    try:
                                        url_pattern = ast.unparse(kw.value)
                                    except Exception:
                                        url_pattern = "<path>"
                                break
                    if url_pattern is None:
                        url_pattern = "<path>"
                        
                    # For route/api_route, check for explicit methods keyword argument
                    if dec_name_lower in ("route", "api_route") and decorator.keywords:
                        methods_list = []
                        for kw in decorator.keywords:
                            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                                for elt in kw.value.elts:
                                    if isinstance(elt, ast.Constant):
                                        methods_list.append(str(elt.value).upper())
                        if methods_list:
                            method = "|".join(methods_list)

                    # Detect framework
                    if has_fastapi_import:
                        framework = "fastapi"
                    elif isinstance(dec_func, ast.Attribute):
                        owner = dec_func.value
                        if isinstance(owner, ast.Name) and owner.id.lower() in ("router", "api"):
                            framework = "fastapi"

            # @app.route("/path") no-parens edge case or bare decorator
            elif isinstance(decorator, ast.Attribute):
                if decorator.attr.lower() in _ROUTE_DECORATORS:
                    method = _ROUTE_DECORATORS[decorator.attr.lower()]
                    url_pattern = "<path>"
                    if has_fastapi_import:
                        framework = "fastapi"

            if method and url_pattern:
                routes.append(RouteEntry(
                    method=method,
                    url_pattern=url_pattern,
                    view_name=node.name,
                    file_path=file_path,
                    line=node.lineno,
                    framework=framework,
                ))

    return routes


def format_routes(routes: list[RouteEntry]) -> str:
    """Format route list as a readable string."""
    if not routes:
        return "No HTTP routes found."

    lines = ["HTTP Entry Points", "=" * 40]
    by_framework: dict[str, list[RouteEntry]] = {}
    for r in routes:
        by_framework.setdefault(r.framework, []).append(r)

    for framework, framework_routes in sorted(by_framework.items()):
        lines.append(f"\n[{framework.upper()}]")
        for r in sorted(framework_routes, key=lambda x: x.url_pattern):
            lines.append(
                f"  {r.method:6s} {r.url_pattern:40s} → {r.view_name}  [{r.file_path}:{r.line}]"
            )

    return "\n".join(lines)
