import os
import unittest
import tempfile
import shutil
import ast
from pathlib import Path

# CodeMap modules
from analysis.ast_parser import parse_file, find_symbol, ParsedFile
from analysis.call_graph import trace_callers, trace_callees, CallEdge
from analysis.import_graph import ImportGraph
from analysis.url_scanner import scan_routes, RouteEntry
from config import load_config


class TestASTParser(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_compound_nested_conditions(self):
        # Create a temp Python file with nested conditions
        file_path = Path(self.test_dir) / "nested_conds.py"
        code = """
def process_payment(amount):
    if pending:
        if amount > 10000:
            call_gateway()
        else:
            save_local()
"""
        file_path.write_text(code, encoding="utf-8")
        parsed = parse_file(file_path)

        self.assertFalse(parsed.parse_error)
        self.assertEqual(len(parsed.call_edges), 2)

        # Check call_gateway() condition
        gateway_call = next(e for e in parsed.call_edges if e.callee == "call_gateway")
        self.assertEqual(gateway_call.condition, "if pending AND amount > 10000")

        # Check save_local() condition
        local_call = next(e for e in parsed.call_edges if e.callee == "save_local")
        self.assertEqual(local_call.condition, "if pending AND else (not amount > 10000)")

    def test_try_except_handling(self):
        file_path = Path(self.test_dir) / "try_except.py"
        code = """
def run():
    try:
        perform_action()
    except ValueError as e:
        handle_value_error()
    except Exception:
        handle_generic_error()
"""
        file_path.write_text(code, encoding="utf-8")
        parsed = parse_file(file_path)

        self.assertFalse(parsed.parse_error)

        action_call = next(e for e in parsed.call_edges if e.callee == "perform_action")
        self.assertEqual(action_call.condition, "try")

        val_err_call = next(e for e in parsed.call_edges if e.callee == "handle_value_error")
        self.assertEqual(val_err_call.condition, "on ValueError")

        generic_err_call = next(e for e in parsed.call_edges if e.callee == "handle_generic_error")
        self.assertEqual(generic_err_call.condition, "on Exception")


class TestCallGraph(unittest.TestCase):
    def setUp(self):
        # Build dummy edges list
        self.edges = [
            CallEdge(caller="A", callee="B", file_path="A.py", line=10),
            CallEdge(caller="B", callee="C", file_path="B.py", line=20),
            CallEdge(caller="C", callee="D", file_path="C.py", line=30),
            CallEdge(caller="E", callee="B", file_path="E.py", line=40, condition="if x"),
        ]

    def test_trace_callees(self):
        # Tracing forward from A
        res = trace_callees(self.edges, "A", max_depth=15)
        # Should find A -> B -> C -> D
        node_names = [n.qualified_name for n in res.nodes]
        self.assertIn("A", node_names)
        self.assertIn("B", node_names)
        self.assertIn("C", node_names)
        self.assertIn("D", node_names)
        self.assertNotIn("E", node_names)

    def test_trace_callers(self):
        # Tracing backward from B
        res = trace_callers(self.edges, "B", max_depth=15)
        # B is called by A and E
        node_names = [n.qualified_name for n in res.nodes]
        self.assertIn("B", node_names)
        self.assertIn("A", node_names)
        self.assertIn("E", node_names)
        self.assertNotIn("D", node_names)


class TestImportGraph(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_import_graph_and_cycles(self):
        # Create circular imports
        file_a = Path(self.test_dir) / "module_a.py"
        file_b = Path(self.test_dir) / "module_b.py"
        file_c = Path(self.test_dir) / "module_c.py"

        file_a.write_text("import module_b\n", encoding="utf-8")
        file_b.write_text("import module_c\n", encoding="utf-8")
        file_c.write_text("import module_a\n", encoding="utf-8")

        parsed_files = {
            str(file_a): parse_file(file_a),
            str(file_b): parse_file(file_b),
            str(file_c): parse_file(file_c),
        }

        graph = ImportGraph(self.test_dir, parsed_files)
        cycles = graph.find_cycles()

        # Should find cycle module_a -> module_b -> module_c -> module_a
        self.assertEqual(len(cycles), 1)
        self.assertIn("module_a.py", cycles[0])
        self.assertIn("module_b.py", cycles[0])
        self.assertIn("module_c.py", cycles[0])

        top_imported = graph.get_top_imported()
        self.assertEqual(len(top_imported), 3)


class TestURLScanner(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_django_and_fastapi_scanning(self):
        django_file = Path(self.test_dir) / "urls.py"
        django_code = """
from django.urls import path
from views import create_payment
urlpatterns = [
    path('payments/create/', create_payment, name='pay-create'),
]
"""
        django_file.write_text(django_code, encoding="utf-8")

        fastapi_file = Path(self.test_dir) / "main.py"
        fastapi_code = """
from fastapi import FastAPI
app = FastAPI()
@app.post("/payments/webhook")
async def handle_webhook():
    pass
"""
        fastapi_file.write_text(fastapi_code, encoding="utf-8")

        routes = scan_routes(self.test_dir)
        self.assertEqual(len(routes), 2)

        django_route = next(r for r in routes if r.framework == "django")
        self.assertEqual(django_route.url_pattern, "payments/create/")
        self.assertEqual(django_route.view_name, "create_payment")

        fastapi_route = next(r for r in routes if r.framework == "fastapi")
        self.assertEqual(fastapi_route.url_pattern, "/payments/webhook")
        self.assertEqual(fastapi_route.view_name, "handle_webhook")


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_default_config_fallback(self):
        config = load_config(self.test_dir)
        self.assertEqual(config["max_depth"], 15)
        self.assertEqual(config["max_file_size_kb"], 200)
        self.assertIn("tests", config["ignore"])


if __name__ == "__main__":
    unittest.main()
