"""
analysis/signal_scanner.py
--------------------------
Scans ASTs of files for Django signal receiver registrations and signal send calls.
Integrates signal receivers as call edges in the call graph.
"""

from __future__ import annotations

import ast
from pathlib import Path
from dataclasses import dataclass
from typing import Any
from analysis.ast_parser import CallEdge, ParsedFile


@dataclass
class SignalReceiver:
    signal_name: str
    receiver_name: str
    sender_name: str | None
    file_path: str
    line: int


@dataclass
class SignalSendCall:
    signal_name: str
    caller: str
    file_path: str
    line: int


class _SignalVisitor(ast.NodeVisitor):
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.receivers: list[SignalReceiver] = []
        self.send_calls: list[SignalSendCall] = []
        self._current_func: list[str] = []
        self._class_stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        prefix = f"{self._class_stack[-1]}." if self._class_stack else ""
        qualified = prefix + node.name
        self._current_func.append(qualified)

        # Check for @receiver decorator
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Call):
                dec_func = decorator.func
                dec_name = ""
                if isinstance(dec_func, ast.Name):
                    dec_name = dec_func.id
                elif isinstance(dec_func, ast.Attribute):
                    dec_name = dec_func.attr

                if dec_name == "receiver" and decorator.args:
                    try:
                        sig_name = ast.unparse(decorator.args[0])
                    except Exception:
                        sig_name = "<unknown>"
                    sender_name = None
                    for kw in decorator.keywords:
                        if kw.arg == "sender":
                            try:
                                sender_name = ast.unparse(kw.value)
                            except Exception:
                                pass

                    self.receivers.append(
                        SignalReceiver(
                            signal_name=sig_name,
                            receiver_name=qualified,
                            sender_name=sender_name,
                            file_path=self.file_path,
                            line=node.lineno,
                        )
                    )

        self.generic_visit(node)
        self._current_func.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute):
            if func.attr in ("send", "send_robust"):
                try:
                    sig_name = ast.unparse(func.value)
                except Exception:
                    sig_name = "<unknown>"
                caller = self._current_func[-1] if self._current_func else "<module>"
                self.send_calls.append(
                    SignalSendCall(
                        signal_name=sig_name,
                        caller=caller,
                        file_path=self.file_path,
                        line=node.lineno,
                    )
                )
        self.generic_visit(node)


def scan_signals(parsed_files: dict[str, ParsedFile]) -> list[CallEdge]:
    """
    Scan all files, identify signal senders & receivers, and return CallEdges
    representing the decoupled trigger links.
    """
    receivers: list[SignalReceiver] = []
    send_calls: list[SignalSendCall] = []

    for path_str in parsed_files:
        try:
            source = Path(path_str).read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=path_str)
            visitor = _SignalVisitor(path_str)
            visitor.visit(tree)
            receivers.extend(visitor.receivers)
            send_calls.extend(visitor.send_calls)
        except Exception:
            continue

    edges: list[CallEdge] = []
    for sc in send_calls:
        sc_sig_base = sc.signal_name.split(".")[-1].lower()
        for rec in receivers:
            rec_sig_base = rec.signal_name.split(".")[-1].lower()
            if sc_sig_base == rec_sig_base:
                edges.append(
                    CallEdge(
                        caller=sc.caller,
                        callee=rec.receiver_name,
                        file_path=sc.file_path,
                        line=sc.line,
                        condition=f"via Django signal: {sc.signal_name}",
                        condition_type="except",  # standard mapping condition category
                    )
                )
    return edges
